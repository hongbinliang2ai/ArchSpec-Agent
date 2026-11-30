"""LangChain 模型接口。默认使用可复现的本地演示模型。"""

import json
import os
from uuid import uuid4

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from langchain_deepseek import ChatDeepSeek
from pydantic import BaseModel, Field

from tracedesk.domain import Role


class Dispatch(BaseModel):
    """为本轮告警分派适合的专业 Agent。"""
    workers: list[Role] = Field(min_length=1, max_length=3)


class DemoModel(BaseChatModel):
    """只模拟模型决策，MCP 调用、持久化和证据核对走实际实现。"""

    @property
    def _llm_type(self) -> str:
        return "tracedesk-demo"

    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        return self.bind(tools=[convert_to_openai_tool(tool) for tool in tools], **kwargs)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        calls = []
        if not isinstance(messages[-1], ToolMessage) and kwargs.get("tools"):
            name = kwargs["tools"][0]["function"]["name"]
            args = {}
            if name == "Dispatch":
                task = json.loads(next(m.content for m in reversed(messages) if isinstance(m, HumanMessage)))
                question = task["question"]
                roles = ["logs", "metrics", "deployments"]
                if question.startswith("只查"):
                    selection = {"日志": "logs", "指标": "metrics", "发布": "deployments"}
                    roles = [role for word, role in selection.items() if word in question] or roles
                args = {"workers": roles}
            calls.append({"name": name, "args": args, "id": uuid4().hex})
        message = AIMessage(content="" if calls else "已核对工具结果。", tool_calls=calls)
        return ChatResult(generations=[ChatGeneration(message=message)])


def load_model() -> tuple[BaseChatModel, str]:
    mode = os.getenv("TRACEDESK_MODEL", "demo")
    if mode == "demo":
        return DemoModel(cache=False), "本地演示模型"
    if mode != "deepseek":
        raise ValueError("TRACEDESK_MODEL 请选择 demo 或 deepseek")
    key = os.getenv("TRACEDESK_DEEPSEEK_API_KEY")
    if not key:
        raise ValueError("请设置 TRACEDESK_DEEPSEEK_API_KEY")
    name = os.getenv("TRACEDESK_DEEPSEEK_MODEL", "deepseek-flash")
    return ChatDeepSeek(
        model=name, api_key=key, timeout=10, max_retries=0, temperature=0,
        extra_body={"thinking": {"type": "disabled"}}, cache=False,
    ), name
