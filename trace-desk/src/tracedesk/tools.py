"""固定每次 MCP 调用的告警范围，校验返回的证据。"""

from uuid import uuid4

from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel

from tracedesk.domain import CaseId, Evidence


class NoArguments(BaseModel):
    """服务和时间窗已由后端绑定。"""


def bind_scoped_tools(registry: dict[str, BaseTool], case_id: CaseId, owner: str) -> list[BaseTool]:
    def bind(remote: BaseTool) -> BaseTool:
        async def read() -> tuple[str, dict]:
            message = await remote.ainvoke({
                "type": "tool_call", "id": uuid4().hex,
                "name": remote.name, "args": {"case_id": case_id, "owner": owner},
            })
            if not isinstance(message, ToolMessage) or message.status != "success":
                raise ValueError("MCP 未返回可用的结果")
            payload = (message.artifact or {}).get("structured_content")
            if isinstance(payload, dict) and "evidence" in payload and payload["evidence"] is None:
                return "这一数据源在当前告警窗口没有可用记录。", {}
            evidence = Evidence.model_validate(payload["evidence"])
            if evidence.case_id != case_id:
                raise ValueError("MCP 返回了其他告警的证据")
            return evidence.model_dump_json(), evidence.model_dump(mode="json")

        return StructuredTool.from_function(
            coroutine=read, name=remote.name, description=remote.description,
            response_format="content_and_artifact", args_schema=NoArguments,
        )

    return [bind(remote) for remote in registry.values()]
