"""研究结论登记表(只读)。数据在 services/research_registry.py,不读库。"""
from __future__ import annotations

from fastapi import APIRouter, Query

router = APIRouter(prefix="/api/research", tags=["research"])


@router.get("/findings")
def findings(area: str | None = Query(None, description="跨资产 / 因子 / 择时 / 策略;不给就全部")):
    from services.research_registry import list_findings

    return list_findings(area)


@router.get("/experiments")
def experiments():
    """做过的选股 / 因子 / 仓位实验,和 Alpha158 基线(开发机实验账本的快照)。"""
    from services.experiment_log import load

    return load()


@router.get("/strategies")
def strategy_checkup():
    """策略体检(D3):只靠行情的 8 个策略和整个股票池、和瞎选比。读跟着代码走的快照。"""
    import json
    from pathlib import Path

    return json.loads(Path(__file__).resolve().parents[1].joinpath("services", "strategy_checkup.json").read_text(encoding="utf-8"))
