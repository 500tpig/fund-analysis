from __future__ import annotations

import ipaddress
import logging
import sqlite3
import threading
from datetime import date, datetime
from math import isfinite
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit

from fastapi import APIRouter, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from ..ai_analysis.api import PREFIX as ANALYSIS_API_PREFIX, router as analysis_router
from ..ai_analysis.comparison import Comparison
from ..ai_analysis.comparison_api import PREFIX as COMPARISON_API_PREFIX, router as comparison_router
from ..ai_analysis.service import AnalysisService
from ..portfolio_advisor import (
    PREFIX as PORTFOLIO_ANALYSIS_PREFIX,
    PortfolioAnalysisService,
    resolve_portfolio_db_path,
    router as portfolio_analysis_router,
)
from ..collection import collection_slot
from ..fund_data import (
    CDB_CURVE_FUND_CODE,
    CHINA_TZ,
    CompositeFundEstimateProvider,
    EastmoneyFundDataProvider,
    FundCurveProvider,
    FundDataFetchError,
    FundSearchHit,
    cdb_curve_estimate_enabled,
    fetch_cdb_curve_estimate,
    is_cdb_carry_forward,
    search_public_funds,
)
from ..fund_dossier import (
    FundDossierFetcher,
    FundDossierService,
    FundDossierStore,
    build_fund_dossier_api_payload,
    build_peer_comparison,
)
from ..fund_metadata import RULE_CN_SAME_DAY_NIGHT
from ..portfolio_advisor.public_catalog import DEFAULT_PUBLIC_CATALOG
from ..portfolio_advisor.readonly_main_db import read_main_db_snapshot, read_tracking_records
from ..portfolio_advisor.service import PortfolioNotFoundError
from ..history_cache import HistoryCache
from ..market_linkage import (
    build_portfolio_market_linkage,
    build_row_market_linkage,
)
from ..market_quotes import (
    MARKET_QUOTE_ORDER,
    EastmoneyMarketQuoteProvider,
    build_market_quotes_payload,
)
from ..portfolio_analysis import (
    build_portfolio_analysis,
    build_portfolio_risk,
    fetch_nav_histories,
)
from ..simulation.api import router as simulation_router
from ..simulation.store import resolve_simulation_path
from ..today_profit import assess_estimate_basis, beijing_now
from .api_payloads import (
    build_data_freshness_api_payload,
    build_holdings_api_payload,
    build_official_daily_profit_api_payload,
    estimate_failures_from_runs,
    is_fund_asset,
    snapshot_failures_from_runs,
)
from .defaults import DEFAULT_DB_PATH, resolve_write_hosts
from .holdings_entry import (
    MAX_IMAGE_BYTES,
    MAX_IMAGE_COUNT,
    HoldingsRecognitionError,
    StructuredHoldingsRecognizer,
    compress_image,
    recognize_candidates,
    validate_entry_request,
)
from .legacy_redirects import register_legacy_redirects
from .personal_operations import OperationInput, OperationUpdate, calendar_day
from .storage import HoldingConflictError, LocalStorage, OperationConflictError


WEB_DIR = Path(__file__).parent
PROJECT_ROOT = WEB_DIR.resolve().parents[2]
DIST_DIR = PROJECT_ROOT / "frontend" / "dist"
router = APIRouter()
HOLDING_INPUT_FIELDS = frozenset(
    {
        "code",
        "name",
        "amount",
        "weight_pct",
        "cost",
        "asset_type",
        "asset_class",
        "theme",
        "amount_nav_date",
    }
)
HOLDING_UPDATE_INPUT_FIELDS = HOLDING_INPUT_FIELDS | {"expected_updated_at"}


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _required_text(value: Any, field_name: str) -> str:
    text = _optional_text(value)
    if text is None:
        raise ValueError(f"{field_name} is required")
    return text


def _optional_float(value: Any, field_name: str) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be numeric")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be numeric") from exc
    if not isfinite(number):
        raise ValueError(f"{field_name} must be finite")
    return number


def _holding_data_from_mapping(
    payload: Mapping[str, Any],
    *,
    partial: bool = False,
) -> dict[str, Any]:
    allowed_fields = HOLDING_UPDATE_INPUT_FIELDS if partial else HOLDING_INPUT_FIELDS
    unexpected = sorted(set(payload) - allowed_fields)
    if unexpected:
        raise ValueError(f"unsupported holding fields: {', '.join(unexpected)}")
    data: dict[str, Any] = {}
    if not partial or "code" in payload:
        data["code"] = _required_text(payload.get("code"), "code")
    if not partial or "name" in payload:
        data["name"] = _required_text(payload.get("name"), "name")
    for field_name in (
        "amount",
        "weight_pct",
        "cost",
    ):
        if not partial or field_name in payload:
            data[field_name] = _optional_float(payload.get(field_name), field_name)
    for field_name in ("amount", "weight_pct", "cost"):
        if field_name in data and data[field_name] is not None and data[field_name] < 0:
            raise ValueError(f"{field_name} must be greater than or equal to 0")
    if "weight_pct" in data and data["weight_pct"] is not None and data["weight_pct"] > 100:
        raise ValueError("weight_pct must be less than or equal to 100")
    for field_name in (
        "asset_type",
        "asset_class",
        "theme",
    ):
        if not partial or field_name in payload:
            data[field_name] = _optional_text(payload.get(field_name))
    if "amount_nav_date" in payload:
        date_text = _optional_text(payload.get("amount_nav_date"))
        if date_text is None:
            data["amount_nav_date"] = None
        else:
            try:
                data["amount_nav_date"] = date.fromisoformat(date_text[:10]).isoformat()
            except ValueError as exc:
                raise ValueError("amount_nav_date must be YYYY-MM-DD") from exc
    if partial and not data:
        raise ValueError("holding update is empty")
    return data


async def _json_payload(request: Request) -> dict[str, Any]:
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Request body must be JSON") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Request body must be an object")
    return payload


def _get_storage(request: Request) -> LocalStorage:
    storage = request.app.state.storage
    if storage is None:
        storage = LocalStorage(request.app.state.db_path)
        request.app.state.storage = storage
    return storage


def _build_funds_api_payload(
    storage: LocalStorage,
    *,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    now_bj = beijing_now(as_of if as_of is not None else datetime.now(CHINA_TZ))
    today = now_bj.date()
    latest_runs = storage.get_latest_data_source_runs()
    all_holdings = storage.get_valuation_holdings()
    estimates_by_code = storage.get_fund_intraday_estimates_by_code()
    estimate_sources_by_code = {
        code: str(estimate.get("source") or "").strip()
        for code, estimate in estimates_by_code.items()
        if str(estimate.get("source") or "").strip()
    }
    payload = build_holdings_api_payload(
        all_holdings,
        storage.get_fund_market_snapshots_by_code(),
        estimates_by_code,
        today=today,
        as_of=now_bj,
        estimate_failures_by_code=estimate_failures_from_runs(latest_runs),
        snapshot_failures_by_code=snapshot_failures_from_runs(latest_runs),
        accuracy_by_code=storage.get_accuracy_summaries_by_code(estimate_sources_by_code),
        metadata_by_code=storage.get_all_fund_metadata(),
        official_daily_profits_by_code=storage.get_official_daily_profit_map(),
        nav_updates=storage.get_fund_nav_updates(today),
        retroactive_verifications=storage.get_retroactive_verifications(today),
    )
    payload["data_freshness"] = build_data_freshness_api_payload(latest_runs, today=today)
    market_quotes = build_market_quotes_payload(
        storage.get_market_quote_snapshots(),
        latest_runs,
        now=now_bj,
    )
    payload["market_quotes"] = market_quotes
    quotes_by_symbol = {
        str(item.get("symbol") or ""): item
        for item in market_quotes["items"]
        if item.get("symbol")
    }
    for row in payload["rows"]:
        row["market_linkage"] = build_row_market_linkage(row, quotes_by_symbol)
    payload["market_linkage"] = build_portfolio_market_linkage(
        payload["rows"],
        market_quotes,
    )
    payload["portfolio_analysis"] = build_portfolio_analysis(payload["rows"])
    return payload


def _run_status(success_count: int, failure_count: int) -> str:
    if failure_count == 0:
        return "success"
    return "partial" if success_count else "failed"


def _date_prefix(value: Any) -> str | None:
    text = str(value or "").strip()
    return text[:10] if len(text) >= 10 else None


def _summarize_failures(failures: Sequence[Mapping[str, Any]]) -> str | None:
    if not failures:
        return None
    return "; ".join(
        f"{failure.get('code')}: {failure.get('error')}" for failure in failures[:5]
    )


def _refresh_funds(
    storage: LocalStorage,
    market_provider: Any,
    estimate_provider: Any,
) -> dict[str, Any]:
    started_at = datetime.now().astimezone().isoformat()
    today = datetime.now(CHINA_TZ).date()
    today_date = today.isoformat()
    success_codes: list[str] = []
    estimate_success_codes: list[str] = []
    failures: list[dict[str, str]] = []
    holding_nav_failures: list[dict[str, str]] = []
    holding_nav_checks = 0
    estimate_failures: list[dict[str, str]] = []
    nav_dates: list[str] = []
    estimate_dates: list[str] = []

    holdings = storage.get_all_holdings()
    holding_amount_by_code: dict[str, Any] = {}
    for holding in holdings:
        code = str(holding.get("code") or "").strip()
        if not code or not is_fund_asset(holding):
            continue
        holding_amount_by_code.setdefault(code, holding.get("amount"))
    metadata_by_code = storage.get_all_fund_metadata()
    codes = list(holding_amount_by_code)
    same_day_nav_codes = {
        code
        for code in codes
        if str(
            (metadata_by_code.get(code) or {}).get("nav_disclosure_rule") or ""
        ).strip()
        == RULE_CN_SAME_DAY_NIGHT
    }
    market_data_by_code: dict[str, Any] = {}
    baselines = {row["code"]: row for row in storage.get_nav_baselines()}
    for code in codes:
        try:
            market_data = market_provider.fetch_without_quarterly_holdings(code)
            storage.save_fund_market_snapshot(market_data)
        except Exception as exc:
            failures.append({"code": code, "error": str(exc)})
            continue
        market_data_by_code[code] = market_data
        success_codes.append(code)
        if market_data.nav_date:
            nav_dates.append(str(market_data.nav_date)[:10])

        baseline = baselines.get(code)
        if baseline is not None and not baseline["nav_date"]:
            continue
        holding_nav_checks += 1
        try:
            if baseline is None:
                storage.record_official_daily_profit(market_data, holding_amount_by_code.get(code))
            else:
                try:
                    history = market_provider.fetch_unit_nav_history(code, baseline["nav_date"], today_date)
                except Exception as exc:
                    storage.record_nav_failure(baseline["id"], str(exc))
                    raise
                try:
                    reason = storage.apply_nav_history(baseline["id"], history)
                except Exception as exc:
                    storage.record_nav_failure(baseline["id"], str(exc), reason="nav_update_failed")
                    raise
                if reason and reason not in {"baseline_invalidated", "older_history_ignored"}:
                    holding_nav_failures.append({"code": code, "error": f"持仓净值更新阻断: {reason}"})
        except Exception as exc:
            holding_nav_failures.append({"code": code, "error": str(exc)})

    try:
        batch = estimate_provider.fetch_many(codes)
        batch_estimates = batch.estimates
        batch_failures = batch.failures
        batch_evidence = batch.evidence
    except Exception as exc:
        error = f"estimate provider failed: {exc}"
        batch_estimates = {}
        batch_failures = {code: error for code in codes}
        batch_evidence = {"success_codes_by_source": {}, "failed_codes": codes}
    successes_by_source: dict[str, list[str]] = {
        source: [] for source in batch_evidence.get("success_codes_by_source", {})
    }
    cdb_curve_enabled = cdb_curve_estimate_enabled()
    for code in codes:
        estimate = batch_estimates.get(code)
        save_latest = True
        if code == CDB_CURVE_FUND_CODE and cdb_curve_enabled:
            raw = estimate.to_dict() if estimate else {}
            save_latest = (
                not is_cdb_carry_forward(code, raw)
                and assess_estimate_basis(raw, today=today, metadata=metadata_by_code.get(code))["usable_for_inclusion"]
            )
            official = market_data_by_code.get(code)
            if not save_latest and official is not None:
                try:
                    curve = fetch_cdb_curve_estimate(official, as_of=datetime.now(CHINA_TZ))
                except FundDataFetchError as exc:
                    batch_evidence["cdb_curve_error"] = str(exc)
                else:
                    if curve is not None:
                        if estimate is not None:
                            storage.upsert_estimate_daily_sample(
                                estimate, today_date, allow_same_day_target=code in same_day_nav_codes,
                            )
                        estimate, save_latest = curve, True
        if estimate is not None:
            if save_latest:
                storage.save_fund_intraday_estimate(estimate)
            estimate_date = _date_prefix(estimate.estimated_at)
            storage.upsert_estimate_daily_sample(
                estimate,
                today_date,
                allow_same_day_target=code in same_day_nav_codes,
            )
            estimate_success_codes.append(code)
            successes_by_source.setdefault(estimate.source, []).append(code)
            if estimate_date:
                estimate_dates.append(estimate_date)
        else:
            estimate_failures.append(
                {
                    "code": code,
                    "error": batch_failures.get(code, "盘中估值来源未返回该基金"),
                }
            )

    for code in codes:
        market_data = market_data_by_code.get(code)
        storage.reconcile_accuracy_samples(
            code,
            market_data.latest_nav if market_data else None,
            market_data.daily_return_pct if market_data else None,
            str(market_data.nav_date)[:10] if market_data and market_data.nav_date else None,
        )

    completed_at = datetime.now().astimezone().isoformat()
    storage.record_data_source_run(
        source_key="eastmoney_fundmobapi",
        job_type="fund_market_snapshot",
        status=_run_status(len(success_codes), len(failures)),
        started_at=started_at,
        completed_at=completed_at,
        fetched_at=completed_at,
        min_data_date=min(nav_dates) if nav_dates else None,
        max_data_date=max(nav_dates) if nav_dates else None,
        row_count=len(success_codes),
        error_message=_summarize_failures(failures),
        evidence={
            "success_codes": success_codes,
            "failed_codes": [row["code"] for row in failures],
            "failures": failures,
        },
    )
    holding_nav_success = holding_nav_checks - len(holding_nav_failures)
    storage.record_data_source_run(
        source_key="holding_nav",
        job_type="holding_nav_update",
        status=_run_status(holding_nav_success, len(holding_nav_failures)),
        started_at=started_at,
        completed_at=completed_at,
        row_count=holding_nav_success,
        error_message=_summarize_failures(holding_nav_failures),
        evidence={"failures": holding_nav_failures},
    )
    estimate_evidence = dict(batch_evidence)
    estimate_evidence["success_codes_by_source"] = successes_by_source
    estimate_evidence["failed_codes"] = [row["code"] for row in estimate_failures]
    estimate_evidence["failures"] = {
        str(row["code"]): str(row["error"]) for row in estimate_failures
    }
    storage.record_data_source_run(
        source_key="fund_intraday_composite",
        job_type="fund_intraday_estimate",
        status=_run_status(len(estimate_success_codes), len(estimate_failures)),
        started_at=started_at,
        completed_at=completed_at,
        fetched_at=completed_at,
        min_data_date=min(estimate_dates) if estimate_dates else None,
        max_data_date=max(estimate_dates) if estimate_dates else None,
        row_count=len(estimate_success_codes),
        error_message=_summarize_failures(estimate_failures),
        evidence=estimate_evidence,
    )
    return {
        "success": len(success_codes),
        "failure": len(failures),
        "failed_codes": [row["code"] for row in failures],
        "failures": failures,
        "holding_nav_failure": len(holding_nav_failures),
        "holding_nav_failed_codes": [row["code"] for row in holding_nav_failures],
        "holding_nav_failures": holding_nav_failures,
        "estimate_success": len(estimate_success_codes),
        "estimate_failure": len(estimate_failures),
        "estimate_failed_codes": [row["code"] for row in estimate_failures],
        "estimate_failures": estimate_failures,
    }


def _refresh_market_quotes(storage: LocalStorage, provider: Any) -> dict[str, Any]:
    started_at = datetime.now().astimezone().isoformat()
    try:
        batch = provider.fetch_all()
        quotes = batch.quotes
        failures = dict(batch.failures)
    except Exception as exc:
        quotes = {}
        failures = {symbol: str(exc) for symbol in MARKET_QUOTE_ORDER}

    for quote in quotes.values():
        storage.save_market_quote_snapshot(quote)

    completed_at = datetime.now().astimezone().isoformat()
    failure_rows = [
        {"code": symbol, "error": error}
        for symbol, error in failures.items()
    ]
    quote_dates = [quote.trade_date for quote in quotes.values()]
    storage.record_data_source_run(
        source_key=str(getattr(provider, "name", "market_quote_provider")),
        job_type="market_quote",
        status=_run_status(len(quotes), len(failures)),
        started_at=started_at,
        completed_at=completed_at,
        fetched_at=completed_at,
        min_data_date=min(quote_dates) if quote_dates else None,
        max_data_date=max(quote_dates) if quote_dates else None,
        row_count=len(quotes),
        error_message=_summarize_failures(failure_rows),
        evidence={
            "success_symbols": list(quotes),
            "sources": {symbol: quote.source for symbol, quote in quotes.items()},
            "warnings": {symbol: quote.warnings for symbol, quote in quotes.items() if quote.warnings},
            "failures": failures,
        },
    )
    return {
        "quote_success": len(quotes),
        "quote_failure": len(failures),
        "quote_failures": failure_rows,
    }


@router.get("/api/personal-operations")
def list_operations(request: Request, code: str | None = Query(None, pattern=r"^[0-9]{6}$")):
    return {"items": _get_storage(request).personal_operations(code)}


@router.post("/api/personal-operations", status_code=201)
def create_operation(request: Request, payload: OperationInput):
    return _change_operation(request, None, None, payload)


def _change_operation(request: Request, operation_id: int | None, expected: str | None, payload: OperationInput | None):
    try:
        if operation_id is not None and payload:
            optional = OperationInput.model_fields.keys() - {
                "confirmed", "code", "name", "side", "applied_on", "nav_date", "nav_date_evidence",
                "confirmed_on", "received_on", "paid_amount", "received_amount", "shares", "reason", "tags",
            }
            missing = optional - payload.model_fields_set
            if missing:
                existing = read_tracking_records(_get_storage(request).db_path, operation_id=operation_id)
                if existing and existing[0]["updated_at"] != expected:
                    raise OperationConflictError("日记已被修正，请重新打开最新记录")
                retained = {key: existing[0][key] for key in missing} if existing else {}
                if existing and existing[0]["side"] != payload.side:
                    for key in ("requested_amount", "redemption_gross", "budget_source", "recurring_plan_id",
                                "channel_pending_included", "channel_usage_included"):
                        retained.pop(key, None)
                if "decision_id" in payload.model_fields_set and payload.decision_id is None:
                    retained.pop("decision_action", None)
                    if retained.get("execution") in {"as_suggested", "partial"}:
                        retained.pop("execution", None)
                for key in ("cash_in_starting_balance", "channel_pending_included", "channel_usage_included"):
                    if retained.get(key) is not None:
                        retained[key] = bool(retained[key])
                if retained:
                    payload = OperationInput.model_validate({**payload.model_dump(exclude=missing | {"expected_updated_at"}), **retained})
        if payload and payload.decision_id:
            try:
                report = request.app.state.portfolio_analysis_service.get_decision(payload.decision_id)
            except PortfolioNotFoundError as exc:
                raise HTTPException(422, "找不到关联建议") from exc
            action = report.get(payload.decision_action)
            if not action:
                raise HTTPException(422, "找不到关联建议的操作")
            if payload.execution != "different" and (
                action.get("status") != "action" or not action.get("fund_code")
                or payload.code != action["fund_code"] or (action["kind"] == "sell") != (payload.side == "sell")
            ):
                raise HTTPException(422, "成交方向或基金与建议不同，须标记未按建议执行")
        data = payload.model_dump(exclude={"confirmed", "expected_updated_at"}) if payload else None
        return {"id": _get_storage(request).write_operation(data, operation_id, expected)}
    except OperationConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(404, "日记不存在") from exc
    except ValidationError as exc:
        raise HTTPException(422, exc.errors()[0]["msg"]) from exc
    except sqlite3.IntegrityError as exc:
        if exc.sqlite_errorname != "SQLITE_CONSTRAINT_UNIQUE":
            raise
        raise HTTPException(409, "该凭证号或现金事件已关联另一笔日记") from exc


@router.put("/api/personal-operations/{operation_id}")
def update_operation(request: Request, operation_id: int, payload: OperationUpdate):
    return _change_operation(request, operation_id, payload.expected_updated_at, payload)


@router.delete("/api/personal-operations/{operation_id}")
def delete_operation(request: Request, operation_id: int, expected_updated_at: str = Query(..., min_length=1)):
    return _change_operation(request, operation_id, expected_updated_at, None)


@router.get("/api/funds/{code}/unit-nav-history")
def unit_nav_history(request: Request, code: str, start: str, end: str):
    try:
        if len(code) != 6 or not code.isascii() or not code.isdigit() or calendar_day(start) > calendar_day(end):
            raise ValueError("基金代码或净值日期区间无效")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        rows = request.app.state.market_provider.fetch_unit_nav_history(code, start, end)
        return {"code": code, "points": [{"nav_date": row["FSRQ"], "unit_nav": str(row["DWJZ"])} for row in rows]}
    except (FundDataFetchError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(502, "官方单位净值暂不可用") from exc


@router.get("/api/holdings", response_class=JSONResponse)
async def api_holdings(request: Request) -> dict[str, Any]:
    return _build_funds_api_payload(_get_storage(request))


@router.post("/api/holdings", response_class=JSONResponse, status_code=201)
async def api_create_holding(request: Request) -> dict[str, Any]:
    storage = _get_storage(request)
    try:
        data = _holding_data_from_mapping(await _json_payload(request))
        holding_id = storage.add_holding(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"id": holding_id}


@router.put("/api/holdings/{holding_id}", response_class=JSONResponse)
async def api_update_holding(request: Request, holding_id: int) -> dict[str, Any]:
    storage = _get_storage(request)
    try:
        payload = await _json_payload(request)
        expected_updated_at = _optional_text(payload.get("expected_updated_at"))
        data = _holding_data_from_mapping(payload, partial=True)
        storage.update_holding(holding_id, data, expected_updated_at=expected_updated_at)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except HoldingConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Holding not found") from exc
    return {"id": holding_id}


@router.delete("/api/holdings/{holding_id}", response_class=JSONResponse)
async def api_delete_holding(request: Request, holding_id: int) -> dict[str, Any]:
    try:
        _get_storage(request).delete_holding(holding_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Holding not found") from exc
    return {"id": holding_id, "deleted": True}


@router.get("/api/funds", response_class=JSONResponse)
async def api_funds(request: Request) -> dict[str, Any]:
    return _build_funds_api_payload(_get_storage(request))


@router.get("/api/funds/search", response_class=JSONResponse)
def api_search_funds(
    request: Request,
    q: str = Query(..., min_length=1, max_length=64),
    limit: int = Query(8, ge=1, le=20),
) -> dict[str, Any]:
    keyword = q.strip()
    if not keyword:
        raise HTTPException(status_code=400, detail="搜索关键字不能为空")
    try:
        hits = request.app.state.fund_searcher(keyword, limit=limit)
    except FundDataFetchError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    items: list[dict[str, str]] = []
    for hit in hits:
        if isinstance(hit, FundSearchHit):
            items.append(hit.to_dict())
            continue
        if isinstance(hit, Mapping):
            code = str(hit.get("code") or "").strip()
            name = str(hit.get("name") or "").strip()
            if code and name:
                items.append({"code": code, "name": name})
    return {"query": keyword, "items": items}


def _read_dossier_context(request: Request) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """Read current holdings, market quotes, and metadata without mutating main DB."""
    storage = request.app.state.storage
    if storage is not None:
        payload = _build_funds_api_payload(storage)
        return (
            payload.get("rows") or [],
            payload.get("market_quotes") or {},
            storage.get_all_fund_metadata(),
        )
    db_path = Path(request.app.state.db_path)
    if db_path.exists():
        snapshot = read_main_db_snapshot(db_path, now=datetime.now(CHINA_TZ))
        hp = snapshot.get("holdings_payload") or {}
        return (
            hp.get("rows") or [],
            hp.get("market_quotes") or {},
            snapshot.get("metadata_by_code") or {},
        )
    return ([], {"items": []}, {})


@router.get("/api/funds/compare", response_class=JSONResponse)
def api_compare_funds(
    request: Request,
    codes: str = Query(..., min_length=6, max_length=80),
) -> JSONResponse:
    raw_codes = [part.strip() for part in codes.split(",") if part.strip()]
    ordered: list[str] = []
    seen: set[str] = set()
    for code in raw_codes:
        if len(code) != 6 or not code.isascii() or not code.isdigit():
            raise HTTPException(status_code=400, detail=f"无效的基金代码：{code}")
        if code not in seen:
            ordered.append(code)
            seen.add(code)
    if len(ordered) < 2 or len(ordered) > 5:
        raise HTTPException(status_code=400, detail="请提供 2 到 5 只 6 位基金代码进行比较")

    dossier_service: FundDossierService = request.app.state.dossier_service
    dossiers: dict[str, dict[str, Any]] = {}
    failures: list[dict[str, str]] = []
    for code in ordered:
        try:
            dossiers[code] = dossier_service.get_public_dossier(code)
        except FundDataFetchError as exc:
            failures.append({"code": code, "error": str(exc)})
    if ordered[0] not in dossiers:
        raise HTTPException(status_code=502, detail=failures[0]["error"] if failures else "无法获取主基金档案")

    holding_rows, _, _ = _read_dossier_context(request)
    holding_codes = {
        str(row.get("code") or "").strip()
        for row in holding_rows
        if not row.get("is_cash_asset") and str(row.get("code") or "").strip()
    }
    comparison = build_peer_comparison(
        target_dossier=dossiers[ordered[0]],
        holding_codes=holding_codes,
        available_dossiers=dossiers,
        extra_codes=ordered[1:],
    )
    return JSONResponse(
        content={"codes": ordered, "comparison": comparison, "failures": failures},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/api/funds/dossiers/sync", response_class=JSONResponse)
async def api_sync_fund_dossiers(request: Request) -> JSONResponse:
    body: dict[str, Any] = {}
    raw_body = await request.body()
    if raw_body.strip():
        body = await _json_payload(request)
    force = bool(body.get("force", False))
    requested_codes = body.get("codes")
    if requested_codes is not None:
        if not isinstance(requested_codes, list):
            raise HTTPException(status_code=400, detail="codes 必须为基金代码列表")
        codes = [str(c).strip() for c in requested_codes if str(c).strip()]
    else:
        holding_rows, _, _ = _read_dossier_context(request)
        codes = [
            str(row.get("code") or "").strip()
            for row in holding_rows
            if not row.get("is_cash_asset") and str(row.get("code") or "").strip()
        ]
        codes.extend(spec.code for spec in DEFAULT_PUBLIC_CATALOG.candidates)
    dossier_service: FundDossierService = request.app.state.dossier_service
    summary = await run_in_threadpool(dossier_service.sync_codes, codes, force_refresh=force)
    return JSONResponse(content=summary, headers={"Cache-Control": "no-store"})


@router.get("/api/funds/{code}/dossier", response_class=JSONResponse)
def api_fund_dossier(
    request: Request,
    code: str,
    compare: str = Query("", max_length=60),
) -> JSONResponse:
    normalized = code.strip()
    if len(normalized) != 6 or not normalized.isascii() or not normalized.isdigit():
        raise HTTPException(status_code=400, detail="基金代码必须为 6 位数字")
    extra_codes = [c.strip() for c in compare.split(",") if c.strip()]
    holding_rows, market_quotes, metadata_by_code = _read_dossier_context(request)
    dossier_service: FundDossierService = request.app.state.dossier_service
    try:
        payload = build_fund_dossier_api_payload(
            code=normalized,
            dossier_service=dossier_service,
            holding_rows=holding_rows,
            market_quotes_payload=market_quotes,
            metadata_by_code=metadata_by_code,
            extra_compare_codes=extra_codes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FundDataFetchError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})


@router.post("/api/funds/{code}/dossier/refresh", response_class=JSONResponse)
def api_refresh_fund_dossier(
    request: Request,
    code: str,
    compare: str = Query("", max_length=60),
) -> JSONResponse:
    normalized = code.strip()
    if len(normalized) != 6 or not normalized.isascii() or not normalized.isdigit():
        raise HTTPException(status_code=400, detail="基金代码必须为 6 位数字")
    extra_codes = [c.strip() for c in compare.split(",") if c.strip()]
    holding_rows, market_quotes, metadata_by_code = _read_dossier_context(request)
    dossier_service: FundDossierService = request.app.state.dossier_service
    try:
        payload = build_fund_dossier_api_payload(
            code=normalized,
            dossier_service=dossier_service,
            holding_rows=holding_rows,
            market_quotes_payload=market_quotes,
            metadata_by_code=metadata_by_code,
            force_refresh=True,
            extra_compare_codes=extra_codes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FundDataFetchError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})


@router.get("/api/funds/portfolio-risk", response_class=JSONResponse)
def api_portfolio_risk(
    request: Request,
    range_key: str = Query("1y", alias="range"),
) -> dict[str, Any]:
    if range_key not in FundCurveProvider._PERIOD_DAYS:
        raise HTTPException(status_code=400, detail=f"unsupported performance range: {range_key}")
    storage = _get_storage(request)
    rows = _build_funds_api_payload(storage)["rows"]
    codes = [
        str(row.get("code") or "").strip()
        for row in rows
        if row.get("is_fund_asset") and str(row.get("code") or "").strip()
    ]
    curve_provider = request.app.state.curve_provider

    def fetch_performance(code: str, period: str) -> Mapping[str, Any]:
        return curve_provider.fetch_performance(code, period, benchmark="")

    histories, failures = fetch_nav_histories(codes, fetch_performance, period=range_key)
    return build_portfolio_risk(rows, histories, failures, period=range_key)


@router.get("/api/funds/{code}/performance", response_class=JSONResponse)
def api_fund_performance(
    request: Request,
    code: str,
    range_key: str = Query("3m", alias="range"),
    benchmark: str = Query(""),
) -> dict[str, Any]:
    try:
        return request.app.state.curve_provider.fetch_performance(
            code,
            range_key,
            benchmark=benchmark,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FundDataFetchError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/api/market-quotes/{symbol}/history", response_class=JSONResponse)
def api_market_quote_history(
    request: Request,
    symbol: str,
    range_key: str = Query("3m", alias="range"),
    compare: str = Query(""),
) -> dict[str, Any]:
    try:
        return request.app.state.curve_provider.fetch_market_history(
            symbol,
            range_key,
            compare=compare,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FundDataFetchError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/api/funds/{code}/intraday-curve", response_class=JSONResponse)
def api_fund_intraday_curve(request: Request, code: str) -> dict[str, Any]:
    try:
        return request.app.state.curve_provider.fetch_intraday(code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FundDataFetchError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/api/funds/{code}/official-profit", response_class=JSONResponse)
async def api_fund_official_profit(request: Request, code: str) -> dict[str, Any]:
    normalized = code.strip()
    storage = _get_storage(request)
    records = storage.get_official_daily_profit_records(normalized)
    payload = build_official_daily_profit_api_payload(normalized, records)
    payload["confirmed_nav"] = {
        "baseline": next((row["nav_tracking"] for row in storage.get_valuation_holdings() if row["code"] == normalized), None),
        "items": storage.get_nav_daily_records(normalized),
    }
    return payload


@router.post("/api/funds/refresh", response_class=JSONResponse)
def api_refresh_funds(request: Request, scheduled: bool = False) -> dict[str, Any]:
    return _refresh_all(request, coalesce=not scheduled, scheduled=scheduled)


def _refresh_all(
    request: Request, *, coalesce: bool = False, scheduled: bool = False
) -> dict[str, Any]:
    """Run one full refresh; concurrent callers never overlap upstream requests.

    With ``coalesce`` a caller that arrives during an in-flight refresh waits
    for it and reuses its result instead of fetching again. Holdings writes
    pass ``coalesce=False`` so their refresh always sees the new holdings.
    """
    lock: threading.Lock = request.app.state.refresh_lock
    if coalesce and not lock.acquire(blocking=False):
        with lock:
            last = request.app.state.last_refresh_result
        if last is not None:
            return {
                **last,
                "coalesced": True,
                "monitor": _build_funds_api_payload(_get_storage(request)),
            }
        lock.acquire()
    elif not coalesce:
        lock.acquire()
    try:
        if scheduled:
            slot = collection_slot(datetime.now().astimezone())
            if slot is None:
                return {"skipped": True, "message": "当前不在采集窗口"}
            # 定时采集在锁内参考包括网页刷新在内的记录去重；手动刷新不受槽限制。
            runs = _get_storage(request).get_latest_data_source_runs()
            if any(
                run["job_type"] == "fund_intraday_estimate"
                and run["source_key"] == "fund_intraday_composite"
                and datetime.fromisoformat(run["started_at"]) >= slot
                for run in runs
            ):
                return {"skipped": True, "message": "本时间槽已采集"}
        result = _run_refresh(request)
        request.app.state.last_refresh_result = {
            key: value for key, value in result.items() if key != "monitor"
        }
        return result
    finally:
        lock.release()


def _run_refresh(request: Request) -> dict[str, Any]:
    storage = _get_storage(request)
    result = _refresh_funds(
        storage,
        request.app.state.market_provider,
        request.app.state.estimate_provider,
    )
    result.update(
        _refresh_market_quotes(
            storage,
            request.app.state.market_quote_provider,
        )
    )
    result["has_failure"] = bool(
        result["failure"] or result["holding_nav_failure"] or result["estimate_failure"] or result["quote_failure"]
    )
    holding_nav_message = f"持仓更新异常 {result['holding_nav_failure']} 只；" if result["holding_nav_failure"] else ""
    result["message"] = (
        f"官方净值成功 {result['success']} 只、失败 {result['failure']} 只；"
        f"{holding_nav_message}"
        f"盘中估算成功 {result['estimate_success']} 只、失败 {result['estimate_failure']} 只；"
        f"市场行情成功 {result['quote_success']} 项、失败 {result['quote_failure']} 项。"
    )
    result["coalesced"] = False
    result["monitor"] = _build_funds_api_payload(storage)
    return result


@router.post("/api/holdings/entry/recognize", response_class=JSONResponse)
async def api_recognize_holdings(
    request: Request,
    images: list[UploadFile] | None = File(None),
) -> dict[str, Any]:
    if not images:
        raise HTTPException(status_code=400, detail="请选择 1 到 5 张持仓截图")
    if len(images) > MAX_IMAGE_COUNT:
        raise HTTPException(status_code=400, detail="一次最多识别 5 张截图")
    recognizer = request.app.state.holdings_recognizer
    if not getattr(recognizer, "configured", True):
        raise HTTPException(status_code=503, detail="未配置持仓识图服务")
    raw_images: list[bytes] = []
    try:
        for image in images:
            data = await image.read(MAX_IMAGE_BYTES + 1)
            if len(data) > MAX_IMAGE_BYTES:
                raise HoldingsRecognitionError(413, "单张图片不能超过 8 MB")
            raw_images.append(data)

        def _compress_and_recognize() -> dict[str, Any]:
            compressed = [compress_image(raw) for raw in raw_images]
            return recognize_candidates(compressed, recognizer, request.app.state.fund_searcher)

        return await run_in_threadpool(_compress_and_recognize)
    except HoldingsRecognitionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    finally:
        for image in images:
            await image.close()


@router.post("/api/holdings/entry/preview", response_class=JSONResponse)
async def api_preview_holdings_entry(request: Request) -> dict[str, Any]:
    try:
        mode, items = validate_entry_request(await _json_payload(request))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    storage = _get_storage(request)
    return storage.preview_holdings_entry(items, mode)


@router.post("/api/holdings/entry/confirm", response_class=JSONResponse)
async def api_confirm_holdings_entry(request: Request) -> dict[str, Any]:
    payload = await _json_payload(request)
    try:
        mode, items = validate_entry_request(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    storage = _get_storage(request)
    remove_codes = payload.get("remove_codes", [])
    if not isinstance(remove_codes, list):
        raise HTTPException(status_code=400, detail="待删除代码必须为列表")
    try:
        counts = storage.apply_holdings_entry(
            items, mode, preview_version=payload.get("preview_version", ""),
            confirm_remove=payload.get("confirm_remove") is True, remove_codes=remove_codes,
        )
    except HoldingConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="持仓写入失败，已回滚") from exc
    written = counts["add_count"] + counts["update_count"]
    changed = bool(written or counts["remove_count"])
    refreshed = await run_in_threadpool(_refresh_all, request) if changed else {
        "has_failure": False, "message": "持仓未变更",
    }
    message = f"已写入 {written} 条持仓，删除 {counts['remove_count']} 条" if changed else "已保留原持仓"
    return {
        "schema_version": "holdings_entry_confirm.v2",
        "mode": mode,
        "holdings_written": written,
        **counts,
        "message": message,
        "refresh": {
            "attempted": changed,
            "has_failure": refreshed["has_failure"],
            "message": refreshed["message"],
        },
    }


register_legacy_redirects(router)


def _is_ipv6(text: str) -> bool:
    try:
        ipaddress.IPv6Address(text)
    except ValueError:
        return False
    return True


def _valid_port(text: str) -> bool:
    return text.isascii() and text.isdigit() and 0 < int(text) < 65536


def _host_name(value: str) -> str | None:
    """取主机名：去端口、去 IPv6 方括号、小写。

    只接受 `主机名`、`主机名:端口`、`[IPv6]` 与 `[IPv6]:端口`。出现查询串、片段、反斜杠、
    空白、控制字符或越界端口时返回 None，不做任何截断改写。
    """
    text = value.strip()
    if not text or any(char in text for char in "/*@?#\\"):
        return None
    if any(char.isspace() or not char.isprintable() for char in text):
        return None
    if text.startswith("["):
        host, sep, rest = text[1:].partition("]")
        if not sep or not _is_ipv6(host):
            return None
        if rest and (not rest.startswith(":") or not _valid_port(rest[1:])):
            return None
        return host.lower()
    if "[" in text or "]" in text:
        return None
    if _is_ipv6(text):
        return text.lower()
    host, sep, port = text.partition(":")
    if not sep:
        return text.lower()
    return host.lower() if host and _valid_port(port) else None


def _normalize_write_hosts(hosts: Sequence[str]) -> frozenset[str]:
    """校验可信写请求 Host，返回用于匹配的主机名集合；非法写法直接报错。"""
    normalized: set[str] = set()
    for entry in hosts:
        name = _host_name(str(entry))
        if name is None:
            raise ValueError(f"invalid trusted write host: {entry!r}")
        normalized.add(name)
    return frozenset(normalized)


def create_app(
    db_path: Path | str = DEFAULT_DB_PATH,
    *,
    storage: LocalStorage | None = None,
    lazy_storage: bool = True,
    market_provider: Any | None = None,
    estimate_provider: Any | None = None,
    market_quote_provider: Any | None = None,
    curve_provider: Any | None = None,
    fund_searcher: Any | None = None,
    holdings_recognizer: Any | None = None,
    simulation_db_path: Path | str | None = None,
    simulation_service: Any | None = None,
    write_origin_hosts: Sequence[str] | None = None,
    analysis_service: AnalysisService | None = None,
    comparison: Comparison | None = None,
    portfolio_analysis_db_path: Path | str | None = None,
    portfolio_analysis_service: PortfolioAnalysisService | None = None,
    dossier_db_path: Path | str | None = None,
    dossier_service: FundDossierService | None = None,
) -> FastAPI:
    resolved_main_db = Path(db_path).resolve()
    if analysis_service is not None and (
        analysis_service.simulation is not simulation_service
        or analysis_service.quotes_db != resolved_main_db
    ):
        raise ValueError("分析与模拟页需要使用同一组隔离数据源")
    if comparison is not None and (
        comparison.analysis.quotes_db != resolved_main_db
        or (analysis_service is not None and comparison.analysis.records_db != analysis_service.records_db)
    ):
        raise ValueError("策略对照需要共用隔离行情和预算")
    portfolio_sim_db = simulation_service.store.path if simulation_service is not None else simulation_db_path
    if portfolio_analysis_service is not None:
        if portfolio_analysis_service.main_db_path != resolved_main_db:
            raise ValueError("组合分析服务需要使用与当前应用相同的主库路径")
        resolve_portfolio_db_path(
            resolved_main_db,
            explicit_path=portfolio_analysis_service.portfolio_db_path,
            simulation_db_path=portfolio_sim_db,
        )
        resolved_portfolio_service = portfolio_analysis_service
    else:
        resolved_portfolio_service = PortfolioAnalysisService(
            resolved_main_db,
            portfolio_db_path=portfolio_analysis_db_path,
            simulation_db_path=portfolio_sim_db,
        )
    web_app = FastAPI(title="基金估值")

    @web_app.middleware("http")
    async def check_write_origin(request: Request, call_next):
        protected_analysis = analysis_service is not None and request.url.path.startswith(ANALYSIS_API_PREFIX + "/")
        protected_comparison = comparison is not None and (
            request.url.path == COMPARISON_API_PREFIX
            or request.url.path.startswith(COMPARISON_API_PREFIX + "/")
        )
        protected_portfolio = (
            request.url.path == PORTFOLIO_ANALYSIS_PREFIX
            or request.url.path.startswith(PORTFOLIO_ANALYSIS_PREFIX + "/")
        )
        protected_journal = request.url.path == "/api/personal-operations" or request.url.path.startswith("/api/personal-operations/")
        protected_private = protected_analysis or protected_comparison or protected_portfolio or protected_journal
        if protected_private or request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            # scheme 由 Uvicorn 仅对可信 loopback 代理采用转发值；不读取转发 Host。
            host = request.headers.get("host", "")
            target = f"{request.url.scheme}://{host}"
            origins = request.headers.getlist("origin")
            fetch_sites = request.headers.getlist("sec-fetch-site")
            # Host 名必须在白名单内；同源形式的 DNS rebinding 目标不在其中。
            rejected = _host_name(host) not in web_app.state.write_origin_hosts
            rejected |= any(value != "same-origin" for value in fetch_sites)
            if origins:
                rejected |= any(origin != target for origin in origins)
            elif "referer" in request.headers:
                for value in request.headers.getlist("referer"):
                    try:
                        referer = urlsplit(value)
                        rejected |= f"{referer.scheme}://{referer.netloc}" != target
                    except ValueError:
                        rejected = True
            elif not fetch_sites:
                # 保留无浏览器来源头的 CLI；携 Cookie 且无来源凭据的写入或私密读取拒绝。
                rejected |= "cookie" in request.headers
            if rejected:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Cross-origin write request forbidden"},
                    headers={"Cache-Control": "no-store"} if protected_private else None,
                )
        try:
            response = await call_next(request)
        except Exception:
            if not protected_private:
                raise
            logging.getLogger(__name__).exception("Private request failed")
            response = PlainTextResponse("Internal Server Error", status_code=500)
        if protected_private:
            response.headers["Cache-Control"] = "no-store"
        return response

    web_app.state.db_path = Path(db_path)
    web_app.state.storage = storage
    # 模拟库独立于真实库，首次访问 /api/simulation 时才打开。
    web_app.state.simulation_db_path = simulation_db_path
    web_app.state.simulation_service = simulation_service
    web_app.state.portfolio_analysis_service = resolved_portfolio_service
    web_app.state.market_provider = market_provider or EastmoneyFundDataProvider()
    web_app.state.estimate_provider = estimate_provider or CompositeFundEstimateProvider()
    web_app.state.market_quote_provider = (
        market_quote_provider or EastmoneyMarketQuoteProvider()
    )
    web_app.state.fund_searcher = fund_searcher or search_public_funds
    if dossier_service is not None:
        web_app.state.dossier_service = dossier_service
    else:
        dossier_store = FundDossierStore(
            resolved_main_db,
            dossier_db_path=dossier_db_path,
            simulation_db_path=portfolio_sim_db,
            portfolio_db_path=resolved_portfolio_service.portfolio_db_path,
        )
        web_app.state.dossier_service = FundDossierService(
            dossier_store,
            FundDossierFetcher(fund_searcher=web_app.state.fund_searcher),
        )
    if curve_provider is None:
        main = storage.db_path if storage is not None else resolved_main_db
        cache = HistoryCache(
            main, resolved_main_db, resolve_simulation_path(portfolio_sim_db, None),
            resolved_portfolio_service.portfolio_db_path, web_app.state.dossier_service.store.db_path,
        )
        curve_provider = FundCurveProvider(cache=cache)
    web_app.state.curve_provider = curve_provider
    resolved_portfolio_service.read_cached_dossiers = web_app.state.dossier_service.store.get_many
    web_app.state.holdings_recognizer = holdings_recognizer or StructuredHoldingsRecognizer()
    web_app.state.refresh_lock = threading.Lock()
    web_app.state.last_refresh_result = None
    web_app.state.write_origin_hosts = _normalize_write_hosts(
        resolve_write_hosts() if write_origin_hosts is None else write_origin_hosts
    )
    if storage is None and not lazy_storage:
        web_app.state.storage = LocalStorage(web_app.state.db_path)
    web_app.include_router(router)
    web_app.include_router(simulation_router)
    web_app.include_router(portfolio_analysis_router)
    if analysis_service is not None:
        web_app.state.analysis_service = analysis_service
        web_app.include_router(analysis_router)
    if comparison is not None:
        web_app.state.comparison = comparison
        web_app.include_router(comparison_router)
    index_path = DIST_DIR / "index.html"

    @web_app.post("/api/import", include_in_schema=False)
    @web_app.post("/api/import/preview", include_in_schema=False)
    async def removed_web_csv_import() -> None:
        raise HTTPException(status_code=404, detail="Not Found")

    @web_app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str) -> FileResponse:
        normalized = full_path.strip("/")
        if normalized == "api" or normalized.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        if normalized:
            candidate = (DIST_DIR / normalized).resolve()
            try:
                candidate.relative_to(DIST_DIR.resolve())
            except ValueError as exc:
                raise HTTPException(status_code=404, detail="Not Found") from exc
            if candidate.is_file():
                return FileResponse(candidate)
        if not index_path.is_file():
            raise HTTPException(status_code=500, detail="frontend dist index.html not found")
        return FileResponse(index_path)

    return web_app


app = create_app()
