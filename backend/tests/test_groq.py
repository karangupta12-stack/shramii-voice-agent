"""The opt-in live command is exercised exclusively against fake HTTP here."""
from io import StringIO

import httpx
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from pydantic import SecretStr

from agents.extraction import Extraction


def test_smoke_command_offline(fake_model):
    replies, requests = fake_model
    for language, problem, landmark, quote in [
        ("English", "leaking", "Moonberry Park", "14:00-16:00"),
        ("Hindi", "पानी टपक रहा है", "चाँदबाग", "दोपहर २ से ४ बजे"),
        ("Hinglish", "leak kar raha hai", "Moonberry Park", "Dopahar 2 se 4 baje"),
    ]:
        replies.append({
            **dict.fromkeys(Extraction.model_fields), "language": language,
            "problem": problem, "landmark": landmark, "preferred_time": "14:00-16:00",
            "time_quote": quote, "unclear_fields": [],
        })
    output = StringIO()
    call_command("smoke_groq", stdout=output)
    assert output.getvalue().splitlines() == ["English passed", "Hindi passed", "Hinglish passed"]
    assert len(requests) == 3 and "offline-only" not in str(requests)


def test_command_stops_on_rate_limit(fake_model):
    replies, requests = fake_model
    replies.append(429)
    with pytest.raises(CommandError, match="rate_limited") as failure:
        call_command("smoke_groq")
    assert len(requests) == 1 and "private" not in str(failure.value)


def test_command_does_not_run_without_key(fake_model, settings):
    settings.GROQ_API_KEY = SecretStr("")
    with pytest.raises(CommandError, match="GROQ_API_KEY"):
        call_command("smoke_groq")
    assert not fake_model[1]


@pytest.mark.parametrize("response,code", [
    (401, "model_access_denied"), (404, "model_access_denied"),
    (httpx.ReadTimeout("private timeout"), "extraction_unavailable"),
    (500, "extraction_unavailable"), ("{}", "invalid_model_output"),
])
def test_smoke_stops_without_leaking_provider_errors(fake_model, response, code):
    replies, requests = fake_model
    replies.append(response)
    with pytest.raises(CommandError, match=code) as failure:
        call_command("smoke_groq", check_missing=True)
    assert len(requests) == 1 and "private" not in str(failure.value)


@pytest.mark.parametrize("invented", [None, "Invented Park"])
def test_missing_fields_check(fake_model, monkeypatch, invented):
    monkeypatch.setattr("calls.management.commands.smoke_groq.EXAMPLES", [])
    fake_model[0].append({**dict.fromkeys(Extraction.model_fields), "problem": "leaking",
                          "landmark": invented, "language": "English", "unclear_fields": []})
    if invented:
        with pytest.raises(CommandError, match="Missing information"):
            call_command("smoke_groq", check_missing=True)
    else:
        output = StringIO()
        call_command("smoke_groq", check_missing=True, stdout=output)
        assert output.getvalue().strip() == "Missing information passed"
