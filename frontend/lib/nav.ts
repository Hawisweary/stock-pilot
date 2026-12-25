// 界面 v3 导航:按"要回答的问题"分 6 类。侧栏、⌘K 搜索、页头面包屑、功能地图都读这一份。
// 第 1 期只换外壳,网址不变;合并页面(全球 + 跨资产、美股 + 美股 ETF 等)在后面几期做。
import type { LucideIcon } from "lucide-react";
import { Sun, Globe2, ListFilter, FlaskConical, Briefcase, Database } from "lucide-react";

export type FeatureFlag = "backtest" | "portfolio" | "factor_lab" | "factor_ic";

export type NavPage = {
  href: string;
  label: string;
  /** 这页回答什么,一句话(页头和功能地图用) */
  question: string;
  /** ⌘K 概念搜索用的关键词,空格分隔 */
  keywords: string;
  /** 也算这一页的路径前缀(子路由、页内 tab 对应的旧路由) */
  match?: string[];
  flag?: FeatureFlag;
};

export type NavSection = { id: string; label: string; icon: LucideIcon; pages: NavPage[] };

export const NAV: NavSection[] = [
  {
    id: "today", label: "今日", icon: Sun, pages: [
      { href: "/", label: "概览", question: "今天市场怎样、组合怎样、有没有要处理的事。", keywords: "首页 dashboard 今天 提醒 市场状态 评分分布" },
      { href: "/calendar", label: "日历", question: "这几天有哪些会影响持仓的事件。", keywords: "财报 披露 日历 宏观 交易日 休市 业绩预告 非农 CPI GDP PMI 美联储 议息 LPR 解禁 交割 除权" },
    ],
  },
  {
    id: "market", label: "市场", icon: Globe2, pages: [
      { href: "/market", label: "A 股", question: "A 股整体贵不贵、处在什么状态、钱去了哪里。", keywords: "大盘 指数 上证 深证 沪深300 估值 ERP 股债性价比 宽度 涨停 跌停 龙虎榜 北向 资金流 行业 概念 宏观" },
      { href: "/us", label: "美股", match: ["/us-etf"], question: "美股几大指数走到哪、利率和美元怎么样；个股和 ETF 列表。", keywords: "美股 标普 纳斯达克 道琼斯 罗素 VIX SPY QQQ 美股ETF 美债 美元 美股ERP" },
      { href: "/global", label: "全球与跨资产", match: ["/xasset"], question: "全球各地股市今天怎么样；商品、航运、波动率里哪些对 A 股有验证过的影响。", keywords: "全球 地球 港股 日经 韩国 印度 欧洲 汇率 利率 跨资产 原油 黄金 BDI VIX 铜 航运 加密 GPR 地缘" },
      { href: "/etf", label: "A 股 ETF", question: "A 股 ETF 池子里哪些分高、近期怎么走。", keywords: "ETF 场内基金 宽基 红利" },
    ],
  },
  {
    id: "pick", label: "选股", icon: ListFilter, pages: [
      { href: "/stocks", label: "股票", question: "每只股票的评分和走势，点进去看 K 线、财务和资金。", keywords: "个股 股票列表 K线 财务 资金 评分", match: ["/stocks"] },
      { href: "/screener", label: "筛选器", question: "按 V5 十维评分设条件，筛出一批股票，可以直接拿去回测。", keywords: "筛选 条件选股 选股器" },
      { href: "/heatmap", label: "V5 评分", question: "全市场 V5 评分怎么分布、哪些行业分高。", keywords: "V5 评分 热力图 维度 分布 行业" },
    ],
  },
  {
    id: "research", label: "研究", icon: FlaskConical, pages: [
      { href: "/research", label: "研究结论", question: "做过的研究哪些站得住、哪些没过，现在各用在哪。", keywords: "研究 结论 样本外 验证 t值 森林图 跨资产 XLE 黄金 BDI VIX 质量因子 大师规则 神奇公式 ERP 择时 动量 过拟合 DSR PBO" },
      { href: "/factors", label: "因子", question: "因子有没有用：IC、衰减、单调性、彼此相关。", keywords: "因子 IC 衰减 单调 相关 多空 表达式 遗传规划 F023 F031", match: ["/ic"], flag: "factor_lab" },
      { href: "/backtest", label: "回测", question: "一个策略在历史上表现如何，结论稳不稳。", keywords: "回测 滚动 walk-forward 参数扫描 过拟合 蒙特卡洛 双均线", flag: "backtest" },
      { href: "/qlib", label: "模型与策略", question: "模型给的股票排序，和做过的选股、因子、仓位实验。没合格的不进选股。", keywords: "qlib 机器学习 ML 模型 策略 实验 账本 Alpha158 基线 止损 仓位", flag: "factor_lab" },
    ],
  },
  {
    id: "portfolio", label: "组合", icon: Briefcase, pages: [
      { href: "/portfolio", label: "模拟组合", question: "每个模拟组合赚了多少、拿着什么、风险多大、赚在哪、亏在哪。", keywords: "模拟盘 组合 持仓 交易 调仓 净值 VaR ES 压力测试 跟踪误差 风险 归因 贡献", flag: "portfolio" },
    ],
  },
  {
    id: "system", label: "系统", icon: Database, pages: [
      { href: "/data", label: "数据健康", question: "数据是不是最新、哪些股票没抓到、质量有没有问题；手动更新也在这里。", keywords: "数据 更新 同步 抓取 增量 全量 重算 质量 看板 停更 缺失 逾期", match: ["/data-quality"] },
      { href: "/learn", label: "学习", question: "从零学：概念、怎么看数据、策略、怎么用本软件、风控。仅供学习，不构成投资建议。", keywords: "学习 教程 新手 概念" },
      { href: "/map", label: "功能地图", question: "每一类、每一页回答什么问题；想查一个东西不知道在哪，从这里找。", keywords: "地图 导航 目录 在哪 找 帮助 功能" },
    ],
  },
];

const hit = (pathname: string, base: string) =>
  base === "/" ? pathname === "/" : pathname === base || pathname.startsWith(base + "/");

/** 当前路径属于哪个分类、哪一页 */
export function findNav(pathname: string): { section: NavSection; page: NavPage } | null {
  for (const section of NAV)
    for (const page of section.pages)
      if (hit(pathname, page.href) || (page.match ?? []).some((m) => hit(pathname, m))) return { section, page };
  return null;
}

/** ⌘K:按页面名、分类名、关键词匹配;多个词都要命中 */
export function searchPages(q: string, flags?: Partial<Record<FeatureFlag, boolean>>) {
  const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const out: { section: NavSection; page: NavPage }[] = [];
  for (const section of NAV)
    for (const page of section.pages) {
      if (page.flag && flags && flags[page.flag] === false) continue;
      const hay = `${page.label} ${section.label} ${page.keywords} ${page.href}`.toLowerCase();
      if (words.every((w) => hay.includes(w))) out.push({ section, page });
    }
  return out;
}
