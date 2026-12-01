from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from scripts.evaluate_snapshots import sample
from tests.test_investigations import run
from tracedesk.api import create_app


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        client.get("/api/cases").raise_for_status()
        yield client


def test_snapshot_is_idempotent_replayable_and_workspace_bound(client):
    bundle = sample("跨日发布", midnight=True)
    original = client.post("/api/snapshots", json=bundle).raise_for_status().json()
    case_id = original["case_id"]
    bundle["samples"].reverse()
    repeat = client.post("/api/snapshots", json=bundle).raise_for_status().json()
    assert repeat == original

    exported = client.get(f"/api/snapshots/{case_id}").raise_for_status().json()
    reimported = client.post("/api/snapshots", json=exported).raise_for_status().json()
    assert reimported == original
    assert case_id in client.get("/api/cases").json()["cases"]
    _, result = run(client, case_id, question="检查发布与错误的先后")
    assert result["diagnosis"]["code"] == "release_regression"
    assert [item["role"] for item in result["timeline"]][0] == "deployments"
    assert result["timeline"][0]["record_ids"] == ["deploy-1"]

    client.cookies.clear()
    assert case_id not in client.get("/api/cases").json()["cases"]
    assert client.get(f"/api/snapshots/{case_id}").status_code == 404


def test_reject_invalid_scope_and_keep_gaps_visible(client):
    bundle = sample("缺失指标", incident=(2, 2))
    bad = deepcopy(bundle)
    bad["logs"][0]["at"] = "2027-01-01T10:10:00Z"
    assert client.post("/api/snapshots", json=bad).status_code == 422
    imported = client.post("/api/snapshots", json=bundle).raise_for_status().json()
    thread, result = run(client, imported["case_id"], question="判断优先排查方向")
    assert result["diagnosis"]["code"] == "insufficient_evidence"
    assert next(item for item in result["workers"] if item["role"] == "metrics")["error"]
    assert client.post("/api/memory", json={
        "thread": thread, "run_id": result["run_id"], "note": "不应保存。",
    }).status_code == 422
