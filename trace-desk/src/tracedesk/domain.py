"""演示告警的界面信息与证据数据格式。"""

from typing import Annotated, Literal

from pydantic import BaseModel, Field

Role = Literal["logs", "metrics", "deployments"]
CaseId = Annotated[str, Field(pattern=r"^(checkout-502|checkout-followup|inventory-latency|checkout-gap|obs-[0-9a-f]{64})$")]

CASES = {
    "checkout-502": {"service": "checkout-api", "signal": "http_5xx", "label": "结算接口 5xx 告警",
                     "question": "结算接口 5xx 突增，帮我查日志、指标和发布记录，判断先排查哪里。"},
    "checkout-followup": {"service": "checkout-api", "signal": "http_5xx", "label": "结算接口再次告警",
                          "question": "结算接口再次出现 5xx，帮我核对这次的日志、指标和发布。"},
    "inventory-latency": {"service": "inventory-api", "signal": "latency_p95", "label": "库存接口响应变慢",
                          "question": "库存接口响应时间上升，查日志、指标和最近发布。"},
    "checkout-gap": {"service": "checkout-api", "signal": "http_5xx", "label": "结算接口监控缺失",
                     "question": "结算接口出现错误，查三类证据，判断旧故障有没有复发。"},
}


class Evidence(BaseModel):
    case_id: CaseId
    role: Role
    source_id: str
    minute: int
    text: str
    facts: dict[str, str | int | float | bool]
    observed_at: str | None = None
    record_ids: list[str] = Field(default_factory=list)
