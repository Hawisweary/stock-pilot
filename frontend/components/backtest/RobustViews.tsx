"use client";

import { Bar, BarChart, Cell, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { OverfitStats } from "@/types/beta";
import { OverfitPanel } from "@/components/OverfitPanel";
import { KpiStrip, Panel } from "@/components/PageShell";
import { signed, tone } from "./fmt";

type Any = Record<string, unknown>;
const num = (v: unknown) => (v == null || v === "" ? null : Number(v));

/** 滚动窗口:同一策略换不同起点各跑一段,看是不是只在某一段灵 */
export function RollingView({ data }: { data: Any }) {
  const rows = ((data.window_results as Any[]) || []).map((w) => ({ period: String(w.period), v: Number(w.return_pct) }));
  const win = rows.filter((r) => r.v > 0).length;
  const psr = num(data.psr);
  return (
    <>
      <p className="mb-3 max-w-[96ch] text-sm leading-relaxed">
        {rows.length} 个窗口里 <b>{win}</b> 个赚钱,平均 <b className={tone(num(data.avg_return))}>{signed(num(data.avg_return))}</b>。
        {psr != null && <span className="text-muted-foreground"> 整段夏普真正大于 0 的概率是 {(psr * 100).toFixed(0)}%{psr >= 0.95 ? ",算显著。" : ",没到 95%,不算显著。"}</span>}
      </p>
      <KpiStrip items={[
        { label: "赚钱的窗口", value: `${win} / ${rows.length}` },
        { label: "窗口平均收益", value: <span className={tone(num(data.avg_return))}>{signed(num(data.avg_return))}</span> },
        { label: "最大回撤", value: num(data.max_drawdown) == null ? "—" : `${Math.abs(num(data.max_drawdown)!).toFixed(1)}%` },
        { label: "夏普", value: num(data.sharpe) == null ? "—" : num(data.sharpe)!.toFixed(2), sub: psr != null ? `大于 0 的概率 ${(psr * 100).toFixed(0)}%` : undefined },
      ]} />
      <Panel title="每个窗口的收益" source="横轴是窗口起始日 · 相邻窗口有重叠,不是互相独立的试验">
        <ResponsiveContainer width="100%" height={260}>
          <BarChart data={rows} margin={{ top: 4, right: 8, left: 0, bottom: 0 }}>
            <XAxis dataKey="period" tick={{ fontSize: 10, fill: "var(--muted-foreground)" }} axisLine={false} tickLine={false} tickFormatter={(p: string) => p.slice(2, 10)} minTickGap={12} />
            <YAxis width={48} tick={{ fontSize: 10, fill: "var(--muted-foreground)" }} axisLine={false} tickLine={false} tickFormatter={(v: number) => `${v}%`} />
            <Tooltip cursor={{ fill: "var(--hair)" }} contentStyle={{ background: "var(--popover)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12 }}
              formatter={(v) => [signed(Number(v)), "收益"]} labelFormatter={(p) => String(p).replace("~", " 到 ")} />
            <ReferenceLine y={0} stroke="var(--muted-foreground)" strokeOpacity={0.5} />
            <Bar dataKey="v" radius={3} maxBarSize={48} isAnimationActive={false}>
              {rows.map((r, i) => <Cell key={i} fill={r.v >= 0 ? "var(--up)" : "var(--down)"} fillOpacity={0.75} />)}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </Panel>
    </>
  );
}

/** 参数扫描:持股数 × 最低分,每格颜色 = 收益;一片同色比一个孤零零的深格可信 */
export function ScanView({ data }: { data: Any }) {
  const rev = data.strategy === "reversal";   // 反转的最低分是"至少跌百分之几"
  const lvl = (v: unknown) => (rev ? `至少跌 ${String(v)}%` : `最低 ${String(v)} 分`);
  const rows = ((data.results as Any[]) || []).map((r) => ({ n: Number(r.top_n), s: Number(r.min_score), ret: num(r.total_return_pct), sh: num(r.sharpe) }));
  const ns = [...new Set(rows.map((r) => r.n))].sort((a, b) => a - b);
  const ss = [...new Set(rows.map((r) => r.s))].sort((a, b) => a - b);
  const top = Math.max(1, ...rows.map((r) => Math.abs(r.ret ?? 0)));
  const pos = rows.filter((r) => (r.ret ?? 0) > 0).length;
  const best = data.best as Any | undefined;
  return (
    <>
      <p className="mb-3 max-w-[96ch] text-sm leading-relaxed">
        {rows.length} 组参数里 <b>{pos}</b> 组赚钱。
        {best && <> 按夏普排第一的是持 {String(best.top_n)} 只、{lvl(best.min_score)},收益 <b className={tone(num(best.total_return_pct))}>{signed(num(best.total_return_pct))}</b>{pos ? ";能不能信看最下面那张表。" : "。没有一组赚钱,不用再挑参数。"}</>}
      </p>
      <Panel title="每组参数的收益" source="格子里:收益 / 夏普 · 行 = 选股门槛,列 = 持股数">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[300px] border-separate border-spacing-1 text-xs sm:text-sm">
            <thead><tr className="text-xs text-muted-foreground"><th className="w-12" />{ns.map((n) => <th key={n} className="font-normal">{n} 只</th>)}</tr></thead>
            <tbody>
              {ss.map((s) => (
                <tr key={s}>
                  <td className="whitespace-nowrap text-xs text-muted-foreground">{rev ? `跌 ${s}%` : `${s} 分`}</td>
                  {ns.map((n) => {
                    const c = rows.find((r) => r.n === n && r.s === s);
                    const v = c?.ret ?? null;
                    const isBest = best && Number(best.top_n) === n && Number(best.min_score) === s;
                    return (
                      <td key={n} className={`h-12 rounded-lg text-center font-mono tabular-nums ${isBest ? "outline-2 -outline-offset-2 outline-primary" : ""}`}
                        style={v == null ? undefined : { background: `color-mix(in oklab, var(${v >= 0 ? "--up" : "--down"}) ${Math.round(8 + (Math.abs(v) / top) * 45)}%, transparent)` }}>
                        {v == null ? "—" : signed(v)}
                        <div className="text-[11px] text-muted-foreground">{c?.sh == null ? "" : c.sh.toFixed(2)}</div>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
      <OverfitPanel data={data.overfit as OverfitStats | null} />
    </>
  );
}

/** 样本外:前一段挑参数,后一段(没看过的)检验 */
export function WalkView({ data }: { data: Any }) {
  const bp = (data.best_params as Any) || {};
  const tr = num(data.test_return_pct);
  const s0 = num(bp.sharpe);
  const s1 = num(data.test_sharpe);
  const held = tr != null && tr > 0;
  return (
    <>
      <p className="mb-3 max-w-[96ch] text-sm leading-relaxed">
        训练段里表现最好的是持 {String(bp.top_n)} 只、最低 {String(bp.min_score)} 分;放到后面没看过的 {String(data.test_days ?? "")} 天,
        {tr == null ? "没有结果" : <>{held ? "赚" : "亏"}了 <b className={tone(tr)}>{Math.abs(tr).toFixed(1)}%</b></>}。
        <span className="text-muted-foreground"> {held ? "样本外仍赚钱,但只有一段,还要多试几段。" : "训练段挑出来的参数,在样本外没有延续。"}</span>
      </p>
      <Panel title="训练段和样本外对比" source={`训练截至 ${String(data.train_end ?? "—")} · 样本外 ${String(data.test_period ?? "").replace("~", " 到 ")} · 两段不重叠`}>
        <table className="w-full text-sm">
          <thead><tr className="text-right text-xs text-muted-foreground"><th /><th className="pb-1 font-normal">训练段</th><th className="pb-1 font-normal">样本外</th></tr></thead>
          <tbody className="[&_td]:py-1.5 [&_td:not(:first-child)]:text-right [&_td:not(:first-child)]:font-mono [&_td:not(:first-child)]:tabular-nums">
            <tr className="border-t border-border"><td>收益</td><td className={tone(num(bp.total_return_pct))}>{signed(num(bp.total_return_pct))}</td><td className={tone(tr)}>{signed(tr)}</td></tr>
            <tr className="border-t border-border"><td>夏普</td><td>{s0 == null ? "—" : s0.toFixed(2)}</td><td>{s1 == null ? "—" : s1.toFixed(2)}</td></tr>
            <tr className="border-t border-border"><td>最大回撤</td><td>{num(bp.max_drawdown_pct) == null ? "—" : `${Math.abs(num(bp.max_drawdown_pct)!).toFixed(1)}%`}</td>
              <td>{num(data.test_max_drawdown_pct) == null ? "—" : `${Math.abs(num(data.test_max_drawdown_pct)!).toFixed(1)}%`}</td></tr>
          </tbody>
        </table>
      </Panel>
      <OverfitPanel data={data.in_sample_overfit as OverfitStats | null} title="训练段挑出来的参数,是本事还是运气" />
    </>
  );
}
