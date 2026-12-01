"""固定样本，走导入 API、MCP 子进程和 LangGraph，对照发布优先基线。"""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi.testclient import TestClient

from tracedesk.api import create_app

RELEASE = "release_regression"
UPSTREAM = "upstream_timeout"
UNKNOWN = "insufficient_evidence"


def sample(label, *, error="schema_mismatch", deployment=-4, log_at=1,
           baseline=(100, 1), incident=(100, 24), version="v2", change_log=False, midnight=False):
    alert = datetime(2026, 11, 1, 0 if midnight else 10, 1, tzinfo=UTC)

    def at(minutes):
        return (alert + timedelta(minutes=minutes)).isoformat()

    return {
        "title": label, "service": "checkout",
        "window_start": at(-30), "alert_at": at(0), "window_end": at(20),
        "releases": (
            None if change_log else [{"record_id": "deploy-1", "at": at(deployment),
                                      "version": version}] if deployment is not None else []
        ),
        "logs": [] if error is None else [
            {"record_id": "log-1", "at": at(log_at), "code": error, "version": "v2"}
        ],
        "samples": [
            {"record_id": "baseline", "at": at(-3), "requests": baseline[0], "errors": baseline[1]},
            {"record_id": "incident", "at": at(0), "requests": incident[0], "errors": incident[1]},
        ],
    }


# 用例标签表达人工预期。标签不会发送给系统。
SCENARIOS = [
    (RELEASE, sample("正常发布回归")),
    (RELEASE, sample("错误率恰好增加 5 个百分点", incident=(100, 6))),
    (RELEASE, sample("发布与告警跨 UTC 午夜", midnight=True)),
    (RELEASE, sample("发布当分钟出现告警", deployment=0, log_at=0)),
    (RELEASE, sample("已有少量错误后进一步上升", baseline=(200, 30), incident=(200, 70))),
    (RELEASE, sample("发布后 12 分钟打开了出错路径", deployment=-12)),
    (UPSTREAM, sample("无发布且上游连接超时", error="upstream_timeout", deployment=None)),
    (UPSTREAM, sample("上游超时小流量服务", error="upstream_timeout", deployment=None,
                      baseline=(20, 0), incident=(20, 5))),
    (UPSTREAM, sample("上游重试引发错误率快速上升", error="upstream_timeout", deployment=None,
                      baseline=(1000, 6), incident=(1000, 110), log_at=0)),
    (UPSTREAM, sample("上游超时跨日观察窗", error="upstream_timeout", deployment=None, midnight=True)),
    (UPSTREAM, sample("指标略早于错误日志", error="upstream_timeout", deployment=None, log_at=4)),
    (UNKNOWN, sample("近期有发布但没有日志", error=None)),
    (UNKNOWN, sample("日志版本与发布版本冲突", version="v3")),
    (UNKNOWN, sample("错误早于发布", deployment=5)),
    (UNKNOWN, sample("错误率没有明显变化", incident=(100, 3))),
    (UNKNOWN, sample("告警后只有两个请求", incident=(2, 2))),
    (UNKNOWN, sample("发布记录源未导入", error="upstream_timeout", change_log=True)),
    (UNKNOWN, sample("日志与指标相隔太远", log_at=14)),
    (UNKNOWN, sample("只看见不可归类的错误和发布", error="unclassified")),
    (UNKNOWN, sample("发布和上游超时同时出现，需要更多证据", error="upstream_timeout")),
]


def recent_release_only(bundle):
    alert = datetime.fromisoformat(bundle["alert_at"])
    before_alert = [datetime.fromisoformat(item["at"]) for item in bundle["releases"] or []]
    return RELEASE if any(timedelta(0) <= alert - at <= timedelta(minutes=15)
                          for at in before_alert) else UNKNOWN


def evaluate():
    os.environ["TRACEDESK_MODEL"] = "demo"
    rows = []
    with TemporaryDirectory() as tmp, TestClient(create_app(Path(tmp))) as client:
        client.get("/api/cases").raise_for_status()
        for expected, bundle in SCENARIOS:
            imported = client.post("/api/snapshots", json=bundle).raise_for_status().json()
            result = client.post("/api/investigations", json={
                "thread": str(uuid4()), "case_id": imported["case_id"],
                "question": "核对日志、指标、发布，判断优先排查方向。",
            }).raise_for_status().json()
            outcome = result["diagnosis"]["code"]
            rows.append({"case": bundle["title"], "expected": expected,
                         "baseline": recent_release_only(bundle), "correlation": outcome,
                         "evidence": result["diagnosis"]["supporting_sources"],
                         "sha256": imported["sha256"]})
    non_release = [row for row in rows if row["expected"] != RELEASE]
    metrics = {
        strategy: {
            "correct": [sum(row[strategy] == row["expected"] for row in rows), len(rows)],
            "false_release": [sum(row[strategy] == RELEASE for row in non_release), len(non_release)],
        }
        for strategy in ("baseline", "correlation")
    }
    return {"dataset": "20 curated synthetic alert snapshots", "metrics": metrics, "cases": rows}


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
