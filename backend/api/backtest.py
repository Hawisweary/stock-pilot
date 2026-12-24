"""回测系统 API — 统一引擎 + 参数扫描 + 历史"""
import json

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

router = APIRouter(prefix="/api/backtest", tags=["backtest"])


class SaveRunRequest(BaseModel):
    params: dict
    result: dict


@router.get("/run")
def run_backtest_api(
    days: int = Query(90, description="回测交易日数"),
    top_n: int = Query(5, description="持仓数量"),
    lookback: int = Query(20, description="因子/动量窗口"),
    pos_style: str = Query("equal", description="equal|weighted"),
    strategy: str = Query("composite", description="composite|fundamental|...|momentum|factor_combination|F0xx"),
    min_score: float = Query(50, description="最低分"),
    rebalance: str = Query("weekly", description="daily|weekly|monthly"),
    apply_costs: bool = Query(True, description="含交易成本"),
    apply_t1: bool = Query(True, description="T+1"),
    combination_id: int | None = Query(None, description="合成方案 ID（strategy=factor_combination）"),
    save: bool = Query(True, description="保存到历史(默认自动保存)"),
    engine: str = Query("python", description="python|rust"),
    ml_horizon: int | None = Query(None, description="ml_pred 策略预测周期 5/20/60"),
    benchmark_mode: str = Query("auto", description="auto(按策略风格,选了指数股票池就用该指数)|csi300|csi500|csi1000|dividend|equal|index"),
    sector_window: int = Query(5, ge=2, le=20, description="行业轮动回看交易日"),
    exec_mode: str = Query("next_open", description="next_open（T+1 开盘，默认）|close（legacy 当日收盘）"),
    initial_cash: float = Query(100_000, description="初始资金（元）"),
    commission: float | None = Query(None, description="覆盖佣金率（如 0.00025）"),
    slippage: float | None = Query(None, description="覆盖滑点（如 0.001）"),
    stamp_tax: float | None = Query(None, description="覆盖印花税（如 0.0005）"),
    risk_free_rate: float = Query(0.02, description="年化无风险利率，Sharpe 用"),
    universe: str = Query("all", description="股票池:all|csi300|csi500|csi800|csi1000(按当时成分)"),
    volume_cap_pct: float | None = Query(None, gt=0, le=1, description="成交量上限:单只一天最多买到当日成交额的比例(如 0.1),默认关"),
    impact_k: float | None = Query(None, gt=0, le=5, description="冲击成本系数(平方根模型,如 0.5),默认关;未校准"),
):
    from services.backtest_rust_adapter import run_backtest_with_engine

    params = {
        "days": days,
        "top_n": top_n,
        "lookback": lookback,
        "pos_style": pos_style,
        "strategy": strategy,
        "min_score": min_score,
        "rebalance": rebalance,
        "apply_costs": apply_costs,
        "apply_t1": apply_t1,
        "combination_id": combination_id,
        "ml_horizon": ml_horizon,
        "benchmark_mode": benchmark_mode,
        "sector_window": sector_window,
        "exec_mode": exec_mode,
        "initial_cash": initial_cash,
        "commission_override": commission,
        "slippage_override": slippage,
        "stamp_tax_override": stamp_tax,
        "risk_free_rate": risk_free_rate,
        "universe": universe,
        "volume_cap_pct": volume_cap_pct,
        "impact_k": impact_k,
    }
    result = run_backtest_with_engine(params, engine=engine)
    if save and "error" not in result:
        _save(params, result, "single", engine=engine)
    return result


def _save(params: dict, result: dict, run_type: str, engine: str | None = None) -> None:
    """回测成功后自动存历史;保存失败不影响返回结果。"""
    if not isinstance(result, dict) or "error" in result:
        return
    try:
        from services.backtest_engine import save_backtest_run

        rec = save_backtest_run({**params, **({"engine": engine} if engine else {})}, result, run_type=run_type)
        result["saved_run_id"] = rec["id"]
    except Exception as e:  # noqa: BLE001
        result["save_error"] = str(e)[:120]


@router.get("/scan")
def parameter_scan(
    days: int = Query(90),
    strategy: str = Query("composite"),
    top_n_list: str | None = Query(None, description="逗号分隔,如 3,5,8,10,15,20;默认 3,5,8"),
    min_score_list: str | None = Query(None, description="逗号分隔,默认 45,50,55,60"),
    save: bool = Query(True),
):
    from services.backtest_engine import run_parameter_scan

    def _parse(v, cast):
        if not v:
            return None
        try:
            out = [cast(x) for x in v.split(",") if x.strip()]
        except ValueError:
            raise HTTPException(status_code=400, detail=f"参数列表格式不对:{v}")
        if not out or len(out) > 12:
            raise HTTPException(status_code=400, detail="每个参数列表 1–12 个值")
        return out

    tl, ml = _parse(top_n_list, int), _parse(min_score_list, float)
    if len(tl or [3, 5, 8]) * len(ml or [45, 50, 55, 60]) > 48:  # 每组约 3 秒,限制总组数
        raise HTTPException(status_code=400, detail="参数组合最多 48 组")
    r = run_parameter_scan(days=days, strategy=strategy, top_n_list=tl, min_score_list=ml)
    if save:
        _save({"days": days, "strategy": strategy, "top_n_list": tl, "min_score_list": ml}, r, "scan")
    return r


@router.get("/rolling")
def rolling_backtest_api(
    window: int = Query(60),
    step: int = Query(20),
    top_n: int = Query(5),
    min_score: float = Query(50),
    strategy: str = Query("composite"),
    save: bool = Query(True),
):
    from services.backtest_engine import run_rolling_backtest

    r = run_rolling_backtest(
        window=window, step=step, top_n=top_n, min_score=min_score, strategy=strategy
    )
    if save:
        _save({"window": window, "step": step, "top_n": top_n, "min_score": min_score, "strategy": strategy},
              r, "rolling")
    return r


@router.get("/walk-forward")
def walk_forward_api(
    train_days: int = Query(60),
    test_days: int = Query(20),
    top_n: int = Query(5),
    strategy: str = Query("composite"),
    save: bool = Query(True),
):
    from services.backtest_engine import run_walk_forward

    r = run_walk_forward(train_days=train_days, test_days=test_days, top_n=top_n, strategy=strategy)
    if save:
        _save({"train_days": train_days, "test_days": test_days, "top_n": top_n, "strategy": strategy},
              r, "walkforward")
    return r


@router.get("/history")
def backtest_history(limit: int = Query(10)):
    from services.backtest_engine import list_backtest_runs

    return list_backtest_runs(limit=limit)


@router.get("/history/{run_id}")
def backtest_history_detail(run_id: int):
    """单条回测记录:参数、结果(含净值序列)、复现信息(代码版本 / 数据口径)。"""
    from services.backtest_engine import get_backtest_run

    return get_backtest_run(run_id)


@router.post("/history")
def save_backtest_history(req: SaveRunRequest):
    from services.backtest_engine import save_backtest_run

    return save_backtest_run(req.params, req.result)


@router.get("/legacy")
def run_legacy_backtest(
    days: int = Query(60),
    top_n: int = Query(5),
    min_score: int = Query(60),
    pos_style: str = Query("equal"),
):
    from services.backtest_engine import run_backtest

    return run_backtest(
        days=days,
        top_n=top_n,
        min_score=min_score,
        pos_style=pos_style,
        strategy="composite",
        rebalance="daily",
    )
