"""从当前工具结果形成候选判断和可核对的依据。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Diagnosis:
    code: str
    title: str
    summary: str
    next_step: str
    supporting_sources: list[str]


def diagnose(evidence: list[dict]) -> Diagnosis:
    by_role = {item["role"]: item for item in evidence}
    log = by_role.get("logs", {})
    metrics = by_role.get("metrics", {})
    deploy = by_role.get("deployments", {})
    error = log.get("facts", {}).get("error")
    measured = metrics.get("facts", {})
    release = deploy.get("facts", {})

    if (
        error == "schema_mismatch"
        and measured.get("metric") == "http_5xx"
        and measured["after"] > measured["before"]
        and release.get("change") == "deploy"
        and release["version"] == log["facts"].get("version")
        and 0 <= metrics["minute"] - deploy["minute"] <= 15
        and 0 <= log["minute"] - deploy["minute"] <= 15
    ):
        return Diagnosis(
            "release_regression", "优先排查发布回归",
            f"发布后 {metrics['minute'] - deploy['minute']} 分钟错误率上升，"
            "日志报告的版本与发布记录一致，并出现结构兼容异常。",
            "先核对该版本的序列化变更与请求契约。需要回退时走人工审批。",
            [deploy["source_id"], metrics["source_id"], log["source_id"]],
        )
    if (
        error == "db_pool_timeout"
        and measured.get("metric") == "db_pool"
        and measured["occupancy"] >= 0.95
        and abs(log["minute"] - metrics["minute"]) <= 5
    ):
        return Diagnosis(
            "pool_pressure", "优先排查数据库连接池",
            "连接池高占用与应用等待连接超时出现在同一时间段。",
            "核对慢查询、连接等待和连接释放情况，再决定是否调整配置。",
            [metrics["source_id"], log["source_id"]],
        )
    if (
        error == "upstream_timeout"
        and measured.get("metric") == "http_5xx"
        and measured["after"] > measured["before"]
        and release.get("change") == "none"
    ):
        return Diagnosis(
            "upstream_timeout", "优先排查上游依赖",
            "日志记录了上游连接超时，同一窗口错误率上升，发布记录里没有新版本。",
            "查看上游延迟、连接错误和链路跟踪，确认超时发生在哪一跳。",
            [log["source_id"], metrics["source_id"], deploy["source_id"]],
        )
    return Diagnosis(
        "insufficient_evidence", "证据不足",
        "当前证据无法支持具体故障判断。",
        "补齐异常时间窗内的日志、指标及变更记录，再复核候选原因。",
        [],
    )
