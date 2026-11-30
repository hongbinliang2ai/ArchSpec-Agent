"""用 FastAPI、真实 MCP stdio 和隔离 SQLite 验证可演示的行为。"""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from tracedesk.api import create_app
from tracedesk.domain import CASES


def run(client, case_id, *, question=None, thread=None):
    thread = thread or str(uuid4())
    response = client.post("/api/investigations", json={
        "thread": thread, "case_id": case_id, "question": question or CASES[case_id]["question"],
    })
    assert response.status_code == 200, response.text
    return thread, response.json()


@pytest.mark.parametrize(("case_id", "expected", "evidence_count"), [
    ("checkout-502", "release_regression", 3),
    ("checkout-followup", "upstream_timeout", 3),
    ("inventory-latency", "pool_pressure", 2),
    ("checkout-gap", "insufficient_evidence", 0),
])
def test_demo_cases_with_real_mcp(case_id, expected, evidence_count, tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        _, result = run(client, case_id)
    assert result["diagnosis"]["code"] == expected
    assert len(result["diagnosis"]["supporting_sources"]) == evidence_count
    assert not result["routing_fallback"]
    assert len(result["timeline"]) == 3
    assert all(worker["tool_calls"] == 1 and not worker["error"] for worker in result["workers"])
    assert all(item["case_id"] == case_id for item in result["timeline"])


def test_routes_only_selected_agent_and_replaces_previous_evidence(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        thread, _ = run(client, "checkout-502")
        _, result = run(client, "checkout-502", question="只查日志", thread=thread)
        assert [worker["role"] for worker in result["workers"]] == ["logs"]
        assert [item["role"] for item in result["timeline"]] == ["logs"]
        assert result["diagnosis"]["code"] == "insufficient_evidence"


def test_confirmed_memory_survives_restart_and_does_not_override_evidence(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        thread, initial = run(client, "checkout-502")
        assert initial["prior_case"] is None
        saved = client.post("/api/memory", json={
            "thread": thread, "run_id": initial["run_id"], "note": "已人工核对版本兼容问题。",
        })
        assert saved.status_code == 200
        cookies = dict(client.cookies)

    with TestClient(create_app(tmp_path), cookies=cookies) as restarted:
        recovered = restarted.get(f"/api/investigations/{thread}").json()
        assert recovered["run_id"] == initial["run_id"]
        _, followup = run(restarted, "checkout-followup")
        assert followup["prior_case"]["case_id"] == "checkout-502"
        assert followup["diagnosis"]["code"] == "upstream_timeout"
        _, different_service = run(restarted, "inventory-latency")
        assert different_service["prior_case"] is None
        gap_thread, gap = run(restarted, "checkout-gap")
        assert gap["prior_case"]["case_id"] == "checkout-502"
        assert gap["diagnosis"]["code"] == "insufficient_evidence"
        forbidden = restarted.post("/api/memory", json={
            "thread": gap_thread, "run_id": gap["run_id"], "note": "证据不足。",
        })
        assert forbidden.status_code == 422

    with TestClient(create_app(tmp_path)) as other:
        assert other.get(f"/api/investigations/{thread}").status_code == 404
        _, unshared = run(other, "checkout-followup")
        assert unshared["prior_case"] is None
