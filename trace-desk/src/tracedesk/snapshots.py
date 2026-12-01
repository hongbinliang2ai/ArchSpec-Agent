"""校验告警证据，把可重放的输入固定在工作区内。"""

import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from tracedesk.domain import Evidence, Role

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")]
ErrorCode = Literal["schema_mismatch", "upstream_timeout", "db_pool_timeout", "unclassified"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")
    record_id: Identifier
    at: AwareDatetime

    @field_validator("at")
    @classmethod
    def normalize_time(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)


class ErrorEvent(Record):
    code: ErrorCode
    version: Identifier


class Release(Record):
    version: Identifier


class HttpSample(Record):
    requests: Annotated[int, Field(strict=True, ge=1, le=1_000_000)]
    errors: Annotated[int, Field(strict=True, ge=0)]

    @model_validator(mode="after")
    def check_counts(self):
        if self.errors > self.requests:
            raise ValueError("错误请求数不能大于总请求数")
        return self


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    service: Identifier
    title: str = Field(min_length=1, max_length=80)
    window_start: AwareDatetime
    alert_at: AwareDatetime
    window_end: AwareDatetime
    logs: list[ErrorEvent] = Field(default_factory=list, max_length=100)
    samples: list[HttpSample] = Field(default_factory=list, max_length=100)
    releases: list[Release] | None = Field(default=None, max_length=30)

    @field_validator("window_start", "window_end", "alert_at")
    @classmethod
    def normalize_time(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def check_scope(self):
        if not self.window_start < self.alert_at <= self.window_end:
            raise ValueError("告警时间必须落在有效观察窗内")
        if self.window_end - self.window_start > timedelta(hours=2):
            raise ValueError("观察窗最多两小时")
        ids = set()
        for records in (self.logs, self.samples, self.releases or []):
            records.sort(key=lambda item: (item.at, item.record_id))
            for record in records:
                if record.record_id in ids:
                    raise ValueError("记录编号不能重复")
                if not self.window_start <= record.at <= self.window_end:
                    raise ValueError("证据时间超出观察窗")
                ids.add(record.record_id)
        if len({sample.at for sample in self.samples}) != len(self.samples):
            raise ValueError("同一时刻只能有一条服务指标采样")
        return self

    def canonical(self) -> str:
        return json.dumps(self.model_dump(mode="json"), sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"))


class SnapshotStore:
    def __init__(self, path: Path):
        self.path = path.resolve()

    def prepare(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS snapshots (
                owner TEXT NOT NULL, case_id TEXT NOT NULL, digest TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY (owner, case_id)
            )""")

    def insert(self, owner: str, snapshot: Snapshot) -> tuple[str, str]:
        payload = snapshot.canonical()
        digest = hashlib.sha256(payload.encode()).hexdigest()
        case_id = "obs-" + digest
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR IGNORE INTO snapshots VALUES (?, ?, ?, ?)",
                       (owner, case_id, digest, payload))
        return case_id, digest

    def get(self, owner: str, case_id: str) -> Snapshot | None:
        with closing(sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True)) as db:
            row = db.execute("SELECT digest, payload FROM snapshots WHERE owner=? AND case_id=?",
                             (owner, case_id)).fetchone()
        if row is None:
            return None
        digest, payload = row
        if hashlib.sha256(payload.encode()).hexdigest() != digest or case_id != "obs-" + digest:
            raise ValueError("证据快照校验失败")
        return Snapshot.model_validate_json(payload)

    def list(self, owner: str) -> dict:
        with closing(sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True)) as db:
            rows = db.execute("""SELECT case_id, json_extract(payload, '$.service'),
                json_extract(payload, '$.title') FROM snapshots WHERE owner=?
                ORDER BY rowid DESC""", (owner,)).fetchall()
        return {case_id: metadata(service, title) for case_id, service, title in rows}


def metadata(service: str, title: str) -> dict:
    return {"service": service, "label": title, "signal": "http_5xx", "source": "snapshot",
            "question": "核对日志、指标和发布记录，判断这条 5xx 告警应优先排查哪里。"}


def summarize(case_id: str, role: Role, snapshot: Snapshot) -> Evidence | None:
    """只从同服务、同窗口内的记录计算本轮的结构化证据。"""
    if role == "logs":
        events = [log for log in snapshot.logs if log.at >= snapshot.alert_at]
        if not events:
            return None
        first = events[0]
        pairs = {(log.code, log.version) for log in events}
        error = first.code if len(pairs) == 1 else "unclassified"
        text = f"告警后采集到 {len(events)} 条错误日志，类型 {error}，首条版本 {first.version}。"
        return make_evidence(case_id, role, first.at, text, {"error": error, "version": first.version},
                             [log.record_id for log in events])
    if role == "deployments":
        if snapshot.releases is None:
            return None
        if not snapshot.releases:
            return make_evidence(case_id, role, snapshot.window_end, "观察窗内未记录到发布。",
                                 {"change": "none"}, [])
        release = snapshot.releases[-1]
        return make_evidence(case_id, role, release.at, f"观察窗最近一次发布为 {release.version}。",
                             {"change": "deploy", "version": release.version}, [release.record_id])

    baseline = [sample for sample in snapshot.samples if sample.at < snapshot.alert_at]
    current = [sample for sample in snapshot.samples if sample.at >= snapshot.alert_at]
    counts = [sum(sample.requests for sample in phase) for phase in (baseline, current)]
    if min(counts) < 10:
        return None
    before = sum(sample.errors for sample in baseline) / counts[0]
    after = sum(sample.errors for sample in current) / counts[1]
    text = f"告警前 {counts[0]} 次请求，5xx {before:.1%}；告警后 {counts[1]} 次请求，5xx {after:.1%}。"
    return make_evidence(case_id, role, current[0].at, text,
                         {"metric": "http_5xx", "before": before, "after": after, "sampled": True},
                         [sample.record_id for sample in snapshot.samples])


def make_evidence(case_id: str, role: Role, at: datetime, text: str, facts: dict,
                  record_ids: list[str]) -> Evidence:
    instant = at.astimezone(UTC)
    return Evidence(
        case_id=case_id, role=role, source_id=f"{role.upper()}-{case_id[4:16]}",
        minute=instant.hour * 60 + instant.minute, observed_at=instant.isoformat(),
        text=text, facts=facts, record_ids=record_ids,
    )
