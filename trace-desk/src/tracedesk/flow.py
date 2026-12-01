"""主 Agent 分派，专业 Agent 并行采集，统一核对证据。"""

import asyncio
import json
from dataclasses import asdict
from time import perf_counter
from typing import Annotated, TypedDict

from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph

from tracedesk.diagnosis import diagnose
from tracedesk.domain import CaseId, Role
from tracedesk.models import Dispatch
from tracedesk.roles import ROLES, filter_tools
from tracedesk.tools import bind_scoped_tools


class WorkerResult(TypedDict):
    role: Role
    evidence: list[dict]
    error: str | None
    duration_ms: int
    tool_calls: int


def replace_or_append(left: list[WorkerResult], right: list[WorkerResult] | None):
    return [] if right is None else (left or []) + right


class State(TypedDict, total=False):
    run_id: str
    case_id: CaseId
    question: str
    owner: str
    case_metadata: dict
    previous_questions: list[str]
    roles: list[Role]
    routing_fallback: bool
    results: Annotated[list[WorkerResult] | None, replace_or_append]
    timeline: list[dict]
    diagnosis: dict
    prior_case: dict | None


def build_graph(model: BaseChatModel, registry: dict[str, BaseTool], checkpointer):
    dispatch_model = model.with_structured_output(Dispatch)
    instructions = "\n".join(f"{role} {cfg.description}" for role, cfg in ROLES.items())

    async def dispatch(state: State) -> State:
        recent = [*state.get("previous_questions", []), state["question"]][-4:]
        try:
            plan = await asyncio.wait_for(dispatch_model.ainvoke([
                SystemMessage(
                    "你是后端故障排查调度 Agent。完整排查应查日志、指标和发布记录。"
                    "用户指定只看某类数据时，可选对应的专业 Agent。"
                    "历史提问仅供理解，不能作为当前告警的证据。"
                    f"可用职责\n{instructions}"
                ),
                HumanMessage(json.dumps({
                    "question": state["question"],
                    "service": state["case_metadata"]["service"],
                    "previous_questions": recent[:-1],
                }, ensure_ascii=False)),
            ]), timeout=12)
            selected = list(dict.fromkeys(plan.workers))
            fallback = False
        except Exception:
            # 路由失败时回退到已登记的只读调查工具。
            selected, fallback = list(ROLES), True
        return {
            "previous_questions": recent, "roles": selected, "routing_fallback": fallback,
            "results": None, "timeline": [], "diagnosis": {},
        }

    def worker_node(role: Role):
        config = ROLES[role]

        async def run_worker(state: State) -> State:
            started = perf_counter()
            evidence = []
            call_count = 0
            error = None
            try:
                tools = filter_tools(bind_scoped_tools(registry, state["case_id"], state["owner"]), config.tools)
                agent = create_agent(model=model, tools=tools, system_prompt=config.system_prompt, name=role)
                result = await asyncio.wait_for(
                    agent.ainvoke({"messages": [HumanMessage(state["question"])]},
                                  config={"recursion_limit": 7}),
                    timeout=18,
                )
                tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
                call_count = len(tool_messages)
                unique = {}
                for message in tool_messages:
                    item = message.artifact
                    if message.status == "success" and isinstance(item, dict) and item.get("role") == role:
                        unique[item["source_id"]] = item
                evidence = list(unique.values())
                if not evidence:
                    error = "未取得可用证据"
            except Exception:
                # 单支调查失败后，汇总节点仍能使用其他支路的证据。
                error = "该路工具或模型暂时不可用"
            return {"results": [{
                "role": role, "evidence": evidence, "error": error,
                "duration_ms": round((perf_counter() - started) * 1000), "tool_calls": call_count,
            }]}

        return run_worker

    def assemble(state: State) -> State:
        evidence = sorted(
            (item for worker in state["results"] or [] for item in worker["evidence"]),
            key=lambda item: (item.get("observed_at") or f"{item['minute']:04}", item["source_id"]),
        )
        return {"timeline": evidence, "diagnosis": asdict(diagnose(evidence))}

    graph = StateGraph(State)
    graph.add_node("dispatch", dispatch)
    graph.add_node("assemble", assemble)
    graph.add_edge(START, "dispatch")
    for role in ROLES:
        graph.add_node(role, worker_node(role))
        graph.add_edge(role, "assemble")
    graph.add_conditional_edges("dispatch", lambda state: state["roles"], list(ROLES))
    graph.add_edge("assemble", END)
    return graph.compile(checkpointer=checkpointer)
