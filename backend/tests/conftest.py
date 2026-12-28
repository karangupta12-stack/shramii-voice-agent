"""Real, disposable PostgreSQL and MongoDB databases for integration tests."""
import json
import os
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest
from django.conf import settings as django_settings
from pydantic import SecretStr
from rest_framework.test import APIClient

from agents import extraction
from bookings.services import seed_postgres
from core.dates import tomorrow
from mongodb.client import client

# Also cover the fresh Django process in the workflow restart test.
os.environ["LANGSMITH_TRACING"] = "false"
django_settings.LANGSMITH_TRACING = False
django_settings.LANGSMITH_API_KEY = SecretStr("")


@pytest.fixture(scope="session")
def django_db_modify_db_settings():
    config = django_settings.DATABASES["default"]
    config["TEST"]["NAME"] = "test_shramii_" + uuid4().hex
    # Give PostgreSQL time for test database creation and cleanup on Docker Desktop.
    config["OPTIONS"]["options"] = "-c statement_timeout=30000"


@pytest.fixture
def day():
    # The seed and live Django threads must see the same Indian calendar day.
    instant = datetime(2027, 1, 14, 12, tzinfo=timezone.utc)
    with patch("core.dates.datetime", wraps=datetime) as clock:
        clock.now.side_effect = lambda zone: instant.astimezone(zone)
        yield tomorrow()


@pytest.fixture
def seeded(django_db_reset_sequences, day):
    seed_postgres(day)


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def isolated_mongo(settings):
    name = "test_shramii_" + uuid4().hex
    settings.MONGO_DATABASE = name
    mongo = client()
    try:
        yield mongo[name]
    finally:
        mongo.drop_database(name)
        mongo.drop_database(name + "_demo")


@pytest.fixture
def transcripts(isolated_mongo):
    return isolated_mongo.transcripts


@pytest.fixture
def mongo_demo(isolated_mongo):
    return isolated_mongo.client[isolated_mongo.name + "_demo"]


@pytest.fixture
def fake_model(monkeypatch, settings):
    settings.GROQ_MODEL = "offline-test"
    settings.GROQ_API_KEY = SecretStr("offline-only")
    settings.CALL_RETRY_LIMIT = 3
    replies, requests = [], []

    def answer(request):
        assert str(request.url) == "https://api.groq.com/openai/v1/chat/completions"
        payload = json.loads(request.content)
        requests.append(payload)
        response = replies.pop(0)
        if isinstance(response, Exception):
            raise response
        if isinstance(response, int):
            return httpx.Response(response, json={"error": {"message": "private provider information"}})
        finish = "stop"
        if isinstance(response, tuple):
            finish, response = response
        message = response if isinstance(response, str) else json.dumps(response, ensure_ascii=False)
        return httpx.Response(200, json={
            "id": "offline", "object": "chat.completion", "model": payload["model"], "created": 0,
            "choices": [{"index": 0, "finish_reason": finish,
                         "message": {"role": "assistant", "content": message}}],
        })

    real_client = extraction.ChatGroq

    def offline_groq(**kwargs):
        return real_client(**kwargs, http_client=client)

    extraction.groq_model.cache_clear()
    monkeypatch.setattr(extraction, "ChatGroq", offline_groq)
    with httpx.Client(transport=httpx.MockTransport(answer), trust_env=False) as client:
        yield replies, requests
    extraction.groq_model.cache_clear()
    assert not replies
