"""Independent fictional acceptance cases. Export only when explicitly requested."""
import json
import os
from pathlib import Path

import httpx
import pytest
from django.db.models import Count

from agents.extraction import Extraction
from bookings.models import Schedule, Visit, WaitingEntry
from calls.models import SchedulingDecision, TranscriptOutbox, WorkflowTurn

REPAIR = "My fridge is leaking near Moonberry Park. Come 09:00-11:00."
CASES = [
    ("invalid", 3, ["7"], "await_response", "pending"),
    ("missed", 3, [None], "retry_call", "pending"),
    ("absent", 6, ["1", "I will not be home."], "clarify_intent", "confirmed"),
    ("unclear", 7, ["1", "After lunch, maybe."], "collect_details", "confirmed"),
    ("full", 2, ["3", REPAIR, "accept"], "reschedule", "confirmed"),
    ("urgent", 4, ["1", "There is a burning smell."], "human_handoff", "confirmed"),
    ("unknown", 8, ["How much will the repair cost?"], "human_handoff", "pending"),
    ("stop", 9, ["Stop calling me."], "opt_out", "pending"),
    ("confirm", 5, ["1", REPAIR], "retain", "confirmed"),
    ("cancel", 1, ["2"], "promote_waiting", "cancelled"),
    ("faq", 1, ["What are your service hours?", "What is the AC inspection fee?"], "await_response", "pending"),
    ("recover", 5, ["1", REPAIR], "retain", "confirmed"),
]


def booking(visit_id):
    visit = Visit.objects.select_related("customer").get(pk=visit_id)
    row = Schedule.objects.filter(visit=visit, assignment_status="active").values(
        "id", "technician_id", "slot_id").first()
    return {"status": visit.booking_status, "opt_out": visit.customer.do_not_call, "reservation": row}


def record(state, customer_input):
    return {"input": customer_input, "booking": booking(state["visit_id"]),
            **{key: state[key] for key in ("revision", "message", "nodes", "stage", "action", "next_action",
                "human_handoff", "error", "source_ids", "alternative_slots") if key in state}}


@pytest.mark.parametrize("case,visit,inputs,outcome,status", CASES, ids=[c[0] for c in CASES])
def test_acceptance(case, visit, inputs, outcome, status, api_client, seeded, isolated_mongo, fake_model, day):
    db = isolated_mongo
    before = booking(visit)
    assert before["status"] == "pending" and not before["opt_out"]
    assert Visit.objects.count() == 10 and WaitingEntry.objects.filter(status="waiting").count() == 4
    base = {**dict.fromkeys(Extraction.model_fields), "language": "English", "unclear_fields": []}
    replies, requests = fake_model
    if case == "recover":
        replies.append(httpx.ReadTimeout("controlled timeout"))
    if REPAIR in inputs:
        replies.append({**base, "problem": "leaking", "landmark": "Moonberry Park",
                        "preferred_time": "09:00-11:00", "time_quote": "09:00-11:00"})
    if case == "unclear":
        replies.append({**base, "unclear_fields": ["preferred_time"]})

    start = "/api/v1/workflows/start"
    respond = "/api/v1/workflows/respond"
    opened = api_client.post(start, {"visit_id": visit, "event_id": "open"})
    assert opened.status_code == 201
    state = opened.json()
    turns = [record(state, "Start call")]
    for index, message in enumerate(inputs):
        body = {"event_id": f"reply-{index}", "workflow_id": state["workflow_id"], "revision": state["revision"]}
        if message is None:
            body["no_answer"] = True
        elif message == "accept":
            assert state["action"] == "offer_alternatives" and booking(visit)["reservation"] == before["reservation"]
            assert [item["slot_id"] for item in state["alternative_slots"]] == [3, 4]
            body.update(accept=True, slot_id=3, decision_id=state["decision_id"])
        else:
            body["response"] = message
        if case == "recover" and message == REPAIR:
            failed = api_client.post(respond, body)
            assert failed.status_code == 503 and failed.json()["next_action"] == "retry_detail"
            assert booking(visit)["reservation"] == before["reservation"] and not SchedulingDecision.objects.exists()
            turns.append(record(failed.json(), message))
        response = api_client.post(respond, body)
        assert response.status_code == 200
        state = response.json()
        turns.append(record(state, message if message not in (None, "accept") else
                            ("no_answer=true" if message is None else "accept slot 3")))
        replay = api_client.post(respond, body)
        assert replay.status_code == 200 and replay.json() == state

    after = booking(visit)
    actual = state.get("action") or state["next_action"]
    assert (actual, after["status"]) == (outcome, status)
    assert state["human_handoff"] == (case in {"urgent", "unknown"})
    assert after["opt_out"] == (case == "stop")
    if case == "cancel":
        assert after["reservation"] is None and WaitingEntry.objects.filter(status="promoted").count() == 1
        assert Visit.objects.count() == 11 and booking(11)["status"] == "pending"
        assert booking(11)["reservation"]["technician_id"] == booking(11)["reservation"]["slot_id"] == 1
    elif case == "full":
        assert after["reservation"]["slot_id"] == 3
        assert Schedule.objects.get(pk=before["reservation"]["id"]).assignment_status == "released"
    else:
        assert before["reservation"] == after["reservation"]
    if case == "stop":
        assert api_client.post(start, {"visit_id": visit, "event_id": "again"}).status_code == 409
    if case == "unclear":
        assert "time window" in state["message"]
    if case == "faq":
        assert turns[1]["source_ids"] == ["faq.hours"] and state["source_ids"] == ["inspection.ac"]
        assert "350" in state["answer"]
    if case == "unknown":
        assert not state["source_ids"] and "don't know" in state["answer"]

    active = Schedule.objects.filter(assignment_status="active")
    for fields in [("visit_id",), ("technician_id", "scheduled_date", "slot_id")]:
        assert not active.values(*fields).annotate(n=Count("pk")).filter(n__gt=1).exists()
    assert WorkflowTurn.objects.count() == 1 + len(inputs)
    assert not TranscriptOutbox.objects.filter(sent_at=None).exists()
    assert SchedulingDecision.objects.count() == db.decision_logs.count_documents({})
    assert db.decision_logs.count_documents({"human_handoff": True}) == int(state["human_handoff"])
    events = list(db.transcripts.distinct("event_id"))
    assert len(events) == db.transcripts.count_documents({}) == TranscriptOutbox.objects.exclude(
        event_type="scheduling_decision").count()
    if os.getenv("EXPORT_ACCEPTANCE") == "yes":
        evidence = {"case": case, "visit": visit, "service_date": str(day), "initial": before, "turns": turns,
                    "expected": [outcome, status], "actual": [actual, after["status"]], "result": "pass",
                    "fake_model_requests": len(requests), "sql_checkpoints": WorkflowTurn.objects.count(),
                    "sql_pending": 0, "mongo_transcripts": len(events),
                    "mongo_decisions": db.decision_logs.count_documents({}),
                    "replacement": booking(11) if case == "cancel" else None}
        path = Path(__file__).resolve().parents[2] / "docs" / "acceptance"
        path.mkdir(exist_ok=True)
        (path / f"{case}.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
