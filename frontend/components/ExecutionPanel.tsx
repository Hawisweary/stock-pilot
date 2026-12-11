"use client";

import type { ExecutionStats, MonteCarloStats } from "@/types/beta";

const SKIP_LABEL: Record<string, string> = {
  unaffordable_lot: "整手买不起",
  limit: "涨跌停买不进",
  volume_cap: "成交量上限没买满",
  cash: "现金不够没买满",
};

const yuan = (v: number) => (Math.abs(v) >= 1e4 ? `${(v / 1e4).toFixed(1)} 万` : v.toFixed(0));

/** P18 / D29.2:费用分项、资金利用、买不进的次数和金额、蒙特卡洛分位。 */
export function ExecutionPanel({ exec, mc }: { exec?: ExecutionStats | null; mc?: MonteCarloStats | null }) {
  if (!exec && !mc) return null;
  const cell = (label: string, value: string, hint?: string, warn = false) => (
    <div className="rounded border border-border px-3 py-2" title={hint}>
      <div className="text-[11px] text-muted-foreground">{label}</div>
      <div className={`font-mono tabular-nums text-sm ${warn ? "text-amber-600 dark:text-amber-400" : ""}`}>{value}</div>
    </div>
  );
  const skips = exec ? Object.entries(exec.skipped || {}) : [];
  return (
    <div className="rounded-md border border-border p-3 space-y-2">
      {exec && (
        <>
          <div className="text-xs font-medium">
            成交与资金利用
            {exec.options.volume_cap_pct ? ` · 成交量上限 ${(exec.options.volume_cap_pct * 100).toFixed(0)}%` : ""}
            {exec.options.impact_k ? ` · 冲击系数 ${exec.options.impact_k}(未校准)` : ""}
          </div>
          <div className="grid grid-cols-2 md:grid-cols-6 gap-2 text-xs">
            {cell("佣金 + 过户费", yuan(exec.costs.commission_transfer))}
            {cell("印花税", yuan(exec.costs.stamp_tax))}
            {cell("滑点", yuan(exec.costs.slippage))}
            {cell("冲击成本", exec.options.impact_k ? yuan(exec.costs.impact) : "未计")}
            {cell("费用 / 毛收益", exec.costs_over_gross_pnl == null ? "—" : `${(exec.costs_over_gross_pnl * 100).toFixed(1)}%`,
              "总费用占扣费前盈利的比例;毛收益为负时不显示", (exec.costs_over_gross_pnl ?? 0) > 0.5)}
            {cell("费用占初始资金", exec.costs_pct_of_start == null ? "—" : `${exec.costs_pct_of_start}%`)}
            {cell("平均闲置现金", exec.idle_cash_pct_avg == null ? "—" : `${exec.idle_cash_pct_avg}%`,
              "每天现金占净值比例的平均;整手买不起、涨跌停、成交量上限都会让现金闲着", (exec.idle_cash_pct_avg ?? 0) > 20)}
            {cell("平均持股 / Top N", `${exec.holdings_avg ?? "—"} / ${exec.top_n}`, undefined,
              exec.holdings_avg != null && exec.holdings_avg < exec.top_n * 0.8)}
            {cell("下单额占当日成交额", exec.participation_pct.p95 == null ? "—" : `p95 ${exec.participation_pct.p95}% · 最大 ${exec.participation_pct.max}%`,
              "越大越难按回测价格成交")}
          </div>
          {skips.length > 0 && (
            <div className="text-[11px] text-muted-foreground">
              没买进 / 没买满:{skips.map(([k, v]) => `${SKIP_LABEL[k] ?? k} ${v.count} 次(${yuan(v.value)})`).join(" · ")}
            </div>
          )}
          {exec.notes.length > 0 && <div className="text-[11px] text-amber-700 dark:text-amber-500">{exec.notes.join(" · ")}</div>}
        </>
      )}
      {mc && (
        <>
          <div className="text-xs font-medium pt-1">蒙特卡洛(平稳块自助法 · {mc.paths} 条路径 · 平均块长 {mc.mean_block} 天)</div>
          <div className="grid grid-cols-2 md:grid-cols-5 gap-2 text-xs">
            {cell("最终收益 5% / 50% / 95%", `${mc.final_return_pct.p5}% / ${mc.final_return_pct.p50}% / ${mc.final_return_pct.p95}%`)}
            {cell("实际收益(在路径里的分位)", `${mc.actual_return_pct}%(${(mc.actual_rank * 100).toFixed(0)}%)`)}
            {cell("最大回撤 中位 / 最差 5%", `${mc.max_drawdown_pct.p50}% / ${mc.max_drawdown_pct.p95}%`)}
            {cell(`跌破初始 ${mc.ruin_level * 100}% 的概率`, `${(mc.ruin_prob * 100).toFixed(1)}%`, undefined, mc.ruin_prob > 0.05)}
            {cell("样本天数", String(mc.days))}
          </div>
          <div className="text-[11px] text-muted-foreground">{mc.note}</div>
        </>
      )}
    </div>
  );
}
