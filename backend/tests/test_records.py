from datetime import timedelta

import pytest

from bookings.models import Schedule, Visit
from bookings.services import seed_postgres
from mongodb.documents import prepare_collections, seed_examples
from mongodb.schemas import DecisionLog, ExtractedDetails, Transcript

pytestmark = pytest.mark.usefixtures("seeded")


def test_read_only_routes(api_client):
    counts = {
        "customers": 14, "technicians": 3, "time-slots": 4, "visits": 10,
        "waiting-list": 4, "schedules": 10, "schedules/tomorrow": 10,
    }
    for path, expected in counts.items():
        response = api_client.get("/api/v1/" + path)
        assert response.status_code == 200 and len(response.json()) == expected
        assert response.json() == (api_client.get("/api/v1/" + path)).json()
        assert "seed_key" not in response.content.decode()
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            assert (api_client.generic(method, "/api/v1/" + path)).status_code == 405


def test_tomorrow_excludes_history_and_other_days(api_client, day):
    seed_postgres(day + timedelta(days=1))
    last_today = Schedule.objects.filter(scheduled_date=day).last()
    last_today.assignment_status = "released"
    last_today.save()
    rows = api_client.get("/api/v1/schedules/tomorrow").json()
    assert len(rows) == 9
    assert rows == sorted(rows, key=lambda r: (r["technician_name"], r["start_time"]))
    assert all(row["scheduled_date"] == day.isoformat() for row in rows)
    assert rows[0] == {
        "visit_id": 1, "technician_name": "Amit Rao", "customer_name": "Asha Nair",
        "appliance_type": "AC", "scheduled_date": day.isoformat(),
        "start_time": "09:00:00", "end_time": "11:00:00",
        "booking_status": "pending", "assignment_status": "active",
    }


def test_mongo_examples_and_handoff(mongo_demo):
    visit_id = Visit.objects.first().id
    prepare_collections(mongo_demo)
    seed_examples(mongo_demo, visit_id)
    original = mongo_demo.decision_logs.find_one()
    seed_examples(mongo_demo, visit_id)
    assert mongo_demo.decision_logs.find_one() == original
    for name, model in [
        ("transcripts", Transcript), ("extracted_details", ExtractedDetails),
        ("decision_logs", DecisionLog),
    ]:
        collection = mongo_demo[name]
        assert "visit_id_1" in collection.index_information()
        assert collection.count_documents({}) == 1
        document = collection.find_one({"visit_id": visit_id}, {"_id": 0})
        assert model.model_validate(document).source == "demo"
    logs = mongo_demo.decision_logs
    assert "human_handoff_1_visit_id_1" in logs.index_information()
    logs.insert_one({**original, "_id": "negative-control", "human_handoff": False})
    assert list(logs.find({"human_handoff": True}).sort("visit_id", 1)) == [original]
