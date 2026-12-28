"""Exercise the real threaded Django server and separate SQL connections."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx
import pytest
from django.db import IntegrityError, connection, transaction
from pymongo.errors import AutoReconnect

from agents.calling import MENU, is_opt_out
from bookings.models import Customer, Schedule, Visit, WaitingEntry
from calls.models import CallResponse, CallSession, TranscriptOutbox
from mongodb.transcripts import deliver


@pytest.fixture
def api(seeded, transcripts, settings, live_server):
    settings.CALL_RETRY_LIMIT = 3
    with httpx.Client(base_url=live_server.url + "/api/v1/", trust_env=False, timeout=10) as client:
        yield client


def start(api, visit=1):
    result = api.post("calls/start", json={"visit_id": visit})
    assert result.status_code == 201, result.text
    return result.json()


def send(api, call, key, event="key-1"):
    data = {"call_id": call["call_id"], "event_id": event}
    if key is None:
        data["no_answer"] = True
    else:
        data["response"] = key
    return api.post("calls/respond", json=data)


def test_live_demo(api, transcripts):
    """Run with pytest -s to display actual requests' effects and MongoDB events."""
    for path in ["/", "/health", "/health/db", "/docs", "/openapi.json"]:
        assert api.get(str(api.base_url).split("/api/")[0] + path).status_code == 200
    for name, size in zip(
        ["customers", "technicians", "visits", "waiting-list", "time-slots", "schedules",
         "schedules/tomorrow"], [14, 3, 10, 4, 4, 10, 10],
    ):
        result = api.get(name)
        assert result.status_code == 200 and len(result.json()) == size

    for visit_id, key, status, assignment, action in [
        (1, "1", "confirmed", "active", "collect_details"),
        (2, "2", "cancelled", "released", "fill_waiting_list"),
        (3, "3", "reschedule_requested", "active", "collect_details"),
        (4, None, "pending", "active", "retry_later"),
        (5, "Stop calling me", "pending", "active", "end_call"),
    ]:
        visit = Visit.objects.get(pk=visit_id)
        slot = Schedule.objects.get(visit_id=visit_id)
        assert (visit.booking_status, slot.assignment_status) == ("pending", "active")
        call = start(api, visit_id)
        assert call["state"] == "awaiting_response" and MENU in call["greeting"]
        assert set(call["available_actions"]) == {"1", "2", "3"}
        if visit_id == 1:
            assert all(value in call["greeting"] for value in ("Asha Nair", "AC", "09:00", "11:00"))
        event = f"demo-{visit_id}"
        response = send(api, call, key, event)
        assert response.status_code == 200, response.text
        reply = response.json()
        assert send(api, call, key, event).json() == reply
        assert reply["next_action"] == action and reply["ended_at"]
        visit.refresh_from_db()
        slot.refresh_from_db()
        assert (visit.booking_status, slot.assignment_status) == (status, assignment)
        assert Schedule.objects.count() == 10
        assert WaitingEntry.objects.filter(status="waiting").count() == 4
        saved = CallResponse.objects.get(visit_id=visit_id)
        assert saved.raw_response == (key or "[no answer]")
        assert saved.call_id == UUID(call["call_id"])
        current = api.get("calls/" + call["call_id"])
        history = api.get(f"visits/{visit_id}/calls")
        assert current.status_code == history.status_code == 200
        assert history.json() == [current.json()]
        assert current.json()["state"] == reply["state"]
        docs = list(transcripts.find({"call_id": call["call_id"]}).sort("sequence"))
        assert [doc["event_id"] for doc in docs] == [
            "greeting:" + call["call_id"], event, "reply:" + event,
        ]
        assert [doc["message"] for doc in docs] == [call["greeting"], saved.raw_response, reply["message"]]
        print(f"Visit {visit_id}: pending/active -> {status}/{assignment}, {action}")
        print(call["greeting"], saved.raw_response, reply["message"], sep="\n")
        if visit_id == 1:
            print("MongoDB event", docs[1])
    assert transcripts.count_documents({}) == 15
    assert len(api.get("schedules/tomorrow").json()) == 9
    assert Customer.objects.get(pk=5).do_not_call
    assert CallSession.objects.get(pk=UUID(call["call_id"])).reason


def test_invalid_attempts_and_replays(api, transcripts):
    call = start(api)
    first = send(api, call, "7").json()
    assert first["invalid_attempts"] == 1 and MENU in first["message"]
    assert send(api, call, "7").json() == first
    assert send(api, call, "1").status_code == 409
    assert send(api, call, "7", "key-2").json()["invalid_attempts"] == 2
    last = send(api, call, "7", "key-3").json()
    assert last["invalid_attempts"] == 3 and last["human_handoff"] and last["reason"]
    assert last["state"] == last["next_action"] == "human_handoff"
    assert send(api, call, "7").json() == first
    assert send(api, call, "2", "late").status_code == 409
    assert Visit.objects.get(pk=1).booking_status == "pending"
    assert Schedule.objects.get(pk=1).assignment_status == "active"
    assert list(CallResponse.objects.order_by("id").values_list("attempt_number", flat=True)) == [1, 2, 3]
    assert transcripts.count_documents({}) == 7


def test_no_answer_and_retry(api, settings):
    first = start(api)
    assert send(api, first, None).json()["state"] == "no_answer"
    assert send(api, first, "[no answer]").status_code == 409
    second = start(api)
    assert send(api, second, None).status_code == 409
    settings.CALL_RETRY_LIMIT = 1
    assert send(api, second, "7", "second").json()["human_handoff"]
    assert len(api.get("visits/1/calls").json()) == 2
    assert list(CallResponse.objects.order_by("id").values_list("attempt_number", flat=True)) == [1, 2]


def test_opt_out_across_visits(api):
    Visit.objects.filter(pk=2).update(customer_id=1)
    phrase = "  MUJHE dobara  call mat KARNA! "
    result = send(api, start(api), phrase).json()
    assert result["state"] == "opted_out" and result["reason"]
    assert Customer.objects.get(pk=1).do_not_call
    assert CallResponse.objects.get().raw_response == phrase
    for visit_id in [1, 2]:
        assert api.post("calls/start", json={"visit_id": visit_id}).status_code == 409
        assert Visit.objects.get(pk=visit_id).booking_status == "pending"
        assert Schedule.objects.get(pk=visit_id).assignment_status == "active"


def test_exact_opt_out_phrases():
    for phrase in ["Do not call me again", "Stop calling me", "Don't call me",
                   "Mujhe dobara call mat karna", "Dobara phone mat karna", "DON\u2019T CALL ME."]:
        assert is_opt_out(phrase)
    assert not is_opt_out("Don't call me before 5")
    assert not is_opt_out("Can you stop calling me tomorrow?")


def test_errors_and_eligibility(api, day):
    assert api.post("calls/start", json={"visit_id": 999}).status_code == 404
    assert api.get("visits/999/calls").status_code == 404
    unknown = {"call_id": str(uuid4())}
    assert api.get("calls/" + unknown["call_id"]).status_code == 404
    assert send(api, unknown, "1").status_code == 404
    assert api.get("calls/not-a-uuid").status_code == 422
    Visit.objects.filter(pk=1).update(current_visit_date=day + timedelta(days=1))
    Visit.objects.filter(pk=2).update(booking_status="confirmed")
    Schedule.objects.filter(pk=3).update(assignment_status="released")
    Customer.objects.filter(pk=4).update(phone_identifier="NOT-A-DEMO")
    for visit_id in range(1, 5):
        assert api.post("calls/start", json={"visit_id": visit_id}).status_code == 409
    call = start(api, 5)
    assert api.post("calls/start", json={"visit_id": 5}).status_code == 409
    for invalid in [{}, {"response": "1", "no_answer": True}, {"response": "  "}]:
        body = {"call_id": call["call_id"], "event_id": "bad", **invalid}
        assert api.post("calls/respond", json=body).status_code == 422
    Visit.objects.filter(pk=5).update(booking_status="completed")
    assert send(api, call, "2").status_code == 409
    assert not CallResponse.objects.exists()


def test_active_call_unique_index(seeded):
    with pytest.raises(IntegrityError) as error, transaction.atomic():
        CallSession.objects.bulk_create([CallSession(visit_id=1), CallSession(visit_id=1)])
    assert error.value.__cause__.diag.constraint_name == "uq_open_call"


@pytest.mark.parametrize("same_event", [False, True])
def test_concurrent_responses(api, transcripts, same_event):
    call = start(api)
    gate = Barrier(2)

    def submit(key):
        gate.wait(timeout=5)
        return send(api, call, key, "event-" + key)

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(submit, ["2", "2" if same_event else "1"]))
    if same_event:
        assert results[0].json() == results[1].json()
        assert [r.status_code for r in results] == [200, 200]
    else:
        assert sorted(r.status_code for r in results) == [200, 409]
    saved = CallResponse.objects.get()
    assert Visit.objects.get(pk=1).booking_status == saved.response_type
    expected = "released" if saved.raw_response == "2" else "active"
    assert Schedule.objects.get(pk=1).assignment_status == expected
    assert transcripts.count_documents({}) == 3


def test_atomic_rollback(api, transcripts, request):
    call = start(api)
    # Force the final outbox insert to fail after the booking changes have flushed.
    def execute(sql):
        with connection.cursor() as cursor:
            cursor.execute(sql)

    execute("ALTER TABLE transcript_outbox ADD CONSTRAINT test_reply CHECK (event_type <> 'reply')")
    request.addfinalizer(lambda: execute("ALTER TABLE transcript_outbox DROP CONSTRAINT test_reply"))
    failure = send(api, call, "2")
    assert failure.status_code == 500
    assert failure.json() == {"detail": "Database operation failed."}
    assert Visit.objects.get(pk=1).booking_status == "pending"
    assert Schedule.objects.get(pk=1).assignment_status == "active"
    assert CallSession.objects.get().ended_at is None
    assert not CallResponse.objects.exists()
    assert transcripts.count_documents({}) == 1


def test_mongo_failure_recovery(api, transcripts, monkeypatch):
    # Lose the acknowledgement of the first real MongoDB write.
    def lost_ack(*args, **kwargs):
        transcripts.update_one(*args, **kwargs)
        raise AutoReconnect("simulated lost acknowledgement")

    broken = Mock()
    broken.update_one.side_effect = lost_ack
    monkeypatch.setattr("mongodb.transcripts.database", lambda: Mock(transcripts=broken))
    call = start(api)
    response = send(api, call, "2")
    assert response.status_code == 200
    assert Visit.objects.get(pk=1).booking_status == "cancelled"
    assert Schedule.objects.get(pk=1).assignment_status == "released"
    assert TranscriptOutbox.objects.filter(sent_at=None).count() == 3
    assert transcripts.count_documents({}) == 1
    assert deliver(transcripts) == 3
    assert deliver(transcripts) == 0
    monkeypatch.setattr("mongodb.transcripts.database", lambda: transcripts.database)
    assert send(api, call, "2").json() == response.json()
    assert CallResponse.objects.count() == 1
    docs = list(transcripts.find().sort("sequence"))
    assert [d["event_type"] for d in docs] == ["greeting", "cancelled", "reply"]
    assert all(d["timestamp"].tzinfo for d in docs)


def test_concurrent_starts_and_retry_after_invalid(api, transcripts):
    gate = Barrier(2)

    def attempt():
        gate.wait(timeout=5)
        return api.post("calls/start", json={"visit_id": 1})

    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(attempt) for _ in range(2)]
        results = [future.result() for future in futures]
    assert sorted(r.status_code for r in results) == [201, 409]
    call = next(r.json() for r in results if r.status_code == 201)
    assert send(api, call, "7").json()["state"] == "awaiting_response"
    assert send(api, call, "1", "corrected").json()["state"] == "confirmed"
    assert Visit.objects.get(pk=1).booking_status == "confirmed"
    assert transcripts.count_documents({}) == 5


def test_concurrent_event_id_across_calls(api, transcripts):
    from django.db.backends.signals import connection_created

    calls = [start(api, 1), start(api, 2)]
    gate = Barrier(2)
    backends = set()

    def record_connection(sender, connection, **kwargs):
        backends.add(connection.connection.info.backend_pid)
        gate.wait(timeout=5)

    connection_created.connect(record_connection)
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(lambda call: send(api, call, "2", "shared"), calls))
    finally:
        connection_created.disconnect(record_connection)
    assert len(backends) == 2
    assert sorted(r.status_code for r in results) == [200, 409]
    assert CallResponse.objects.count() == 1
    assert Schedule.objects.filter(assignment_status="released").count() == 1
    assert Visit.objects.filter(booking_status="cancelled").count() == 1
    assert CallSession.objects.filter(ended_at=None).count() == 1
    assert transcripts.count_documents({}) == 4
