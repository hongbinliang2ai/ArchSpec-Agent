"""独立 MCP 进程，按当前工作区读取只读证据。"""

import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel

from tracedesk.domain import CaseId, Evidence, Role
from tracedesk.snapshots import SnapshotStore, summarize

LOGS = {
    "checkout-502": ("10:08 checkout-api v1.9.2 出现序列化失败，日志包含 schema mismatch。",
                     608, {"error": "schema_mismatch", "version": "v1.9.2"}),
    "checkout-followup": ("14:02 checkout-api v1.9.4 报上游连接超时，未见 schema mismatch。",
                          842, {"error": "upstream_timeout", "version": "v1.9.4"}),
    "inventory-latency": ("11:03 inventory-api 等待数据库连接超时。",
                          663, {"error": "db_pool_timeout", "version": "v2.4.0"}),
    "checkout-gap": ("16:20 checkout-api 返回部分请求错误，日志中没有明确异常分类。",
                     980, {"error": "unclassified"}),
}
METRICS = {
    "checkout-502": ("10:08 结算接口 5xx 比例由 0.3% 升至 16.8%。",
                     608, {"metric": "http_5xx", "before": 0.003, "after": 0.168}),
    "checkout-followup": ("14:02 结算接口 5xx 比例由 0.4% 升至 11.0%。",
                          842, {"metric": "http_5xx", "before": 0.004, "after": 0.11}),
    "inventory-latency": ("11:02 库存接口连接池占用率达到 98%，P95 延迟升至 1.8 秒。",
                          662, {"metric": "db_pool", "occupancy": 0.98, "p95_ms": 1800}),
    "checkout-gap": ("16:00 后指标采集出现空档，无法核对当前 5xx 比例。",
                     960, {"metric": "unavailable"}),
}
RELEASES = {
    "checkout-502": ("10:05 checkout-api 完成 v1.9.2 发布。", 605,
                     {"change": "deploy", "version": "v1.9.2"}),
    "checkout-followup": ("13:00 至 14:10 结算接口没有发布记录。", 850,
                          {"change": "none"}),
    "inventory-latency": ("10:30 至 11:10 库存接口没有发布记录。", 670,
                          {"change": "none"}),
    "checkout-gap": ("16:15 checkout-api 完成 v1.9.5 发布。", 975,
                     {"change": "deploy", "version": "v1.9.5"}),
}

server = FastMCP("tracedesk-observability")


class ProbeResult(BaseModel):
    evidence: Evidence | None


def _evidence(case_id: CaseId, owner: str, role: Role, rows: dict) -> ProbeResult:
    if case_id.startswith("obs-"):
        store = SnapshotStore(Path(os.environ["TRACEDESK_EVIDENCE_DB"]))
        snapshot = store.get(owner, case_id)
        return ProbeResult(evidence=summarize(case_id, role, snapshot) if snapshot else None)
    text, minute, facts = rows[case_id]
    return ProbeResult(evidence=Evidence(case_id=case_id, role=role,
                                        source_id=f"{role.upper()}-{case_id}",
                                        minute=minute, text=text, facts=facts))


@server.tool()
def read_logs(case_id: CaseId, owner: str) -> ProbeResult:
    """读取当前告警窗口内的应用错误日志。"""
    return _evidence(case_id, owner, "logs", LOGS)


@server.tool()
def read_metrics(case_id: CaseId, owner: str) -> ProbeResult:
    """读取当前告警窗口内的服务指标及采集状态。"""
    return _evidence(case_id, owner, "metrics", METRICS)


@server.tool()
def read_deployments(case_id: CaseId, owner: str) -> ProbeResult:
    """读取当前告警窗口内的发布和版本记录。"""
    return _evidence(case_id, owner, "deployments", RELEASES)


if __name__ == "__main__":
    server.run(transport="stdio")
