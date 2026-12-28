"""Offline model responses through the real LangChain/Groq parser and real databases."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import httpx
import pytest
from django.core.management import call_command
from django.db import connections
from pydantic import SecretStr
from pymongo.errors import AutoReconnect
from rest_framework.test import APIClient

from agents import extraction
from bookings.models import Customer, Schedule, Visit
from calls.models import CallSession, DetailSession, DetailTurn, TranscriptOutbox

BASE = "/api/v1/details/"
pytestmark = pytest.mark.usefixtures("seeded", "isolated_mongo", "fake_model")


def fields(**values):
    empty = dict.fromkeys(extraction.Extraction.model_fields)
    return {**empty, "unclear_fields": [], **values}


def begin(api, choice="1", visit=1):
    call = api.post("/api/v1/calls/start", {"visit_id": visit})
    assert call.status_code == 201
    call_id = call.json()["call_id"]
    reply = api.post("/api/v1/calls/respond", {
        "call_id": call_id, "event_id": f"keypad-{visit}", "response": choice,
    })
    assert reply.json()["next_action"] == "collect_details"
    result = api.post(BASE + "start", {"visit_id": visit})
    assert result.status_code == 201
    assert result.json()["call_id"] == call_id
    return call_id


def send(api, call_id, text, event="turn-1", code=200):
    response = api.post(BASE + "respond", {"call_id": call_id, "event_id": event, "text": text})
    assert response.status_code == code, response.content
    return response.json()


@pytest.mark.parametrize("choice,status", [("1", "confirmed"), ("3", "reschedule_requested")])
def test_start_and_resume(api_client, transcripts, choice, status):
    call = begin(api_client, choice)
    assert CallSession.objects.get(pk=call).ended_at
    assert Visit.objects.get(pk=1).booking_status == status
    first = api_client.get(BASE + call).json()
    assert first["details"]["missing_fields"] == ["problem", "landmark", "preferred_time"]
    assert first["details"]["appliance_type"] == "AC"
    assert api_client.post(BASE + "start", {"visit_id": 1}).json() == first
    assert transcripts.count_documents({"event_type": "detail_start"}) == 1
    assert api_client.post("/api/v1/calls/respond", {
        "call_id": call, "event_id": "closed", "response": "2",
    }).status_code == 409


def test_ineligible_and_invalid(api_client):
    assert api_client.post(BASE + "start", {"visit_id": 1}).status_code == 409
    assert api_client.post(BASE + "start", {"visit_id": 99999}).status_code == 404
    assert api_client.get(BASE + str(uuid4())).status_code == 404
    assert api_client.post(BASE + "start", {"visit_id": 0}).status_code == 400
    assert api_client.post(BASE + "respond", {"event_id": "bad id", "text": " "}).status_code == 400
    Visit.objects.filter(pk=1).update(booking_status="confirmed")
    assert api_client.post(BASE + "start", {"visit_id": 1}).status_code == 409
    assert not DetailSession.objects.exists()


@pytest.mark.parametrize("text,problem,landmark,quote,language", [
    ("Fridge is leaking near SBI Bank. Come 14:00-16:00", "leaking", "SBI Bank", "14:00-16:00", "English"),
    ("फ्रिज ठंडा नहीं कर रहा। घर बैंक के पास है। दोपहर २ से ४ बजे आएं।",
     "ठंडा नहीं कर रहा", "बैंक", "दोपहर २ से ४ बजे", "Hindi"),
    ("Mera fridge thanda nahi kar raha. SBI Bank ke paas ghar hai. Dopahar 2 se 4 baje aa jaiyega.",
     "thanda nahi kar raha", "SBI Bank", "Dopahar 2 se 4 baje", "Hinglish"),
])
def test_languages(api_client, fake_model, isolated_mongo, text, problem, landmark, quote, language):
    call = begin(api_client, visit=2)
    replies, requests = fake_model
    replies.append(fields(problem=problem, landmark=landmark, time_quote=quote,
                          preferred_time="14:00-16:00", language=language))
    result = send(api_client, call, text)
    assert result["state"] == "complete" and result["next_action"] == "details_collected"
    assert result["details"] == {
        "problem": problem, "landmark": landmark, "preferred_time": "14:00-16:00",
        "appliance_type": "Refrigerator", "language": language, "urgency": None,
        "missing_fields": [], "unclear_fields": [], "human_review": False, "review_reason": None,
    }
    assert requests[0]["messages"][-1]["content"] == text
    assert requests[0]["model"] == "offline-test" and requests[0]["service_tier"] == "on_demand"
    schema = requests[0]["response_format"]
    assert schema["type"] == "json_schema"
    assert "preferred_time" in schema["json_schema"]["schema"]["properties"]
    assert "09:00-11:00" in requests[0]["messages"][0]["content"]
    assert isolated_mongo.transcripts.find_one({"_id": "turn-1"})["message"] == text
    saved = isolated_mongo.extracted_details.find_one({"_id": "turn-1"})
    assert saved["details"] == result["details"] and saved["call_id"] == call and saved["visit_id"] == 2
    assert Schedule.objects.get(visit_id=2).assignment_status == "active"
    assert Visit.objects.get(pk=2).problem_description == "Ice buildup"


def test_multi_turn_correction_and_replay(api_client, fake_model, isolated_mongo):
    call = begin(api_client, "3")
    replies, requests = fake_model
    replies.extend([fields(problem="water leaking", landmark="Invented school"),
                    fields(landmark="SBI Bank"),
                    fields(preferred_time="09:00-11:00", time_quote="09:00-11:00"),
                    fields(landmark="City Park")])
    first = send(api_client, call, "AC has water leaking")
    assert "landmark" in first["message"] and first["details"]["landmark"] is None
    second = send(APIClient(), call, "Near SBI Bank", "second")
    assert second["details"]["problem"] == "water leaking"
    assert "water leaking" in requests[1]["messages"][0]["content"]
    assert "09:00-11:00" in second["message"]
    assert send(api_client, call, "09:00-11:00", "third")["state"] == "complete"
    last = send(api_client, call, "Correction: City Park", "fourth")
    assert last["details"]["landmark"] == "City Park"
    assert last["details"]["preferred_time"] == "09:00-11:00"
    assert APIClient().get(BASE + call).json()["details"] == last["details"]
    assert send(api_client, call, "AC has water leaking") == first
    send(api_client, call, "changed input", code=409)
    send(api_client, call, "reuse keypad ID", "keypad-1", 409)
    assert len(requests) == 4 and DetailTurn.objects.count() == 4
    assert isolated_mongo.extracted_details.count_documents({}) == 4
    assert isolated_mongo.transcripts.count_documents({"event_type": "detail_response"}) == 4
    assert Visit.objects.get(pk=1).booking_status == "reschedule_requested"


def test_vague_time_and_handoff(api_client, fake_model):
    call = begin(api_client)
    text = "Come sometime after lunch, maybe"
    fake_model[0].extend([fields(preferred_time="14:00-16:00", time_quote="after lunch")] * 3)
    for i in range(3):
        result = send(api_client, call, text, f"vague-{i}")
        assert result["details"]["preferred_time"] is None
        if i == 0:
            assert "14:00-16:00" in result["message"] and "16:00-18:00" in result["message"]
    assert result["state"] == "human_handoff"
    assert result["details"]["human_review"] and result["details"]["review_reason"]


@pytest.mark.parametrize("text", ["There is a burning smell", "Jalne ki badbu aa rahi hai", "जलने की गंध आ रही है"])
def test_urgent_without_model(api_client, fake_model, text):
    call = begin(api_client)
    result = send(api_client, call, text)
    assert result["next_action"] == "human_handoff"
    assert result["details"]["urgency"] == "high" and result["details"]["review_reason"]
    assert not fake_model[1]
    assert Visit.objects.get(pk=1).booking_status == "confirmed"
    assert Schedule.objects.get(visit_id=1).assignment_status == "active"
    send(api_client, call, "cancel", "late", 409)


@pytest.mark.parametrize("choice,status,assignment", [
    ("cancel", "cancelled", "released"), ("reschedule", "reschedule_requested", "active"),
])
def test_changed_intent(api_client, fake_model, choice, status, assignment):
    call = begin(api_client)
    slot = Schedule.objects.get(visit_id=1)
    result = send(api_client, call, "Actually, I will not be home.")
    assert result["state"] == "awaiting_choice" and "cancel or reschedule" in result["message"]
    assert Visit.objects.get(pk=1).booking_status == "confirmed"
    assert Schedule.objects.get(pk=slot.pk).assignment_status == "active"
    assert send(api_client, call, "maybe", "uncertain")["state"] == "awaiting_choice"
    result = send(api_client, call, choice, "decision")
    assert send(api_client, call, choice, "decision") == result
    assert Visit.objects.get(pk=1).booking_status == status
    assert Schedule.objects.get(pk=slot.pk).assignment_status == assignment
    assert Schedule.objects.count() == 10 and not fake_model[1]


def test_model_cannot_cancel_booking(api_client, fake_model):
    call = begin(api_client)
    fake_model[0].append(fields(intent="cancel"))
    assert send(api_client, call, "Can I change my plans?")["state"] == "awaiting_choice"
    assert Visit.objects.get(pk=1).booking_status == "confirmed"


def test_opt_out(api_client, fake_model):
    Visit.objects.filter(pk=2).update(customer_id=1)
    call = begin(api_client)
    result = send(api_client, call, "Mujhe dobara call mat karna!")
    assert result["state"] == "opted_out" and Customer.objects.get(pk=1).do_not_call
    assert api_client.post("/api/v1/calls/start", {"visit_id": 2}).status_code == 409
    send(api_client, call, "cancel", "late", 409)
    assert Visit.objects.get(pk=1).booking_status == "confirmed"
    assert Schedule.objects.get(visit_id=1).assignment_status == "active"
    assert not fake_model[1]


@pytest.mark.parametrize("failure", [
    httpx.ReadTimeout("private"), 401, 403, 404, 429, 500, "malformed", {"problem": 4}, None,
    "", ("length", fields(problem="water leak")), ("stop", None),
])
def test_failure_and_same_id_recovery(api_client, settings, fake_model, transcripts, failure):
    call = begin(api_client)
    if failure is None:
        settings.GROQ_MODEL = ""
    else:
        fake_model[0].append(failure)
    result = send(api_client, call, "water leak", code=503)
    assert len(fake_model[1]) == (0 if failure is None else 1)
    if failure == 429:
        assert result["error"] == "rate_limited"
    elif failure in (401, 403, 404):
        assert result["error"] == "model_access_denied"
    assert "private" not in str(result) and result["error"]
    assert result["details"]["problem"] is None
    assert Visit.objects.get(pk=1).booking_status == "confirmed"
    assert Schedule.objects.get(visit_id=1).assignment_status == "active"
    assert DetailTurn.objects.get().reply_id is None
    settings.GROQ_MODEL = "offline-test"
    fake_model[0].append(fields(problem="water leak"))
    result = send(api_client, call, "water leak")
    assert result["details"]["problem"] == "water leak"
    assert transcripts.count_documents({"event_type": "detail_response"}) == 1
    assert transcripts.count_documents({"event_type": "detail_reply"}) == 1


def test_missing_key_prevents_request(api_client, settings, fake_model):
    call = begin(api_client, "3")
    settings.GROQ_API_KEY = SecretStr("")
    result = send(api_client, call, "water leak", code=503)
    assert result["error"] == "model_not_configured" and not fake_model[1]
    assert Visit.objects.get(pk=1).booking_status == "reschedule_requested"
    assert Schedule.objects.get(visit_id=1).assignment_status == "active"
    assert send(api_client, call, "There is a burning smell", "urgent")["state"] == "human_handoff"
    assert not fake_model[1]


def test_lost_snapshot_ack(api_client, isolated_mongo, monkeypatch):
    from pymongo.synchronous.collection import Collection

    call = begin(api_client)
    original = Collection.update_one

    def lose_ack(collection, *args, **kwargs):
        result = original(collection, *args, **kwargs)
        if collection.name == "extracted_details":
            raise AutoReconnect("lost acknowledgement")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(Collection, "update_one", lose_ack)
        result = send(api_client, call, "cancel")
    assert TranscriptOutbox.objects.filter(sent_at=None).count() == 2
    assert isolated_mongo.extracted_details.count_documents({}) == 1
    call_command("replay_transcripts")
    assert send(api_client, call, "cancel") == result
    assert not TranscriptOutbox.objects.filter(sent_at=None).exists()
    assert isolated_mongo.extracted_details.count_documents({}) == 1
    assert isolated_mongo.transcripts.count_documents({"event_type": "detail_reply"}) == 1
    assert Schedule.objects.get(visit_id=1).assignment_status == "released"


def test_concurrent_duplicate_cancellation(api_client):
    call = begin(api_client)
    gate = Barrier(2)

    def attempt(choice):
        try:
            gate.wait(timeout=5)
            return APIClient().post(BASE + "respond", {
                "call_id": call, "event_id": choice, "text": choice,
            }).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(attempt, ["cancel", "cancel"]))
    assert codes == [200, 200]
    assert DetailTurn.objects.count() == 1 and DetailSession.objects.get().revision == 1


def test_released_reservation_blocks_model(api_client, fake_model):
    call = begin(api_client)
    Schedule.objects.filter(visit_id=1).update(assignment_status="released")
    send(api_client, call, "water leaking", code=409)
    assert not fake_model[1] and not DetailTurn.objects.exists()


def test_failed_turn_superseded_by_opt_out(api_client, settings, transcripts):
    call = begin(api_client)
    settings.GROQ_MODEL = ""
    failure = send(api_client, call, "leaking", code=503)
    assert send(api_client, call, "leaking", code=503) == failure
    assert transcripts.count_documents({"event_id": "turn-1"}) == 1
    send(api_client, call, "Stop calling me", "stop")
    send(api_client, call, "leaking", code=409)
    assert Customer.objects.get(pk=1).do_not_call


def test_no_unsupported_or_invented_time(api_client, fake_model):
    call = begin(api_client)
    fake_model[0].extend([
        fields(time_quote="2am to 4am", preferred_time="14:00-16:00"),
        fields(time_quote="13:00-15:00", preferred_time="13:00-15:00"),
        fields(time_quote="2 to 4 pm", preferred_time="14:00-16:00"),
    ])
    for i, text in enumerate(["2am to 4am", "13:00-15:00"]):
        result = send(api_client, call, text, f"unsupported-{i}")
        assert result["details"]["preferred_time"] is None
        assert "preferred_time" in result["details"]["unclear_fields"]
    fixed = send(api_client, call, "2 to 4 pm", "valid")
    assert fixed["details"]["preferred_time"] == "14:00-16:00"
    assert not fixed["details"]["unclear_fields"]


def test_stale_extraction_cannot_overwrite_newer_turn(api_client, fake_model, monkeypatch):
    call = begin(api_client)
    original = extraction.extract

    def delayed_extraction(*args):
        output = original(*args)
        send(APIClient(), call, "Actually, I will not be home.", "newer")
        return output

    monkeypatch.setattr(extraction, "extract", delayed_extraction)
    fake_model[0].append(fields(problem="leaking"))
    send(api_client, call, "leaking", "slow", 409)
    assert api_client.get(BASE + call).json()["state"] == "awaiting_choice"
    assert DetailTurn.objects.get().event_id == "newer"
