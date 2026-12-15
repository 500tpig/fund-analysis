"""Offline daily facts from a frozen production snapshot, validated by the Vue model."""

import hashlib
import json
import sqlite3
import subprocess
import sys
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from .fund_dossier import FundDossierStore
from .portfolio_advisor.cash_ledger import parse_verified_date
from .portfolio_advisor.decision import BUCKETS, classify, holding_rows
from .portfolio_advisor.decision_rules import RuleSettings
from .portfolio_advisor.readonly_main_db import _read_transaction, read_main_db_snapshot
from .portfolio_advisor.reconciliation import reconcile_funding
from .portfolio_advisor.service import PortfolioAnalysisService, _decorate_decision, _rule_version
from .today_profit import beijing_now, cny_decimal

VALIDATOR = Path(__file__).resolve().parents[2] / "frontend/scripts/validate-daily-report.mjs"


def _money(value, field):
    amount = cny_decimal(value)
    if amount is None:
        raise ValueError(f"{field} 金额缺失或无效")
    return amount


def _pct(amount, total):
    # 与 reportModel.ts 的 Math.round(amount / bookTotal * 10000) 同序，包括浮点临界值。
    scaled = Decimal.from_float(float(amount) / float(total) * 10000)
    return int(scaled.to_integral_value(rounding=ROUND_HALF_UP)) / 100


def _rules(active, decision, updated, now):
    raw = active["settings"]
    # RuleSettings 的默认值只适用于新建规则，不能补齐损坏的生效版本。
    for key in ("single_pct", "qdii_pct", "tech_qdii_pct", "cn_equity_pct", "hk_theme_pct"):
        if key not in raw["discipline"]:
            raise ValueError(f"生效规则缺少 discipline.{key}")
    if "targets" not in raw["strategy"]:
        raise ValueError("生效规则缺少 strategy.targets")
    settings = RuleSettings.model_validate(raw)
    calculated = datetime.fromisoformat(decision["as_of"])
    if calculated > now or calculated >= datetime.fromisoformat(decision["valid_until"]):
        raise ValueError("decision_reports.as_of 或 valid_until 与快照时点冲突")
    result = _decorate_decision(decision, active, now, updated)
    state = result["cooling_off_state"]
    status = "unknown"
    if not result["expired"] and state["coverage_ready"] is True:
        if type(state["active"]) is not bool:
            raise ValueError("cooling_off_state.active 无效")
        status = "active" if state["active"] else "inactive"
    return settings, {
        "version": f"v{active['id']}", "calculatedAt": result["as_of"], "validUntil": result["valid_until"],
        "coverageReady": state["coverage_ready"], "coolingStatus": status,
    }


def _contributions(change, amounts, total):
    """只转换共用展示结果的字段和时间格式，不再按市场选择收益。"""
    if not change["items"]:
        return []
    items = []
    for contribution in change["items"]:
        item = {
            "code": contribution["code"], "amount": contribution["amount"],
            "returnPct": contribution["return_pct"], "returnDate": contribution["return_date"],
            "status": contribution["status"],
        }
        if contribution["observed_at"]:
            item["observedAt"] = beijing_now(datetime.fromisoformat(contribution["observed_at"])).isoformat()
        if contribution["source"]:
            item["source"] = contribution["source"]
        items.append(item)
    covered = sum(amounts[item["code"]] for item in items)
    return [{
        "kind": change["mode"], "date": change["date"], "ratePct": change["rate_pct"],
        "coveredBookAmount": float(covered), "coveragePct": _pct(covered, total),
        "subtotal": change["profit"], "items": items,
        "scope": "每只基金只计一次，官方披露后逐只替换预估。" if change["mode"] == "today"
        else "仅汇总展示日已核对收益。",
    }]


def _quotes(rows, directions, quotes, now):
    links = defaultdict(set)
    for row in rows:
        code = row["code"]
        linkage = row["market_linkage"] or {}
        symbols = set(linkage.get("filter_symbols", []))
        symbols.update(item["symbol"] for item in linkage.get("components", []))
        # 宽基与利率只作方向参考，国开债须有业绩基准依据。
        direction = directions[code]
        if direction == "us_broad_equity":
            symbols.add("SPX")
        elif direction == "cn_equity":
            symbols.update(("CSI300", "CSI_ALL_SHARE"))
        elif direction == "cn_bond":
            symbols.add("CN10Y_YIELD")
            if "国开" in (row["benchmark_name"] or ""):
                symbols.add("CN10Y_CDB_YIELD")
        for symbol in symbols:
            links[symbol].add(code)

    result = []
    for quote in quotes:
        symbol = quote["symbol"]
        if not links[symbol] or quote["snapshot_status"] == "missing":
            continue
        market = "CN"
        if quote["instrument_type"] == "fx":
            market = "FX"
        elif symbol in {"SPX", "NDX"}:
            market = "US"
        elif symbol in {"HSI", "CSI_HKC_INTERNET"}:
            market = "HK"
        at = quote["quoted_at"]
        if at and len(at) == 10:
            at = None
        if (not quote["trade_date"] or date.fromisoformat(quote["trade_date"]) > now.date()
                or (at and datetime.fromisoformat(at) > now) or not isinstance(quote["source"], str)
                or not quote["source"].strip()):
            raise ValueError(f"{symbol} 行情日期或来源无效")
        bond = quote["instrument_type"] == "bond_yield"
        change = quote["change_value" if bond else "change_pct"]
        if change is None or quote["last_price"] is None:
            raise ValueError(f"{symbol} 缺少行情值或变动")
        result.append({"symbol": symbol, "name": quote["name"], "market": market,
                       "tradeDate": quote["trade_date"], "quotedAt": at, "source": quote["source"],
                       "value": quote["last_price"], "change": round(change * 100, 2) if bond else change,
                       "changeUnit": "bp" if bond else "%",
                       "codes": sorted(links[symbol])})
    return result


def _tasks(rows, holdings, marked, profile, today):
    tasks = {}
    missing = [h["code"] for h in holdings if h["basisDate"] is None]
    if missing:
        tasks["basis"] = f"核实金额基准、份额和净值日（{'、'.join(missing)}）。"
    splits = [r["code"] for r in rows if (r["nav_tracking"] or {}).get("reason") == "distribution_or_split"]
    if splits:
        tasks["distribution"] = f"核实分红或拆分记录及到账方式（{'、'.join(splits)}）。"
    if parse_verified_date(profile.get("cash_verified_at")) != today:
        tasks["cash"] = "现金核对日与报告日不符或缺失，请核对余额和流水。"
    plans = {p["fund_code"] for p in profile["recurring_plans"] if p["status"] == "active"
             and (not p.get("start_date") or p["start_date"] <= today.isoformat())
             and (not p.get("end_date") or p["end_date"] >= today.isoformat())}
    if mismatch := sorted(plans ^ marked):
        tasks["debits"] = f"定投计划与持仓标记不一致（{'、'.join(mismatch)}），请核对开关和实扣。"
    for gap in profile.get("reconciliation_gaps", []):
        tasks["journal-" + hashlib.sha256(gap.encode()).hexdigest()[:16]] = gap
    for event in profile["cash_events"]:
        if (event["category"] in {"pending_purchase", "pending_redemption"}
                and event["status"] in {"pending_confirmation", "pending_arrival"}):
            tasks["event-" + event["id"]] = f"核对申赎确认及资金到账情况（{event['label']}）。"
    for channel in profile["channel_conditions"]:
        code = channel["fund_code"]
        pending = _money(channel["in_transit_buy_amount"], f"{code}.in_transit_buy_amount")
        if pending > 0:
            tasks["pending-" + code] = (
                f"核对 {code} 在途申购 {pending:.2f} 元的确认情况。"
                "日报账面仓位未计入这笔款项，生产决策将其计入风险敞口。"
            )
    return [{"id": key, "text": text} for key, text in tasks.items()]


def _account(rows, directions, settings, rules, profile, marked, now, change):
    holdings, amounts = [], {}
    buckets = defaultdict(Decimal)
    for row in rows:
        code = row["code"]
        if code in amounts:
            raise ValueError(f"holdings 重复基金代码 {code}")
        direction = directions[code]
        if direction not in settings.strategy.targets:
            raise ValueError(f"{code} 方向 {direction} 缺少生效目标区间")
        amount = _money(row["amount"], f"{code}.amount")
        basis = row["amount_nav_date"] if row["amount_basis_status"] == "confirmed" else None
        if basis and date.fromisoformat(basis) > now.date():
            raise ValueError(f"{code}.basisDate 晚于快照")
        holdings.append({"code": code, "name": row["name"], "direction": direction, "amount": float(amount),
                         "basisDate": basis})
        amounts[code] = amount
        buckets[direction] += amount
    total = sum(amounts.values())
    if total <= 0:
        raise ValueError("缺少正金额基金持仓，无法计算仓位")
    d = settings.discipline
    caps = {"overseas_tech_active_qdii": float(d.tech_qdii_pct), "cn_equity": float(d.cn_equity_pct),
            "hk_equity": float(d.hk_theme_pct)}
    allocation = [{"key": key, "label": BUCKETS[key], "amount": float(buckets[key]),
                   "weightPct": _pct(buckets[key], total), "targetPct": list(map(float, target)),
                   "limitPct": caps.get(key)} for key, target in settings.strategy.targets.items()]
    return {
        "bookTotal": float(total), "basis": "快照基金账面金额合计，可能跨净值日，含基准待核金额。",
        "holdings": holdings, "contributions": _contributions(change, amounts, total),
        "allocation": allocation, "limits": {"singlePct": float(d.single_pct), "qdiiPct": float(d.qdii_pct)},
        "rules": rules, "tasks": _tasks(rows, holdings, marked, profile, now.date()),
    }


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n"


def generate(root, day):
    manifest = (root / "SNAPSHOT").read_text()
    info = dict(line.split("=", 1) for line in manifest.splitlines() if "=" in line)
    try:
        pulled = datetime.fromisoformat(info.get("pulled_at", ""))
    except ValueError as exc:
        raise ValueError("SNAPSHOT.pulled_at 缺失或格式无效") from exc
    if pulled.tzinfo is None or not info.get("source_release", "").strip():
        raise ValueError("SNAPSHOT 缺少 pulled_at 时区或 source_release")
    now = beijing_now(pulled)
    if day != now.date().isoformat():
        raise ValueError(f"reportDate {day} 与 SNAPSHOT pulled_at {pulled.isoformat()} 不匹配")
    main, portfolio, cache = (root / name for name in ("fund_analysis.db", "portfolio_analysis.db", "fund_dossiers.db"))
    for path in (main, portfolio, cache):
        if "databases" in info and path.stem not in info["databases"].split():
            raise ValueError(f"SNAPSHOT.databases 未列出本次快照的 {path.name}")
        if path.is_symlink() or not path.is_file() or path.parent == Path("data").resolve():
            raise ValueError(f"缺少独立快照文件或路径无效 {path}")
        # SQLite 即使 mode=ro 也可能为 WAL 库创建辅助文件，只接受独立快照。
        with path.open("rb") as db:
            if db.read(20)[18:20] == b"\x02\x02":
                raise ValueError(f"{path} 仍为 WAL 模式，需独立快照")
    with _read_transaction(portfolio) as conn:
        active = _rule_version(conn, "active")
        if not active or not active["effective_at"] or datetime.fromisoformat(active["effective_at"]) > now:
            raise ValueError("缺少已生效的 decision_rule_versions")
        profile = PortfolioAnalysisService._read_profile(conn, active)
        if not profile["exists"]:
            raise ValueError("缺少 funding_profile")
        saved = conn.execute("SELECT report_json FROM decision_reports WHERE rule_version_id = ? "
                             "AND julianday(as_of) <= julianday(?) ORDER BY julianday(as_of) DESC, id DESC LIMIT 1",
                             (active["id"], now.isoformat())).fetchone()
        if not saved:
            raise ValueError("缺少生效版本的 decision_reports 计算时间与有效期")
        settings, rules = _rules(active, json.loads(saved[0]), datetime.fromisoformat(profile["updated_at"]), now)
    snapshot = read_main_db_snapshot(main, now=now, operations_start_on=profile.get("operations_start_on"))
    rows = holding_rows(snapshot)
    profile = reconcile_funding(profile, snapshot["personal_operations"], now.date())
    with _read_transaction(main) as conn:
        marked = {r[0] for r in conn.execute("SELECT code FROM holdings WHERE dca_status = 1")}
    dossiers = FundDossierStore(main, dossier_db_path=cache, portfolio_db_path=portfolio).get_many(
        [r["code"] for r in rows])
    directions = {code: classify(code, snapshot["metadata_by_code"].get(code, {}), dossiers.get(code, {}))[0]
                  for code in (row["code"] for row in rows)}
    account = _account(rows, directions, settings, rules, profile, marked, now, snapshot["holdings_payload"]["summary"]["today"]["change"])
    quotes = _quotes(rows, directions, snapshot["holdings_payload"]["market_quotes"]["items"], now)
    if (root / "SNAPSHOT").read_text() != manifest:
        raise ValueError("读取过程中 SNAPSHOT 已变化，请重新生成")
    facts = {"version": "daily-facts.v1", "reportDate": day, "snapshotAt": now.isoformat(),
             "sourceRelease": info["source_release"], "account": account, "market": {"quotes": quotes}}
    facts["factsId"] = hashlib.sha256(_json(facts).encode()).hexdigest()
    return facts


def _fields(obj, keys, path):
    if not isinstance(obj, dict):
        raise ValueError(f"{path} 必须是对象")
    if diff := set(obj) ^ set(keys.split()):
        raise ValueError(f"{path} 缺少或不允许字段 {sorted(diff)}")


def merge(facts, research=None):
    tasks = list(facts["account"]["tasks"])
    events = []
    basis = "本次未进行联网市场研究"
    analysis = {"verdict": "本次未进行 AI 市场研究，仅展示账户与行情事实。", "changes": []}
    if research is not None:
        research = {"manualTasks": [], **research}
        _fields(research, "version reportDate snapshotAt factsId events eventBasis analysis manualTasks", "research.json")
        for key in ("version", "reportDate", "snapshotAt", "factsId"):
            expected = "daily-research.v1" if key == "version" else facts[key]
            if research[key] != expected:
                raise ValueError(f"research.json.{key} 不匹配，应为 {expected}")
        events, basis, analysis = research["events"], research["eventBasis"], research["analysis"]
        _fields(analysis, "verdict changes", "analysis")
        if not isinstance(analysis["verdict"], str) or len(analysis["verdict"]) > 100:
            raise ValueError("analysis.verdict 应为不超过 100 字的字符串")
        for key, items in (("events", events), ("analysis.changes", analysis["changes"]),
                           ("manualTasks", research["manualTasks"])):
            if not isinstance(items, list):
                raise ValueError(f"{key} 必须是数组")
        for i, event in enumerate(events):
            _fields(event, "date kind title codes source", f"events[{i}]")
            if not isinstance(event["source"], str):
                raise ValueError(f"events[{i}].source 需要完整新闻链接")
            url = urlsplit(event["source"])
            if url.scheme not in ("http", "https") or not url.hostname or any(c.isspace() for c in event["source"]):
                raise ValueError(f"events[{i}].source 需要完整新闻链接")
            try:
                date.fromisoformat(event["date"])
            except (ValueError, TypeError) as exc:
                raise ValueError(f"events[{i}].date 无效") from exc
        for i, change in enumerate(analysis["changes"]):
            _fields(change, "codes reason text", f"analysis.changes[{i}]")
            if not isinstance(change["text"], str) or len(change["text"]) > 120:
                raise ValueError(f"analysis.changes[{i}].text 应为不超过 120 字的字符串")
        seen = {t["id"]: t["text"] for t in tasks}
        for i, task in enumerate(research["manualTasks"]):
            _fields(task, "id text source", f"manualTasks[{i}]")
            if any(not isinstance(v, str) or not v.strip() for v in task.values()):
                raise ValueError(f"manualTasks[{i}] 必须填写 id、text 和 source")
            if task["id"] not in seen and task["text"] not in seen.values():
                tasks.append({"id": task["id"], "text": f"{task['text']}（人工补充，{task['source']}）"})
                seen[task["id"]] = task["text"]
    return {"version": "daily-report.v1", "reportDate": facts["reportDate"], "snapshotAt": facts["snapshotAt"],
            "account": {**facts["account"], "tasks": tasks},
            "market": {"quotes": facts["market"]["quotes"], "events": events, "eventBasis": basis},
            "analysis": analysis}


def _read(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"重复字段 {key}")
            result[key] = value
        return result

    try:
        value = json.loads(path.read_text(), object_pairs_hook=unique)
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{path} 必须是对象")
    return value


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        pending = Path(temp.name)
        try:
            temp.write(content.encode())
            temp.close()
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


def run(args):
    try:
        day = args.date or beijing_now().date().isoformat()
        root = args.snapshot_dir.resolve()
        output = (args.output_dir or Path("data/reports") / f"{day}-daily").resolve()
        if output.is_relative_to(root) or output.is_relative_to(Path("data/prod-snapshot").resolve()):
            raise ValueError("禁止向快照目录写入")
        facts = generate(root, day)
        research = None
        path = output / "facts.json"
        if args.action == "build":
            # 离线重算同时识别手改事实和盘后已刷新但尚未重新生成的快照。
            if _read(path) != facts:
                raise ValueError(f"{path} 与当前快照不一致，请重新生成 facts 并核对研究输入")
            if not args.facts_only:
                research = _read(output / "research.json")
            path = output / "report.json"
        report = merge(facts, research)
        content = _json(report)
        check = subprocess.run(["node", "--experimental-strip-types", str(VALIDATOR)],
                               input=content, text=True, capture_output=True)
        if check.returncode:
            raise ValueError(f"日报校验失败 {check.stderr.strip()}")
        _write(path, content if args.action == "build" else _json(facts))
        account = report["account"]
        coverage = "，".join(f"{b['date']} {b['kind']} {len(b['items'])}只 {b['coveragePct']:.2f}%"
                            for b in account["contributions"])
        print(f"{day} 快照 {facts['snapshotAt']} 持仓 {len(account['holdings'])}只 "
              f"收益覆盖 {coverage or '暂无'} 待核 {len(account['tasks'])}项 {path}")
        return 0
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, InvalidOperation) as exc:
        print(f"daily-report {args.action} 失败: {exc}", file=sys.stderr)
        return 2
