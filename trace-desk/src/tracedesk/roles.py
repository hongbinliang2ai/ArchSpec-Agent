"""根据 DeerFlow 子 Agent 配置改编的排障职责与白名单。"""

from dataclasses import dataclass

from langchain_core.tools import BaseTool

from tracedesk.domain import Role


@dataclass(frozen=True)
class SubagentConfig:
    name: Role
    description: str
    system_prompt: str
    tools: tuple[str, ...]


ROLES = {
    "logs": SubagentConfig("logs", "核对应用日志，找异常类型和首次出现时间。",
                           "你是日志排查 Agent。调用日志工具一次并总结异常，注明时间。", ("read_logs",)),
    "metrics": SubagentConfig("metrics", "检查告警指标幅度、异常开始时间和采集缺口。",
                              "你是指标排查 Agent。调用指标工具一次并总结可用数值。", ("read_metrics",)),
    "deployments": SubagentConfig(
        "deployments", "核对相近时间是否发布了新版本。",
        "你是发布排查 Agent。调用发布记录工具一次，说明版本和时间。", ("read_deployments",),
    ),
}

# 改编自 DeerFlow SubagentExecutor._filter_tools，每个排障角色使用独立白名单。
def filter_tools(all_tools: list[BaseTool], allowed: tuple[str, ...]) -> list[BaseTool]:
    allowed_set = set(allowed)
    return [tool for tool in all_tools if tool.name in allowed_set]
