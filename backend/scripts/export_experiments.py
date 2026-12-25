"""把实验账本导成一份小文件,给 /qlib 页"实验记录""Alpha158 基线"用。

账本(data/experiments/ledger.db)只在开发机,主机没有,所以跟着代码走一份快照:services/experiment_log.json。
只放我们自己算出来的统计(t 值、超额、夏普差),不放行情和财报原始数据。做完新实验、在下面 META 补一条说明后重跑:

    python scripts/export_experiments.py --runs <主检出>/data/experiments          # 写快照
    python scripts/export_experiments.py --runs <主检出>/data/experiments --check  # 只核对快照是不是最新

账本以只读方式打开。同一种做法跑过几次的,取最后一次;一个实验有几版的,取最后一版。
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.experiment_log import PATH  # noqa: E402

BASELINE = "alpha158_lgb"
FIN = {"rev_g": "单季营收同比", "rev_ttm_g": "近四季营收同比", "np_g": "单季净利同比", "np_acc": "净利增速加快", "roe": "净资产收益率",
       "roe_chg": "净资产收益率变化", "gpa": "毛利 ÷ 总资产", "cfo_a": "经营现金流 ÷ 总资产", "accr": "利润里的现金(应计)", "lev": "负债率低"}

# 判定指标 → 画哪几种图。每种:key、名称、单位、门槛线(None = 不画)、怎么从一条试验里取数
VIEWS = {
    "net_excess_t": [("t", "检验值", "", 2.0, lambda m: m.get("net_excess_t")),
                     ("excess", "每年多赚", "%", None, lambda m: m.get("net_excess_ann_pct"))],
    "sharpe_diff": [("sharpe", "夏普高多少", "", "min_diff", lambda m: m.get("sharpe_diff")),
                    ("excess", "每年多赚", "%", None, lambda m: _sub(m.get("ann_pct"), m.get("ann_equal_pct")))],
    "tail_rate_diff": [("tail", "大亏机会高多少", "个百分点", None, lambda m: _mul(m.get("diff"), 100))],
    "resid_ic_t": [("t", "检验值", "", 1.645, lambda m: m.get("resid_ic_t")),
                   ("spread", "最好一组比最差一组,20 天多赚", "%", None, lambda m: _sub(m["quintile_excess_pct"][-1], m["quintile_excess_pct"][0]))],
}

# 个别实验的账本里没存上面那些数,单独写
BY_NAME = {"factor_admission": [("t", "单独看的检验值", "", 1.645, lambda m: m.get("t")),
                                ("resid", "去掉已有因子后还剩", "", 1.645, lambda m: (m.get("resid") or {}).get("t"))]}
BY_NAME["factor_merged"] = BY_NAME["factor_admission"]
_ONE_T = [("t", "检验值", "", 1.645, lambda m: m.get("t"))]
BY_NAME |= {k: _ONE_T for k in ("us_factor_admission", "us_factor_admission_fund", "us_alpha158_admission")}
BY_NAME["us_composite"] = [*_ONE_T, ("excess", "每年多赚", "%", None, lambda m: m.get("net_ann_pct"))]
BY_NAME["forecast_exclude"] = BY_NAME["worst_exclude"] = [
    ("t", "策略平均的检验值", "", 1.645, lambda m: m["策略平均"]["t"]),
    ("excess", "策略平均每年多赚", "%", None, lambda m: m["策略平均"]["diff_ann_pct"]),
    ("pool", "整个股票池每年多赚", "%", None, lambda m: m["股票池"]["diff_ann_pct"])]
BY_NAME["moneyflow"] = [("t", "检验值", "", 1.645, lambda m: m.get("resid_ic_t")),
                        ("best", "最好一组扣费后,每次多赚", "%", None, lambda m: m.get("best_net_pct"))]
BY_NAME["regime"] = [("t", "检验值", "", 1.645, lambda m: m["t"]), ("gain", "每年多赚", "%", None, lambda m: m["gain"])]
BY_NAME["delay_cost"] = [(f"d{k}", f"晚 {k} 天,每年差多少", "%", None, lambda m, k=k: m[f"晚{k}天"]["diff_ann_pct"]) for k in (1, 2, 5)]
FLIP = ("factor_admission", "factor_merged", "us_factor_admission", "us_factor_admission_fund", "us_alpha158_admission")   # 越低越好的翻过来看
SHOW = {"us_alpha158_admission": 20}                # 做法太多的只列前一段最强的几种,总数记在 tried

# 每个实验的白话说明。outcome:没通过 / 通过 / 部分通过 / 只测量(没有门槛的)
META = {
    "reversal_a": {
        "title": "买最近跌得最多的股票", "group": "选股", "outcome": "没通过",
        "rule": "每周换一次,扣掉手续费后跟主池平均比。两段的检验值都要过 2",
        "result": "跌得最多的只多赚一点,换手太勤,手续费基本吃光。有用的信息在另一头:刚涨最多的那批之后明显更差。",
        "next": "不拿来选股。第一版没去掉 ST 股票,已作废,这里是第二版。"},
    "alpha158_lgb": {
        "title": "Alpha158 模型选股", "group": "选股", "outcome": "没通过",
        "rule": "每 20 个交易日选预测最好的 50 只或 100 只,扣掉手续费后跟主池平均比。两段的检验值都要过 2",
        "result": "模型能认出最差的股票,挑不出最好的。后一段赚的主要看从哪天开始算。",
        "next": "不拿来选股,留作基线:新模型要先赢过它。"},
    "exclude_worst": {
        "title": "去掉模型认为最差的股票", "group": "选股", "outcome": "通过",
        "rule": "去掉预测最差的 10% 或 20%,其余平均买,跟不去掉时比。两段的检验值都要过 2",
        "result": "每年多赚 2 到 3 个百分点。只按波动大来去掉的对照组没通过。",
        "next": "想法来自同一段数据,还不算独立证据。要用锁着的最终检验段确认,什么时候用要单独定。"},
    "exclude_on_strategies": {
        "title": "现有策略先去掉最差的股票再选", "group": "选股", "outcome": "部分通过",
        "rule": "四种策略各试三种去法,跟同一策略不去掉时比。12 种一起看,两段的检验值都要过 2",
        "result": "只有动量过了门槛,因为它原来选的 9 成以上正好是模型认为最差的。图上多赚的数很大,是原来的动量亏得太多;去掉以后还是亏钱,也输给主池平均。",
        "next": "不采用。"},
    "crowding_tail": {
        "title": "因子拥挤时更容易大亏吗", "group": "因子", "outcome": "没通过",
        "rule": "拥挤度到 70 以后的 20 个交易日,掉进最差一成的机会是不是比平时高。两段都要显著",
        "result": "前一段明显更高,后一段方向一样但不显著。",
        "next": "拥挤度只在因子页展示,不用来减仓。"},
    "position_sizing": {
        "title": "按风险分配仓位", "group": "仓位和风控", "outcome": "部分通过",
        "rule": "同样的 15 只股票,四种分法跟平均分比。前一段显著、后一段方向相同、回撤都不更大",
        "result": "只有波动倒数过了门槛,每年只多 0.4 到 0.8 个百分点。",
        "next": "提升太小,继续平均分。这个实验登记晚于运行,规则没改过,账本里注明了。"},
    "stop_loss": {
        "title": "加止损划算吗", "group": "仓位和风控", "outcome": "没通过",
        "rule": "四种止损跟不止损比。夏普要高 0.10 以上、前一段显著、后一段方向相同、回撤都不更大",
        "result": "四种止损两段都更差:卖在低点,反弹时不在场,还多付手续费。",
        "next": "不加止损。"},
    "exposure_limits": {
        "title": "限制行业集中和风格偏离", "group": "仓位和风控", "outcome": "没通过",
        "rule": "四种限制跟不限制比。夏普要高 0.10 以上、前一段显著、后一段方向相同、回撤都不更大",
        "result": "走势更贴近大盘,但没有更稳,限了风格以后回撤反而更大。",
        "next": "不加限制。"},
    "earnings_position": {
        "title": "财报前后要不要动仓位", "group": "仓位和风控", "outcome": "没通过",
        "rule": "四种做法跟一直拿着比。夏普要高 0.10 以上、前一段显著、后一段方向相同、回撤都不更大",
        "result": "财报当天波动是平时的 1.4 倍,第二天就恢复。躲开省下的不够付手续费。",
        "next": "照常持有。"},
    "fin_factors": {
        "title": "只用已公布财报的成长和质量因子", "group": "因子", "outcome": "部分通过",
        "rule": "扣掉市值、反转、动量、换手、估值以后,还能不能排出之后 20 个交易日的好坏。12 个一起校正,两段都要过",
        "result": "只有应计两段都过。成长因子前一段很强,后一段变弱。",
        "next": "应计已经包含在质量合成因子里,不单独加。"},
    "factor_admission": {
        "title": "因子库里哪些值得留", "group": "因子", "outcome": "部分通过",
        "rule": "从最强的开始收,和已收下的太像就算重复。单独看两段都要站得住,去掉市值和已收下的因子以后还要有剩",
        "result": "21 个里收下 8 个。其余大多单独看也有用,但说的是同一件事,主要是涨跌幅和均线那几个。",
        "next": "以后做的新因子都先过这一关。现有因子不删,在因子页标出来。"},
    "factor_merged": {
        "title": "合成因子有没有新东西", "group": "因子", "outcome": "没通过",
        "rule": "把低波动、量比、RSI、均线金叉合成一个,和因子库里值得留的 8 个比。过关的条件和那次一样",
        "result": "平均合成的和量比几乎一样。按预测力加权的单独看不错,但去掉已有的因子就没剩了。",
        "next": "不收进因子库。"},
    "strategy_checkup": {
        "title": "现有策略能不能赚钱", "group": "选股", "outcome": "没通过",
        "rule": "扣掉费用后要比整个股票池平均买多赚,不算费用时还要比同样只数随便挑的强。两段都要做到",
        "result": "8 个都没过。追涨的动量和行业轮动差得最多,只有买高股息的两段都没输给股票池,但也可能是运气。",
        "next": "这些策略只当学习和对照,不拿来真买。要不要停掉在用的模拟组合,由你定。"},
    "worst_exclude": {
        "title": "财报最差的、刚涨太多的不买", "group": "选股", "outcome": "部分通过",
        "rule": "选股前先去掉,扣掉手续费后跟不去掉时比。三种去法一起校正,两段都要多赚,而且不像是运气",
        "result": "近 20 日涨得最多的 5% 不买,过了:整个股票池每年多赚 0.9% 和 1.8%。策略那边的好处主要来自双均线一个。只去掉财报质量最差的两成,后一段没站住。",
        "next": "当作以后新选股方法的默认条件。现有策略去掉以后大多仍输给股票池平均,不为它改。"},
    "forecast_exclude": {
        "title": "业绩预告最差的不买", "group": "选股", "outcome": "没通过",
        "rule": "预告排在最差两成的公司 60 个交易日内不买,跟不去掉时比。两段都要多赚,而且不像是运气",
        "result": "方向是对的,但每年只多赚 0.2% 到 0.6%,分不清是不是运气。",
        "next": "不采用。业绩公布这条线到此为止。"},
    "delay_cost": {
        "title": "晚一天成交会少赚多少", "group": "仓位和风控", "outcome": "只测量",
        "rule": "同一份名单,正常是次日开盘买,这里再晚 1、2、5 个交易日。只对晚 1 天下结论,八种策略一起校正",
        "result": "没有哪种策略明显怕晚一天。买高股息和财报质量好的,晚几天几乎没差别。动量和行业轮动晚了反而亏得少,因为它们刚买进的头几天跌得最多。",
        "next": "不用为了抢时间改执行方式。"},
    "moneyflow": {
        "title": "主力资金净流入有没有用", "group": "因子", "outcome": "没通过",
        "rule": "资金流先去掉同期涨跌和市值这些,再看能不能排出之后 1、5、20 个交易日的好坏。方向由前一段定,15 种一起校正,扣掉手续费后两段都要赚",
        "result": "大单加超大单净流入,2022 年以前流入多的略好,2023 年起反过来,流入多的更差。按主动买卖算的净流入两段方向一致,但最好的一组 20 天只多赚约 0.15%,付不起手续费。",
        "next": "不拿来选股。V5 的资金面用了这个指标,留给以后裁决 V5 时参考。"},
    "regime": {
        "title": "看市场状态调仓位、换策略", "group": "仓位和风控", "outcome": "没通过",
        "rule": "每天只用当时知道的数据判断上涨、震荡、下跌、高波动。调仓位的跟同样平均仓位但不动的比,换策略的跟 7 个策略平均比。一起校正,两段都要多赚",
        "result": "四种判断方法都没过,均线、动量、机器学习这些对照也没过。现在线上用的规则,前一段每年多赚 2.3%,后一段少赚 5.8%。按状态换策略,没有稳定强过干脆不看状态。",
        "next": "市场状态只用来描述现在的环境,不拿来定仓位或选策略。不看状态那一行两段都多赚,是因为 7 个策略的平均被动量拖垮了,跟股票池平均比没有优势,不算通过。"},
    "earnings_drift": {
        "title": "财报公布后会不会继续涨", "group": "因子", "outcome": "没通过",
        "rule": "公布后 20 个交易日,超预期最多的一组扣掉手续费后还要多赚。两段都要过",
        "result": "能排出好坏,但最好的一组 20 天只多赚 0.1% 到 0.3%,不够付手续费。",
        "next": "不拿来选股。"},
    "earnings_alerts": {
        "title": "业绩预告公布后会不会继续涨", "group": "因子", "outcome": "没通过",
        "rule": "和财报那次同一套,加上预告和快报",
        "result": "效果比正式财报大,但扣掉手续费后,后一段还是亏的。",
        "next": "不拿来选股。"},
    "us_factor_admission": {
        "title": "美股:13 个价格和成交类因子", "group": "美股", "outcome": "没通过",
        "rule": "标普 500 里,能不能排出之后 20 个交易日的好坏。一起校正,两段都要过",
        "result": "一个都没留下。", "next": "先放下美股选股。"},
    "us_factor_admission_fund": {
        "title": "美股:15 个财报因子", "group": "美股", "outcome": "没通过",
        "rule": "和价格类那次同一套。财报用首次公布的数,公布后的下一个交易日才能用",
        "result": "一个都没留下,其中一个因为数据不够没法判。", "next": "先放下美股选股。"},
    "us_alpha158_admission": {
        "title": "美股:Alpha158 逐个看", "group": "美股", "outcome": "没通过",
        "rule": "和前两批同一套,157 个一起校正",
        "result": "单独看前一段有 41 个像是有用,一起校正后一个不剩,最靠前的几个后一段多数反过来。",
        "next": "先放下美股选股。"},
    "us_composite": {
        "title": "美股:把因子合起来", "group": "美股", "outcome": "没通过",
        "rule": "七种合法,每年重新训练,只预测没见过的年份。排序和扣掉手续费后的收益两段都要过",
        "result": "七种都没过。", "next": "先放下美股选股。以后要做,改看中小盘,配合财报事件。"},
}


def label(experiment: str, variant: str) -> str:
    """账本里的做法简称 → 页面上的说法。"""
    if experiment == "exclude_on_strategies":                      # 动量5·模型10%
        strat, how = variant.split("·")
        n = re.search(r"\d+$", strat).group()
        return f"{strat[:-len(n)]}前 {n},去掉{'波动最大' if how.startswith('高波动') else '模型最差'} {how.lstrip('模型高波动')}"
    if experiment == "reversal_a":
        m = re.fullmatch(r"门槛(\d+)前10", variant)
        return {"模拟盘口径": "20 日跌 20% 以上,前 10(模拟盘)"}.get(variant) or (
            f"20 日跌 {m[1]}% 以上,前 10" if m else re.sub(r"(\d+)日跌幅前(\d+)", r"\1 日跌最多的前 \2", variant))
    if experiment == "exclude_worst":
        return {"模型去掉最差10%": "去掉模型最差的 10%", "模型去掉最差20%": "去掉模型最差的 20%", "高波动去掉10%": "去掉波动最大的 10%(对照)"}[variant]
    if experiment == "factor_merged":
        return {"equal": "四个平均", "ic_ir": "按预测力加权"}[variant]
    if experiment == "strategy_checkup":
        from scripts.strategy_checkup import LABEL
        return LABEL[variant]
    if experiment == "factor_admission":
        from scripts.factor_admission import LABEL
        return LABEL[variant]
    if experiment == "delay_cost":
        from scripts.strategy_checkup import LABEL
        return {"质量前50": "财报质量最好的 50 只"}.get(variant) or LABEL[variant]
    if experiment == "us_factor_admission":
        from services.us_factors import FACTORS
        return FACTORS[variant][0]
    if experiment == "us_factor_admission_fund":
        from services.us_fundamentals import FACTORS
        return FACTORS[variant][0]
    if experiment == "moneyflow":
        n, h = variant.split("·")
        k = {"主力1日": "主力当天", "主力5日": "主力近 5 日", "主力20日": "主力近 20 日", "超大单5日": "超大单近 5 日", "主动净流入5日": "主动买卖近 5 日"}[n]
        return f"{k},看之后 {h[:-1]} 天"
    if experiment in ("worst_exclude", "forecast_exclude"):
        return {"质量最差两成": "财报质量最差的两成", "涨最多的5%": "近 20 日涨最多的 5%", "净利最差两成": "预告净利最差的两成", "跳空最差两成": "公布当天跌得最多的两成"}.get(variant, variant)
    if experiment == BASELINE:
        return variant.replace("前", "预测最好的前 ") + " 只"
    return FIN.get(variant, variant) if experiment == "fin_factors" else variant


def _sub(a, b):
    return None if a is None or b is None else round(a - b, 3)


def _mul(a, k):
    return None if a is None else round(a * k, 2)


def _passed(trial: dict, runs: Path) -> bool:
    """框架跑的实验,判定在 result.json;单独脚本跑的,判定写在账本的 conclusion 里。"""
    if trial["conclusion"]:
        return trial["conclusion"].startswith(("通过", "收下"))
    return bool(json.loads((runs / trial["run_id"] / "result.json").read_text())["verdict"][trial["variant"]]["pass"])


def build(root: Path) -> dict:
    conn = sqlite3.connect(f"file:{root / 'ledger.db'}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        specs = conn.execute("SELECT * FROM specs ORDER BY registered_at, experiment, version").fetchall()
        trials = [dict(r) for r in conn.execute("SELECT * FROM trials ORDER BY id")]
        finals = conn.execute("SELECT experiment, COUNT(*) n FROM final_uses GROUP BY 1").fetchall()
    finally:
        conn.close()
    latest = {s["experiment"]: s for s in specs}
    lost = sorted(set(latest) - set(META))
    if lost:
        raise SystemExit(f"这些实验在 META 里没有说明,先补上:{lost}")
    out = []
    for name, s in latest.items():
        spec, runs = json.loads(s["spec_json"]), root / "runs"
        mine = {}
        for t in trials:                                           # 后面的盖掉前面的 = 取最后一次
            if t["experiment"] == name and t["version"] == s["version"]:
                mine.setdefault(t["variant"], {})[t["segment"]] = t
        views = BY_NAME.get(name) or VIEWS[spec["primary_metric"]]
        variants = []
        for v, seg in mine.items():
            m = {k: json.loads(t["metrics_json"]) for k, t in seg.items()}
            if name in FLIP and m["train"].get("ic") is not None and m["train"]["ic"] < 0:       # 方向由前一段定
                for x in m.values():
                    x["t"] = None if x.get("t") is None else -x["t"]
                    if x.get("resid"):
                        x["resid"]["t"] = -x["resid"]["t"]
            variants.append({"name": label(name, v), "passed": _passed(seg["valid"], runs) and _passed(seg["train"], runs),
                             "values": {key: [x if x is None else round(x, 3) for x in (get(m["train"]), get(m["valid"]))] for key, _, _, _, get in views}})
        tried = len(variants)
        if name in SHOW:
            variants = sorted(variants, key=lambda v: -abs(v["values"]["t"][0] or 0))[:SHOW[name]]
        out.append({
            "id": name, "tried": tried, "version": s["version"], "date": s["registered_at"][:10], **META[name], "question": spec["question"],
            "periods": {k: spec["periods"][k] for k in ("train", "valid")},
            "views": [{"key": k, "label": lb, "unit": u, "threshold": spec["rule"].get(th) if isinstance(th, str) else th}
                      for k, lb, u, th, _ in views],
            "variants": variants})
    base = latest[BASELINE]
    rows = [t for t in trials if t["experiment"] == BASELINE and t["version"] == base["version"]]
    picks = [{"name": label(BASELINE, t["variant"]), "segment": t["segment"],
              **{k: json.loads(t["metrics_json"])[k] for k in ("net_excess_ann_pct", "net_excess_t", "by_start_min", "by_start_max", "turnover", "ic")}}
             for t in rows]
    deciles = json.loads((root / "runs" / rows[-1]["run_id"] / "deciles.json").read_text())
    out.sort(key=lambda e: e["date"], reverse=True)
    return {"asof": max(t["created_at"][:10] for t in trials), "experiments": out,
            "runs": len({t["run_id"] for t in trials}), "final_uses": sum(r["n"] for r in finals),
            "final_from": json.loads(base["spec_json"])["periods"]["final"][0],
            "baseline": {"id": BASELINE, "deciles": deciles, "picks": picks}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs", type=Path, required=True, help="放 ledger.db 和 runs/ 的目录")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    text = json.dumps(build(a.runs), ensure_ascii=False, indent=1) + "\n"
    if a.check:
        same = PATH.exists() and PATH.read_text(encoding="utf-8") == text
        print("快照是最新的" if same else "快照过期,重跑一次不带 --check")
        return 0 if same else 1
    PATH.write_text(text, encoding="utf-8")
    d = json.loads(text)
    print(f"{PATH.name}:{len(d['experiments'])} 个实验,{sum(len(e['variants']) for e in d['experiments'])} 种做法,{len(text) // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
