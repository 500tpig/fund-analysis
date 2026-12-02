"""The fixture-only analysis routes are mounted by the local acceptance app."""

from typing import Annotated, Literal

from fastapi import APIRouter, Header, Request
from pydantic import BaseModel, ConfigDict, StringConstraints

from ..simulation.api import _call
from .service import AnalysisService

PREFIX = "/api/simulation/analysis"
router = APIRouter(prefix=PREFIX)
IdempotencyKey = Annotated[str, Header(min_length=1, max_length=128,
                                      pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$",
                                      alias="Idempotency-Key")]


class AnalysisInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: Annotated[str, StringConstraints(pattern=r"^[0-9]{6}$")] | None = None


class FollowUpInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: Literal["pending", "coverage", "drawdown"]


def service_for(request: Request) -> AnalysisService:
    return request.app.state.analysis_service


@router.get("/{account_id}")
def list_reports(request: Request, account_id: str):
    return {"items": service_for(request).reports(account_id)}


@router.post("/{account_id}")
def analyze(request: Request, account_id: str, payload: AnalysisInput, key: IdempotencyKey):
    return _call(lambda: service_for(request).submit(account_id, key, code=payload.code))


@router.get("/{account_id}/{report_id}")
def read_report(request: Request, account_id: str, report_id: str):
    return _call(lambda: service_for(request).report(account_id, report_id))


@router.post("/{account_id}/{report_id}/follow-up")
def follow_up(request: Request, account_id: str, report_id: str, payload: FollowUpInput, key: IdempotencyKey):
    return _call(lambda: service_for(request).submit(account_id, key, parent_id=report_id, topic=payload.topic))
