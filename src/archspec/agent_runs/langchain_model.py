"""把 LangChain 的聊天模型接口接到现有审查模块。"""

from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    convert_to_messages,
    convert_to_openai_messages,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import PrivateAttr

from archspec.agent_runs.llm import (
    LlmGateway,
    LlmGatewayError,
    LlmToolCall,
    LlmTurnResult,
    LlmUsage,
)


class DeepSeekLangChainModel(BaseChatModel):
    """保留 DeepSeek 的连接选项、错误和预算边界，并提供 LangChain 模型接口。"""

    _gateway: LlmGateway = PrivateAttr()

    def __init__(self, gateway: LlmGateway) -> None:
        super().__init__(cache=False)
        self._gateway = gateway

    @property
    def _llm_type(self) -> str:
        return "archspec-deepseek"

    def bind_tools(self, tools, **kwargs) -> Runnable:
        return self.bind(tools=[convert_to_openai_tool(tool) for tool in tools], **kwargs)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        payload = convert_to_openai_messages(messages)
        turn = self._gateway.complete(payload, kwargs.get("tools", []))
        usage = {
            "input_tokens": turn.usage.prompt_tokens,
            "output_tokens": turn.usage.completion_tokens,
            "total_tokens": turn.usage.prompt_tokens + turn.usage.completion_tokens,
        }
        if turn.usage.cached_tokens is not None:
            usage["input_token_details"] = {"cache_read": turn.usage.cached_tokens}
        return ChatResult(generations=[ChatGeneration(message=AIMessage(
            content=turn.content or "",
            tool_calls=[
                {"id": call.id, "name": call.name, "args": call.arguments}
                for call in turn.tool_calls
            ],
            usage_metadata=usage,
            response_metadata={
                "model_name": turn.model, "request_id": turn.request_id,
                "finish_reason": turn.finish_reason,
            },
        ))])


class LangChainGateway:
    """统一转换模型消息、工具调用和用量。调用方可替换为其他 BaseChatModel。"""

    def __init__(self, chat_model: BaseChatModel, requested_model: str) -> None:
        self.chat_model = chat_model
        self.requested_model = requested_model

    def complete(
        self, messages: list[dict[str, object]], tools: list[dict[str, object]],
    ) -> LlmTurnResult:
        model = self.chat_model.bind_tools(tools) if tools else self.chat_model
        message = model.invoke(convert_to_messages(messages))
        if not isinstance(message, AIMessage) or not isinstance(message.content, str):
            raise LlmGatewayError("INVALID_MODEL_RESPONSE", "模型返回内容格式异常", False)
        if message.invalid_tool_calls or any(not item.get("id") for item in message.tool_calls):
            raise LlmGatewayError("INVALID_TOOL_ARGUMENTS", "模型返回了无法读取的工具参数", False)
        usage = message.usage_metadata or {}
        meta = message.response_metadata
        return LlmTurnResult(
            content=message.content or None,
            tool_calls=[
                LlmToolCall(item["id"], item["name"], item["args"]) for item in message.tool_calls
            ],
            usage=LlmUsage(
                usage.get("input_tokens", 0), usage.get("output_tokens", 0),
                usage.get("input_token_details", {}).get("cache_read"),
            ),
            model=meta.get("model_name") or self.requested_model,
            request_id=meta.get("request_id"),
            finish_reason=meta.get("finish_reason"),
        )
