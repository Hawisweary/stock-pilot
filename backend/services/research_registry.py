"""研究结论登记表(界面 v3 · 研究 › 研究结论)。

只放已经做完、数字写进 docs/重构清单.md 的结论;每条注明出处小节,数字照抄,不在这里重算。
新结论做完后在这里加一条(和清单同一次提交),页面自动出现。

字段:
- verdict:通过 / 未通过 / 待定
    通过   = 按该研究事先定的门槛过了(跨资产:发现段 BH q < 0.10 且验证段同向 t > 1.645;因子:D15 体检 NW t > 2 且扣基线仍显著)
    未通过 = 没过门槛,或样本外消失
    待定   = 数据不够长 / 只在开发机旧数据上看过,不下结论
- use:现在怎么用 —— 已上线展示 / 候选,待 Harry 定 / 不用
- t:用来画森林图的 t 值点。kind:disc 发现段、val 验证段、full 全样本(没有切分)
- host:主机正式库是否复跑确认过
"""
from __future__ import annotations

VERDICTS = ("通过", "未通过", "待定")
USES = ("已上线展示", "候选,待 Harry 定", "不用")
AREAS = ("跨资产", "因子", "择时", "策略")
T_KINDS = ("disc", "val", "full")

FINDINGS: list[dict] = [
    # ── 跨资产(D30 第 3 项;发现段 2015–2021,验证段 2022 起;次日开盘买)──
    {
        "id": "xasset-xle", "area": "跨资产", "title": "美股能源 XLE → A 股石油石化",
        "question": "XLE 隔夜涨,A 股石油石化第二天开盘买到收盘会不会偏强?",
        "verdict": "通过", "use": "已上线展示", "host": True,
        "t": [{"kind": "disc", "v": 4.53}, {"kind": "val", "v": 3.17}],
        "numbers": "发现 t 4.53 / 验证 t 3.17,BH q 0.0006;主机按当月申万行业重跑也通过",
        "note": "跨资产页只展示最近一天的涨跌和分位,不择时、不进评分。",
        "date": "2026-12-10", "source": "重构清单 D30 三 b / 三 b2", "page": "/global#xasset",
    },
    {
        "id": "xasset-gold", "area": "跨资产", "title": "COMEX 黄金 → A 股贵金属(反向)",
        "question": "黄金隔夜涨,A 股贵金属第二天是不是开盘冲高、盘中回吐?",
        "verdict": "通过", "use": "已上线展示", "host": True,
        "t": [{"kind": "disc", "v": -4.38}, {"kind": "val", "v": -3.37}],
        "numbers": "主机:发现 t −4.38 / 验证 t −3.37(开发机 −3.79 / −3.12);沪金、美股金矿方向一致",
        "note": "方向是反的:开盘高开,盘中回落。",
        "date": "2026-12-10", "source": "重构清单 D30 三 b / 三 b2", "page": "/global#xasset",
    },
    {
        "id": "xasset-bdi", "area": "跨资产", "title": "BDI 运价 → 美股干散货船 SBLK / GNK",
        "question": "波罗的海干散货指数涨,干散货船股第二天会不会跟?",
        "verdict": "通过", "use": "已上线展示", "host": True,
        "t": [{"kind": "disc", "v": 3.09}, {"kind": "val", "v": 1.95}],
        "numbers": "发现 t 3.09 / 验证 t 1.95,BH q 0.019",
        "note": "A 股航运没过(见下一条),美股更强。",
        "date": "2026-12-10", "source": "重构清单 D30 三 b / 三 b2", "page": "/global#xasset",
    },
    {
        "id": "xasset-vix", "area": "跨资产", "title": "VIX → SPY(恐慌后反弹)",
        "question": "VIX 当天上升,SPY 第二天开盘买到收盘会不会偏强?",
        "verdict": "通过", "use": "已上线展示", "host": True,
        "t": [{"kind": "disc", "v": 4.17}, {"kind": "val", "v": 1.65}],
        "numbers": "主机:发现 t 4.17 / 验证 t 1.65(门槛 1.645,刚过);开发机验证 1.61 没过",
        "note": "验证段刚过门槛,最不稳的一条;20 日期限验证 t 只有 0.46。",
        "date": "2026-12-10", "source": "重构清单 D30 三 b2", "page": "/global#xasset",
    },
    {
        "id": "xasset-crypto", "area": "跨资产", "title": "加密货币 20 日反转 → A 股数字货币概念",
        "question": "比特币 / 以太坊过去 20 天跌得多,数字货币概念股之后会不会反弹?",
        "verdict": "未通过", "use": "不用", "host": True,
        "t": [{"kind": "disc", "v": -4.13}, {"kind": "val", "v": -0.12}],
        "numbers": "发现 t −4.13(BTC)/ −3.52(ETH),验证 t −0.12 / −0.11",
        "note": "2022 年以后消失了;发现段很强也不能用。",
        "date": "2026-12-10", "source": "重构清单 D30 三 b / 三 b2", "page": None,
    },
    {
        "id": "xasset-bdi-cn", "area": "跨资产", "title": "BDI 运价 → A 股航运",
        "question": "BDI 涨,A 股航运第二天会不会跟?",
        "verdict": "未通过", "use": "不用", "host": True,
        "t": [{"kind": "disc", "v": 1.28}, {"kind": "val", "v": 1.97}],
        "numbers": "发现 t 1.28(BH q 0.52)/ 验证 t 1.97",
        "note": "发现段就不显著,验证段好看不算数。",
        "date": "2026-12-10", "source": "重构清单 D30 三 b", "page": None,
    },
    {
        "id": "xasset-wti", "area": "跨资产", "title": "WTI 原油 → A 股石油石化",
        "question": "原油隔夜涨,A 股石油石化第二天会不会跟?",
        "verdict": "未通过", "use": "不用", "host": True,
        "t": [{"kind": "val", "v": 0.88}],
        "numbers": "验证 t 0.88",
        "note": "同一个行业,用 XLE 做信号能过,用原油不行。",
        "date": "2026-12-10", "source": "重构清单 D30 三 b", "page": None,
    },
    {
        "id": "xasset-gpr", "area": "跨资产", "title": "地缘政治风险指数 GPR → A 股各行业",
        "question": "地缘风险升高,哪些行业会受影响?",
        "verdict": "未通过", "use": "不用", "host": True,
        "t": [],
        "numbers": "所有行业、所有期限都不显著(开发机和主机一致)",
        "note": "直接做因子没用,可以留作大盘环境的说明变量。",
        "date": "2026-12-10", "source": "重构清单 D30 三 b2", "page": None,
    },
    # ── 因子(D29.3 / D29.4,D15 体检:20 日 IC、NW t、扣 5 个基线因子后的残差)──
    {
        "id": "factor-quality", "area": "因子", "title": "财报质量合成因子",
        "question": "现金转化、应计、应收 / 存货异常合起来,能不能分出之后表现差的股票?",
        "verdict": "通过", "use": "已上线展示", "host": True,
        "t": [{"kind": "full", "v": 4.01}],
        "numbers": "20 日 IC 0.017,NW t 4.01;扣基线残差 IC 0.012(t 3.28);2016–2026 每年 IC 为正;覆盖约 4,500 只",
        "note": "已加进因子库(F032),只展示和评估,不进评分。超额主要来自避开最差一档,更适合做排除 / 扣分;和 5 个基线因子相关最多 0.06。",
        "date": "2026-12-10", "source": "重构清单 D29.3", "page": "/factors",
    },
    {
        "id": "factor-accruals-pit", "area": "因子", "title": "利润里有多少是现金(应计)",
        "question": "利润高但现金没跟上的公司,之后是不是表现更差?",
        "verdict": "通过", "use": "不用", "host": False,
        "t": [{"kind": "disc", "v": 2.84}, {"kind": "val", "v": 2.28}],
        "numbers": "扣常见因子后的 20 日 IC:2016-06~2023-06 0.017(t 2.84,q 0.005);2023-07~2025-06 0.022(t 2.28)",
        "note": "一起测的 12 个成长 / 质量因子里只有它两段都过。幅度小,主要是避开最差一档。已经含在上面的质量合成因子(F032)里,不单独加,免得算两遍。",
        "date": "2026-12-24", "source": "重构清单 D12", "page": "/factors",
    },
    {
        "id": "factor-growth-pit", "area": "因子", "title": "成长因子(营收、净利增速)",
        "question": "最新一季增长快的公司,之后涨得更多吗?",
        "verdict": "未通过", "use": "不用", "host": False,
        "t": [{"kind": "disc", "v": 4.71}, {"kind": "val", "v": 1.49}],
        "numbers": "图上是单季净利同比增加 ÷ 净资产:扣常见因子后 IC 0.035(t 4.71)/ 0.022(t 1.49);单季营收同比 t 3.63 / 1.06;成长合成 t 4.10 / 0.94",
        "note": "前七年很强,后两年方向一样但不够显著(只有 21 个信号日)。等数据更长再看,先不用。",
        "date": "2026-12-24", "source": "重构清单 D12", "page": "/factors",
    },
    {
        "id": "filter-quality-exclude", "area": "策略", "title": "去掉质量最差 20% 的股票",
        "question": "选股时先排除财报质量最差的 20%,收益会不会变好?",
        "verdict": "通过", "use": "候选,待 Harry 定", "host": True,
        "t": [{"kind": "full", "v": 3.6}, {"kind": "full", "v": 4.2}],
        "numbers": "估值最高档:2016 起每年 +0.8%(t 3.6),2018-06 起 +1.1%(t 4.2);两个起点、两种调仓、两个基础组合都成立",
        "note": "幅度小、稳定;回撤只少不到 1 个百分点。是否接进 V5 选股做排除规则,等 Harry 定。",
        "date": "2026-12-10", "source": "重构清单 D29.3 跟进(质量红旗排除 + 成长过滤)", "page": None,
    },
    {
        "id": "filter-growth", "area": "策略", "title": "成长过滤(只留增速适中的)",
        "question": "在估值最高档里再要求营收增速 10%–50%,会不会更好?",
        "verdict": "未通过", "use": "不用", "host": True,
        "t": [{"kind": "full", "v": 0.7}, {"kind": "full", "v": 0.9}],
        "numbers": "每年多 +1%–2% 但 t 只有 0.7 / 0.9;持股 250–300 只",
        "note": "差异主要来自 2016–2017 样本少的时候;2018 起回撤反而略大。",
        "date": "2026-12-10", "source": "重构清单 D29.3 跟进", "page": None,
    },
    {
        "id": "factor-master-rules", "area": "因子", "title": "大师规则选股(神奇公式 / 格雷厄姆 / 林奇 PEG)",
        "question": "经典的大师选股公式在 A 股有没有独立价值?",
        "verdict": "未通过", "use": "不用", "host": True,
        "t": [{"kind": "full", "v": -1.76}, {"kind": "full", "v": -0.07}, {"kind": "full", "v": -0.90}],
        "numbers": "原始 IC 都显著,扣掉 5 个基线因子后残差 t:神奇公式 −1.76、格雷厄姆 −0.07、PEG −0.90",
        "note": "本质是估值因子换了说法(神奇公式和行业内 EP 相关 0.79);组合都没跑赢 V5 估值最高档。不做独立策略。",
        "date": "2026-12-10", "source": "重构清单 D29.4", "page": None,
    },
    # ── 择时(D29.9 ERP)──
    {
        "id": "timing-erp-cn", "area": "择时", "title": "A 股股债性价比(ERP)择时",
        "question": "ERP 高的时候买入沪深 300,之后一年是不是更赚?能不能拿来择时?",
        "verdict": "未通过", "use": "已上线展示", "host": True,
        "t": [{"kind": "full", "v": 1.30}, {"kind": "disc", "v": 1.56}, {"kind": "val", "v": 4.25}],
        "numbers": "沪深 300 250 日 β NW t:全样本 1.30 / 发现 1.56 / 验证 4.25;样本外 R² 全为负",
        "note": "方向对(最高一档之后一年 +14%),但不如历史均值,不能择时;验证段 t 高是一两次大行情撑的。A 股页只当估值提示展示。",
        "date": "2026-12-10", "source": "重构清单 D29.9", "page": "/market#regime",
    },
    {
        "id": "timing-erp-us", "area": "择时", "title": "美股 ERP 择时(1881–2024)",
        "question": "美股 ERP 低的时候,之后一年收益是不是更差?",
        "verdict": "未通过", "use": "已上线展示", "host": True,
        "t": [{"kind": "full", "v": 2.01}, {"kind": "disc", "v": 2.36}, {"kind": "val", "v": 0.72}],
        "numbers": "12 个月 β NW t:全样本 2.01 / 发现 2.36 / 验证 0.72;样本外 R² 全为负",
        "note": "不能择时;ERP 落在 10 年最低 20% 时之后一年约 5%(其他档 8%–14%),可当偏贵提示。",
        "date": "2026-12-10", "source": "重构清单 D29.9", "page": "/us",
    },
    # ── 策略 ──
    {
        "id": "factor-crowding-tail", "area": "因子", "title": "因子拥挤时,之后更容易大亏吗",
        "question": "一个因子的股票变贵、换手变高、同涨同跌变强时,之后 20 天相对全市场大亏的机会会不会更高?",
        "verdict": "未通过", "use": "已上线展示", "host": False,
        "t": [],
        "numbers": "大亏机会(拥挤 / 平时):2018–2023 年 21.2% / 8.9%,p < 0.001;2023-07~2025-06 14.0% / 8.7%,p = 0.137",
        "note": "两段方向一致,但验证段不够显著,按事先登记的规则算没过。只在因子页和组合风险里提示,不自动降仓。",
        "date": "2026-12-24", "source": "重构清单 D13", "page": "/factors?tab=crowding",
    },
    {
        "id": "strategy-stop-loss", "area": "策略", "title": "加止损划算吗",
        "question": "选好的 15 只股票,跌多了就卖,会不会少亏、更稳?",
        "verdict": "未通过", "use": "不用", "host": False,
        "t": [],
        "numbers": "7 种选股平均,夏普差(2017–2023 / 2023-07~2025-06):亏 10% 卖 −0.17 / −0.13;亏 20% 卖 −0.06 / −0.10;高点回落 15% 卖 −0.17 / −0.19;组合回落 10% 减半 −0.17 / −0.09",
        "note": "四种都更差,前几年的最大回撤也没变小:常常卖在反弹前。只测了每 20 天调仓的选股组合,海龟这类跟趋势的没测。",
        "date": "2026-12-24", "source": "重构清单 D14", "page": "/portfolio",
    },
    {
        "id": "strategy-earnings-position", "area": "策略", "title": "财报前后要不要动仓位",
        "question": "财报当天波动大,提前躲开,或者反应差就卖,会更稳吗?",
        "verdict": "未通过", "use": "不用", "host": False,
        "t": [],
        "numbers": "7 种选股平均,夏普差(2017–2023 / 2023-07~2025-06):前 1 天卖后 1 天买回 −0.08 / −0.06;前 5 天卖后 1 天买回 +0.02 / −0.16;财报后两天跑输 5% 就卖 −0.01 / −0.01;不买 5 天内要出财报的 0.00 / 0.00",
        "note": "财报日的波动是平时的 1.4 倍,但第二天就基本恢复,平均涨跌接近 0。躲开省下的波动不够付来回的手续费。业绩预告和快报没算。",
        "date": "2026-12-24", "source": "重构清单 D14", "page": "/portfolio",
    },
    {
        "id": "strategy-exposure-limits", "area": "策略", "title": "限制行业和风格偏离",
        "question": "选 15 只股票时,不让它们挤在一个行业、也不让其他风格偏太多,会更稳吗?",
        "verdict": "未通过", "use": "不用", "host": False,
        "t": [],
        "numbers": "7 种选股平均,夏普差(2017–2023 / 2023-07~2025-06):行业最多 3 只 0.00 / −0.10;其他风格偏离 ≤ 0.5 −0.05 / −0.12;两个都限 −0.06 / −0.15;信号先去掉行业和其他风格 −0.28 / −0.19",
        "note": "和大盘的差距变小了,但没有赚得更稳:限风格后回撤反而更大。一年动量限风格后两段都变好(+0.38 / +0.26),是看完结果才注意到的,只当线索。",
        "date": "2026-12-24", "source": "重构清单 D14", "page": "/portfolio",
    },
    {
        "id": "strategy-position-sizing", "area": "策略", "title": "按风险分配仓位",
        "question": "同样的 15 只股票,波动大的少买一点,比平均分更好吗?",
        "verdict": "待定", "use": "不用", "host": False,
        "t": [],
        "numbers": "7 种选股平均,夏普差(2017–2023 / 2023-07~2025-06):波动倒数 +0.03 / +0.04;风险平价 +0.03 / +0.02;最小方差 +0.09 / +0.05;按目标波动减仓 −0.05 / −0.04",
        "note": "只有波动倒数按规则算过(p 0.0015),但一年只多 0.4–0.8 个百分点,10 万元买 15 只时整手误差就能盖过它。继续等权。登记比运行晚,规则没改过。",
        "date": "2026-12-24", "source": "重构清单 D14", "page": "/portfolio",
    },
    {
        "id": "strategy-momentum-10d", "area": "策略", "title": "10 日动量 Top 10(周调仓)",
        "question": "买过去 10 天涨得最多的股票,能不能赚钱?",
        "verdict": "未通过", "use": "不用", "host": False,
        "t": [],
        "numbers": "开发机近 500 天年化 −79%(独立向量化复核);参数扫描 DSR 0.04、PBO 0.995",
        "note": "不是数据问题:A 股短期反转很强,10 日涨幅最大的股票之后往回落。要不要换成 12-1 月动量另议。",
        "date": "2026-12-10", "source": "重构清单 D29.1 / 资金容量 · 动量大亏排查", "page": "/backtest",
    },
    {
        "id": "strategy-composite-topn", "area": "策略", "title": "综合分 Top N 的参数稳不稳",
        "question": "综合分选股挑出来的最优 Top N,是不是挑出来的偶然结果?",
        "verdict": "待定", "use": "不用", "host": False,
        "t": [],
        "numbers": "开发机 300 天、10 个 Top N:DSR 0.954、PBO 0.264、平台得分 0.72",
        "note": "看着不像过拟合,但评分历史 2026-06-03 才开始(主机也一样),样本太短,先不下结论。",
        "date": "2026-12-10", "source": "重构清单 D29.1", "page": "/backtest",
    },
    {
        "id": "strategy-us-analyst-ml", "area": "策略", "title": "美股分析师评级变动后的漂移(ML)",
        "question": "分析师上调 / 下调评级之后,股价会不会继续漂?券商能力能不能预测?",
        "verdict": "未通过", "use": "不用", "host": False,
        "t": [],
        "numbers": "样本外 AUC 0.542;券商能力跨年持续性 rho ≈ −0.004",
        "note": "结论已锁定;接入新信息源(财报超预期、新闻)前不重做。",
        "date": "2026-08", "source": "backend/research/us_analyst_ml · 重构清单", "page": None,
    },
]


def list_findings(area: str | None = None) -> dict:
    rows = [f for f in FINDINGS if not area or f["area"] == area]
    order = {v: i for i, v in enumerate(VERDICTS)}
    rows = sorted(rows, key=lambda f: (order[f["verdict"]], AREAS.index(f["area"])))
    counts = {v: sum(1 for f in FINDINGS if f["verdict"] == v) for v in VERDICTS}
    return {
        "areas": list(AREAS),
        "verdicts": list(VERDICTS),
        "counts": counts,
        "live": sum(1 for f in FINDINGS if f["use"] == "已上线展示"),
        "pending": sum(1 for f in FINDINGS if f["use"] == "候选,待 Harry 定"),
        "total": len(FINDINGS),
        "threshold_t": 1.645,
        "findings": rows,
    }
