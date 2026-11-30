"""在相同告警上对照只读日志与三路调查，输出证据检查结果。"""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi.testclient import TestClient

from tracedesk.api import create_app
from tracedesk.domain import CASES

EXPECTED = {
    "checkout-502": "release_regression",
    "checkout-followup": "upstream_timeout",
    "inventory-latency": "pool_pressure",
    "checkout-gap": "insufficient_evidence",
}


def evaluate() -> dict:
    os.environ["TRACEDESK_MODEL"] = "demo"
    rows = []
    with TemporaryDirectory() as directory, TestClient(create_app(Path(directory))) as client:
        for case_id, expected in EXPECTED.items():
            for mode in ("logs_only", "parallel"):
                response = client.post("/api/investigations", json={
                    "case_id": case_id, "thread": str(uuid4()),
                    "question": "只查日志" if mode == "logs_only" else CASES[case_id]["question"],
                })
                response.raise_for_status()
                result = response.json()
                rows.append({
                    "case": case_id, "mode": mode, "expected": expected,
                    "observed": result["diagnosis"]["code"],
                    "evidence": len(result["timeline"]),
                    "supported": len(result["diagnosis"]["supporting_sources"]),
                    "tool_calls": sum(worker["tool_calls"] for worker in result["workers"]),
                })
    metrics = {}
    for mode in ("logs_only", "parallel"):
        selected = [row for row in rows if row["mode"] == mode]
        diagnosed = [row for row in selected if row["expected"] != "insufficient_evidence"]
        gaps = [row for row in selected if row["expected"] == "insufficient_evidence"]
        metrics[mode] = {
            "supported_expected_diagnosis": [
                sum(row["expected"] == row["observed"] and row["supported"] > 0 for row in diagnosed),
                len(diagnosed),
            ],
            "correct_abstention": [
                sum(row["observed"] == "insufficient_evidence" for row in gaps), len(gaps),
            ],
        }
    return {"model": "deterministic_demo", "metrics": metrics, "cases": rows}


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
