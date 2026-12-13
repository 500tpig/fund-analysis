"""FastAPI routes for real-account portfolio analysis under /api/portfolio-analysis."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Body, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from .decision_rules import RuleChangeInput
from .models import FundingProfileInput, GenerateReportInput
from .service import (
    PortfolioAnalysisService,
    PortfolioConflictError,
    PortfolioNotFoundError,
)

PREFIX = "/api/portfolio-analysis"
router = APIRouter(prefix=PREFIX)

IdempotencyKey = Annotated[
    str,
    Header(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$",
        alias="Idempotency-Key",
    ),
]
FundCode = Annotated[str, Field(pattern=r"^[0-9]{6}$")]


class GenerateDailyBriefInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fund_codes: list[FundCode] | None = Field(default=None, min_length=1)


def _service(request: Request) -> PortfolioAnalysisService:
    return request.app.state.portfolio_analysis_service


@router.get("/profile")
def get_profile(request: Request):
    return _service(request).get_profile()


@router.get("/profit-calendar")
def get_profit_calendar(
    request: Request,
    month: str | None = Query(default=None),
    year: int | None = Query(default=None),
    date_basis: str | None = Query(default=None),
):
    try:
        return _service(request).get_profit_calendar(month=month, year=year, date_basis=date_basis)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/profile")
def update_profile(request: Request, payload: FundingProfileInput):
    try:
        return _service(request).save_profile(payload)
    except PortfolioConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/reports")
def list_reports(request: Request):
    return {"items": _service(request).list_reports()}


@router.post("/reports")
def create_report(
    request: Request,
    key: IdempotencyKey,
    payload: GenerateReportInput | None = Body(default=None),
):
    try:
        return _service(request).generate_report(key, payload)
    except PortfolioConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/reports/{report_id}")
def get_report(request: Request, report_id: str):
    try:
        return _service(request).get_report(report_id)
    except PortfolioNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/daily-brief/reports")
def list_daily_briefs(request: Request):
    return {"items": _service(request).list_daily_briefs()}


@router.post("/daily-brief/reports")
def generate_daily_brief(
    request: Request,
    key: IdempotencyKey,
    payload: GenerateDailyBriefInput | None = Body(default=None),
):
    try:
        return _service(request).generate_daily_brief(key, payload.fund_codes if payload else None)
    except PortfolioConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/daily-brief/reports/{report_id}")
def get_daily_brief(request: Request, report_id: str):
    try:
        return _service(request).get_daily_brief(report_id)
    except PortfolioNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/decision/rules")
def get_decision_rules(request: Request):
    return _service(request).decision_rules()


@router.post("/decision/rules")
def change_decision_rules(request: Request, payload: RuleChangeInput):
    try:
        return {"id": _service(request).change_decision_rules(payload)}
    except PortfolioConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/decision/rules/{version_id}/confirm")
def confirm_decision_rules(request: Request, version_id: int):
    try:
        _service(request).confirm_pending_rules(version_id)
        return {"id": version_id}
    except PortfolioConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/decision/reports")
def list_decisions(request: Request):
    return {"items": _service(request).list_decisions()}


@router.post("/decision/reports")
def generate_decision(request: Request, key: IdempotencyKey):
    return _service(request).generate_decision(key)


@router.get("/decision/reports/{report_id}")
def get_decision(request: Request, report_id: str):
    try:
        return _service(request).get_decision(report_id)
    except PortfolioNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/decision/reports/{report_id}/tracking")
def track_report(request: Request, report_id: str, action: Literal["primary", "companion"] = "primary"):
    try:
        return _service(request).track_decision(request.app.state.market_provider.fetch_unit_nav_history,
                                                report_id=report_id, action=action)
    except PortfolioNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/decision/operations/{operation_id}/tracking")
def track_operation(request: Request, operation_id: int):
    try:
        return _service(request).track_decision(request.app.state.market_provider.fetch_unit_nav_history,
                                                operation_id=operation_id)
    except PortfolioNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
