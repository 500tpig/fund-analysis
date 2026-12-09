"""Isolated local server fixture for browser acceptance of /holdings?view=analysis.

Uses strictly sanitized sample data in a temporary directory, never touching
data/fund_analysis.db or data/simulation.db.
"""

from __future__ import annotations

import argparse
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import uvicorn

from fund_analysis.portfolio_advisor.models import FundingProfileInput
from fund_analysis.portfolio_advisor.service import PortfolioAnalysisService
from fund_analysis.portfolio_advisor.stub_model import PublicModelReply
from fund_analysis.simulation.service import SimulationService
from fund_analysis.simulation.store import SimulationStore
from fund_analysis.web.app import create_app
from test_cash_ledger import _stage13_sanitized_profile_no_intents
from test_portfolio_advisor import (
    SHANGHAI_T1,
    SHANGHAI_T2,
    _sanitized_handoff_profile,
    _seed_sanitized_main_db,
)


def build_fixture_app(root: Path, *, mode: str = "ok", profile_kind: str = "handoff"):
    main_db = root / "fund_analysis.db"
    sim_db = root / "simulation.db"
    _seed_sanitized_main_db(main_db)
    sim = SimulationService(SimulationStore(sim_db, environment="fixture"))
    sim.create_account("fixture-pa-browser-init")

    clock_state = [SHANGHAI_T1]

    async def failing_model(_payload: dict) -> PublicModelReply:
        raise RuntimeError("simulated stub failure")

    kwargs = {"clock": lambda: clock_state[0]}
    if mode == "fail":
        kwargs["model"] = failing_model

    svc = PortfolioAnalysisService(main_db, simulation_db_path=sim_db, **kwargs)
    profile_payload = (
        _stage13_sanitized_profile_no_intents()
        if profile_kind == "stage13"
        else _sanitized_handoff_profile()
    )
    svc.save_profile(FundingProfileInput(**profile_payload))
    svc.generate_report("seed-report-1")
    clock_state[0] = SHANGHAI_T2
    # 恢复实时/推进时钟，方便页面点击「重新分析」生成不同时间点的新快照
    svc.clock = lambda: datetime.now(timezone.utc)

    return create_app(
        db_path=main_db,
        simulation_db_path=sim_db,
        portfolio_analysis_service=svc,
    ), main_db, sim_db


def main() -> None:
    parser = argparse.ArgumentParser(description="Run isolated sanitized portfolio analysis server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8769)
    parser.add_argument("--mode", choices=("ok", "fail"), default="ok")
    parser.add_argument("--profile", choices=("handoff", "stage13"), default="handoff")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="fund-pa-fixture-") as tmp:
        app, _, _ = build_fixture_app(Path(tmp), mode=args.mode, profile_kind=args.profile)
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
