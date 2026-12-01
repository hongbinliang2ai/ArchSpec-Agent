"""采集本机服务一次受控发布故障，导出 TraceDesk 证据包。"""

import json
import socket
import threading
import time
from datetime import UTC, datetime

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse


def capture() -> dict:
    app = FastAPI()
    logs = []
    version = "v1"
    released = threading.Event()

    def now() -> str:
        return datetime.now(UTC).isoformat()

    @app.get("/checkout")
    def checkout():
        if released.is_set():
            logs.append({"at": now(), "record_id": f"log-{len(logs) + 1}",
                         "code": "schema_mismatch", "version": version})
            return JSONResponse({"error": "schema_mismatch"}, status_code=503)
        return {"status": "ok"}

    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="off"))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and worker.is_alive() and time.monotonic() < deadline:
                time.sleep(0.01)
            if not server.started:
                raise RuntimeError("未能启动本机演练服务")

            with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=3, trust_env=False) as client:
                def sample(record_id: str) -> dict:
                    responses = [client.get("/checkout") for _ in range(12)]
                    return {"record_id": record_id, "at": now(), "requests": len(responses),
                            "errors": sum(response.status_code >= 500 for response in responses)}

                start = now()
                before = sample("http-before")
                version = "v2"
                release = {"record_id": "release-v2", "at": now(), "version": version}
                alert = now()
                released.set()
                after = sample("http-after")
                return {"service": "checkout-lab", "title": "本机结算服务发布故障",
                        "window_start": start, "alert_at": alert, "window_end": now(),
                        "logs": logs, "samples": [before, after], "releases": [release]}
        finally:
            server.should_exit = True
            worker.join(timeout=5)


if __name__ == "__main__":
    print(json.dumps(capture(), ensure_ascii=False, indent=2))
