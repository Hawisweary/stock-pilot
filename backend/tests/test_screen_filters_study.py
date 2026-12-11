import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import screen_filters_study as sf  # noqa: E402


def test_drop_worst_keeps_missing_quality_and_drops_bottom():
    member = pd.DataFrame({"A": [1.0], "B": [1.0], "C": [1.0], "D": [np.nan], "E": [1.0]}, index=["d1"])
    qual = pd.DataFrame({"A": [-2.0], "B": [0.0], "C": [1.0], "D": [-9.0], "E": [np.nan]}, index=["d1"])
    out = sf.drop_worst(member, qual, 0.5)  # 分位按全股票池(含不在组合里的 D)算:中位 -1
    assert out.loc["d1"].dropna().index.tolist() == ["B", "C", "E"]  # A 最差被去掉;E 缺质量分保留


def test_nw_mean_t_sign():
    rng = np.random.default_rng(0)
    x = rng.normal(0.001, 0.01, 2000)
    assert sf.nw_mean_t(x) > 2 and sf.nw_mean_t(-x) < -2
    assert np.isnan(sf.nw_mean_t(x[:10]))
