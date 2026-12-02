"""FastAPI routes for real-account portfolio analysis under /api/portfolio-analysis."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Body, Header, HTTPException, Request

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


def _service(request: Request) -> PortfolioAnalysisService:
    return request.app.state.portfolio_analysis_service


@router.get("/profile")
def get_profile(request: Request):
    return _service(request).get_profile()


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
