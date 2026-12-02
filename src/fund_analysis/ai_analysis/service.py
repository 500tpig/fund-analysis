"""Local model selection, durable reports and transactional attempt accounting."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Awaitable, Callable
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..simulation.rules import SHANGHAI
from ..simulation.service import SimulationError, SimulationService
from ..simulation.store import resolve_simulation_path, utc_now, utc_text
from .candidates import NewsFact
from .snapshot import LESSONS, TOPICS, build_snapshot, signature

INPUT_LIMIT = 4_000
OUTPUT_LIMIT = 800
MAX_ATTEMPT_CENTS = 100
MONTHLY_CENTS = 10_000
DAILY_ATTEMPTS = 10
MODEL = "local-stub-v1"
CONFIG = "simulation-analysis-v1"
SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    parent_id TEXT REFERENCES requests(id),
    code TEXT,
    topic TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    snapshot TEXT,
    signature TEXT,
    result TEXT,
    model TEXT NOT NULL,
    config TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS reports_by_account ON requests(account_id, parent_id, started_at);
CREATE INDEX IF NOT EXISTS followups_by_report ON requests(parent_id, started_at);
CREATE TABLE IF NOT EXISTS attempts (
    request_id TEXT NOT NULL REFERENCES requests(id),
    attempt INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    day TEXT NOT NULL,
    month TEXT NOT NULL,
    status TEXT NOT NULL,
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER,
    rate_version TEXT NOT NULL,
    reserved_cents INTEGER NOT NULL,
    settled_cents INTEGER,
    PRIMARY KEY (request_id, attempt)
);
CREATE INDEX IF NOT EXISTS attempts_by_day ON attempts(day);
"""


def encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True)
class ModelReply:
    body: str
    output_tokens: int | None
    cost_cents: int | None


class NotAccepted(Exception):
    """The local adapter positively confirmed that the attempt was not accepted."""


async def local_model(payload: dict) -> ModelReply:
    relations = payload["relations"]
    explanations = [{"relation_id": key, "evidence_ids": row["evidence_ids"]}
                    for key, row in relations.items() if not row["gap_ids"]][:2]
    hypotheses = [{"relation_id": key, "evidence_ids": row["evidence_ids"], "gap_ids": row["gap_ids"]}
                  for key, row in relations.items() if row["gap_ids"]][:1]
    topic = payload["topic"]
    facts = payload["facts"]
    if topic is None:
        featured = {"assets", "priced_subtotal", "market_value", "simulation_nav",
                    "pending_confirmation", "pending_payment"}
        fact_ids = [key for key, row in facts.items() if row["metric"] in featured]
    else:
        fact_ids = list(facts)
    result = encode({
        "fact_ids": fact_ids[:4],
        "explanations": explanations,
        "hypotheses": hypotheses,
        "gap_ids": list(payload["gaps"])[:4],
        "learning": {"concept_id": topic, "example_id": topic} if topic else None,
    })
    return ModelReply(result, len(result.encode()), 12)


def model_input(snapshot: dict, topic: str | None) -> dict:
    # Rebuild the model context; references, URLs, ledger details and names never come from HTTP input.
    facts = {
        key: {field: row[field] for field in ("metric", "fund_code", "unit", "date", "coverage", "evidence_ids")}
        | {"value": row["value"] if row["unit"] else None}
        for key, row in snapshot["facts"].items()
        if topic is None
        or topic == "pending" and row["unit"] in {"笔", "时间"}
        or topic == "coverage" and row["coverage"] is not None
        or topic == "drawdown" and row["metric"] == "drawdown"
    }
    relations = {key: {k: row[k] for k in ("topic", "evidence_ids", "gap_ids")}
                 for key, row in snapshot["relations"].items() if topic is None or row["topic"] == topic}
    gaps = {key: row["reason"] for key, row in snapshot["gaps"].items()}
    payload = {"version": CONFIG, "as_of": snapshot["as_of"], "timezone": "Asia/Shanghai",
               "kind": "follow_up" if topic else "analysis", "topic": topic, "fund_codes": snapshot["fund_codes"], "facts": facts, "relations": relations, "gaps": gaps}
    # The model may select any offered ID; the complete facts and gaps stay in the report.
    for group in (facts, gaps):
        required = {g for r in relations.values() for g in r["gap_ids"]} if group is gaps else set()
        for key in reversed(list(group)):
            if len(encode(payload).encode()) <= INPUT_LIMIT:
                return payload
            if key not in required:
                del group[key]
    return payload


def unique_keys(pairs: list[tuple[str, object]]) -> dict:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate key")
    return value


def validate_reply(body: str, payload: dict) -> dict:
    def ids(value: object, allowed) -> bool:
        return isinstance(value, list) and all(
            isinstance(entry, str) and entry in allowed for entry in value
        ) and len(set(value)) == len(value)

    if len(body.encode()) > OUTPUT_LIMIT:
        raise ValueError("oversized reply")
    result = json.loads(body, object_pairs_hook=unique_keys)
    if not isinstance(result, dict) or set(result) != {
        "fact_ids", "explanations", "hypotheses", "learning", "gap_ids"
    }:
        raise ValueError("invalid shape")
    if not ids(result["fact_ids"], payload["facts"]) or not ids(result["gap_ids"], payload["gaps"]):
        raise ValueError("invalid fact or gap reference")
    for field in ("explanations", "hypotheses"):
        entries = result[field]
        hypothesis = field == "hypotheses"
        keys = {"relation_id", "evidence_ids", "gap_ids"} if hypothesis else {"relation_id", "evidence_ids"}
        if not isinstance(entries, list):
            raise ValueError("invalid relation list")
        seen = set()
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) != keys or not isinstance(entry["relation_id"], str):
                raise ValueError("invalid relation shape")
            relation_id = entry["relation_id"]
            row = payload["relations"].get(relation_id)
            if (row is None or relation_id in seen or bool(row["gap_ids"]) != hypothesis
                    or not ids(entry["evidence_ids"], row["evidence_ids"])
                    or set(entry["evidence_ids"]) != set(row["evidence_ids"])):
                raise ValueError("invalid relation evidence")
            if hypothesis and (not ids(entry["gap_ids"], row["gap_ids"])
                               or set(entry["gap_ids"]) != set(row["gap_ids"])):
                raise ValueError("invalid hypothesis gap")
            seen.add(relation_id)
    lesson = result["learning"]
    if lesson is not None:
        if (not isinstance(lesson, dict) or set(lesson) not in ({"concept_id"}, {"concept_id", "example_id"})
                or not isinstance(lesson["concept_id"], str) or lesson["concept_id"] not in LESSONS
                or (payload["topic"] is not None and lesson["concept_id"] != payload["topic"])
                or ("example_id" in lesson and lesson["example_id"] != lesson["concept_id"])):
            raise ValueError("invalid lesson")
    return result


class AnalysisService:
    def __init__(
        self, simulation: SimulationService, quotes_db: Path, records_db: Path, *,
        model: Callable[[dict], Awaitable[ModelReply]] = local_model,
        clock: Callable[[], datetime] = utc_now, timeout: float = 30,
        rate_known: bool = True, news: tuple[NewsFact, ...] | None = None,
    ):
        if simulation.store.environment != "fixture":
            raise ValueError("阶段 8 本地分析需要 fixture 模拟库")
        self.simulation = simulation
        self.quotes_db = quotes_db.resolve(strict=True)
        resolve_simulation_path(simulation.store.path, self.quotes_db)
        self.records_db = resolve_simulation_path(records_db, self.quotes_db)
        resolve_simulation_path(self.records_db, simulation.store.path)
        self.model, self.clock, self.timeout, self.rate_known = model, clock, timeout, rate_known
        self.news = news
        with closing(self.connect()) as conn:
            conn.executescript(SCHEMA)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.records_db, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def write(self):
        with closing(self.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    def reports(self, account_id: str) -> list[dict]:
        with closing(self.connect()) as conn:
            rows = conn.execute(
                """SELECT id, code, started_at, status FROM requests
                WHERE account_id = ? AND parent_id IS NULL AND snapshot IS NOT NULL
                ORDER BY started_at DESC, rowid DESC LIMIT 20""", (account_id,),
            )
            return [dict(row) for row in rows]

    def report(self, account_id: str, report_id: str, followup_id: str | None = None) -> dict:
        with closing(self.connect()) as conn:
            row = self._record(conn, account_id, report_id)
            if row["parent_id"] is not None:
                raise SimulationError("report_not_found", "未找到分析报告", status=404)
            followups = conn.execute(
                """SELECT * FROM requests WHERE parent_id = ?
                ORDER BY started_at DESC, rowid DESC""", (report_id,),
            ).fetchall()
        if followup_id is not None:
            followups = followups[next(i for i, item in enumerate(followups) if item["id"] == followup_id):]
        snapshot = json.loads(row["snapshot"])
        now = self.clock()
        expired = self._expired(account_id, snapshot, row["signature"], now)
        return {
            "id": report_id, **snapshot, "expired": expired, "server_time": utc_text(now),
            "model": row["model"], "configuration": row["config"],
            "analysis": self._result(row, snapshot),
            "follow_up": self._result(followups[0], snapshot) if followups else None,
            "previous_answer": next((self._result(item, snapshot) for item in followups[1:]
                                     if item["status"] == "ok"), None) if followups
                              and followups[0]["status"] != "ok" else None,
            "topics": TOPICS,
        }

    def _expired(self, account_id: str, snapshot: dict, expected: str, now: datetime) -> bool:
        if utc_text(now) >= snapshot["valid_until"]:
            return True
        try:
            current = build_snapshot(self.simulation, self.quotes_db, account_id,
                                     snapshot["scope"]["code"], now,
                                     news=self.news if "candidate_plan" in snapshot else None)
        except (SimulationError, sqlite3.Error, OSError):
            return True
        return signature(current) != expected

    @staticmethod
    def _record(conn: sqlite3.Connection, account_id: str, request_id: str):
        row = conn.execute("SELECT * FROM requests WHERE id = ? AND account_id = ?",
                           (request_id, account_id)).fetchone()
        if row is None:
            raise SimulationError("report_not_found", "未找到分析报告", status=404)
        return row

    def _result(self, row: sqlite3.Row, snapshot: dict) -> dict:
        status = row["status"]
        if status == "pending" and (self.clock() - datetime.fromisoformat(row["started_at"])).total_seconds() > 65:
            status = "interrupted"
        selection = json.loads(row["result"]) if row["result"] else None
        rendered = None
        if selection:
            lesson = selection["learning"]
            rendered = {
                "fact_ids": selection["fact_ids"], "gap_ids": selection["gap_ids"],
                **{field: [{**snapshot["relations"][item["relation_id"]],
                            "evidence_ids": item["evidence_ids"]} for item in selection[field]]
                   for field in ("explanations", "hypotheses")},
                "learning": None if lesson is None else {
                    "title": LESSONS[lesson["concept_id"]][0], "text": LESSONS[lesson["concept_id"]][1],
                    "example": LESSONS[lesson["concept_id"]][2] if "example_id" in lesson else None,
                },
            }
        return {"status": status, "topic": row["topic"], "generated_at": row["finished_at"],
                "selection": rendered}

    def submit(self, account_id: str, request_id: str, *, code: str | None = None,
               parent_id: str | None = None, topic: str | None = None) -> dict:
        now = self.clock()
        report_id = parent_id or request_id
        with self.write() as conn:
            existing = conn.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
            if existing is not None:
                if tuple(existing[k] for k in ("account_id", "parent_id", "code", "topic")) != (
                    account_id, parent_id, code, topic
                ):
                    raise SimulationError("request_conflict", "请求 ID 已用于其他分析操作", status=409)
            else:
                if parent_id is None:
                    snapshot = build_snapshot(self.simulation, self.quotes_db, account_id, code, now, news=self.news)
                    fingerprint = signature(snapshot)
                else:
                    root = self._record(conn, account_id, parent_id)
                    if root["parent_id"] is not None:
                        raise SimulationError("report_not_found", "未找到分析报告", status=404)
                    snapshot = json.loads(root["snapshot"])
                    fingerprint = root["signature"]
                conn.execute(
                    """INSERT INTO requests(id, account_id, parent_id, code, topic, started_at, status,
                    snapshot, signature, model, config) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)""",
                    (request_id, account_id, parent_id, code, topic, utc_text(now),
                     encode(snapshot) if parent_id is None else None, fingerprint, MODEL, CONFIG),
                )
        if existing is None:
            if parent_id and self._expired(account_id, snapshot, fingerprint, self.clock()):
                self._finish(request_id, "expired")
            else:
                self._run(request_id, model_input(snapshot, topic))
        return self.report(account_id, report_id, request_id if parent_id is not None else None)

    @staticmethod
    def _budget(conn: sqlite3.Connection, now: datetime) -> dict[str, int]:
        day = now.astimezone(SHANGHAI).date().isoformat()
        count = conn.execute("SELECT COUNT(*) FROM attempts WHERE day = ?", (day,)).fetchone()[0]
        usage = conn.execute(
            """SELECT COALESCE(SUM(settled_cents), 0),
                COALESCE(SUM(CASE WHEN settled_cents IS NULL THEN reserved_cents ELSE 0 END), 0)
                FROM attempts WHERE month = ? OR settled_cents IS NULL""", (day[:7],),
        ).fetchone()
        return {"attempts_today": count, "daily_limit": DAILY_ATTEMPTS, "settled_cents": usage[0],
                "reserved_cents": usage[1], "monthly_limit_cents": MONTHLY_CENTS}

    def budget(self) -> dict[str, int]:
        with closing(self.connect()) as conn:
            conn.execute("BEGIN")
            return self._budget(conn, self.clock())

    def _reserve(self, request_id: str, attempt: int, input_tokens: int) -> str | None:
        now = self.clock()
        day = now.astimezone(SHANGHAI).date().isoformat()
        with self.write() as conn:
            if not self.rate_known:
                return "rate_unknown"
            if input_tokens > INPUT_LIMIT:
                return "input_limit"
            budget = self._budget(conn, now)
            if budget["attempts_today"] >= DAILY_ATTEMPTS:
                return "daily_limit"
            if budget["settled_cents"] + budget["reserved_cents"] + MAX_ATTEMPT_CENTS > MONTHLY_CENTS:
                return "budget_exhausted"
            conn.execute(
                """INSERT INTO attempts(request_id, attempt, started_at, day, month, status,
                input_tokens, rate_version, reserved_cents) VALUES (?, ?, ?, ?, ?, 'reserved', ?, ?, ?)""",
                (request_id, attempt, utc_text(now), day, day[:7], input_tokens, "fixture-v1", MAX_ATTEMPT_CENTS),
            )
        return None

    async def _invoke(self, payload: dict) -> ModelReply:
        return await asyncio.wait_for(self.model(payload), timeout=self.timeout)

    def _run(self, request_id: str, payload: dict, *,
             validate: Callable[[str, dict], dict] = validate_reply,
             reserve: Callable[[int, int], str | None] | None = None):
        input_tokens = len(encode(payload).encode())
        for attempt in (1, 2):
            denied = (reserve(attempt, input_tokens) if reserve is not None
                      else self._reserve(request_id, attempt, input_tokens))
            if denied:
                self._finish(request_id, denied)
                return
            try:
                reply = asyncio.run(self._invoke(payload))
            except NotAccepted:
                self._finish(request_id, "not_accepted", attempt, cost=0, final=attempt == 2)
                continue
            except TimeoutError:
                self._finish(request_id, "timeout", attempt)
                return
            except Exception:
                self._finish(request_id, "model_failed", attempt)
                return
            if not isinstance(reply, ModelReply):
                self._finish(request_id, "invalid_output", attempt)
                return
            output = reply.output_tokens if type(reply.output_tokens) is int and reply.output_tokens >= 0 else None
            cost = reply.cost_cents
            if output is None or type(cost) is not int or not 0 <= cost <= MAX_ATTEMPT_CENTS:
                self._finish(request_id, "cost_unknown", attempt, output=output)
                return
            try:
                if output > OUTPUT_LIMIT:
                    raise ValueError("output limit")
                result = validate(reply.body, payload)
            except (ValueError, TypeError, AttributeError, RecursionError):
                self._finish(request_id, "invalid_output", attempt, output=output, cost=cost)
                return
            self._finish(request_id, "ok", attempt, output=output, cost=cost, result=result)
            return

    def _finish(self, request_id: str, status: str, attempt: int | None = None, *,
                output: int | None = None, cost: int | None = None, final: bool = True,
                result: dict | None = None):
        finished = utc_text(self.clock())
        with self.write() as conn:
            if attempt is not None:
                conn.execute(
                    """UPDATE attempts SET finished_at = ?, status = ?, output_tokens = ?, settled_cents = ?
                    WHERE request_id = ? AND attempt = ?""", (finished, status, output, cost, request_id, attempt),
                )
            if final:
                conn.execute("UPDATE requests SET finished_at = ?, status = ?, result = ? WHERE id = ?",
                             (finished, status, encode(result) if result is not None else None, request_id))
