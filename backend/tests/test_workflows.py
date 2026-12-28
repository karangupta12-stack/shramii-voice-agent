"""Live workflow requests against temporary PostgreSQL and MongoDB databases."""
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event

import httpx
import pytest
from django.conf import settings
from django.core.management import call_command
from django.db import connection
from pymongo.errors import AutoReconnect
from pymongo.synchronous.collection import Collection

from agents import extraction
from bookings.models import Schedule, Visit, WaitingEntry
from calls import scheduling
from calls.models import CallResponse, SchedulingDecision, TranscriptOutbox, WorkflowTurn


@pytest.fixture
def api(seeded, isolated_mongo, fake_model, live_server):
    with httpx.Client(base_url=live_server.url + "/api/v1/", timeout=20, trust_env=False) as client:
        yield client


def post(api, path, data, code=200):
    response = api.post(path, json=data)
    assert response.status_code == code, response.text
    return response.json()


def start(api, visit=1):
    return post(api, "workflows/start", {"visit_id": visit, "event_id": f"start-{visit}"}, 201)


def event(state, key, **data):
    return {"workflow_id": state["workflow_id"], "revision": state["revision"], "event_id": key, **data}


def reply(api, state, key, text=None, code=200, **data):
    if text is not None:
        data["response"] = text
    return post(api, "workflows/respond", event(state, key, **data), code)


def read(api, state):
    result = api.get("workflows/" + state["workflow_id"])
    assert result.status_code == 200
    return result.json()


def active(visit):
    return Schedule.objects.get(visit_id=visit, assignment_status="active")


def repair(fake_model, window):
    fake_model[0].append({
        **dict.fromkeys(extraction.Extraction.model_fields), "problem": "broken", "landmark": "City Park",
        "preferred_time": window, "time_quote": window, "language": "English", "unclear_fields": [],
    })
    return f"It is broken. Near City Park. Come {window}."


def test_live_workflow_demo(api, fake_model, isolated_mongo):
    cases = []
    for visit, key, message in [
        (5, "1", repair(fake_model, "09:00-11:00")),
        (1, "2", None),
        (4, "1", "There is a burning smell."),
        (2, "3", repair(fake_model, "09:00-11:00")),
    ]:
        original = active(visit)
        opened = start(api, visit)
        assert opened["nodes"] == ["calling"] and opened["stage"] == "calling"
        first = reply(api, opened, f"key-{visit}", key)
        steps = [(None, opened), (key, first)]
        if message:
            assert first["nodes"] == ["calling", "details"] and read(api, first) == first
            steps.append((message, reply(api, first, f"text-{visit}", message)))
        result = steps[-1][1]
        assert read(api, opened) == result
        doc = isolated_mongo.decision_logs.find_one({"workflow_id": opened["workflow_id"], "source": "execution"})
        assert doc["decision_id"] == result["decision_id"]
        if visit == 1:
            assert "Riya Joshi" in doc["reason"] and "Riya Joshi" not in str(result)
            assert result["nodes"] == ["calling", "decision"]
            assert WaitingEntry.objects.get(pk=1).status == "promoted"
            assert active(11).visit.booking_status == "pending" and active(11).slot_id == original.slot_id
        else:
            assert doc["reason"] == result["reason"]
            assert active(visit).pk == original.pk
        if visit == 4:
            assert result["nodes"] == ["details", "decision", "handoff"]
            assert result["handoff_reason"] == doc["handoff_reason"] and result["handoff_at"]
        if visit == 5:
            assert result["nodes"] == ["details", "decision"]
            assert result["action"] == "retain" and active(5).visit.booking_status == "confirmed"
        if visit == 2:
            assert result["stage"] == "offer" and [s["slot_id"] for s in result["alternative_slots"]] == [3, 4]
        cases.append({
            "visit": visit, "workflow_id": result["workflow_id"],
            "steps": [{"input": text, "nodes": s["nodes"], "stage": s["stage"], "next": s["next_action"]}
                      for text, s in steps],
            "sql_status": Visit.objects.get(pk=visit).booking_status,
            "mongo": {k: doc[k] for k in ("decision_id", "action", "reason", "human_handoff",
                                          "previous_assignment", "resulting_assignment", "alternative_slots")},
        })
    assert [case["mongo"]["action"] for case in cases] == [
        "retain", "promote_waiting", "human_handoff", "offer_alternatives",
    ]
    assert WorkflowTurn.objects.count() == 11 and SchedulingDecision.objects.count() == 4
    assert not TranscriptOutbox.objects.filter(sent_at=None).exists()
    print("WORKFLOW_DEMO", json.dumps(cases))


def test_resume_in_fresh_django_process(api, isolated_mongo):
    state = reply(api, start(api), "confirm", "1")
    # A second interpreter connects only to the disposable test databases.
    sql_name = connection.settings_dict["NAME"]
    assert sql_name.startswith("test_shramii_") and isolated_mongo.name.startswith("test_shramii_")
    script = """
import django, json, os, sys
from django.conf import settings
assert settings.DATABASES["default"]["NAME"].startswith("test_shramii_")
settings.MONGO_DATABASE = os.environ["WORKFLOW_TEST_MONGO"]
django.setup()
from rest_framework.test import APIClient
data = json.load(sys.stdin)
client = APIClient(HTTP_HOST="localhost")
current = client.get("/api/v1/workflows/" + data["workflow_id"]).json()
assert current["stage"] == "details" and current["revision"] == data["revision"]
response = client.post("/api/v1/workflows/respond", data, format="json")
assert response.status_code == 200
print(json.dumps(response.json()))
"""
    child = subprocess.run(
        [sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "POSTGRES_DB": sql_name, "WORKFLOW_TEST_MONGO": isolated_mongo.name,
             "DJANGO_SETTINGS_MODULE": "config.settings"},
        text=True, input=json.dumps(event(state, "restart", response="cancel")),
        capture_output=True, timeout=45, check=True,
    )
    result = json.loads(child.stdout)
    assert result == read(api, state) and result["action"] == "promote_waiting"
    assert isolated_mongo.decision_logs.count_documents({"workflow_id": state["workflow_id"]}) == 1


def test_replay_and_conflicts(api):
    state = start(api)
    assert start(api) == state
    result = reply(api, state, "first", "1")
    assert reply(api, state, "first", "1") == result
    reply(api, state, "first", "2", code=409)
    reply(api, state, "stale", "2", code=409)
    reply(api, start(api, 2), "first", "1", code=409)
    final = reply(api, result, "cancel", "cancel")
    assert reply(api, state, "first", "1") == result
    assert reply(api, result, "cancel", "cancel") == final
    reply(api, final, "late", "1", code=409)
    assert read(api, state) == final
    assert Visit.objects.count() == 11 and SchedulingDecision.objects.count() == 1


def test_manual_writes_cannot_bypass_checkpoint(api):
    state = start(api)
    post(api, "calls/respond", {"call_id": state["call_id"], "event_id": "bypass", "response": "2"}, 409)
    prompt = reply(api, state, "confirm", "1")
    post(api, "details/start", {"visit_id": 1}, 409)
    post(api, "details/respond", {"call_id": state["call_id"], "event_id": "bypass", "text": "cancel"}, 409)
    post(api, "decisions/run", {"visit_id": 1, "event_id": "bypass"}, 409)
    assert read(api, state) == prompt and active(1).slot_id == 1


def test_invalid_then_handoff_and_no_answer(api):
    state = start(api)
    for attempt in range(2):
        state = reply(api, state, f"bad-{attempt}", "9")
        assert state["stage"] == "calling" and state["next_action"] == "await_response"
    final = reply(api, state, "bad-3", "wrong")
    assert final["stage"] == "human_review" and "limit" in final["handoff_reason"]
    assert active(1).visit.booking_status == "pending"
    result = reply(api, start(api, 2), "missed", no_answer=True)
    assert result["stage"] == "finished" and result["next_action"] == "retry_later"
    assert active(2).visit.booking_status == "pending"


@pytest.mark.parametrize("stage", ["calling", "details", "offer"])
def test_opt_out(api, fake_model, stage):
    state = start(api, 2)
    if stage != "calling":
        state = reply(api, state, "reschedule", "3")
    if stage == "offer":
        state = reply(api, state, "request", repair(fake_model, "09:00-11:00"))
    assert state["stage"] == stage
    result = reply(api, state, "stop", "Do not call me again")
    assert result["stage"] == "finished" and result["action"] == "opt_out"
    assert active(2).visit.customer.do_not_call and active(2).slot_id == 2
    post(api, "workflows/start", {"visit_id": 2, "event_id": "blocked"}, 409)


def test_clarify_and_reschedule(api, fake_model):
    original = active(1)
    state = reply(api, start(api), "yes", "1")
    choice = reply(api, state, "changed", "Actually I will not be home.")
    assert choice["next_action"] == "clarify_intent" and active(1).pk == original.pk
    ask = reply(api, choice, "change", "reschedule")
    assert ask["next_action"] == "collect_details" and active(1).pk == original.pk
    done = reply(api, ask, "preferred", repair(fake_model, "14:00-16:00"))
    assert done["action"] == "reschedule" and active(1).slot_id == 3
    original.refresh_from_db()
    assert original.assignment_status == "released"


def test_partial_extraction_resumes_with_saved_details(api, fake_model):
    prompt = reply(api, start(api), "confirm", "1")
    base = {**dict.fromkeys(extraction.Extraction.model_fields), "unclear_fields": []}
    fake_model[0].append({**base, "problem": "leaking", "landmark": "Market"})
    question = reply(api, prompt, "partial", "It is leaking near Market.")
    assert question["stage"] == "details" and question["nodes"] == ["details"]
    assert "time window" in question["message"] and not SchedulingDecision.objects.exists()
    window = "09:00-11:00"
    fake_model[0].append({**base, "preferred_time": window, "time_quote": window})
    final = reply(api, read(api, prompt), "window", window)
    assert final["action"] == "retain" and final["detail_revision"] == 2
    details = api.get("details/" + final["call_id"]).json()["details"]
    assert details["problem"] == "leaking" and details["landmark"] == "Market"


def test_urgent_on_first_reply_and_repeated_uncertainty(api):
    urgent = reply(api, start(api), "smell", "There is a burning smell")
    assert urgent["human_handoff"] and "Burning" in urgent["reason"]
    state = reply(api, start(api, 2), "yes", "1")
    state = reply(api, state, "changed", "I will not be home")
    assert state["next_action"] == "clarify_intent"
    for i in range(3):
        state = reply(api, state, f"unsure-{i}", "I will not be home")
    assert state["stage"] == "human_review" and "unclear" in state["reason"]
    assert active(1).slot_id == 1 and active(2).slot_id == 2


@pytest.mark.parametrize("accept", [True, False])
def test_explicit_offer_choice(api, fake_model, accept):
    state = reply(api, start(api, 2), "change", "3")
    offer = reply(api, state, "full", repair(fake_model, "09:00-11:00"))
    assert offer["stage"] == "offer" and active(2).slot_id == 2
    reply(api, offer, "vague", "okay", code=409)
    reply(api, offer, "wrong", decision_id=state["call_id"], accept=True, slot_id=4, code=409)
    reply(api, offer, "unlisted", decision_id=offer["decision_id"], accept=True, slot_id=1, code=409)
    data = {"decision_id": offer["decision_id"], "accept": accept}
    if accept:
        data["slot_id"] = 4
    final = reply(api, offer, "choice", **data)
    assert reply(api, offer, "choice", **data) == final
    assert final["action"] == ("reschedule" if accept else "human_handoff")
    assert active(2).slot_id == (4 if accept else 2)
    assert SchedulingDecision.objects.count() == 2


def test_offer_slot_taken_by_another_workflow(api, fake_model):
    state = reply(api, start(api, 2), "ask", "3")
    offer = reply(api, state, "full", repair(fake_model, "09:00-11:00"))
    other = reply(api, start(api, 5), "ask-5", "3")
    reply(api, other, "move", repair(fake_model, "14:00-16:00"))
    again = reply(api, offer, "accept", decision_id=offer["decision_id"], accept=True, slot_id=3)
    assert again["stage"] == "offer" and again["decision_id"] != offer["decision_id"]
    assert active(2).slot_id == 2 and active(5).slot_id == 3
    assert 3 not in [s["slot_id"] for s in again["alternative_slots"]]


def test_retry_model_failure_and_private_state(api, fake_model, isolated_mongo):
    initial = reply(api, start(api), "confirm", "1")
    fake_model[0].extend([httpx.ReadTimeout("private-api-token"), httpx.ReadTimeout("private-api-token")])
    text = repair(fake_model, "09:00-11:00")
    failed = reply(api, initial, "fault", text, code=503)
    assert failed == read(api, initial) and failed["next_action"] == "retry_detail"
    assert failed["error"] == "extraction_unavailable" and not SchedulingDecision.objects.exists()
    assert reply(api, initial, "fault", text, code=503) == failed
    reply(api, initial, "fault", "other message", code=409)
    done = reply(api, initial, "fault", text)
    assert done["action"] == "retain" and done["error"] is None
    assert reply(api, initial, "fault", text) == done
    assert isolated_mongo.transcripts.count_documents({"event_id": "fault"}) == 1
    states = json.dumps(list(WorkflowTurn.objects.values_list("state", flat=True)))
    for value in (text, "City Park", "private-api-token", "DJANGO_SECRET_KEY", "api_key", "password"):
        assert value not in states
    assert not any(secret and secret in states for secret in (
        settings.SECRET_KEY, settings.DATABASES["default"]["PASSWORD"], os.environ["MONGO_INITDB_ROOT_PASSWORD"],
    ))


def test_failed_event_superseded_by_opt_out(api, fake_model):
    initial = reply(api, start(api), "confirm", "1")
    fake_model[0].append("malformed")
    failed = reply(api, initial, "fault", "broken", code=503)
    assert reply(api, failed, "stop", "stop calling me")["action"] == "opt_out"
    reply(api, initial, "fault", "broken", code=409)
    assert active(1).visit.customer.do_not_call


def test_decision_failure_rolls_back_the_whole_turn(api, monkeypatch, isolated_mongo):
    opened = start(api)
    original = scheduling.execute

    def fail_after_promotion(request):
        original(request)
        raise RuntimeError("private agent information")

    with monkeypatch.context() as scoped:
        scoped.setattr(scheduling, "execute", fail_after_promotion)
        error = reply(api, opened, "cancel", "2", code=503)
        assert "private" not in str(error)
    assert read(api, opened) == opened and active(1).visit.booking_status == "pending"
    assert WaitingEntry.objects.filter(status="waiting").count() == 4
    assert not SchedulingDecision.objects.exists() and not CallResponse.objects.exists()
    assert isolated_mongo.decision_logs.count_documents({}) == 0
    assert reply(api, opened, "cancel", "2")["action"] == "promote_waiting"


def test_pending_handoff_replays_without_booking_changes(api, isolated_mongo, monkeypatch):
    state = reply(api, start(api), "yes", "1")
    original = Collection.update_one

    def offline(collection, *args, **kwargs):
        assert not connection.in_atomic_block
        if collection.name == "decision_logs":
            raise AutoReconnect("unavailable")
        return original(collection, *args, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(Collection, "update_one", offline)
        result = reply(api, state, "urgent", "A burning smell")
    assert read(api, state) == result and result["human_handoff"]
    assert TranscriptOutbox.objects.filter(sent_at=None, event_type="scheduling_decision").exists()
    assert isolated_mongo.decision_logs.count_documents({}) == 0
    call_command("replay_transcripts")
    call_command("replay_transcripts")
    assert isolated_mongo.decision_logs.count_documents({"human_handoff": True, "workflow_id": state["workflow_id"]}) == 1
    assert SchedulingDecision.objects.count() == 1 and active(1).slot_id == 1


@pytest.mark.parametrize("same", [False, True])
def test_concurrent_replies(api, same):
    state = start(api)
    first = event(state, "cancel", response="2")
    second = first if same else event(state, "confirm", response="1")
    gate = Barrier(2)

    def race(data):
        gate.wait(timeout=10)
        return api.post("workflows/respond", json=data)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(race, [first, second]))
    assert sorted(r.status_code for r in responses) == ([200, 200] if same else [200, 409])
    if same:
        assert responses[0].json() == responses[1].json()
        assert WaitingEntry.objects.filter(status="promoted").count() == 1
    assert CallResponse.objects.count() == 1 and WorkflowTurn.objects.count() == 2
    assert read(api, state) == next(r.json() for r in responses if r.status_code == 200)


def test_late_inference_cannot_overwrite_cancellation(api, fake_model, monkeypatch):
    state = reply(api, start(api), "change", "3")
    entered, release = Event(), Event()
    original = extraction.extract

    def delayed(*args):
        assert not connection.in_atomic_block
        entered.set()
        assert release.wait(timeout=10)
        return original(*args)

    monkeypatch.setattr(extraction, "extract", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(reply, api, state, "slow", repair(fake_model, "14:00-16:00"), 409)
        assert entered.wait(timeout=10)
        try:
            final = reply(api, state, "cancel", "cancel")
        finally:
            release.set()
        task.result()
    assert final["action"] == "promote_waiting" and read(api, state) == final
    assert not TranscriptOutbox.objects.filter(event_id="slow").exists()


def test_validation_and_missing_workflow(api):
    post(api, "workflows/start", {"visit_id": 999, "event_id": "missing"}, 404)
    post(api, "workflows/start", {"visit_id": 0, "event_id": "bad id"}, 400)
    unknown = "11111111-1111-4111-8111-111111111111"
    assert api.get("workflows/" + unknown).status_code == 404
    state = start(api)
    for data in [{}, {"response": "   "}, {"no_answer": "true"}, {"response": 1},
                 {"response": "1", "no_answer": True}, {"response": "2", "action": "cancel"},
                 {"accept": True, "decision_id": unknown}]:
        post(api, "workflows/respond", event(state, "bad", **data), 400)
    assert read(api, state) == state
