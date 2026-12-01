"""本地工作台与调查接口。"""

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID, uuid4

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langsmith import tracing_context
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from tracedesk.domain import CASES, CaseId
from tracedesk.flow import build_graph
from tracedesk.memory import IncidentMemory
from tracedesk.models import load_model
from tracedesk.snapshots import Snapshot, SnapshotStore, metadata

COOKIE = "tracedesk_workspace"
WEB = Path(__file__).with_name("web")


class Investigation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    thread: UUID
    case_id: CaseId
    question: str = Field(min_length=1, max_length=500)


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    thread: UUID
    run_id: UUID
    note: str = Field(min_length=1, max_length=300)


def workspace(request: Request, response: Response) -> str:
    try:
        return str(UUID(request.cookies.get(COOKIE, "")))
    except ValueError:
        identifier = str(uuid4())
        response.set_cookie(COOKIE, identifier, httponly=True, samesite="strict", max_age=31536000)
        return identifier


def thread_config(owner: str, thread: UUID) -> dict:
    return {"configurable": {"thread_id": f"{owner}/{thread}"}}


def view(state: dict) -> dict:
    case = state.get("case_metadata") or CASES[state["case_id"]]
    workers = {worker["role"]: worker for worker in (state.get("results") or [])}
    return {
        "run_id": state["run_id"], "question": state["question"], "case_id": state["case_id"],
        "service": case["service"], "source": case.get("source", "demo"), "diagnosis": state["diagnosis"], "timeline": state["timeline"],
        "prior_case": state.get("prior_case"), "routing_fallback": state["routing_fallback"],
        "workers": [
            {key: workers[role][key] for key in ("role", "duration_ms", "tool_calls", "error")}
            for role in state["roles"] if role in workers
        ],
    }


def create_app(data_dir: Path | None = None) -> FastAPI:
    root = data_dir or Path(os.getenv("TRACEDESK_DATA_DIR", "data"))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        memory = IncidentMemory(root / "memory.sqlite3")
        await memory.prepare()
        snapshots = SnapshotStore(root / "evidence.sqlite3")
        await asyncio.to_thread(snapshots.prepare)
        app.state.snapshots = snapshots
        model, model_label = load_model()
        client = MultiServerMCPClient({"observability": {
            "transport": "stdio", "command": sys.executable,
            "args": ["-m", "tracedesk.mcp_server"],
            "env": {"TRACEDESK_EVIDENCE_DB": str(snapshots.path)},
        }})
        async with client.session("observability") as session, AsyncSqliteSaver.from_conn_string(
            str(root / "checkpoints.sqlite3")
        ) as saver:
            tools = await load_mcp_tools(session)
            app.state.graph = build_graph(model, {tool.name: tool for tool in tools}, saver)
            app.state.model_label = model_label
            app.state.memory = memory
            app.state.active = set()
            yield

    app = FastAPI(title="TraceDesk", lifespan=lifespan)
    app.mount("/assets", StaticFiles(directory=WEB), name="assets")

    @app.get("/")
    def home():
        return FileResponse(WEB / "index.html")

    @app.get("/api/cases")
    def list_cases(request: Request, response: Response):
        owner = workspace(request, response)
        return {"cases": {**CASES, **app.state.snapshots.list(owner)}, "model": app.state.model_label}

    @app.post("/api/snapshots", status_code=201)
    async def import_snapshot(request: Request, response: Response):
        owner = workspace(request, response)
        payload = bytearray()
        async for chunk in request.stream():
            if len(payload) + len(chunk) > 256 * 1024:
                raise HTTPException(413, "证据包大小上限为 256 KB。")
            payload.extend(chunk)
        try:
            snapshot = Snapshot.model_validate_json(payload)
        except ValidationError as exc:
            detail = exc.errors(include_url=False, include_context=False, include_input=False)[0]
            field = ".".join(str(part) for part in detail["loc"])
            raise HTTPException(422, f"{field} {detail['msg']}".strip()) from exc
        case_id, digest = await asyncio.to_thread(app.state.snapshots.insert, owner, snapshot)
        return {"case_id": case_id, "sha256": digest, "case": metadata(snapshot.service, snapshot.title)}

    async def read_snapshot(owner: str, case_id: CaseId) -> Snapshot:
        item = await asyncio.to_thread(app.state.snapshots.get, owner, case_id)
        if item is None:
            raise HTTPException(404, "未找到当前工作区的证据包。")
        return item

    @app.get("/api/snapshots/{case_id}", response_model=Snapshot)
    async def export_snapshot(case_id: CaseId, request: Request, response: Response):
        return await read_snapshot(workspace(request, response), case_id)

    async def case_metadata(owner: str, case_id: CaseId) -> dict:
        if case_id in CASES:
            return CASES[case_id]
        item = await read_snapshot(owner, case_id)
        return metadata(item.service, item.title)

    def memory_signal(case: dict) -> str:
        return "snapshot:" + case["signal"] if case.get("source") == "snapshot" else case["signal"]

    @app.post("/api/investigations")
    async def investigate(body: Investigation, request: Request, response: Response):
        owner = workspace(request, response)
        case = await case_metadata(owner, body.case_id)
        token = (owner, body.thread)
        if token in app.state.active:
            raise HTTPException(409, "本次调查正在执行，请稍等。")
        app.state.active.add(token)
        try:
            config = thread_config(owner, body.thread)
            saved = (await app.state.graph.aget_state(config)).values
            if saved.get("case_id") not in (None, body.case_id):
                raise HTTPException(409, "调查窗口已绑定告警，请先新建调查。")
            prior = await app.state.memory.find(owner, body.case_id, case["service"], memory_signal(case))
            with tracing_context(enabled=False):
                result = await app.state.graph.ainvoke({
                    "run_id": str(uuid4()), "case_id": body.case_id, "question": body.question,
                    "prior_case": prior, "owner": owner, "case_metadata": case,
                }, config)
            return view(result)
        finally:
            app.state.active.discard(token)

    @app.get("/api/investigations/{thread}")
    async def restore(thread: UUID, request: Request, response: Response):
        owner = workspace(request, response)
        snapshot = await app.state.graph.aget_state(thread_config(owner, thread))
        if snapshot.next or not snapshot.values.get("diagnosis"):
            raise HTTPException(404, "暂无已完成的调查。")
        return view(snapshot.values)

    @app.post("/api/memory")
    async def confirm(body: Confirmation, request: Request, response: Response):
        owner = workspace(request, response)
        if (owner, body.thread) in app.state.active:
            raise HTTPException(409, "请等本轮调查完成后再确认。")
        snapshot = await app.state.graph.aget_state(thread_config(owner, body.thread))
        state = snapshot.values
        if state.get("run_id") != str(body.run_id) or snapshot.next:
            raise HTTPException(404, "找不到当前调查结果。")
        diagnosis = state.get("diagnosis", {})
        if not diagnosis.get("supporting_sources"):
            raise HTTPException(422, "证据不足的判断不能保存为已确认案例。")
        case = await case_metadata(owner, state["case_id"])
        await app.state.memory.confirm(
            owner, state["case_id"], case["service"], memory_signal(case), diagnosis["title"], body.note,
        )
        return {"saved": True}

    return app


def main() -> None:
    uvicorn.run(create_app(), host="127.0.0.1", port=int(os.getenv("TRACEDESK_PORT", "8097")))
