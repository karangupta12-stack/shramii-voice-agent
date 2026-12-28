"""Scheduling integration tests with live HTTP, isolated databases and a fake model."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from threading import Barrier
from unittest.mock import patch

import httpx
import pytest
from bson.json_util import dumps
from django.core.management import call_command
from django.db import connection
from pymongo.errors import AutoReconnect
from pymongo.synchronous.collection import Collection

from agents.extraction import Extraction
from bookings.models import Customer, Schedule, Technician, Visit, WaitingEntry
from calls.models import DetailSession, SchedulingDecision, TranscriptOutbox
from core.dates import tomorrow


@pytest.fixture
def api(seeded, isolated_mongo, fake_model, live_server):
    with httpx.Client(base_url=live_server.url + "/api/v1/", trust_env=False, timeout=15) as client:
        yield client


def post(api, path, code=200, **data):
    response = api.post(path, json=data)
    assert response.status_code == code, response.text
    return response.json()


def keypad(api, visit, key):
    call = post(api, "calls/start", 201, visit_id=visit)["call_id"]
    event = {"no_answer": True} if key is None else {"response": key}
    post(api, "calls/respond", call_id=call, event_id=f"key-{visit}", **event)
    return call


def collect(api, fake_model, visit, window, key="3"):
    call = keypad(api, visit, key)
    post(api, "details/start", 201, visit_id=visit)
    fake_model[0].append({
        **dict.fromkeys(Extraction.model_fields), "problem": "broken", "landmark": "City Park",
        "preferred_time": window, "time_quote": window, "language": "English", "unclear_fields": [],
    })
    result = post(api, "details/respond", call_id=call, event_id=f"text-{visit}",
                  text=f"It is broken. Near City Park. Come {window}.")
    assert result["state"] == "complete"
    return call


def run(api, visit, event=None, code=200):
    return post(api, "decisions/run", code, visit_id=visit, event_id=event or f"run-{visit}")


def respond(api, offer, slot=None, event="accept", code=200):
    choice = {"accept": False} if slot is None else {"accept": True, "slot_id": slot}
    return post(api, "decisions/respond", code, visit_id=offer["visit_id"],
                decision_id=offer["decision_id"], event_id=event, **choice)


def active(visit):
    return Schedule.objects.get(visit_id=visit, assignment_status="active")


def test_match_retains_and_replays(api, fake_model, isolated_mongo):
    old = active(1)
    call = collect(api, fake_model, 1, "09:00-11:00", "1")
    result = run(api, 1)
    assert result["action"] == "retain" and result["call_id"] == call
    assert active(1).pk == old.pk and active(1).technician_id == old.technician_id
    assert result["reason"] == active(1).decision_reason
    assert api.get("decisions/1").json() == run(api, 1) == result
    run(api, 1, "another", 409)
    run(api, 2, "run-1", 409)
    run(api, 1, "key-1", 409)
    assert SchedulingDecision.objects.count() == 1
    assert isolated_mongo.decision_logs.count_documents({"source": "execution"}) == 1


def test_invalid_workflow(api):
    run(api, 999, code=404)
    run(api, 1, code=409)
    assert api.get("decisions/1").status_code == 404
    post(api, "decisions/run", 400, visit_id=0, event_id="bad id")
    post(api, "decisions/run", 400, visit_id=1, event_id="bypass", action="cancel")
    keypad(api, 1, "1")
    run(api, 1, code=409)
    assert not SchedulingDecision.objects.exists()


def test_fcfs_pending_and_duplicate_promotion(api, day):
    initial = active(1)
    keypad(api, 1, "2")
    assert not Schedule.objects.filter(visit_id=1, assignment_status="active").exists()
    result = run(api, 1)
    assert result["action"] == "promote_waiting" and result["status"] == "pending_confirmation"
    assert result["waiting_entry_id"] == 1 and "Riya Joshi" in result["reason"]
    promoted = Visit.objects.get(pk=result["resulting_assignment"]["visit_id"])
    assert promoted.customer.name == "Riya Joshi" and promoted.booking_status == "pending"
    row = active(promoted.pk)
    assert (row.scheduled_date, row.technician_id, row.slot_id) == (day, initial.technician_id, initial.slot_id)
    assert WaitingEntry.objects.get(pk=1).status == "promoted"
    assert run(api, 1) == result
    run(api, 1, "new-id", 409)
    assert Visit.objects.count() == Schedule.objects.count() == 11
    assert WaitingEntry.objects.filter(status="waiting").count() == 3
    assert Schedule.objects.get(pk=initial.pk).assignment_status == "released"


@pytest.mark.parametrize("disqualifier", ["opt_out", "assigned", "not_mock", "wrong_date"])
def test_skip_ineligible(api, disqualifier):
    if disqualifier == "opt_out":
        Customer.objects.filter(pk=11).update(do_not_call=True)
    elif disqualifier == "assigned":
        Visit.objects.filter(pk=6).update(customer_id=11)
    elif disqualifier == "not_mock":
        Customer.objects.filter(pk=11).update(phone_identifier="NOT-A-DEMO")
    else:
        WaitingEntry.objects.filter(pk=1).update(requested_date=date(2030, 1, 1))
    keypad(api, 1, "2")
    result = run(api, 1)
    assert "Lata Rao" in result["reason"] and result["waiting_entry_id"] == 3
    assert WaitingEntry.objects.get(pk=1).status == "waiting"


def test_empty_queue_keeps_slot_free(api):
    keypad(api, 3, "2")
    result = run(api, 3)
    assert result["action"] == "leave_released" and result["status"] == "available"
    assert result["resulting_assignment"] is None
    assert Schedule.objects.filter(assignment_status="active").count() == 9
    assert WaitingEntry.objects.filter(status="waiting").count() == 4


@pytest.mark.parametrize("visit,key", [(8, "3"), (1, "1")])
def test_reschedule_and_history(api, fake_model, visit, key):
    old = active(visit)
    collect(api, fake_model, visit, "14:00-16:00", key)
    result = run(api, visit)
    assert result["action"] == "reschedule" and result["technician_id"] == 3
    assert result["requested_slot"]["slot_id"] == 3
    old.refresh_from_db()
    assert old.assignment_status == "released"
    assert active(visit).slot_id == 3 and active(visit).technician_id == 3
    booking = Visit.objects.get(pk=visit)
    assert booking.preferred_slot_id == 3 and booking.booking_status == "confirmed"
    assert booking.original_visit_date == booking.current_visit_date
    assert Schedule.objects.filter(visit_id=visit).count() == 2


def test_priority_current_then_lowest_eligible_id(api, fake_model):
    Schedule.objects.filter(visit_id=3).update(assignment_status="released")
    collect(api, fake_model, 8, "14:00-16:00")
    assert run(api, 8)["technician_id"] == 3
    Schedule.objects.filter(visit_id=7).update(assignment_status="released")
    collect(api, fake_model, 10, "14:00-16:00")
    assert run(api, 10)["technician_id"] == 1


def test_full_slot_acceptance_and_stale_offer(api, fake_model):
    old = active(2)
    call = collect(api, fake_model, 2, "09:00-11:00")
    offer = run(api, 2)
    assert offer["action"] == "offer_alternatives"
    assert [x["slot_id"] for x in offer["alternative_slots"]] == [3, 4]
    assert active(2).pk == old.pk
    respond(api, offer, 1, "not-offered", 409)
    result = respond(api, offer, 4)
    assert result["action"] == "reschedule" and active(2).technician_id == 2
    assert active(2).slot_id == 4 and respond(api, offer, 4) == result
    assert DetailSession.objects.get(pk=call).details["preferred_time"] == "16:00-18:00"
    respond(api, offer, 3, "superseded", 409)
    assert active(2).slot_id == 4


def test_offer_loses_availability_and_rejection(api, fake_model):
    collect(api, fake_model, 2, "09:00-11:00")
    offer = run(api, 2)
    collect(api, fake_model, 5, "14:00-16:00")
    run(api, 5)
    refreshed = respond(api, offer, 3)
    assert refreshed["action"] == "offer_alternatives"
    assert [s["slot_id"] for s in refreshed["alternative_slots"]] == [1, 4]
    assert active(2).slot_id == 2
    rejected = respond(api, refreshed, event="reject")
    assert rejected["human_handoff"] and "rejected" in rejected["reason"]
    assert active(2).slot_id == 2


def test_no_replacement(api, fake_model):
    # All windows for the remaining active technician are already occupied.
    Technician.objects.exclude(pk=1).update(active=False)
    collect(api, fake_model, 2, "09:00-11:00")
    result = run(api, 2)
    assert result["human_handoff"] and not result["alternative_slots"]
    assert active(2).slot_id == 2


@pytest.mark.parametrize("message", ["There is a burning smell", "Actually, I will not be home."])
def test_handoff_and_execution_query(api, isolated_mongo, message):
    call = keypad(api, 1, "1")
    post(api, "details/start", 201, visit_id=1)
    post(api, "details/respond", call_id=call, event_id="detail", text=message)
    result = run(api, 1)
    assert result["human_handoff"] and result["reason"] == result["handoff_reason"]
    assert active(1).slot_id == 1
    logs = list(isolated_mongo.decision_logs.find({"source": "execution", "human_handoff": True}))
    assert len(logs) == 1 and logs[0]["_id"] == result["decision_id"]
    assert logs[0]["call_id"] == call and logs[0]["timestamp"].tzinfo
    assert logs[0]["visit_id"] == 1 and logs[0]["reason"] == result["reason"]
    assert api.get("schedules/summary").json()["human_review_cases"] == 1


@pytest.mark.parametrize("key,action", [(None, "retry_call"), ("Stop calling me", "opt_out")])
def test_non_booking_outcomes(api, key, action):
    old = active(1)
    keypad(api, 1, key)
    result = run(api, 1)
    assert result["action"] == action
    assert active(1).pk == old.pk and Visit.objects.get(pk=1).booking_status == "pending"
    if action == "opt_out":
        post(api, "calls/start", 409, visit_id=1)
    else:
        assert result["next_action"] == "retry_later"


def test_invalid_keypad_and_handoff(api):
    call = keypad(api, 1, "7")
    run(api, 1, code=409)
    for key in ("bad2", "bad3"):
        post(api, "calls/respond", call_id=call, event_id=key, response="7")
    result = run(api, 1)
    assert result["human_handoff"] and "limit" in result["reason"]
    assert active(1).slot_id == 1


def test_summary_dates_and_counts(api, day):
    summary = api.get("schedules/summary").json()
    assert summary["date"] == day.isoformat() == "2027-01-15"
    assert summary == api.get(f"schedules/summary?date={day}").json()
    assert summary["total_capacity"] == 12 and summary["available_slots"] == 2
    assert summary["active_reservations"] == summary["awaiting_confirmation"] == 10
    assert summary["remaining_waiting_list"] == 4 and summary["confirmed_appointments"] == 0
    assert api.get("schedules/summary?date=2027-01-16").json()["active_reservations"] == 0
    assert api.get("schedules/summary?date=oops").status_code == 400


def test_indian_midnight():
    with patch("core.dates.datetime", wraps=datetime) as clock:
        clock.now.side_effect = lambda zone: datetime(2026, 12, 31, 18, 29, 59, tzinfo=timezone.utc).astimezone(zone)
        assert tomorrow() == date(2027, 1, 1)
        clock.now.side_effect = lambda zone: datetime(2026, 12, 31, 18, 30, tzinfo=timezone.utc).astimezone(zone)
        assert tomorrow() == date(2027, 1, 2)


def race(api, first, second):
    from django.db.backends.signals import connection_created

    # Both HTTP handlers must establish independent PostgreSQL connections.
    gate = Barrier(2)
    pids = set()

    def connected(sender, connection, **kwargs):
        pids.add(connection.connection.info.backend_pid)
        gate.wait(timeout=8)

    connection_created.connect(connected)
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            tasks = [workers.submit(api.post, path, json=payload) for path, payload in (first, second)]
            results = [task.result() for task in tasks]
    finally:
        connection_created.disconnect(connected)
    assert len(pids) == 2
    return results


def allocation(visit, event):
    return "decisions/run", {"visit_id": visit, "event_id": event}


def duplicates(day):
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT technician_id, slot_id, count(*) FROM schedules
            WHERE scheduled_date = %s AND assignment_status = 'active'
            GROUP BY technician_id, slot_id HAVING count(*) > 1
        """, [day])
        return cursor.fetchall()


def test_race_one_available_slot(api, fake_model, day):
    for visit in (1, 2):
        collect(api, fake_model, visit, "14:00-16:00")
    results = race(api, allocation(1, "a"), allocation(2, "b"))
    assert [r.status_code for r in results] == [200, 200]
    assert sorted(r.json()["action"] for r in results) == ["offer_alternatives", "reschedule"]
    assert sum(active(i).slot_id == 3 for i in (1, 2)) == 1
    assert not duplicates(day)


def test_race_two_cancellations_one_waiter(api, day):
    Customer.objects.filter(pk=13).update(do_not_call=True)
    for visit in (1, 5):
        keypad(api, visit, "2")
    results = race(api, allocation(1, "one"), allocation(5, "two"))
    assert [r.status_code for r in results] == [200, 200]
    assert sorted(r.json()["action"] for r in results) == ["leave_released", "promote_waiting"]
    assert WaitingEntry.objects.filter(status="promoted").count() == 1
    assert Visit.objects.filter(customer_id=11).count() == 1
    assert not duplicates(day)


def test_race_same_decision(api):
    keypad(api, 1, "2")
    first, second = race(api, allocation(1, "same"), allocation(1, "same"))
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert SchedulingDecision.objects.count() == 1
    assert WaitingEntry.objects.filter(status="promoted").count() == 1


def test_race_reschedule_and_cancel(api, fake_model, day):
    call = collect(api, fake_model, 1, "14:00-16:00")
    cancel = ("details/respond", {"call_id": call, "event_id": "cancel", "text": "cancel"})
    first, second = race(api, allocation(1, "allocate"), cancel)
    assert first.status_code == second.status_code == 200
    assert first.json()["action"] in {"reschedule", "promote_waiting"}
    assert Visit.objects.get(pk=1).booking_status == "cancelled"
    assert not Schedule.objects.filter(visit_id=1, assignment_status="active").exists()
    assert not duplicates(day)


@pytest.mark.parametrize("cancellation", [False, True])
def test_rollback_after_assignment_write(api, fake_model, isolated_mongo, cancellation):
    if cancellation:
        keypad(api, 1, "2")
    else:
        collect(api, fake_model, 1, "14:00-16:00")
    before = list(Schedule.objects.order_by("id").values())
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE scheduling_decisions ADD CONSTRAINT test_reject CHECK (false)")
    try:
        assert run(api, 1, code=500) == {"detail": "Database operation failed."}
    finally:
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE scheduling_decisions DROP CONSTRAINT test_reject")
    assert list(Schedule.objects.order_by("id").values()) == before
    assert Visit.objects.count() == 10 and WaitingEntry.objects.filter(status="waiting").count() == 4
    assert Visit.objects.get(pk=1).booking_status == ("cancelled" if cancellation else "reschedule_requested")
    assert not TranscriptOutbox.objects.filter(event_type="scheduling_decision").exists()
    assert isolated_mongo.decision_logs.count_documents({}) == 0


def test_lost_mongo_ack_and_replay_without_sql_locks(api, isolated_mongo, monkeypatch):
    keypad(api, 1, "2")
    original = Collection.update_one

    def lose_ack(collection, *args, **kwargs):
        assert not connection.in_atomic_block
        result = original(collection, *args, **kwargs)
        if collection.name == "decision_logs":
            raise AutoReconnect("lost acknowledgement")
        return result

    with monkeypatch.context() as scoped:
        scoped.setattr(Collection, "update_one", lose_ack)
        result = run(api, 1)
    pending = TranscriptOutbox.objects.get(event_type="scheduling_decision")
    assert pending.sent_at is None
    assert isolated_mongo.decision_logs.count_documents({}) == 1
    call_command("replay_transcripts")
    call_command("replay_transcripts")
    pending.refresh_from_db()
    assert pending.sent_at is not None and run(api, 1) == result
    assert isolated_mongo.decision_logs.count_documents({}) == 1
    assert isolated_mongo.transcripts.count_documents({"event_type": "scheduling_decision"}) == 0
    assert Visit.objects.count() == 11 and SchedulingDecision.objects.count() == 1


def test_offer_invalidated_by_new_customer_input(api, fake_model):
    call = collect(api, fake_model, 2, "09:00-11:00")
    offer = run(api, 2)
    post(api, "details/respond", call_id=call, event_id="new-info", text="There is a burning smell")
    respond(api, offer, 3, code=409)
    assert run(api, 2, "urgent")["human_handoff"]
    assert active(2).slot_id == 2


def test_failed_correction_blocks_old_preference(api, fake_model):
    call = collect(api, fake_model, 1, "14:00-16:00")
    fake_model[0].append(httpx.ReadTimeout("timeout"))
    post(api, "details/respond", 503, call_id=call, event_id="correct", text="Actually come at 4 PM")
    run(api, 1, code=409)
    assert active(1).slot_id == 1
    assert not SchedulingDecision.objects.exists()


def test_unverifiable_reservation_in_review_count(api, fake_model):
    collect(api, fake_model, 1, "14:00-16:00")
    Schedule.objects.filter(visit_id=1).update(assignment_status="released")
    result = run(api, 1)
    assert result["human_handoff"] and result["workflow_state"] == "complete"
    summary = api.get("schedules/summary").json()
    assert summary["human_review_cases"] == 1 and summary["active_reservations"] == 9


def test_daily_schedule_and_handoff_records(api, fake_model, isolated_mongo, day):
    """Print reproducible evidence before pytest removes the isolated databases."""
    before = api.get("schedules/summary").json()
    assert before["active_reservations"] == 10 and before["remaining_waiting_list"] == 4
    assert Technician.objects.filter(active=True).count() == 3 and before["total_capacity"] == 12

    collect(api, fake_model, 5, "09:00-11:00", "1")
    confirmed = run(api, 5)
    keypad(api, 1, "2")
    promotion = run(api, 1)
    collect(api, fake_model, 9, "14:00-16:00")
    moved = run(api, 9)
    collect(api, fake_model, 7, "09:00-11:00")
    full = run(api, 7)
    call = keypad(api, 4, "3")
    post(api, "details/start", 201, visit_id=4)
    post(api, "details/respond", call_id=call, event_id="hazard", text="There is a burning smell.")
    urgent = run(api, 4)
    assert [r["action"] for r in [confirmed, promotion, moved, full, urgent]] == [
        "retain", "promote_waiting", "reschedule", "offer_alternatives", "human_handoff",
    ]
    assert [s["slot_id"] for s in full["alternative_slots"]] == [2, 4]
    after = api.get("schedules/summary").json()
    assert after["remaining_waiting_list"] == 3 and after["human_review_cases"] == 1
    assert after["confirmed_appointments"] == 2 and after["awaiting_confirmation"] == 6

    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT technician_id, count(*), count(*) FILTER (WHERE v.booking_status = 'confirmed')
            FROM schedules s JOIN visits v ON v.id = s.visit_id
            WHERE scheduled_date = %s AND assignment_status = 'active'
            GROUP BY technician_id ORDER BY technician_id
        """, [day])
        totals = cursor.fetchall()
    clashes = duplicates(day)
    assert totals == [(1, 4, 0), (2, 3, 1), (3, 3, 1)] and not clashes
    logs = isolated_mongo.decision_logs
    decisions = list(logs.find({"source": "execution"}).sort("visit_id"))
    handoffs = list(logs.find({"source": "execution", "human_handoff": True}))
    assert len(decisions) == 5 and [d["visit_id"] for d in handoffs] == [4]
    for name, data in [("before", before), ("after", after), ("sql_totals", totals),
                       ("clashes", clashes), ("mongo_decisions", decisions), ("mongo_handoffs", handoffs)]:
        print("EVIDENCE", name, dumps(data))
