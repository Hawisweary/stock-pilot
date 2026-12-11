"use client";

import type { OverfitStats } from "@/types/beta";

/** D29.1:参数扫描 / Walk-forward 训练窗的过拟合统计。warn 时标黄。 */
export function OverfitPanel({ data, title = "过拟合检验" }: { data?: OverfitStats | null; title?: string }) {
  if (!data) return null;
  const dsr = data.dsr?.dsr;
  const pbo = data.pbo?.pbo;
  const plateau = data.plateau?.score;
  const cell = (label: string, value: string, bad: boolean | null, hint: string) => (
    <div className="rounded border border-border px-3 py-2" title={hint}>
      <div className="text-[11px] text-muted-foreground">{label}</div>
      <div className={`font-mono tabular-nums text-sm ${bad == null ? "" : bad ? "text-amber-600 dark:text-amber-400" : "text-emerald-600 dark:text-emerald-400"}`}>{value}</div>
    </div>
  );
  return (
    <div className={`rounded-md border p-3 space-y-2 ${data.warn ? "border-amber-400 bg-amber-50 dark:bg-amber-950/30" : "border-border"}`}>
      <div className="text-xs font-medium">
        {title} · {data.days} 个交易日 · {data.trials} 组参数{data.distinct != null && data.distinct < data.trials ? `(结果互不相同的 ${data.distinct} 组)` : ""}
      </div>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-2 text-xs">
        {cell("DSR(扣掉挑选后夏普显著的概率)", dsr == null ? "—" : dsr.toFixed(3), dsr == null ? null : dsr < 0.95,
          "Deflated Sharpe:最优组夏普超过同样多无效试验期望最大夏普的概率,≥ 0.95 才算显著")}
        {cell("PBO(回测过拟合概率)", pbo == null ? "—" : pbo.toFixed(3), pbo == null ? null : pbo > 0.5,
          "组合对称交叉验证:样本内最优的那组在样本外排到中位数以下的比例,> 0.5 说明挑出来的多半是运气")}
        {cell("参数平台得分", plateau == null ? "—" : plateau.toFixed(2), plateau == null ? null : plateau < 0.5,
          "最优参数相邻格子的平均夏普 ÷ 最优夏普;接近 1 是平台,接近 0 是孤峰")}
        {cell("有效试验数", data.dsr ? String(data.dsr.n_eff) : "—", null, "参数相近的组收益高度相关,不算独立试验")}
      </div>
      {data.dsr && (
        <div className="text-[11px] text-muted-foreground">
          最优组年化夏普 {data.dsr.best_sharpe_annual} · 无效试验期望最大夏普 {data.dsr.sr0_annual}
          {data.pbo ? ` · 样本内最优在样本外亏钱的比例 ${(data.pbo.best_is_oos_loss_rate * 100).toFixed(0)}%(${data.pbo.combos} 种切法)` : ""}
        </div>
      )}
      {data.notes.length > 0 && (
        <ul className="text-[11px] text-muted-foreground list-disc pl-4">
          {data.notes.map((n, i) => <li key={i}>{n}</li>)}
        </ul>
      )}
    </div>
  );
}
