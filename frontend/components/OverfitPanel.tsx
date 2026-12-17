"use client";

import type { OverfitStats } from "@/types/beta";
import { Panel } from "@/components/PageShell";

/** 参数扫描 / 样本外训练段的过拟合统计:四个问题,每个给答案 + 合格线。统计量的原名放在悬停说明里。 */
export function OverfitPanel({ data, title = "这是本事还是运气(过拟合检验)" }: { data?: OverfitStats | null; title?: string }) {
  if (!data) return null;
  const dsr = data.dsr?.dsr;
  const pbo = data.pbo?.pbo;
  const plateau = data.plateau?.score;
  const pc = (v: number) => `${(v * 100).toFixed(0)}%`;
  const rows: { q: string; a: string; bar: string; bad: boolean; hint: string }[] = [
    { q: "扣掉“试了很多组”的运气后，最好那组夏普真大于 0 的概率", a: dsr == null ? "数据不够" : pc(dsr), bar: "95% 以上才算", bad: dsr != null && dsr < 0.95,
      hint: "DSR(Deflated Sharpe):最优组夏普超过同样多次无效试验里期望最大夏普的概率" },
    { q: "挑出来的最好一组，换段数据掉到后一半的概率", a: pbo == null ? "数据不够" : pc(pbo), bar: "50% 以下", bad: pbo != null && pbo > 0.5,
      hint: "PBO(回测过拟合概率),组合对称交叉验证" },
    { q: "旁边的参数是不是也好", a: plateau == null ? "最好一组也亏，不算" : plateau.toFixed(2), bar: "接近 1 最好,0.5 以下是孤峰", bad: plateau != null && plateau < 0.5,
      hint: "相邻格子的平均夏普 ÷ 最优夏普" },
  ];
  return (
    <Panel title={title} source={`${data.days} 个交易日 · ${data.trials} 组参数${data.distinct != null && data.distinct < data.trials ? `,结果互不相同的 ${data.distinct} 组` : ""}`}>
      <dl className="text-sm">
        {rows.map((r) => (
          <div key={r.q} title={r.hint} className="grid grid-cols-[1fr_auto] items-baseline gap-x-4 border-b border-border py-2 last:border-0 sm:grid-cols-[1fr_9em_13em]">
            <dt>{r.q}</dt>
            <dd className={`text-right font-mono tabular-nums ${r.bad ? "text-amber-700 dark:text-amber-500" : ""}`}>{r.a}</dd>
            <dd className="col-span-2 text-xs text-muted-foreground sm:col-span-1 sm:text-right">{r.bar}</dd>
          </div>
        ))}
      </dl>
      {data.notes.length > 0 && (
        <ul className="mt-2 list-disc space-y-0.5 pl-4 text-xs text-muted-foreground">
          {data.notes.map((n, i) => <li key={i}>{n}</li>)}
        </ul>
      )}
    </Panel>
  );
}
