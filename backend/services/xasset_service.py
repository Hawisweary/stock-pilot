"""D30 跨资产页面(只读版):按需从外部接口取序列,文件缓存,不写库。

正式版(D30 第 1 项)要等主机建 ArcticDB `xasset` 库每晚增量;在那之前页面用这个只读版:
  - 序列定义读 backend/xasset_map.yaml(和研究脚本同一份)
  - 第一次打开(北京时间每天一次)并发拉取,存 data/cache/xasset.json;之后直接读缓存。force=1 强制重拉
  - 每个序列:最新值和日期、日 / 5 日 / 20 日变化、近 1 年分位、近 3 年日线(详情图用)、是否过期
  - 研究里样本外通过的 3 个信号,显示"昨晚 / 最近一天"的信号值和历史分位(只展示,不择时)

数据只能自用,不能再分发。
"""
from __future__ import annotations

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
MAP = Path(__file__).resolve().parents[1] / "xasset_map.yaml"
CACHE = ROOT / "data" / "cache" / "xasset.json"
EXTERNAL = ROOT / "data" / "external"
HISTORY_DAYS = 3 * 366
STALE_DAYS = {"default": 5, "akshare_wci": 12}  # 周度序列放宽
_LOCK = threading.Lock()

CATEGORIES = [  # (类别, 序列 id)
    ("航运", ["bdi", "bdti", "bcti", "wci", "ec"]),
    ("国内商品期货", ["cu", "al", "au", "lc", "si", "rb", "iore", "jm", "j", "sc", "lh", "m"]),
    ("海外商品 / 行业 ETF", ["wti", "hg", "gc", "hrc", "xle", "copx", "gdx", "lit", "soxx"]),
    ("加密", ["btc", "eth", "doge", "sol", "stable", "fng"]),
    ("波动率 / 地缘", ["vix", "gpr", "gpr_act", "gpr_threat"]),
]

# xasset_linkage_study.py:发现段 2015–2021 BH q < 0.10 且验证段 2022 起同向 t > 1.645。
# 2026-12-10 主机按当月申万(sw_member,无前视)重跑,下面 4 个都通过;t 值:A 股组取主机,美股组两边一样
VALIDATED = [
    {"x": "xle", "target": "A 股石油石化", "direction": "+",
     "text": "美股能源 ETF 昨晚涨跌 → A 股石油石化今天开盘买到收盘的超额同向", "t": "发现 4.53 / 验证 3.17(开发机);主机按当月申万也通过"},
    {"x": "gc", "target": "A 股贵金属", "direction": "−",
     "text": "COMEX 黄金昨晚涨跌 → A 股贵金属今天开盘冲高、盘中回吐(反向)", "t": "发现 −4.38 / 验证 −3.37"},
    {"x": "bdi", "target": "美股干散货船 SBLK / GNK", "direction": "+",
     "text": "BDI 当天涨跌 → 美股干散货船下一交易日开盘后超额同向", "t": "发现 3.09 / 验证 1.95"},
    {"x": "vix", "target": "标普 500 ETF SPY", "direction": "+",
     "text": "VIX 当天上升 → SPY 下一交易日开盘买到收盘偏强(恐慌后反弹);验证段刚过门槛", "t": "发现 4.17 / 验证 1.65"},
]
NOTE = ("研究信号只经过一次样本切分验证(主机已按当月申万行业重跑确认),只作参考,不构成买卖建议。"
        "数据来自 akshare / yfinance 等公开接口,只能自用。")


def _bj_today() -> str:
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")


def _load_map() -> dict:
    import yaml

    return yaml.safe_load(MAP.read_text(encoding="utf-8"))


def _gpr_file() -> Optional[str]:
    fs = sorted(EXTERNAL.glob("data_gpr_daily*.xls*")) + sorted(EXTERNAL.glob("gpr*.xls*"))
    return str(fs[-1]) if fs else None


def series_stats(s: pd.Series, kind: str, source: str, today: Optional[pd.Timestamp] = None) -> dict:
    """单个序列的展示统计(纯函数,可单测)。"""
    s = s.dropna().sort_index()
    s = s[~s.index.duplicated(keep="last")]
    if s.empty:
        return {"error": "没有数据"}
    today = today or pd.Timestamp(_bj_today())
    last_d, last_v = s.index[-1], float(s.iloc[-1])

    def chg(n: int) -> Optional[float]:
        if len(s) <= n:
            return None
        prev = float(s.iloc[-1 - n])
        if kind == "level" or prev == 0:
            return round(last_v - prev, 2)
        return round((last_v / prev - 1) * 100, 2)

    yr = s[s.index > last_d - pd.Timedelta(days=365)]
    pct = float((yr < last_v).mean()) if len(yr) > 20 else None
    stale_lim = STALE_DAYS.get(source.split(":")[0], STALE_DAYS["default"])
    age = int((today - last_d.normalize()).days)
    hist = s[s.index > last_d - pd.Timedelta(days=HISTORY_DAYS)]
    return {
        "last_date": str(last_d.date()), "last": round(last_v, 4),
        "chg_1": chg(1), "chg_5": chg(5), "chg_20": chg(20),
        "chg_unit": "点" if kind == "level" else "%",
        "pct_1y": round(pct, 3) if pct is not None else None,
        "age_days": age, "stale": age > stale_lim,
        "history": [[str(d.date()), round(float(v), 4)] for d, v in hist.items()],
    }


def _signal_now(stats: dict) -> Optional[dict]:
    """最近一天的涨跌(%)和它在近 3 年日涨跌里的分位。"""
    h = stats.get("history") or []
    if len(h) < 60:
        return None
    v = pd.Series([x[1] for x in h], index=pd.to_datetime([x[0] for x in h]))
    r = v.pct_change().dropna() * 100
    last = float(r.iloc[-1])
    return {"date": str(r.index[-1].date()), "chg_pct": round(last, 2), "pct": round(float((r.abs() < abs(last)).mean()), 3)}


def compute() -> dict:
    from services.xasset_data import load_series

    m = _load_map()
    series = m["series"]
    gpr = _gpr_file()
    ids = [i for _, g in CATEGORIES for i in g if i in series]

    def one(sid: str) -> tuple[str, dict]:
        meta = series[sid]
        base = {"id": sid, "name": meta["name"], "kind": meta["kind"], "source": meta["source"].split(":")[0]}
        try:
            s = load_series(meta["source"], gpr, None)
            if s is None:
                return sid, {**base, "error": "本地没有 GPR 文件(data/external/),跳过"}
            return sid, {**base, **series_stats(s, meta["kind"], meta["source"])}
        except Exception as e:  # noqa: BLE001
            return sid, {**base, "error": f"{type(e).__name__}: {str(e)[:120]}"}

    with ThreadPoolExecutor(max_workers=6) as ex:
        res = dict(ex.map(one, ids))
    pairs: dict = {}
    for p in m.get("pairs", []):
        pairs.setdefault(p["x"], []).append({"group": p["g"], "sign": p["sign"]})
    for sid, r in res.items():
        r["pairs"] = pairs.get(sid, [])
    signals = []
    for v in VALIDATED:
        st = res.get(v["x"]) or {}
        signals.append({**v, "name": st.get("name"), "now": _signal_now(st), "stale": st.get("stale")})
    return {
        "as_of": _bj_today(), "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "categories": [{"name": c, "series": [res[i] for i in g if i in res]} for c, g in CATEGORIES],
        "signals": signals, "note": NOTE,
        "errors": sum(1 for r in res.values() if r.get("error")),
    }


def get_xasset(force: bool = False) -> dict:
    with _LOCK:
        if not force and CACHE.exists():
            try:
                d = json.loads(CACHE.read_text(encoding="utf-8"))
                if d.get("as_of") == _bj_today():
                    return d
            except Exception:  # noqa: BLE001
                pass
        d = compute()
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, CACHE)
        return d


def summary(d: dict) -> dict:
    """去掉长历史(总览用);详情按 id 取 history。"""
    out = {k: v for k, v in d.items() if k != "categories"}
    out["categories"] = [{"name": c["name"], "series": [
        {**{k: v for k, v in s.items() if k != "history"},
         "spark": [x[1] for x in (s.get("history") or [])[-250:]][::3]} for s in c["series"]]} for c in d["categories"]]
    return out


def history(d: dict, sid: str) -> Optional[dict]:
    for c in d["categories"]:
        for s in c["series"]:
            if s["id"] == sid:
                return s
    return None

