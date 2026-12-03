"""P9 历史行业 / P10 指数历史成分 / 历史 ST:原始文件 → ArcticDB → 按日期查询,盘点和 SQLite 对账。

不联网、不碰真实库:mem:// ArcticDB + 临时目录里按 Tushare 字段造的小 parquet + 临时 SQLite。
"""
from __future__ import annotations

import os
import sqlite3
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

arcticdb = pytest.importorskip("arcticdb")

import scripts.arctic_import_ref as imp  # noqa: E402
from services import cn_reference as ref  # noqa: E402

URI = "mem://"

# index_classify:index_code, industry_name, level, industry_code, is_pub, parent_code, src
CLS21 = [
    ("801010.SI", "农林牧渔", "L1", "110000", "1", "0"),
    ("801016.SI", "种植业", "L2", "110100", "1", "110000"),
    ("850111.SI", "种子", "L3", "110101", "1", "110100"),
    ("801080.SI", "电子", "L1", "270000", "1", "0"),
    ("801081.SI", "半导体", "L2", "270100", "1", "270000"),
    ("850812.SI", "分立器件", "L3", "270102", "1", "270100"),
]
CLS14 = [
    ("801020.SI", "采掘", "L1", "210000", "1", "0"),
    ("801021.SI", "煤炭开采Ⅱ", "L2", "210100", "1", "210000"),
    ("851021.SI", "煤炭开采Ⅲ", "L3", "210101", "1", "210100"),
    ("801080.SI", "电子", "L1", "270000", "1", "0"),          # 与 2021 版同代码同层级:两套都对得上
    ("801081.SI", "半导体", "L2", "270100", "1", "270000"),
    ("850812.SI", "分立器件", "L3", "270102", "1", "270100"),
]
AGRI = ("801010.SI", "农林牧渔", "801016.SI", "种植业", "850111.SI", "种子")
ELEC = ("801080.SI", "电子", "801081.SI", "半导体", "850812.SI", "分立器件")
COAL = ("801020.SI", "采掘", "801021.SI", "煤炭开采Ⅱ", "851021.SI", "煤炭开采Ⅲ")


def member(ts_code, name, codes, in_date, out_date, is_new):
    keys = ["l1_code", "l1_name", "l2_code", "l2_name", "l3_code", "l3_name"]
    return {**dict(zip(keys, codes)), "ts_code": ts_code, "name": name, "in_date": in_date, "out_date": out_date,
            "is_new": is_new}


MEMBER_Y = [
    member("000001.SZ", "平安银行", ELEC, "20210730", None, "Y"),
    member("600000.SH", "浦发银行", AGRI, "20150101", None, "Y"),
    member("000002.SZ", "万科A", ELEC, "20200102", None, "Y"),
    member("000003.SZ", "测试三", AGRI, "20150101", None, "Y"),
]
MEMBER_N = [
    member("000001.SZ", "平安银行", AGRI, "20150101", "20210730", "N"),   # 调出日 = 新行业调入日
    member("000001.SZ", "平安银行", COAL, "20140101", "20211212", "N"),   # 只在 2014 版里对得上
    member("300001.SZ", "特锐德", ELEC, "20160101", "20180630", "N"),     # 调出后没有新行业
    member("000002.SZ", "万科A", AGRI, "20150101", "20200101", "N"),
    member("000002.SZ", "万科A", ELEC, "20200102", None, "Y"),            # 与 member_Y 重复,去重
]
# index_weight:index_code, con_code, trade_date, weight
WEIGHTS = {
    ("000300.SH", "202001"): [("600000.SH", "20200102", 50.0), ("000001.SZ", "20200102", 30.0),
                              ("000002.SZ", "20200102", 20.0),
                              ("600000.SH", "20200123", 50.0), ("000001.SZ", "20200123", 30.0),
                              ("000003.SZ", "20200123", 20.0)],
    ("000300.SH", "202002"): [("600000.SH", "20200228", 40.0), ("000001.SZ", "20200228", 30.0),
                              ("600001.SH", "20200228", 30.0)],
    ("000905.SH", "202001"): [("600000.SH", "20200123", 60.0), ("300001.SZ", "20200123", 40.0)],
}
# namechange:ts_code, name, start_date, end_date, ann_date, change_reason
NC_2016 = [
    ("600001.SH", "邯郸钢铁", "20100101", "20160505", "20100101", "改名"),
    ("600001.SH", "*ST邯钢", "20160506", "20170601", "20160501", "*ST"),
    ("000005.SZ", "世纪星源", "20150101", "20200101", "20150101", "改名"),  # 结束日晚于下一段开始日 → 截断
]
NC_2017 = [
    ("600001.SH", "ST邯钢", "20170602", "20180301", "20170601", "摘星改为ST"),
    ("600001.SH", "邯郸钢铁", "20180302", None, "20180301", "撤销ST"),
    ("600002.SH", "齐鲁石化", "20150610", None, "20150609", "撤销*ST"),   # 最早一条就是摘帽 → 推断之前 *ST
    ("000005.SZ", "*ST星源", "20190101", None, "20181228", "*ST"),
    ("600001.SH", "*ST邯钢", "20160506", "20170601", "20160501", "*ST"),  # 跨年文件重复
]


def write_staging(root, member_y=MEMBER_Y, member_n=MEMBER_N):
    sw = root / "sw"
    sw.mkdir(parents=True)
    cols = ["index_code", "industry_name", "level", "industry_code", "is_pub", "parent_code"]
    for src, rows in (("SW2021", CLS21), ("SW2014", CLS14)):
        pd.DataFrame(rows, columns=cols).assign(src=src).to_parquet(sw / f"classify_{src}.parquet")
    pd.DataFrame(member_y).to_parquet(sw / "member_Y.parquet")
    pd.DataFrame(member_n).to_parquet(sw / "member_N.parquet")
    for (code, ym), rows in WEIGHTS.items():
        d = root / "index_weight" / code
        d.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows, columns=["con_code", "trade_date", "weight"]).assign(index_code=code) \
            .to_parquet(d / f"{ym}.parquet")
    nc = root / "namechange"
    nc.mkdir()
    cols = ["ts_code", "name", "start_date", "end_date", "ann_date", "change_reason"]
    for y, rows in (("2016", NC_2016), ("2017", NC_2017)):
        pd.DataFrame(rows, columns=cols).to_parquet(nc / f"{y}.parquet")
    return root


@pytest.fixture
def lib():
    from arcticdb import LibraryOptions

    ref.clear_cache()
    return arcticdb.Arctic(URI).get_library("cn_market", create_if_missing=True,
                                            library_options=LibraryOptions(dynamic_schema=True))


@pytest.fixture
def staging(tmp_path):
    return write_staging(tmp_path / "staging")


@pytest.fixture
def loaded(lib, staging):
    b = imp.build(staging)
    imp.write(b["frames"], lib, URI)
    return b


# ── 申万行业 ──────────────────────────────────────────────────────────


def test_sw_interval_boundaries(lib, loaded):
    g = lambda code, day: (ref.sw_industry(code, day, lib=lib) or {}).get("l1_name")  # noqa: E731
    assert g("000001", "20210729") == "农林牧渔"
    assert g("000001.SZ", "20210730") == "电子"        # 换行业当天:调入日较晚的一段优先
    assert g("000001", "2021-07-31") == "电子"
    assert g("300001", "20160101") == "电子"           # 调入日当天在内
    assert g("300001", "20180630") == "电子"           # 调出日当天在内(后面没有新行业)
    assert g("300001", "20180701") is None
    assert g("300001", "20151231") is None
    r = ref.sw_industry("000001", "20220101", lib=lib)
    assert r["l3_name"] == "分立器件" and r["out_date"] is None and r["in_date"] == pd.Timestamp("2021-07-30")


def test_sw_src_switch_and_inference(lib, loaded):
    s = loaded["stats"]["sw"]
    assert s["src"] == {"SW2021_only": 4, "SW2014_only": 1, "both_as_SW2021": 4, "unknown_as_SW2021": 0}
    assert s["dup_dropped"] == 1 and s["out_before_in"] == 0
    assert ref.sw_industry("000001", "20200101", src="SW2014", lib=lib)["l1_name"] == "采掘"
    assert ref.sw_industry("000001", "20200101", lib=lib)["l1_name"] == "农林牧渔"
    assert ref.sw_industry("000001", "20211213", src="SW2014", lib=lib) is None
    assert ref.sw_industry("600000", "20200101", src="SW2014", lib=lib) is None
    with pytest.raises(ValueError):
        ref.sw_industry_on("20200101", src="SW2099", lib=lib)


def test_sw_cross_section(lib, loaded):
    on = ref.sw_industry_on("20200101", lib=lib)
    assert on["l1_name"].to_dict() == {"000001.SZ": "农林牧渔", "000002.SZ": "农林牧渔", "000003.SZ": "农林牧渔",
                                       "600000.SH": "农林牧渔"}  # 000002 调出日当天仍是旧行业;300001 已调出
    assert ref.sw_industry_on("20200102", codes=["000002"], lib=lib)["l1_name"].tolist() == ["电子"]


# ── 指数成分 ──────────────────────────────────────────────────────────


def test_index_members_latest_period(lib, loaded):
    m = ref.index_members("000300.SH", "20200122", lib=lib)
    assert m["trade_date"].unique().tolist() == [pd.Timestamp("2020-01-02")]
    assert m["ts_code"].tolist() == ["000001.SZ", "000002.SZ", "600000.SH"]
    m = ref.index_members("000300.SH", "20200123", lib=lib)       # 当天发布的那一期当天就用
    assert m["trade_date"].iloc[0] == pd.Timestamp("2020-01-23") and "000003.SZ" in set(m["ts_code"])
    assert ref.index_members("000300.SH", "20200227", lib=lib)["trade_date"].iloc[0] == pd.Timestamp("2020-01-23")
    far = ref.index_members("000300.SH", "20210601", lib=lib)     # 超过 100 天没有新一期:往前全找
    assert far["trade_date"].iloc[0] == pd.Timestamp("2020-02-28") and len(far) == 3
    assert ref.index_members("000300.SH", "20191231", lib=lib).empty
    z = ref.index_members("000905.SH", "20200201", lib=lib)       # 同一天同一只股票在两个指数里,互不干扰
    assert z.set_index("ts_code")["weight"].to_dict() == {"300001.SZ": 40.0, "600000.SH": 60.0}
    assert ref.index_dates("000300.SH", lib=lib) == [pd.Timestamp(d) for d in ("2020-01-02", "2020-01-23", "2020-02-28")]
    s = loaded["stats"]["index_weight"]["000300.SH"]
    assert s["dates"] == 3 and s["months_with_several_dates"] == 1 and s["missing_months"] == []


# ── ST ────────────────────────────────────────────────────────────────


def test_st_type_of():
    assert [ref.st_type_of(n) for n in ("ST邯钢", "*ST邯钢", "SST前锋", "S*ST前锋", "邯郸钢铁", None, " *st星源")] == [
        "ST", "*ST", "ST", "*ST", "", "", "*ST"]


def test_st_intervals(lib, loaded):
    st_ = lambda d: ref.is_st("600001", d, lib=lib)  # noqa: E731
    assert [st_(d) for d in ("20160505", "20160506", "20170601", "20170602", "20180301", "20180302")] == [
        False, True, True, True, True, False]
    assert ref.is_st("600002.SH", "20150609", lib=lib) and not ref.is_st("600002", "20150610", lib=lib)  # 推断区间
    assert not ref.is_st("000005", "20181231", lib=lib) and ref.is_st("000005", "20190101", lib=lib)    # 截断
    assert not ref.is_st("999999", "20190101", lib=lib)
    assert ref.st_on("20170101", lib=lib) == ["600001.SH"]
    assert ref.name_on("600001", "20170602", lib=lib) == "ST邯钢"
    nc = lib.read(ref.NAMECHANGE).data
    assert nc.loc[nc["ts_code"] == "000005.SZ", "end_date"].iloc[0] == pd.Timestamp("2018-12-31")
    s = loaded["stats"]["namechange"]
    assert s["inferred"] == 1 and s["end_truncated"] == 1 and s["raw_rows"] == 8 and s["rows"] == 8
    inf = nc[nc["source"] == "inferred"].iloc[0]
    assert inf["ts_code"] == "600002.SH" and inf["st_type"] == "*ST" and pd.isna(inf["start_date"])


# ── 导入 / 盘点 / CLI ──────────────────────────────────────────────────


def test_reimport_invalidates_cache(lib, staging, loaded):
    assert ref.sw_industry("300001", "20200101", lib=lib) is None
    extra = MEMBER_Y + [member("300001.SZ", "特锐德", AGRI, "20190101", None, "Y")]
    (staging / "sw" / "member_Y.parquet").unlink()
    pd.DataFrame(extra).to_parquet(staging / "sw" / "member_Y.parquet")
    imp.write(imp.build(staging, ["sw"])["frames"], lib, URI)
    assert ref.sw_industry("300001", "20200101", lib=lib)["l1_name"] == "农林牧渔"


def test_check(lib, staging, loaded, monkeypatch, capsys):
    monkeypatch.setattr(ref, "INDEX_SIZE", {"000300.SH": 3, "000905.SH": 2})
    assert imp.check(staging, lib, day="20200301") == 0
    out = capsys.readouterr().out
    assert "000300.SH 20200301 成分 3 只(取 20200228 那一期)" in out
    monkeypatch.setattr(ref, "INDEX_SIZE", {"000300.SH": 300})
    assert imp.check(staging, lib, day="20200301") == 1                  # 成分数与定义不符
    monkeypatch.setattr(ref, "INDEX_SIZE", {"000300.SH": 3, "000905.SH": 2})
    pd.DataFrame([("600000.SH", "20200331", 100.0)], columns=["con_code", "trade_date", "weight"]) \
        .assign(index_code="000905.SH").to_parquet(staging / "index_weight" / "000905.SH" / "202003.parquet")
    assert imp.check(staging, lib, day="20200301") >= 1                  # 原始文件多出来的没导入
    assert "行数不符" in capsys.readouterr().out


def test_cli_dry_run_and_empty_staging(tmp_path, staging, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["x", "--staging", str(staging), "--dry-run", "--uri", URI])
    assert imp.main() == 0
    out = capsys.readouterr().out
    assert '"sw_member": 8' in out and '"index_weight": 11' in out
    monkeypatch.setattr(sys, "argv", ["x", "--staging", str(tmp_path / "nothing"), "--uri", URI])
    assert imp.main() == 1                                                # 空目录不写库


# ── SQLite 对账 ────────────────────────────────────────────────────────


def make_sqlite(tmp_path):
    path = str(tmp_path / "afr.db")
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE stocks (id INTEGER PRIMARY KEY, code TEXT, name TEXT, is_active INT,
            industry_sw TEXT, industry_sw2 TEXT, industry_sw3 TEXT);
        CREATE TABLE industry_aliases (raw_name TEXT, industry_sw TEXT);
        CREATE TABLE risk_flags (id INTEGER PRIMARY KEY, stock_id INT, flag_date TEXT, flag_type TEXT,
            severity TEXT, detail TEXT, source TEXT);
        CREATE TABLE stock_concept_boards (stock_id INT, bk_code TEXT, name TEXT, type TEXT, fetched_date TEXT,
            source TEXT);
        CREATE TABLE etf_holdings (code TEXT, end_date TEXT, symbol TEXT, ratio REAL, updated_at TEXT);
        INSERT INTO industry_aliases VALUES ('农业', '农林牧渔');
    """)
    conn.executemany("INSERT INTO stocks VALUES (?,?,?,?,?,?,?)", [
        (1, "000001", "平安银行", 1, "电子", "半导体Ⅱ", "半导体"),   # 一致 / 只差后缀 / 用上级填
        (2, "600000", "浦发银行", 1, "农林牧渔", "种植业", "种子"),  # 全一致
        (3, "300001", "特锐德", 1, "电子", "", None),                # 对账日 ArcticDB 没有 / SQLite 空
        (4, "000002", "万科A", 1, "农林牧渔", "种植业", "分立器件"),  # 一二级是以前的行业
        (5, "000003", "测试三", 1, "电子", "半导体", "种子"),         # 解释不了
        (6, "600001", "ST邯钢", 1, "采掘", "", ""),                  # 名称过时;SW2014 口径
        (7, "600002", "齐鲁石化", 1, "农业", "", ""),
        (8, "000005", "*ST星源", 1, "银行", "", ""),                 # 非申万名
        (9, "000009", "*ST新", 0, "", "", ""),                       # namechange 里没有
    ])
    conn.executemany("INSERT INTO risk_flags (stock_id, flag_date, flag_type, detail) VALUES (?,?,?,?)", [
        (6, "2017-07-01", "st", "ST标记: ST邯钢"),
        (6, "2018-03-05", "st", "ST标记: ST邯钢"),   # 3 天前刚摘帽
    ])
    conn.executemany("INSERT INTO stock_concept_boards VALUES (?,?,?,?,?,?)", [
        (8, "885699.TI", "ST板块", "概念", "2021-10-01", "ths"),
        (7, "885699.TI", "ST板块", "概念", "2021-10-01", "ths"),   # 解释不了
        *[(sid, "883300.TI", "沪深300样本股", "概念", "2020-02-10", "ths") for sid in (2, 1, 4, 8)],
    ])
    conn.executemany("INSERT INTO etf_holdings VALUES (?,?,?,?,?)", [
        ("510300", "20200131", "600000.SH", 10.0, ""), ("510300", "20200131", "000005.SZ", 5.0, ""),
    ])
    conn.commit()
    conn.close()
    return path


def test_reconcile(tmp_path, lib, loaded):
    db = make_sqlite(tmp_path)
    r = imp.reconcile(db, lib, day="20211001")
    lv = r["industry"]["by_level"]
    assert lv["l1"]["kinds"] == {"arctic_missing": 4, "stale": 1, "other": 1, "sqlite_empty": 1}
    assert lv["l1"]["match"] == 2 and lv["l1"]["examples_unexplained"] == [["000003.SZ", "电子", "农林牧渔", True]]
    assert lv["l2"]["kinds"]["name_format"] == 1 and lv["l3"]["kinds"]["filled_from_upper"] == 1
    assert lv["l2"]["kinds"]["stale"] == 1 and lv["l2"]["kinds"]["other"] == 1   # 000002 二级是旧行业、000003 二级错
    s = r["st"]
    assert s["stocks_name"]["kinds"] == {"sqlite_st_only:sqlite_name_stale": 1, "sqlite_st_only:no_namechange": 1}
    assert s["risk_flags"]["agree"] == 1 and s["risk_flags"]["kinds"] == {"sqlite_st_only:change_nearby": 1}
    b = s["board_885699.TI_20211001"]
    assert b["kinds"] == {"sqlite_st_only:other": 1} and b["examples_unexplained"][0][:2] == ["600002.SH", "20211001"]
    i = r["index"]["board_883300.TI_20200210"]
    assert i["used_period"] == "20200123" and i["both"] == 2
    assert i["kinds"] == {"sqlite_only:adjacent_period": 1, "sqlite_only:other": 1, "arctic_only:other": 1}
    e = r["index"]["etf_510300_20200131"]
    assert e["kinds"] == {"sqlite_only:other": 1} and e["examples_unexplained"] == [["sqlite_only", "000005.SZ"]]
    assert r["unexplained"]["industry_l1"] == 1 and r["unexplained"]["st_board_885699.TI_20211001"] == 1


def test_classify_industry_alias_and_sw2014():
    k = lambda x, z, **kw: imp.classify_industry(  # noqa: E731
        kw.get("level", 1), x, z, kw.get("upper", []), kw.get("hist", set()), kw.get("old", set()),
        {"农林牧渔", "电子", "采掘"}, {"农业": "农林牧渔"})
    assert k("农业", "农林牧渔") == "alias"
    assert k("采掘", "电子", old={"采掘"}) == "sw2014"
    assert k("银行", "电子") == "non_sw_name"
    assert k(" 电子 ", "电子") == "name_format"
    assert imp.norm_ind("煤炭开采Ⅱ") == "煤炭开采" and imp.norm_ind("白酒III") == "白酒"
