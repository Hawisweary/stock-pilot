"""每日把技术因子续进 ArcticDB `factor_tech`(D7 第 2 批)—— 只写 ArcticDB,不写 SQLite,不改任何读取方。

    python scripts/arctic_factor_daily.py              # 每日任务里调用(在 ArcticDB 日线双写之后)
    python scripts/arctic_factor_daily.py --dry-run    # 只算不写,看要补哪几天

- `factor_tech` 还不存在(10 年回算还没跑)→ 直接跳过,返回 0;所以代码先上线、回算后自动开始续
- 读 daily 末日往前 LOOKBACK_DAYS 个自然日(约 520 根 K 线),全市场算一遍(开发机约 30 秒),只追加
  factor_tech 末日之后的日子。420 天不够:停牌一阵的股票凑不满 F018 的 250 根(变空值),ADX 平滑也没收敛
  (第 4 位小数差 1)。开发机真实数据最近 5 天 2.8 万行对回算值:只有 1 个 F013 符号不同(两条均线几乎相等时
  求和顺序不同,向量化版本身就有这处,见 factor_panel 测试说明),其余逐项相同
- 前复权以读入区间内最后一个因子为基准:除 F028 外因子都是比值 / 收益 / 相关,和基准无关;
  F028 用 px_scale 换成当天价格口径 → 追加的值和回算一致,以前的值不用改
最后一行输出一行 JSON 摘要(每日任务日志用)。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config  # noqa: E402
from scripts.arctic_daily_sync import arctic_dir  # noqa: E402
from scripts.arctic_factor_backfill import FACTOR_TECH, META, build  # noqa: E402
from services import arctic_store as st  # noqa: E402
from services import factor_panel as fp  # noqa: E402

LOOKBACK_DAYS = 760


def update(lib, uri=None, dry_run: bool = False) -> dict:
    t0 = time.time()
    if not lib.has_symbol(FACTOR_TECH):
        return {"skipped": f"没有 {FACTOR_TECH}(回算还没跑)"}
    last = st.last_date(FACTOR_TECH, lib)
    dmax = st.last_date(st.DAILY, lib)
    out = {"factor_last": str(last.date()), "daily_last": str(dmax.date()) if dmax is not None else None}
    if dmax is None or dmax <= last:
        return {**out, "appended_days": 0, "secs": round(time.time() - t0, 1)}
    panel, info = build(lib, start=dmax - pd.Timedelta(days=LOOKBACK_DAYS), end=dmax, chunk=1000)
    new = panel[panel.index.get_level_values(0) > last]
    new = new[fp.FACTOR_IDS].astype("float64")
    days = sorted({d.date().isoformat() for d in new.index.get_level_values(0)})
    out.update({"days": days, "rows": len(new),
                "rows_by_day": {d: int((new.index.get_level_values(0) == pd.Timestamp(d)).sum()) for d in days},
                "read_secs": info["read_secs"], "compute_secs": info["compute_secs"]})
    if not dry_run and len(new):
        with st.writer_lock(FACTOR_TECH, uri=uri):
            if st.last_date(FACTOR_TECH, lib) != last:      # 等锁期间别人已经写过
                return {**out, "appended_days": 0, "note": "已被其他进程更新"}
            # append 出的新版本默认不带元数据(12/9 主机 --check 显示"版本 None"):沿用上一版的,没有就用回算口径
            prev = lib.read_metadata(FACTOR_TECH).metadata or {}
            meta = prev if prev.get("version") else {**META, **prev}
            lib.append(FACTOR_TECH, new, metadata=meta, prune_previous_versions=True)
    out["appended_days"] = 0 if dry_run else len(days)
    out["secs"] = round(time.time() - t0, 1)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--uri", default=None)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    uri = a.uri or config.ARCTIC_URI
    p = arctic_dir(uri)
    if p is not None and not p.exists():
        print(json.dumps({"skipped": "没有 ArcticDB 库目录"}, ensure_ascii=False))
        return 0
    lib = st.get_library(st.LIB_CN, uri=uri, create=False)
    print(json.dumps(update(lib, uri=uri, dry_run=a.dry_run), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
