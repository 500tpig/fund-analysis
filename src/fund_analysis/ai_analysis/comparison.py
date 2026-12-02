"""Local, fixture-only forward comparison. Model replies are proposals, never orders."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from urllib.parse import urlsplit

from ..market_linkage import build_row_market_linkage
from ..simulation.decimals import MONEY_PLACES, parse_decimal, places_of
from ..simulation.nav_sources import NavObservation
from ..simulation.rules import SHANGHAI, local_datetime
from ..simulation.service import Decision, SimulationService, request_hash
from ..simulation.store import resolve_simulation_path, utc_text
from .candidates import build_candidate_plan
from .service import MODEL, OUTPUT_LIMIT, AnalysisService, encode, unique_keys
from .snapshot import quote_is_available

FUND = "016665"
CONFIG = "strategy-comparison-v1"
START = time(14)
END = time(14, 10)
INVALIDATION = ("rule_changed", "nav_invalid", "evidence_expired")
SCHEMA = """
CREATE TABLE IF NOT EXISTS comparison_cycles (
    request_id TEXT PRIMARY KEY REFERENCES requests(id),
    day TEXT NOT NULL,
    snapshot TEXT,
    disposition TEXT,
    order_id TEXT
);
"""


def validate_proposal(body: str, payload: dict) -> dict:
    if len(body.encode()) > OUTPUT_LIMIT:
        raise ValueError("oversized proposal")
    proposal = json.loads(body, object_pairs_hook=unique_keys)
    fields = {"action", "reason", "counter_reason", "evidence_ids", "counter_evidence_ids", "invalid_if"}
    if not isinstance(proposal, dict) or not fields <= proposal.keys() <= fields | {
        "fund_code", "amount_cny", "shares",
    }:
        raise ValueError("invalid proposal shape")
    action = proposal["action"]
    code = proposal.get("fund_code")
    if action not in ("buy", "sell", "hold", "observe") or (
        code != FUND and not (action == "observe" and "fund_code" not in proposal)
    ):
        raise ValueError("invalid action or fund")
    quantity_fields = proposal.keys() & {"amount_cny", "shares"}
    quantity = {"buy": "amount_cny", "sell": "shares"}.get(action)
    if quantity_fields != ({quantity} if quantity else set()):
        raise ValueError("invalid quantity fields")
    if quantity:
        precision = MONEY_PLACES if action == "buy" else payload["rule"]["share_places"]
        amount = parse_decimal(proposal[quantity], quantity, max_places=precision, allow_zero=False)
        # Bound representable ledger inputs before Decimal operations in the shared engine.
        if amount.adjusted() >= 14:
            raise ValueError("quantity too large")
    for field in ("reason", "counter_reason"):
        value = proposal[field]
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= 240 or not value.isprintable():
            raise ValueError("invalid rationale")
    for field, allowed in (
        ("evidence_ids", payload["evidence"]),
        ("counter_evidence_ids", payload["evidence"]),
        ("invalid_if", INVALIDATION),
    ):
        values = proposal[field]
        if not isinstance(values, list) or not all(isinstance(v, str) and v in allowed for v in values):
            raise ValueError("unknown evidence or condition")
        if len(set(values)) != len(values):
            raise ValueError("duplicate evidence or condition")
    if quantity and ("nav" not in proposal["evidence_ids"] or not proposal["invalid_if"]
                     or any(key not in payload["support"] for key in proposal["evidence_ids"])):
        raise ValueError("trade requires valid fund evidence and conditions")
    return proposal


class Comparison:
    def __init__(self, fixed: SimulationService, analysis: AnalysisService):
        self.fixed, self.analysis, self.ai = fixed, analysis, analysis.simulation
        self.clock = analysis.clock
        if fixed.store.environment != "fixture":
            raise ValueError("策略对照需要两个隔离模拟库")
        for path in (self.ai.store.path, analysis.quotes_db, analysis.records_db):
            resolve_simulation_path(fixed.store.path, path)
        self.fixed_id, self.ai_id = fixed.active_account_id(), self.ai.active_account_id()
        if not self.fixed_id or not self.ai_id:
            raise ValueError("策略对照需要一对模拟账户")
        fixed_view = fixed.account_view(self.fixed_id)
        ai_view = self.ai.account_view(self.ai_id)
        self.started_at = fixed_view["created_at"]
        if self.started_at != ai_view["created_at"] or fixed_view["initial_cash"] != ai_view["initial_cash"]:
            raise ValueError("对照账户起点必须一致")
        self.id = request_hash({"fixed": self.fixed_id, "ai": self.ai_id})[:20]
        with closing(analysis.connect()) as conn:
            conn.executescript(SCHEMA)

    def _key(self, day: date) -> str:
        return f"stage10-{self.id}-{day}"

    @staticmethod
    def _basis(service: SimulationService, conn: sqlite3.Connection, when: datetime) -> tuple[dict | None, str | None]:
        rule, rule_id, reason = service._rule_for(conn, FUND, when.astimezone(SHANGHAI).date())
        if not rule:
            return None, reason or "rule_incomplete"
        row = conn.execute("SELECT imported_at, record_json FROM rule_versions WHERE id = ?", (rule_id,)).fetchone()
        if row["imported_at"] > utc_text(when):
            return None, "rule_incomplete"
        issues, _, nav_day, _ = service._code_issues(conn, FUND, when)
        if issues:
            return None, issues[0]["reason"]
        rows = conn.execute(
            """SELECT id, value, source, source_url, published_at, available_at, hash
            FROM snapshots WHERE kind = 'nav' AND code = ? AND nav_date = ? AND available_at <= ?
            ORDER BY source, available_at, hash""", (FUND, nav_day, utc_text(when)),
        ).fetchall()
        return {
            "rule_id": rule_id, "rule": json.loads(row["record_json"])["body"],
            "nav": {"date": nav_day, "value": rows[0]["value"],
                    "sources": [dict(row) for row in rows]},
        }, None

    @staticmethod
    def _same_basis(left: dict | None, right: dict | None) -> bool:
        if left is None or right is None:
            return False

        def common(basis):
            return (basis["rule_id"], basis["rule"], basis["nav"]["date"], basis["nav"]["value"],
                    [{k: v for k, v in row.items() if k != "id"} for row in basis["nav"]["sources"]])

        return common(left) == common(right)

    def _public_facts(self, cutoff: datetime, basis: dict) -> tuple[dict, list[str], dict, datetime]:
        rule = basis["rule"]
        expires = [local_datetime(cutoff.astimezone(SHANGHAI).date(), min(END, time.fromisoformat(rule["cutoff"])))]
        evidence = {
            "rule": {"source": "隔离渠道规则", "value": basis["rule_id"]},
            "nav": {"source": "官方净值样例", "date": basis["nav"]["date"], "value": basis["nav"]["value"]},
        }
        support = ["rule", "nav"]
        links = build_row_market_linkage({"code": FUND}, {}) or {}
        symbols = sorted({q["symbol"] for q in links.get("components", [])} | set(links.get("filter_symbols", [])))
        with closing(sqlite3.connect(f"{self.analysis.quotes_db.as_uri()}?mode=ro", uri=True)) as quotes:
            quotes.row_factory = sqlite3.Row
            for symbol in symbols:
                row = quotes.execute("SELECT * FROM market_quote_snapshots WHERE symbol = ?", (symbol,)).fetchone()
                if row is not None and quote_is_available(dict(row), cutoff):
                    evidence[f"market-{symbol}"] = {
                        "symbol": symbol, "change_pct": row["change_pct"], "quoted_at": row["quoted_at"],
                        "trade_date": row["trade_date"], "observed_at": row["fetched_at"],
                    }

        news_details: dict[str, dict] = {}

        def source(label, ref, obtained_at, status, *, url, **details):
            key = f"news-{len(news_details) + 1}"
            parts = urlsplit(url)
            safe_url = url if parts.scheme in {"http", "https"} and parts.hostname and not parts.username else None
            news_details[key] = {"source": label, "fact": ref, "obtained_at": obtained_at,
                                 "status": status, "url": safe_url, **details}
            if status in ("news_related", "news_background", "news_historical"):
                # Curated factual extracts enter the model; raw articles and links stay local.
                evidence[key] = {"source": label, "fact": ref, "status": status, "obtained_at": obtained_at}
            return key

        build_candidate_plan(self.analysis.news or (), [FUND], {}, cutoff, source, expires)
        return evidence, support, news_details, min(expires)

    def _common_basis(self, cutoff: datetime, now: datetime) -> tuple[dict | None, str | None]:
        with self.fixed.store.read(readonly=True) as fixed, self.ai.store.read(readonly=True) as ai:
            basis, reason = self._basis(self.fixed, fixed, cutoff)
            ai_basis, ai_reason = self._basis(self.ai, ai, cutoff)
            if not basis or not ai_basis:
                return None, reason or ai_reason
            fixed_live, _ = self._basis(self.fixed, fixed, now)
            ai_live, _ = self._basis(self.ai, ai, now)
        if not all(self._same_basis(basis, item) for item in (ai_basis, fixed_live, ai_live)):
            return None, "evidence_changed"
        return basis, None

    def _prepare(self, basis: dict, cutoff: datetime) -> tuple[dict | None, str | None]:
        with self.ai.store.read(readonly=True) as ai:
            account = self.ai._account(ai, self.ai_id)
            side = "sell" if account["status"] == "risk_paused" else "buy"
            gate = self.ai._gates(ai, account, Decision(side, FUND, None, None), cutoff)
            rejection = "account_paused" if account["status"] == "paused" else gate.reason_code
            position = self.ai._holdings(ai, self.ai_id).get(FUND)
            free = position["shares"] - position["frozen"] if position else Decimal(0)
            view = self.ai._account_view(ai, self.ai_id, cutoff)
            if view["quality"] != "complete":
                return None, view["missing"][0]["reason"]
        rule = basis["rule"]
        evidence, support, news, expires = self._public_facts(cutoff, basis)
        total = Decimal(view["balances"]["total"])
        model_input = {
            "kind": "simulation_proposal", "version": CONFIG, "as_of": utc_text(cutoff),
            "fund_code": FUND, "cash_cny": view["balances"]["available"], "sellable_shares": str(free),
            "weight": str((Decimal(view["balances"]["holdings_value"]) / total).quantize(Decimal("0.000001")))
            if total > 0 else None,
            "risk_status": view["status"], "drawdown": view["drawdown"],
            "rule": {key: rule[key] for key in ("min_buy", "min_add", "max_daily_buy",
                                               "min_sell_shares", "subscription_fee_rate", "redemption_fee_tiers")}
            | {"share_places": places_of(Decimal(rule["share_quantum"]))},
            "evidence": evidence, "support": support, "invalid_if": INVALIDATION,
        }
        snapshot = {"model_input": model_input, "basis": basis, "news": news,
                    "valid_until": utc_text(expires), "account_version": view["version"]}
        return snapshot, rejection

    def _claim(self, day: date, status: str, snapshot: dict | None = None) -> bool:
        key = self._key(day)
        with self.analysis.write() as conn:
            row = conn.execute(
                """INSERT OR IGNORE INTO requests(id, account_id, code, topic, started_at, status, signature,
                model, config) VALUES (?, ?, ?, 'simulation', ?, ?, ?, ?, ?)""",
                (key, self.ai_id, FUND, utc_text(self.clock()), status,
                 request_hash(snapshot) if snapshot else None, MODEL, CONFIG),
            )
            if row.rowcount != 1:
                return False
            conn.execute("INSERT INTO comparison_cycles(request_id, day, snapshot) VALUES (?, ?, ?)",
                         (key, day.isoformat(), encode(snapshot) if snapshot else None))
        return True

    def _cycle(self, day: date) -> dict | None:
        with closing(self.analysis.connect()) as conn:
            row = conn.execute(
                """SELECT c.*, r.status, r.started_at, r.finished_at, r.result, r.signature, r.model, r.config
                FROM comparison_cycles c JOIN requests r ON r.id = c.request_id WHERE request_id = ?""",
                (self._key(day),),
            ).fetchone()
        return dict(row) if row else None

    def _still_valid(self, conn: sqlite3.Connection, snapshot: dict, now: datetime) -> str | None:
        account = self.ai._account(conn, self.ai_id)
        if account["status"] in ("paused", "archived") or account["version"] != snapshot["account_version"]:
            return "account_paused"
        if utc_text(now) >= snapshot["valid_until"]:
            return "expired"
        basis, issue = self._basis(self.ai, conn, now)
        if not self._same_basis(basis, snapshot["basis"]):
            return issue or "evidence_changed"
        return None

    def _resume_cycle(self, day: date, row: dict | None) -> None:
        if row is None or row["status"] != "ok" or row["disposition"]:
            return
        key = self._key(day)
        proposal = json.loads(row["result"])
        action = proposal["action"]
        order_id = None
        snapshot = json.loads(row["snapshot"])
        with self.ai._write(self.clock()) as conn:
            now = self.clock()
            order = conn.execute("SELECT * FROM orders WHERE account_id = ? AND idempotency_key = ?",
                                 (self.ai_id, key)).fetchone()
            disposition = self._still_valid(conn, snapshot, now) if order is None else None
            if order is None and disposition is None:
                if action in ("hold", "observe"):
                    disposition = action
                else:
                    order, _ = self.ai._accept_order(
                        conn, self.ai_id, key, request_hash(proposal), side=action, code=FUND,
                        amount=Decimal(proposal["amount_cny"]) if action == "buy" else None,
                        shares=Decimal(proposal["shares"]) if action == "sell" else None, now=now,
                    )
            if order is not None:
                order_id = order["id"]
                disposition = order["reason_code"] if order["status"] == "rejected" else "accepted"
        with self.analysis.write() as conn:
            conn.execute(
                """UPDATE comparison_cycles SET disposition = ?, order_id = ?
                WHERE request_id = ? AND disposition IS NULL""", (disposition, order_id, key),
            )

    def tick(self, observations: Sequence[NavObservation] = ()) -> None:
        """Advance the pair with one clock and one batch of previously acquired observations."""
        now = self.clock()
        day = now.astimezone(SHANGHAI).date()
        cutoff = local_datetime(day, START)
        start = datetime.fromisoformat(self.started_at).astimezone(SHANGHAI).date()
        if day < start:
            return
        for service in (self.fixed, self.ai):
            with service._write(now) as conn:
                for obs in observations:
                    if (obs.code == FUND and obs.observed_at <= now and obs.nav_date <= day
                            and (obs.published_at is None or obs.published_at <= obs.observed_at)):
                        service._record_nav(conn, obs)
            service.scheduled_tick(now=now, cycles=False)
        # Backfill records only for expired opportunities. Never backdate an application.
        with closing(self.analysis.connect()) as conn:
            past = conn.execute(
                """SELECT c.day, c.disposition, r.status FROM comparison_cycles c
                JOIN requests r ON r.id = c.request_id WHERE r.account_id = ? AND c.day < ?""",
                (self.ai_id, day.isoformat()),
            ).fetchall()
        recorded = {date.fromisoformat(row["day"]) for row in past}
        for offset in range((day - start).days):
            previous = start + timedelta(days=offset)
            if previous not in recorded:
                self._claim(previous, "missed")
        for item in past:
            if item["status"] == "ok" and item["disposition"] is None:
                previous = date.fromisoformat(item["day"])
                self._resume_cycle(previous, self._cycle(previous))
        if now < cutoff:
            return
        if now >= local_datetime(day, END):
            self.fixed.run_cycle(self.fixed_id, now=now)
            self._claim(day, "missed")
            self._resume_cycle(day, self._cycle(day))
            return
        basis, reason = self._common_basis(cutoff, now)
        if day.isoweekday() == 3 and basis is not None:
            self.fixed.run_cycle(self.fixed_id, now=now)
        row = self._cycle(day)
        if row is not None:
            self._resume_cycle(day, row)
            return
        snapshot = None
        if basis is not None:
            snapshot, reason = self._prepare(basis, cutoff)
        if not self._claim(day, reason or "pending", snapshot) or reason or not snapshot:
            return

        def reserve(attempt: int, tokens: int) -> str | None:
            with self.ai.store.write() as conn:
                denied = self._still_valid(conn, snapshot, self.clock())
                return denied or self.analysis._reserve(self._key(day), attempt, tokens)

        self.analysis._run(self._key(day), snapshot["model_input"], validate=validate_proposal, reserve=reserve)
        self._resume_cycle(day, self._cycle(day))

    def control(self, side: str, action: str, key: str, version: object) -> dict:
        service, account_id = (self.fixed, self.fixed_id) if side == "fixed" else (self.ai, self.ai_id)
        now = self.clock()
        result = (service.pause(account_id, key, version, now=now, all_orders=side == "ai")
                  if action == "pause" else service.resume(account_id, key, version, now=now))
        local = now.astimezone(SHANGHAI)
        if side == "ai" and action == "pause" and START <= local.time() < END:
            self._claim(local.date(), "account_paused")
        return result

