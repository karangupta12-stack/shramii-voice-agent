"""Exercise adoption and rejection without changing the development database."""
from io import StringIO

import pytest
from django.contrib import admin
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction

from bookings.migrations._baseline import TABLES, install_or_verify, verify
from bookings.models import Schedule, Visit
from calls import services
from calls.models import CallResponse, CallSession, TranscriptOutbox


def test_migrations_and_populated_adoption(seeded):
    # The pytest database was installed from scratch. Add a legacy marker
    # inside a rolled-back transaction to exercise the exact adoption branch.
    with transaction.atomic(), connection.cursor() as cursor:
        verify(cursor)
        cursor.execute("CREATE TABLE alembic_version (version_num varchar(32) PRIMARY KEY)")
        cursor.execute("INSERT INTO alembic_version VALUES ('0002')")
        old = CallResponse.objects.create(visit_id=1, response_type="unclear",
                                          raw_response="?", attempt_number=1)
        call = CallSession.objects.create(visit_id=1)
        pending = TranscriptOutbox.objects.create(
            call=call, visit_id=1, event_id="pending", event_type="greeting", message="Hello", sender="agent",
        )

        def snapshot():
            result = []
            for table in TABLES:
                cursor.execute(f"SELECT * FROM {table} ORDER BY 1")
                result.append(cursor.fetchall())
                if table != "call_sessions":
                    cursor.execute(f"SELECT last_value, is_called FROM {table}_id_seq")
                    result.append(cursor.fetchone())
            return result

        before = snapshot()
        with connection.schema_editor() as editor:
            install_or_verify(None, editor)
        assert snapshot() == before
        old.refresh_from_db()
        pending.refresh_from_db()
        assert old.call_id is old.event_id is old.result is None
        assert pending.call_id == call.call_id and pending.sent_at is None
        transaction.set_rollback(True)


def test_schema_drift_stops_adoption(seeded):
    with transaction.atomic(), connection.cursor() as cursor, connection.schema_editor() as editor:
        with pytest.raises(RuntimeError, match="Incomplete"):
            install_or_verify(None, editor)
        cursor.execute("CREATE TABLE alembic_version (version_num varchar(32) PRIMARY KEY)")
        cursor.execute("INSERT INTO alembic_version VALUES ('0001')")
        with pytest.raises(RuntimeError, match="0002"):
            install_or_verify(None, editor)
        cursor.execute("UPDATE alembic_version SET version_num='0002'")
        cursor.execute("CREATE INDEX unexpected_index ON visits (landmark)")
        with pytest.raises(RuntimeError, match="indexes"):
            install_or_verify(None, editor)
        assert Visit.objects.count() == 10
        transaction.set_rollback(True)


def test_composite_foreign_keys(seeded):
    session = CallSession.objects.create(visit_id=1)
    with pytest.raises(IntegrityError) as response:
        CallResponse.objects.create(call=session, visit_id=2, response_type="confirmed",
                                    raw_response="1", attempt_number=1)
    assert response.value.__cause__.diag.constraint_name == "fk_response_session"
    with pytest.raises(IntegrityError) as transcript:
        TranscriptOutbox.objects.create(call=session, visit_id=2, event_id="mismatch",
                                        sender="agent", event_type="greeting", message="Hello")
    assert transcript.value.__cause__.diag.constraint_name == "fk_transcript_session"


def test_seed_command(django_db_reset_sequences, isolated_mongo, day):
    call_command("seed_data")
    call_command("seed_data", "--date", day.isoformat())
    assert Visit.objects.filter(original_visit_date=day).count() == 10
    assert Schedule.objects.filter(assignment_status="active").count() == 10
    assert isolated_mongo.transcripts.count_documents({}) == 0
    demo = isolated_mongo.client[isolated_mongo.name + "_demo"]
    assert demo.transcripts.count_documents({"source": "demo", "visit_id": 1}) == 1
    assert "visit_id_1" in isolated_mongo.transcripts.index_information()


def test_on_commit_and_replay_command(seeded, transcripts):
    with transaction.atomic():
        services.start(1)
        assert TranscriptOutbox.objects.filter(sent_at=None).count() == 1
        assert transcripts.count_documents({}) == 0
        transaction.set_rollback(True)
    assert not CallSession.objects.exists() and not TranscriptOutbox.objects.exists()
    assert transcripts.count_documents({}) == 0
    services.start(1)
    assert transcripts.count_documents({}) == 1
    TranscriptOutbox.objects.update(sent_at=None)
    for count in (1, 0):
        output = StringIO()
        call_command("replay_transcripts", stdout=output)
        assert f"Delivered {count} pending" in output.getvalue()
    assert transcripts.count_documents({}) == 1


def test_admin_is_inspection_only():
    registered = {m._meta.db_table: a for m, a in admin.site._registry.items()}
    for table in TABLES:
        inspector = registered[table]
        assert not inspector.has_add_permission(None)
        assert not inspector.has_change_permission(None)
        assert not inspector.has_delete_permission(None)


def test_admin_session_and_lists(seeded, client, django_user_model):
    assert client.get("/admin/").status_code == 302
    staff = django_user_model.objects.create_superuser(username="inspection-test", password=None)
    client.force_login(staff)
    for model in admin.site._registry:
        if model._meta.db_table in TABLES:
            url = f"/admin/{model._meta.app_label}/{model._meta.model_name}/"
            assert client.get(url).status_code == 200
            assert client.get(url + "add/").status_code == 403


def test_validation_contract(api_client):
    response = api_client.post("/api/v1/calls/start", {"visit_id": 0})
    assert response.status_code == 422
    assert response.json() == {"detail": [{
        "type": "greater_than", "loc": ["body", "visit_id"], "msg": "Input should be greater than 0",
        "input": 0, "ctx": {"gt": 0},
    }]}
    bad_json = api_client.generic("POST", "/api/v1/calls/start", "{", content_type="application/json")
    assert bad_json.status_code == 422
    assert bad_json.json()["detail"][0]["loc"] == ["body", 1]
    assert api_client.post("/api/v1/schedules", {}).json() == {"detail": "Method Not Allowed"}
    assert api_client.get("/api/v1/calls/respond").status_code == 422
    assert api_client.post("/docs", {}).json() == {"detail": "Method Not Allowed"}
    redirect = api_client.post("/api/v1/calls/start/?demo=1", {"visit_id": 1})
    assert redirect.status_code == 307 and redirect["Location"].endswith("/api/v1/calls/start?demo=1")
    assert api_client.generic("POST", "/api/v1/calls/start", "null",
                              content_type="application/json").status_code == 422
    assert api_client.generic("POST", "/api/v1/calls/start", "{}",
                              content_type="text/plain").status_code == 422
