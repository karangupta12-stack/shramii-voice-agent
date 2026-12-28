"""Only local RunTree objects and fake transports. No external trace or Groq requests."""
import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from langsmith.utils import tracing_is_enabled
from pydantic import SecretStr

from agents.extraction import Extraction
from calls.management.commands.demo_traces import demonstrate, expected_steps, reply, verify
from calls.models import CallSession, SchedulingDecision, WorkflowTurn
from core import tracing
from graph.service import submit


@pytest.fixture
def recorder(monkeypatch, settings):
    settings.LANGSMITH_API_KEY = SecretStr("private-test-key")
    settings.LANGSMITH_TRACING = True
    client = Mock()
    monkeypatch.setattr(tracing, "trace_client", Mock(return_value=client))
    return client


@pytest.mark.parametrize("enabled,key", [(False, "unused"), (True, ""), (False, "")])
def test_off_requires_no_client(recorder, settings, enabled, key):
    settings.LANGSMITH_TRACING = enabled
    settings.LANGSMITH_API_KEY = SecretStr(key)
    with tracing.step("turn", workflow=True) as run:
        assert run is None
    with pytest.raises(CommandError, match="LANGSMITH"):
        call_command("demo_traces")
    tracing.trace_client.assert_not_called()


def test_demo_traces(recorder, seeded, isolated_mongo, fake_model):
    assert not tracing_is_enabled()
    fake_model[0].append({
        **dict.fromkeys(Extraction.model_fields), "problem": "leaking", "landmark": "Moonberry Park",
        "preferred_time": "09:00-11:00", "time_quote": "09:00-11:00",
        "language": "English", "unclear_fields": [],
    })
    success = demonstrate(5)
    failure = demonstrate(2, controlled=True)
    assert len(fake_model[1]) == 1
    assert SchedulingDecision.objects.count() == 1
    runs = [call.kwargs for call in recorder.create_run.call_args_list]
    assert [r["id"] for r in runs if "parent_run_id" not in r] == [success.id, failure.id]
    good = [r for r in runs if r["trace_id"] == success.id]
    assert [r["name"] for r in good[1:]] == [
        "Calling Agent", "Calling Agent", "Detail Collection Agent", "RAG retrieval",
        "Groq model invocation", "Structured output validation", "Detail Collection Agent", "Decision Agent",
    ]
    metadata = good[0]["extra"]["metadata"]
    assert metadata["action"] == "retain" and metadata["stage"] == "finished" and metadata["visit_id"] == 5
    assert failure.error == "controlled_failure"
    assert len(expected_steps(success)) + len(expected_steps(failure)) == len(runs)
    assert any(r["name"] == "Groq model invocation" and r.get("error") for r in runs)
    assert all(not r["inputs"] and not r["outputs"] and r["end_time"] >= r["start_time"] for r in runs)
    for private in ("private-test-key", "offline-only", "Moonberry", "leaking", "Diya", "MOCK-", "09:00"):
        assert private not in str(runs)


@pytest.mark.parametrize("failure", ["init", "upload"])
def test_tracing_outage_does_not_retry_bookings(recorder, seeded, isolated_mongo, caplog, failure):
    target = tracing.trace_client if failure == "init" else recorder.create_run
    target.side_effect = RuntimeError("private exception")
    event = {"visit_id": 5, "event_id": "private-event"}
    result = submit(event)
    assert submit(event) == result
    assert CallSession.objects.count() == WorkflowTurn.objects.count() == 1
    assert "private" not in caplog.text
    assert target.call_count == 1


def test_expected_handoff_is_not_an_error(recorder, seeded, isolated_mongo):
    opened = submit({"visit_id": 1, "event_id": "demo-start"})
    assert reply(opened, "human")["stage"] == "human_review"
    runs = [call.kwargs for call in recorder.create_run.call_args_list]
    assert runs[-1]["name"] == "Human handoff"
    assert not any(r.get("error") for r in runs)


def test_private_exception_propagates_without_export(recorder):
    with pytest.raises(ValueError, match="sensitive"):
        with tracing.step("turn", workflow=True):
            raise ValueError("sensitive")
    sent = recorder.create_run.call_args.kwargs
    assert sent["error"] == "processing_error" and "sensitive" not in str(sent)


def test_private_lookup_failure_stops_before_using_groq(recorder, fake_model):
    recorder.read_project.side_effect = RuntimeError("private access error")
    with pytest.raises(CommandError, match="workspace access") as failure:
        call_command("demo_traces")
    assert "private access error" not in str(failure.value)
    assert not fake_model[1]
    recorder.create_run.assert_not_called()


def test_missing_remote_runs_cannot_produce_link(recorder, seeded, isolated_mongo, fake_model, monkeypatch):
    root = demonstrate(2, controlled=True)
    recorder.aread_project = AsyncMock()
    recorder.runs.query.return_value = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    with pytest.raises(CommandError, match="Could not verify"):
        asyncio.run(verify(recorder, [root]))
    recorder.runs.get_url.assert_not_called()


def test_only_official_endpoints_receive_the_key(settings):
    settings.LANGSMITH_ENDPOINT = "https://example.invalid"
    with pytest.raises(ValueError, match="region"):
        tracing.trace_client(SecretStr("offline-key"))
