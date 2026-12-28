from graph.service import submit


def test_workflow_history(seeded, isolated_mongo, api_client, day):
    opened = submit({"event_id": "open", "visit_id": 1})
    submit({"event_id": "key", "workflow_id": opened["workflow_id"], "revision": 1, "response": "7"})
    url = "/api/v1/workflows/history"
    assert api_client.get(url).status_code == 400
    assert api_client.get(url, {"date": "2020-01-01"}).json() == []
    latest, first = api_client.get(url, {"date": day}).json()
    assert "Asha" in first["greeting"]
    assert latest["customer"] == "7" and latest["state"]["revision"] == 2
    assert api_client.post(url, {}).status_code == 405


def test_urgent_before_confirmation(seeded, isolated_mongo, api_client, day):
    opened = submit({"event_id": "open", "visit_id": 1})
    submit({"event_id": "risk", "workflow_id": opened["workflow_id"], "revision": 1,
            "response": "There is a burning smell."})
    latest = api_client.get("/api/v1/workflows/history", {"date": day}).json()[0]
    assert latest["urgency"] == "high" and latest["state"]["human_handoff"]


def test_form_submissions_are_rejected(api_client):
    response = api_client.post("/api/v1/workflows/start", {"visit_id": 1, "event_id": "form"},
                               format="multipart", HTTP_ORIGIN="https://example.invalid")
    assert response.status_code == 415
    assert "Access-Control-Allow-Origin" not in response
