"use client";

// 美股个股:先看价格和走势,再按“公司 / 财报 / 分析师 / 股东和新闻”分页查
import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { InfoDot } from "@/components/InfoDot";
import { HBars } from "@/components/MiniCharts";
import { KpiStrip, Panel, SegTabs, Split } from "@/components/PageShell";
import { Facts, Intro, QuoteHead, UsKline } from "@/components/UsBits";
import { big } from "@/components/QuoteTable";
import { useHashTab } from "@/lib/useHashTab";

type Quote = { trade_date: string; close: number | null; volume: number | null };
type Detail = {
  ticker: string; name?: string | null; exchange?: string;
  quotes: Quote[];
  fundamentals?: { market_cap?: number | null; pe?: number | null; pb?: number | null; peg?: number | null; enterprise_val?: number | null; error?: string };
  profile?: {
    sector?: string | null; industry?: string | null; beta?: number | null; forward_pe?: number | null;
    market_cap?: number | null; trailing_pe?: number | null; pb?: number | null;
    div_yield?: number | null; wk52_high?: number | null; wk52_low?: number | null;
    target_mean?: number | null; target_high?: number | null; target_low?: number | null;
    recommendation?: string | null; num_analysts?: number | null;
    profit_margin?: number | null; roe?: number | null; rev_growth?: number | null; eps_growth?: number | null;
    eps?: number | null; employees?: number | null; error?: string;
  };
  analyst?: {
    targets?: { current?: number | null; high?: number | null; low?: number | null; mean?: number | null; median?: number | null } | null;
    distribution?: { period?: string; strong_buy?: number; buy?: number; hold?: number; sell?: number; strong_sell?: number } | null;
    actions?: {
      date: string; firm: string; action: string; to_grade: string; from_grade: string;
      target?: number | null; prior_target?: number | null;
    }[];
    error?: string;
  };
  accuracy?: {
    n: number; horizon_days: number; direction_pct: number; reach_pct: number;
    mape_pct: number; bias_pct: number; eval_from?: string; eval_to?: string;
    rating?: {
      horizon_days: number;
      bull_n?: number; bull_win_pct?: number; bull_avg_pct?: number;
      bear_n?: number; bear_win_pct?: number; bear_avg_pct?: number;
      spread_pct?: number;
    } | null;
  } | null;
  financials?: {
    annual?: { period: string; revenue?: number | null; net_income?: number | null; eps?: number | null }[];
    earnings?: { date: string; eps_est?: number | null; eps_actual?: number | null; surprise_pct?: number | null }[];
    next_earnings?: string | null;
  } | null;
  description?: string | null;
  cn_intro?: { what?: string; highlights?: string; financials?: string; valuation?: string; risk?: string } | null;
  cached_at?: string | null;
  error?: string;
};

type Extras = {
  estimates?: {
    periods?: { label: string; eps_avg?: number | null; eps_growth?: number | null; n?: number; rev_growth?: number | null }[];
    revisions?: { up_30d?: number; down_30d?: number } | null;
  } | null;
  holders?: { inst_pct?: number | null; insider_pct?: number | null; inst_count?: number | null;
    top?: { holder: string; pct?: number | null; chg?: number | null }[] } | null;
  insider?: { buy_shares?: number | null; sell_shares?: number | null; net_shares?: number | null } | null;
  actions?: { dividends?: { date: string; amount?: number | null }[]; splits?: { date: string; ratio?: number | null }[] } | null;
  news?: { title: string; publisher?: string | null; link?: string | null; date?: string }[] | null;
};

const TABS = [{ id: "company", label: "公司" }, { id: "earnings", label: "财报" }, { id: "analyst", label: "分析师" }, { id: "holders", label: "股东和新闻" }] as const;
type TabId = (typeof TABS)[number]["id"];
const RATING: Record<string, string> = { strong_buy: "强烈买入", buy: "买入", hold: "持有", underperform: "减持", sell: "卖出" };
const ACT: Record<string, string> = { init: "首次给出", main: "没变", reit: "重申", up: "上调", down: "下调" };
const GRADE: Record<string, string> = { Buy: "买入", "Strong Buy": "强烈买入", Outperform: "跑赢大盘", Overweight: "超配", Positive: "看好", Hold: "持有", Neutral: "中性", "Equal-Weight": "标配", "Equal Weight": "标配", "Market Perform": "与大盘持平", "Sector Perform": "与行业持平", "Sector Weight": "与行业持平", Underperform: "跑输大盘", Underweight: "低配", Sell: "卖出", Reduce: "减持" };
const SECTOR: Record<string, string> = { Technology: "科技", "Financial Services": "金融", Healthcare: "医疗", "Consumer Cyclical": "可选消费", "Consumer Defensive": "必选消费", "Communication Services": "通信", Industrials: "工业", Energy: "能源", Utilities: "公用事业", "Real Estate": "房地产", "Basic Materials": "原材料" };
const pct = (v?: number | null, d = 1) => (v == null ? "—" : `${(v * 100).toFixed(d)}%`);
const plus = (v?: number | null, d = 1) => (v == null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(d)}%`);
const usd = (v?: number | null, d = 2) => (v == null ? "—" : `$${v.toFixed(d)}`);
const num = (v?: number | null, d = 2) => (v == null ? "—" : v.toFixed(d));

/** 目标价从最低到最高,标出平均和现价 */
function TargetLine({ low, high, mean, now }: { low: number; high: number; mean: number; now: number | null }) {
  const a = Math.min(low, now ?? low), b = Math.max(high, now ?? high);
  const X = (v: number) => `${((v - a) / (b - a || 1)) * 100}%`;
  const flip = (v: number) => ((v - a) / (b - a || 1) > 0.8 ? "-translate-x-full" : (v - a) / (b - a || 1) < 0.2 ? "" : "-translate-x-1/2");
  return (
    <div className="relative mb-14 mt-11 h-1.5 rounded-full bg-foreground/10" role="img" aria-label={`目标价从 ${usd(low, 0)} 到 ${usd(high, 0)}，平均 ${usd(mean, 0)}${now ? `，现价 ${usd(now, 0)}` : ""}`}>
      <i className="absolute inset-y-0 rounded-full bg-primary/35" style={{ left: X(low), right: `calc(100% - ${X(high)})` }} />
      <i className="absolute top-1/2 h-3.5 w-3.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-primary" style={{ left: X(mean) }} />
      <span className={`absolute bottom-3.5 whitespace-nowrap text-sm font-medium text-primary ${flip(mean)}`} style={{ left: X(mean) }}>平均目标 {usd(mean, 0)}</span>
      {now != null && <><i className="absolute top-1/2 h-5 w-0.5 -translate-x-1/2 -translate-y-1/2 bg-foreground" style={{ left: X(now) }} /><span className={`absolute top-4 whitespace-nowrap text-sm ${flip(now)}`} style={{ left: X(now) }}>现价 {usd(now, 0)}</span></>}
    </div>
  );
}

export default function UsDetailPage() {
  const { ticker } = useParams<{ ticker: string }>();
  const [d, setD] = useState<Detail | null>(null);
  const [x, setX] = useState<Extras | null>(null);
  const [tab, setTab] = useHashTab<TabId>(TABS.map((t) => t.id), "company");

  useEffect(() => {
    let on = true;
    fetch(`/api/us/${ticker}`).then((r) => r.json()).then((j) => { if (on) setD(j); }).catch(() => { if (on) setD({ error: "加载失败" } as Detail); });
    fetch(`/api/us/${ticker}/extras`).then((r) => r.json()).then((j) => { if (on) setX(j); }).catch(() => {});
    return () => { on = false; };
  }, [ticker]);

  if (!d) return <p className="text-sm text-muted-foreground">加载中…</p>;
  if (d.error) return <p className="text-sm text-muted-foreground">没找到 {ticker} 这只美股。</p>;

  const valid = d.quotes.filter((r) => r.close != null);
  const last = valid[valid.length - 1], prev = valid[valid.length - 2];
  const chg = last?.close != null && prev?.close ? (last.close / prev.close - 1) * 100 : null;
  const f = d.fundamentals && !d.fundamentals.error ? d.fundamentals : null;
  const p = d.profile && !d.profile.error ? d.profile : null;
  const an = d.analyst && !d.analyst.error ? d.analyst : null;
  const acc = d.accuracy, fin = d.financials;
  // 目标价要和同一天的现价比;库里的收盘价可能旧
  const now = an?.targets?.current ?? last?.close ?? null;
  const room = p?.target_mean != null && now ? (p.target_mean / now - 1) * 100 : null;
  const dist = an?.distribution;
  const seg = dist ? ([["强烈买入", dist.strong_buy, "var(--primary)"], ["买入", dist.buy, "color-mix(in oklab, var(--primary) 55%, transparent)"], ["持有", dist.hold, "color-mix(in oklab, var(--muted-foreground) 45%, transparent)"], ["减持", dist.sell, "#fbbf24"], ["卖出", dist.strong_sell, "#d97706"]] as [string, number | undefined, string][]).map(([k, n, c]) => ({ k, n: n ?? 0, c })) : [];
  const votes = seg.reduce((t, s) => t + s.n, 0), buys = (seg[0]?.n ?? 0) + (seg[1]?.n ?? 0);
  const beats = (fin?.earnings ?? []).filter((e) => e.surprise_pct != null);
  const beat = beats.filter((e) => e.surprise_pct! > 0).length;
  const maxBeat = Math.max(1, ...beats.map((e) => Math.abs(e.surprise_pct!)));
  const annual = (fin?.annual ?? []).slice(-5);
  const h = x?.holders, rev = x?.estimates?.revisions;

  return (
    <div>
      <QuoteHead back="/us" backLabel="美股" name={d.name || d.ticker} greenUp price={last?.close != null ? usd(last.close) : "—"} chg={chg} date={last?.trade_date}
        meta={[d.ticker, d.exchange, p?.sector ? SECTOR[p.sector] ?? p.sector : null]} />
      <KpiStrip items={[
        { label: <>市值<InfoDot k="market_cap" /></>, value: big(p?.market_cap ?? f?.market_cap), sub: "美元" },
        { label: <>市盈率<InfoDot k="pe" /></>, value: num(p?.trailing_pe ?? f?.pe, 1), sub: p?.forward_pe != null ? `按明年盈利算 ${p.forward_pe.toFixed(1)}` : undefined },
        { label: "分析师平均目标价", value: usd(p?.target_mean, 0), sub: room != null ? `比现价 ${usd(now, 0)} ${room >= 0 ? "高" : "低"} ${Math.abs(room).toFixed(0)}%` : "没有分析师覆盖" },
        { label: "下次财报", value: fin?.next_earnings ?? "—", sub: beats.length ? `近 ${beats.length} 次有 ${beat} 次超预期` : undefined },
      ]} />
      <UsKline ticker={ticker} />
      <SegTabs tabs={[...TABS]} value={tab} onChange={setTab} />

      {tab === "company" && (
        <Split side={
          <Panel title="财务和估值">
            <Facts rows={[
              ["行业", p?.industry], [<>市净率<InfoDot k="pb" /></>, num(p?.pb ?? f?.pb, 1)], [<>PEG<InfoDot k="peg" /></>, num(f?.peg)],
              [<>净资产收益率<InfoDot k="roe" /></>, pct(p?.roe)], ["净利率", pct(p?.profit_margin)], ["营收同比", p?.rev_growth != null ? plus(p.rev_growth * 100) : null], ["盈利同比", p?.eps_growth != null ? plus(p.eps_growth * 100) : null],
              ["每股盈利", usd(p?.eps)], [<>股息率<InfoDot k="div_yield" /></>, p?.div_yield != null ? `${p.div_yield.toFixed(2)}%` : null], [<>跟大盘的联动<InfoDot k="beta" /></>, num(p?.beta)],
              ["一年最低到最高", p?.wk52_low != null && p.wk52_high != null ? `${usd(p.wk52_low, 0)} 到 ${usd(p.wk52_high, 0)}` : null], ["员工", p?.employees?.toLocaleString("zh-CN")],
            ]} />
          </Panel>
        }>
          <Panel title="这家公司做什么">
            <Intro raw={d.description} parts={[["做什么", d.cn_intro?.what], ["看点", d.cn_intro?.highlights], ["财务", d.cn_intro?.financials], ["估值", d.cn_intro?.valuation], ["风险", d.cn_intro?.risk]]} />
          </Panel>
        </Split>
      )}

      {tab === "earnings" && (
        <Split side={
          <>
            {annual.length > 0 && <Panel title="每年营收" sub="美元，右边是净利润"><HBars rows={annual.map((a) => ({ key: a.period, label: `${a.period} 财年`, value: a.revenue ?? 0, sub: big(a.net_income) }))} fmt={big} /></Panel>}
            {!!x?.estimates?.periods?.length && (
              <Panel title="分析师预计接下来" sub={rev ? `近 30 天 ${rev.up_30d ?? 0} 人调高盈利预测，${rev.down_30d ?? 0} 人调低` : undefined}>
                {x.estimates.periods.map((e) => <div key={e.label} className="mb-4"><b className="text-sm font-semibold">{e.label}</b><Facts rows={[["每股盈利", `${usd(e.eps_avg)}${e.eps_growth != null ? `，${plus(e.eps_growth * 100)}` : ""}`], ["营收同比", e.rev_growth != null ? plus(e.rev_growth * 100) : null], ["几个人预测", e.n]]} /></div>)}
              </Panel>
            )}
          </>
        }>
          <Panel title={beats.length ? `近 ${beats.length} 次财报，${beat} 次比预期好` : "财报"} sub="每股盈利和分析师预期比。蓝色是超了，橙色是没到">
            {beats.length ? (
              <table className="w-full text-sm">
                <thead><tr className="text-xs text-muted-foreground [&>th]:border-b [&>th]:border-border [&>th]:pb-2 [&>th]:font-normal"><th className="text-left">财报日</th><th className="text-right">预期</th><th className="text-right">实际</th><th className="w-[42%] pl-6 text-left">差多少</th></tr></thead>
                <tbody>{beats.map((e) => (
                  <tr key={e.date} className="[&>td]:border-b [&>td]:border-[var(--hair)] [&>td]:py-2">
                    <td className="num">{e.date}</td><td className="num text-right text-muted-foreground">{usd(e.eps_est)}</td><td className="num text-right font-medium">{usd(e.eps_actual)}</td>
                    <td className="pl-6"><span className="flex items-center gap-3"><i className="h-2 rounded-full" style={{ width: `${(Math.abs(e.surprise_pct!) / maxBeat) * 65}%`, minWidth: 3, background: e.surprise_pct! >= 0 ? "var(--primary)" : "#f59e0b" }} /><span className="num text-[13px]">{plus(e.surprise_pct)}</span></span></td>
                  </tr>
                ))}</tbody>
              </table>
            ) : <p className="text-sm text-muted-foreground">还没有财报记录。</p>}
          </Panel>
        </Split>
      )}

      {tab === "analyst" && (
        <Split side={acc ? (
          <Panel title={`他们过去准不准：${acc.direction_pct >= 70 ? "方向大多对" : acc.direction_pct >= 55 ? "方向一般" : "方向不太准"}`} sub={`${acc.eval_from?.slice(0, 7)} 到 ${acc.eval_to?.slice(0, 7)} 的 ${acc.n} 个目标价，看 ${Math.round(acc.horizon_days / 30)} 个月后`}>
            <Facts rows={[
              ["方向对的", `${acc.direction_pct}%`], ["期间碰到过目标价", `${acc.reach_pct}%`], ["平均差多少", `${acc.mape_pct}%`],
              ["习惯定高还是定低", acc.bias_pct > 10 ? `偏高 ${acc.bias_pct}%` : acc.bias_pct < -10 ? `偏低 ${Math.abs(acc.bias_pct)}%` : "差不多"],
              [`看好的 ${acc.rating?.bull_n ?? 0} 次，之后平均`, acc.rating?.bull_avg_pct != null ? plus(acc.rating.bull_avg_pct) : null],
              [`看空的 ${acc.rating?.bear_n ?? 0} 次，之后平均`, acc.rating?.bear_avg_pct != null ? plus(acc.rating.bear_avg_pct) : null],
            ]} />
            {acc.rating?.spread_pct != null && <p className="mt-3 text-sm">{acc.rating.spread_pct >= 5 ? "看好的确实比看空的涨得多，评级有参考价值。" : acc.rating.spread_pct <= 0 ? "看空的反而涨得更多，评级分不出好坏。股票一直涨的时候，“方向对”也会虚高。" : "看好和看空的差别不大。"}</p>}
          </Panel>
        ) : <p className="text-sm text-muted-foreground">历史目标价太少，没法算准不准。</p>}>
          <Panel title={votes ? `${votes} 位分析师里 ${buys} 位建议买` : "分析师怎么看"} sub={p?.recommendation ? `总的评级是${RATING[p.recommendation] ?? p.recommendation}` : undefined}>
            {votes > 0 ? (
              <>
                <div className="flex h-3 gap-0.5 overflow-hidden rounded-full">{seg.filter((s) => s.n).map((s) => <i key={s.k} style={{ flex: s.n, background: s.c }} />)}</div>
                <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-sm">{seg.map((s) => <span key={s.k} className="inline-flex items-center gap-1.5"><i className="h-2 w-2 rounded-full" style={{ background: s.c }} />{s.k} <b className="num">{s.n}</b></span>)}</div>
              </>
            ) : <p className="text-sm text-muted-foreground">没有评级数据。</p>}
            {p?.target_mean != null && p.target_low != null && p.target_high != null && <TargetLine low={p.target_low} high={p.target_high} mean={p.target_mean} now={now} />}
          </Panel>
          {!!an?.actions?.length && (
            <Panel title="最近谁改了看法">
              <div className="overflow-x-auto"><table className="w-full text-sm">
                <thead><tr className="text-xs text-muted-foreground [&>th]:border-b [&>th]:border-border [&>th]:pb-2 [&>th]:font-normal"><th className="text-left">日期</th><th className="text-left">机构</th><th className="text-left">评级</th><th className="text-right">目标价</th></tr></thead>
                <tbody>{an.actions.map((a, i) => {
                  const was = a.prior_target && a.prior_target > 0 && a.target && a.prior_target !== a.target ? a.prior_target : null;
                  return (
                    <tr key={i} className="[&>td]:border-b [&>td]:border-[var(--hair)] [&>td]:py-2">
                      <td className="num whitespace-nowrap pr-3 text-muted-foreground">{a.date}</td><td className="pr-3">{a.firm || "—"}</td>
                      <td className="pr-3">{GRADE[a.to_grade] ?? a.to_grade ?? "—"} <span className="whitespace-nowrap text-xs text-muted-foreground sm:ml-2">{ACT[a.action] ?? a.action}</span></td>
                      <td className="num whitespace-nowrap text-right">{was && <span className="mr-2 text-xs text-muted-foreground">原来 {usd(was, 0)}</span>}<b className="font-medium">{a.target ? usd(a.target, 0) : "—"}</b></td>
                    </tr>
                  );
                })}</tbody>
              </table></div>
              <p className="mt-2 text-xs text-muted-foreground">来自 Yahoo Finance{d.cached_at ? `，${d.cached_at.slice(0, 10)} 取的` : ""}。</p>
            </Panel>
          )}
        </Split>
      )}

      {tab === "holders" && (
        <Split side={
          <>
            {h && <Panel title="谁在持有"><Facts rows={[["机构持股", pct(h.inst_pct)], ["高管和董事持股", pct(h.insider_pct, 2)], ["机构数", h.inst_count?.toLocaleString("zh-CN")], ["高管近半年净买卖", x?.insider?.net_shares != null ? `${x.insider.net_shares >= 0 ? "买" : "卖"} ${big(Math.abs(x.insider.net_shares))}股` : null]]} /></Panel>}
            {!!x?.actions?.dividends?.length && <Panel title="最近的分红" sub={x.actions.splits?.length ? `拆过股：${x.actions.splits.map((s) => `${s.date} 一拆 ${s.ratio}`).join("，")}` : undefined}><Facts rows={x.actions.dividends.slice(-6).reverse().map((v) => [v.date, `每股 ${usd(v.amount)}`])} /></Panel>}
          </>
        }>
          {!!h?.top?.length && <Panel title="最大的几家股东" sub="占全部股份的比例"><HBars rows={h.top.slice(0, 8).map((t) => ({ key: t.holder, label: t.holder, value: (t.pct ?? 0) * 100, sub: t.chg ? (t.chg > 0 ? "加仓" : "减仓") : "没变" }))} fmt={(v) => `${v.toFixed(2)}%`} labelWidth="14em" /></Panel>}
          <Panel title="最近的新闻">
            {x?.news?.length ? <ul className="text-sm">{x.news.slice(0, 8).map((n, i) => (
              <li key={i} className="border-b border-[var(--hair)] py-2.5">{n.link ? <a href={n.link} target="_blank" rel="noopener noreferrer" className="hover:text-primary hover:underline">{n.title}</a> : n.title}<span className="ml-2 whitespace-nowrap text-xs text-muted-foreground">{[n.publisher, n.date].filter(Boolean).join("，")}</span></li>
            ))}</ul> : <p className="text-sm text-muted-foreground">{x ? "没有新闻。" : "加载中…"}</p>}
          </Panel>
        </Split>
      )}
    </div>
  );
}
