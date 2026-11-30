"""跨调查的人工确认记录，与 LangGraph 当轮检查点独立存储。"""

from pathlib import Path

import aiosqlite


class IncidentMemory:
    def __init__(self, path: Path):
        self.path = path

    async def prepare(self) -> None:
        async with aiosqlite.connect(self.path) as conn:
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS confirmed_incidents (
                    workspace TEXT NOT NULL,
                    case_id TEXT NOT NULL,
                    service TEXT NOT NULL,
                    signal TEXT NOT NULL,
                    diagnosis TEXT NOT NULL,
                    note TEXT NOT NULL,
                    confirmed_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (workspace, case_id)
                )
            """)
            await conn.execute("""
                CREATE INDEX IF NOT EXISTS incidents_by_signal
                ON confirmed_incidents (workspace, service, signal, confirmed_at)
            """)
            await conn.commit()

    async def find(self, workspace: str, case_id: str, service: str, signal: str) -> dict | None:
        async with aiosqlite.connect(self.path) as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute("""
                SELECT case_id, diagnosis, note FROM confirmed_incidents
                WHERE workspace=? AND service=? AND signal=? AND case_id<>?
                ORDER BY confirmed_at DESC, case_id LIMIT 1
            """, (workspace, service, signal, case_id)) as cursor:
                row = await cursor.fetchone()
                return dict(row) if row else None

    async def confirm(self, workspace: str, case_id: str, service: str, signal: str,
                      diagnosis: str, note: str) -> None:
        async with aiosqlite.connect(self.path) as conn:
            await conn.execute("""
                INSERT INTO confirmed_incidents(workspace, case_id, service, signal, diagnosis, note)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(workspace, case_id) DO UPDATE SET
                    diagnosis=excluded.diagnosis, note=excluded.note, confirmed_at=CURRENT_TIMESTAMP
            """, (workspace, case_id, service, signal, diagnosis, note))
            await conn.commit()
