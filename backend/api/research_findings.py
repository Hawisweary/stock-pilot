"""研究结论登记表(只读)。数据在 services/research_registry.py,不读库。"""
from __future__ import annotations

from fastapi import APIRouter, Query

router = APIRouter(prefix="/api/research", tags=["research"])


@router.get("/findings")
def findings(area: str | None = Query(None, description="跨资产 / 因子 / 择时 / 策略;不给就全部")):
    from services.research_registry import list_findings

    return list_findings(area)
