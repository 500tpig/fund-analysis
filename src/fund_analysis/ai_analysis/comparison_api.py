"""Read the isolated comparison and control each account independently."""

from typing import Literal

from fastapi import APIRouter, Header, Request
from starlette.concurrency import run_in_threadpool

from ..simulation.api import _call, _expected_version, _require_key
from .comparison_metrics import comparison_view

PREFIX = "/api/simulation/comparison"
router = APIRouter(prefix=PREFIX)


@router.get("")
def comparison(request: Request) -> dict:
    return _call(lambda: comparison_view(request.app.state.comparison))


@router.post("/{side}/{action}")
async def control(
    request: Request, side: Literal["fixed", "ai"], action: Literal["pause", "resume"],
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
) -> dict:
    key = _require_key(idempotency_key)
    version = await _expected_version(request)
    return await run_in_threadpool(
        _call, lambda: request.app.state.comparison.control(side, action, key, version),
    )
