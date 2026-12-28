from unittest.mock import MagicMock

import pytest
from django.db import OperationalError
from pymongo.errors import ServerSelectionTimeoutError

from core import views


@pytest.fixture
def health_client(api_client, monkeypatch):
    sql = MagicMock()
    mongo = MagicMock()
    sql.cursor.return_value.__enter__.return_value.fetchone.return_value = (1,)
    mongo.admin.command.return_value = {"ok": 1}
    monkeypatch.setattr(views, "connection", sql)
    monkeypatch.setattr(views, "client", lambda: mongo)
    yield api_client, sql, mongo
    if sql.cursor.called and sql.cursor.side_effect is None:
        sql.cursor.return_value.__exit__.assert_called_once()


def test_service_and_docs(health_client):
    client, _, _ = health_client
    root = client.get("/")
    assert root.status_code == 200
    assert root.json() == {"service": "Shramii Voice AI Agent", "docs": "/docs"}
    docs = client.get("/docs")
    assert docs.status_code == 200
    assert "SwaggerUIBundle" in docs.content.decode()


@pytest.mark.parametrize("postgres_down", [False, True])
@pytest.mark.parametrize("mongo_down", [False, True])
def test_database_health(health_client, postgres_down, mongo_down):
    client, sql, mongo = health_client
    if postgres_down:
        sql.cursor.side_effect = OperationalError("private")
    if mongo_down:
        mongo.admin.command.side_effect = ServerSelectionTimeoutError("private")
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    sql.cursor.assert_not_called()
    mongo.admin.command.assert_not_called()

    result = client.get("/health/db")
    failed = postgres_down or mongo_down
    assert result.status_code == (503 if failed else 200)
    assert result.json() == {
        "status": "unavailable" if failed else "ok",
        "postgresql": "unavailable" if postgres_down else "ok",
        "mongodb": "unavailable" if mongo_down else "ok",
    }
    sql.cursor.assert_called_once()
    mongo.admin.command.assert_called_once_with("ping")


def test_process_mongo_client_cleanup(monkeypatch):
    from mongodb import client as module

    factory, register = MagicMock(), MagicMock()
    monkeypatch.setattr(module, "MongoClient", factory)
    monkeypatch.setattr(module.atexit, "register", register)
    # Exercise a fresh worker's cache without closing the integration client.
    from functools import lru_cache

    worker_client = lru_cache(maxsize=1)(module.client.__wrapped__)
    assert worker_client() is worker_client()
    factory.assert_called_once()
    register.assert_called_once_with(factory.return_value.close)
    register.call_args.args[0]()
    factory.return_value.close.assert_called_once()


def test_database_error_is_private(api_client, monkeypatch):
    from bookings.views import Customers

    monkeypatch.setattr(Customers, "get_queryset", MagicMock(side_effect=OperationalError("private")))
    response = api_client.get("/api/v1/customers")
    assert response.status_code == 503
    assert response.json() == {"detail": "Database operation failed."}
