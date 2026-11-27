from sortyield.delivery import MODULES, application


def test_real_overview_returns_operational_evidence():
    response = application.test_client().get("/api/overview")
    assert response.status_code == 200
    model = response.get_json()
    assert len(model["run_id"]) == 12
    assert 4 <= len(model["metrics"]) <= 6
    assert len(model["stages"]) == len(MODULES)
    assert len(model["rows"]) >= 6
    assert all(model["columns"] for row in model["rows"] if row)
    assert len(model["series"]) >= 5


def test_scenario_result_and_stage_use_same_snapshot():
    client = application.test_client()
    response = client.post("/api/scenario", json={"capacity": 3})
    assert response.status_code == 200
    result = response.get_json()
    stage = client.get(f"/api/stages/{MODULES[-1][0]}?capacity=3").get_json()
    assert stage == {**result["stages"][-1], "run_id": result["run_id"]}


def test_malformed_capacity_and_unknown_stages_are_explicit():
    client = application.test_client()
    for data in ({"capacity": True}, {"capacity": 0}, {"capacity": 101}, {}, [1]):
        response = client.post("/api/scenario", json=data)
        assert response.status_code == 400
        assert response.get_json()["code"] == "INVALID_SCENARIO"
    assert client.get("/api/stages/unknown").get_json()["code"] == "UNKNOWN_STAGE"


def test_health_page_and_local_assets():
    client = application.test_client()
    assert client.get("/health").get_json()["service"] == "sortyield"
    body = client.get("/").get_data(as_text=True)
    assert "再生分拣产率调度" in body and "theme.css" in body
    assert client.get("/static/workbench.js").status_code == 200


def test_repeated_scenario_has_the_same_run_fingerprint():
    client = application.test_client()
    first = client.post("/api/scenario", json={"capacity": 5}).get_json()
    second = client.post("/api/scenario", json={"capacity": 5}).get_json()
    assert first == second


def test_large_request_returns_structured_error():
    response = application.test_client().post(
        "/api/scenario", json={"capacity": "X" * 9000}
    )
    assert response.status_code == 413
    assert response.get_json()["code"] == "REQUEST_TOO_LARGE"


def test_feed_sheet_confirm_is_idempotent():
    client = application.test_client()
    first = client.post(
        "/api/feed_sheet/confirm", json={"capacity": 18, "sources": ["P-255"]}
    )
    assert first.status_code == 200
    once = first.get_json()["feed_sheet"]
    twice = client.post(
        "/api/feed_sheet/confirm",
        json={"capacity": 18, "sources": ["P-255", "P-255"]},
    ).get_json()["feed_sheet"]
    assert once["确认投入（kg）"] == twice["确认投入（kg）"]
    assert twice["确认来源批"] == ["P-255"]


def test_feed_sheet_confirm_rejects_bad_payload():
    client = application.test_client()
    for data in (
        {"capacity": 18},
        {"capacity": 18, "sources": "P-255"},
        {"capacity": True, "sources": ["P-255"]},
        {"capacity": 18, "sources": [1]},
    ):
        response = client.post("/api/feed_sheet/confirm", json=data)
        assert response.status_code == 400
        assert response.get_json()["code"] == "INVALID_SCENARIO"


def test_blend_feed_stage_matches_the_overview_sheet():
    client = application.test_client()
    overview = client.get("/api/overview").get_json()
    stage = client.get("/api/stages/blend_feed").get_json()
    assert stage["凭证"] == overview["feed_sheet"]["凭证"]
    assert len(stage["records"]) == len(overview["feed_sheet"]["records"])
