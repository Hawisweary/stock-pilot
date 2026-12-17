"use client";

import { useState } from "react";
import type { BacktestResult, ExecutionStats, MonteCarloStats } from "@/types/beta";
import { BetaDualChart, type McBand } from "@/components/BetaDualChart";
import { MonthlyHeatmap } from "@/components/MonthlyHeatmap";
import { HBars } from "@/components/MiniCharts";
import { KpiStrip, Panel, Switch } from "@/components/PageShell";
import { signed, tone, yuan } from "./fmt";

const SKIP_LABEL: Record<string, string> = {
  unaffordable_lot: "整手买不起",
  limit: "涨跌停买不进",
  volume_cap: "成交量上限没买满",
  cash: "现金不够没买满",
};

type Sub = "month" | "luck" | "cost" | "hold";
const SUBS: { id: Sub; label: string }[] = [
  { id: "month", label: "每月收益" },
  { id: "luck", label: "运气成分" },
  { id: "cost", label: "成交与费用" },
  { id: "hold", label: "持仓与成交" },
];

/** 一次单次回测的结果:一句话 → 4 个关键数 → 净值图 → 分页细节。新跑的和历史里点开的共用。 */
export function ResultView({ result, name = "策略", compare, compareLabel }: { result: BacktestResult; name?: string; compare?: BacktestResult | null; compareLabel?: string }) {
  const [sub, setSub] = useState<Sub>("month");
  const r = result;
  const mc = r.monte_carlo as (MonteCarloStats & { band?: McBand }) | null | undefined;
  const ex = r.execution;
  const dd = r.max_drawdown_pct == null ? null : Math.abs(r.max_drawdown_pct);
  const extra = r as BacktestResult & { max_drawdown_period?: string; trade_count?: number };
  const days = r.daily_values?.length ?? 0;
  const warns = r.meta?.warnings ?? [];
  const scoreWarn = warns.filter((w) => w.startsWith("评分历史"));   // 影响结论的放前面,其余放页脚
  const mark = (a?: number | null, b?: number | null, unit = "%") =>
    compare && a != null && b != null ? <span className="text-amber-700 dark:text-amber-500"> · B {unit === "%" ? signed(b) : b.toFixed(2)}</span> : null;

  return (
    <>
      {r.total_return_pct != null && (
        <div className="mb-5">
          <h2 className="text-[22px] font-semibold leading-snug tracking-[-0.01em] text-balance">
            {days} 个交易日{r.total_return_pct >= 0 ? "赚" : "亏"}了 <span className={tone(r.total_return_pct)}>{Math.abs(r.total_return_pct).toFixed(1)}%</span>
            {r.excess_return_pct != null && <>，比{(r.benchmark?.name ?? "基准").replace(/[(（]\d+\s*只[)）]$/, "")}{r.excess_return_pct >= 0 ? "多" : "少"} {Math.abs(r.excess_return_pct).toFixed(1)} 个百分点</>}
          </h2>
          {mc && mc.final_return_pct.p5 < 0 && mc.final_return_pct.p95 > 0 && (
            <p className="mt-1 max-w-[72ch] text-sm text-muted-foreground">把同一段历史打乱顺序重排，结果从 {signed(mc.final_return_pct.p5, 0)} 到 {signed(mc.final_return_pct.p95, 0)} 都有，单看这一次不能下结论。</p>
          )}
        </div>
      )}
      {scoreWarn.map((w) => <p key={w} className="mb-3 max-w-[80ch] text-xs text-amber-700 dark:text-amber-500">{w}</p>)}
      <KpiStrip items={[
        { label: "总收益", value: <span className={tone(r.total_return_pct)}>{signed(r.total_return_pct)}</span>,
          sub: <>年化 {signed(r.annualized_return_pct)}{mark(r.total_return_pct, compare?.total_return_pct)}</> },
        { label: "超额", value: <span className={tone(r.excess_return_pct)}>{signed(r.excess_return_pct)}</span>,
          sub: <>基准 {signed(r.benchmark?.return_pct)}{mark(r.excess_return_pct, compare?.excess_return_pct)}</> },
        { label: "最大回撤", value: dd == null ? "—" : `${dd.toFixed(1)}%`,
          sub: <>{extra.max_drawdown_period ?? ""}{compare?.max_drawdown_pct != null && <span className="text-amber-700 dark:text-amber-500"> · B {Math.abs(compare.max_drawdown_pct).toFixed(1)}%</span>}</> },
        { label: "夏普", value: r.sharpe == null ? "—" : r.sharpe.toFixed(2),
          sub: <>胜率 {r.win_rate_pct ?? "—"}%{extra.trade_count != null ? ` · ${extra.trade_count} 笔` : ""}{mark(r.sharpe, compare?.sharpe, "")}</> },
      ]} />
      {r.daily_values && (
        <BetaDualChart strategyName={name} strategy={r.daily_values} benchmark={r.benchmark_curve} benchmarkName={r.benchmark?.name ?? "基准"}
          compare={compare?.daily_values} compareLabel={compareLabel ?? "对比 B"} />
      )}
      <Switch className="mb-5" label="看哪部分细节" options={SUBS} value={sub} onChange={setSub} />
      {sub === "month" && (
        <Panel title="每月收益">
          <MonthlyHeatmap monthly={r.monthly_returns} daily={r.daily_values} />
        </Panel>
      )}
      {sub === "luck" && (
        <>
          <LuckPanel mc={mc} />
          {mc?.band && r.daily_values && <BetaDualChart title="实际走势落在重排范围的哪里" strategyName={name} strategy={r.daily_values} band={mc.band} showDrawdown={false} />}
        </>
      )}
      {sub === "cost" && <CostPanel ex={ex} />}
      {sub === "hold" && <HoldPanel r={r} />}
      <p className="mb-4 text-xs text-muted-foreground">
        {[r.meta?.data_as_of && `行情到 ${r.meta.data_as_of}`, r.elapsed_ms != null && `用时 ${(r.elapsed_ms / 1000).toFixed(1)} 秒`, ...warns.filter((w) => !scoreWarn.includes(w))].filter(Boolean).join(" · ")}
      </p>
    </>
  );
}

/** 重排历史的最终收益范围:一条横轴标出 5% / 50% / 95% 和实际 */
function LuckPanel({ mc }: { mc?: MonteCarloStats | null }) {
  if (!mc) return <Panel title="运气成分"><p className="text-sm text-muted-foreground">这次回测没有做重排(天数太短，或是旧记录)。</p></Panel>;
  const f = mc.final_return_pct;
  const lo = Math.min(f.p5, mc.actual_return_pct, 0);
  const hi = Math.max(f.p95, mc.actual_return_pct, 0);
  const X = (v: number) => 3 + ((v - lo) / Math.max(hi - lo, 1e-9)) * 94;
  return (
    <Panel title="运气成分：同样的日收益换个顺序会怎样" source={`重排 ${mc.paths} 次 · ${mc.days} 天`}>
      <div className="relative mx-1 mb-2 mt-9 h-16">
        <div className="absolute inset-x-0 top-3 h-3 rounded-full bg-[var(--hair)]" />
        <div className="absolute top-3 h-3 rounded-full bg-primary/30" style={{ left: `${X(f.p5)}%`, width: `${X(f.p95) - X(f.p5)}%` }} />
        <i className="absolute top-1 h-7 border-l border-dashed border-foreground/50" style={{ left: `${X(0)}%` }} />
        <i className="absolute top-1.5 h-6 w-[3px] -translate-x-1/2 rounded bg-primary" style={{ left: `${X(mc.actual_return_pct)}%` }} />
        <span className="absolute -top-6 -translate-x-1/2 whitespace-nowrap text-xs font-medium" style={{ left: `${Math.min(88, Math.max(12, X(mc.actual_return_pct)))}%` }}>实际 {signed(mc.actual_return_pct)}</span>
        {([["5%", f.p5], ["中位", f.p50], ["95%", f.p95]] as [string, number][]).map(([l, v]) => (
          <span key={l} className="absolute top-9 -translate-x-1/2 text-center font-mono text-[11px] leading-tight tabular-nums text-muted-foreground" style={{ left: `${Math.min(95, Math.max(5, X(v)))}%` }}>
            {signed(v, 0)}<br />{l}
          </span>
        ))}
      </div>
      <dl className="mt-4 grid gap-x-8 gap-y-1.5 text-sm sm:grid-cols-3">
        <Item k="实际结果排在" v={`第 ${(mc.actual_rank * 100).toFixed(0)} 百分位`} />
        <Item k="回撤：一般 / 较差时" v={`${Math.abs(mc.max_drawdown_pct.p50).toFixed(0)}% / ${Math.abs(mc.max_drawdown_pct.p95).toFixed(0)}%`} />
        <Item k={`亏掉 ${((1 - mc.ruin_level) * 100).toFixed(0)}% 以上的概率`} v={`${(mc.ruin_prob * 100).toFixed(1)}%`} warn={mc.ruin_prob > 0.05} />
      </dl>
      <p className="mt-3 text-xs text-muted-foreground">{mc.note}</p>
    </Panel>
  );
}

function CostPanel({ ex }: { ex?: ExecutionStats | null }) {
  if (!ex) return <Panel title="成交与费用"><p className="text-sm text-muted-foreground">旧记录，没有成交明细。</p></Panel>;
  const costs = [
    { key: "slip", label: "滑点", value: ex.costs.slippage },
    { key: "comm", label: "佣金和过户费", value: ex.costs.commission_transfer },
    { key: "tax", label: "印花税", value: ex.costs.stamp_tax },
    ...(ex.options.impact_k ? [{ key: "impact", label: "冲击成本", value: ex.costs.impact }] : []),
  ].sort((a, b) => b.value - a.value);
  const skips = Object.entries(ex.skipped || {}).filter(([, v]) => v.count > 0).map(([k, v]) => ({ key: k, label: SKIP_LABEL[k] ?? k, value: v.count, sub: `次 · ${yuan(v.value)}` }));
  return (
    <Panel title={`交易费用一共 ${yuan(ex.costs_total)} 元`}
      source={ex.costs_pct_of_start != null ? `占初始资金 ${ex.costs_pct_of_start.toFixed(1)}%${ex.costs_over_gross_pnl != null ? `,吃掉扣费前盈利的 ${(ex.costs_over_gross_pnl * 100).toFixed(0)}%` : ""}` : undefined}>
      <div className="grid gap-x-10 gap-y-5 md:grid-cols-2">
        <HBars rows={costs} fmt={(v) => `${yuan(v)} 元`} />
        <dl className="space-y-1.5 text-sm">
          <Item k="平均闲置现金" v={ex.idle_cash_pct_avg == null ? "—" : `${ex.idle_cash_pct_avg}%`} warn={(ex.idle_cash_pct_avg ?? 0) > 20} />
          <Item k="平均持股 / 目标" v={`${ex.holdings_avg ?? "—"} / ${ex.top_n} 只`} warn={ex.holdings_avg != null && ex.holdings_avg < ex.top_n * 0.8} />
          <Item k="下单额占当日成交额(最大)" v={ex.participation_pct.max == null ? "—" : `${ex.participation_pct.max}%`} />
        </dl>
      </div>
      {skips.length > 0 && (
        <div className="mt-5">
          <h4 className="mb-1.5 text-xs text-muted-foreground">想买但没买进、没买满</h4>
          <HBars rows={skips} fmt={(v) => String(v)} />
        </div>
      )}
      {ex.notes.length > 0 && <p className="mt-3 text-xs text-amber-700 dark:text-amber-500">{ex.notes.join(" · ")}</p>}
    </Panel>
  );
}

function HoldPanel({ r }: { r: BacktestResult }) {
  const hold = (r.current_holdings ?? []).filter((h) => h.weight_pct > 0).sort((a, b) => b.weight_pct - a.weight_pct);
  const trades = [...(r.recent_trades ?? [])].reverse();
  return (
    <Panel title={hold.length ? `最后一天拿着 ${hold.length} 只` : "最后一天空仓"} source="占净值比例">
      <HBars rows={hold.map((h) => ({ key: h.code, label: h.name || h.code, value: h.weight_pct }))} fmt={(v) => `${v.toFixed(1)}%`} />
      {trades.length > 0 && (
        <details className="mt-4 text-sm">
          <summary className="cursor-pointer text-xs text-muted-foreground hover:text-foreground">最近 {trades.length} 笔成交</summary>
          <div className="mt-2 overflow-x-auto">
            <table className="w-full min-w-[420px] text-xs">
              <tbody>
                {trades.map((t, i) => (
                  <tr key={i} className="border-b border-border last:border-0">
                    <td className="py-1.5 font-mono tabular-nums text-muted-foreground">{String(t.date)}</td>
                    <td className={t.action === "BUY" ? "text-up" : "text-down"}>{t.action === "BUY" ? "买" : "卖"}</td>
                    <td>{String(t.name ?? t.code)}</td>
                    <td className="text-right font-mono tabular-nums">{String(t.shares)} 股</td>
                    <td className="text-right font-mono tabular-nums">{String(t.price)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </Panel>
  );
}

export function Item({ k, v, warn = false }: { k: string; v: React.ReactNode; warn?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <dt className="text-muted-foreground">{k}</dt>
      <dd className={`whitespace-nowrap font-mono tabular-nums ${warn ? "text-amber-700 dark:text-amber-500" : ""}`}>{v}</dd>
    </div>
  );
}
