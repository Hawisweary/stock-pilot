"use client";

import { useId, useMemo } from "react";
import { Area, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Panel } from "@/components/PageShell";
import { useLeadStops } from "@/lib/leadFill";

type Pt = { date: string; value: number };
export type McBand = { day_index: number[]; p5: number[]; p25: number[]; p50: number[]; p75: number[]; p95: number[] };

/** 后端 daily_values / benchmark_curve 是金额(从初始资金起),统一按第一天折成收益率 %。
 *  首值 ≤ 10 视为已经是净值(模拟盘页传的是 nav/100)。 */
function toPct(data?: Pt[]): Pt[] {
  if (!data?.length) return [];
  const base = data[0].value > 10 ? data[0].value : 1;
  return data.map((d) => ({ date: d.date.slice(0, 10), value: (d.value / base - 1) * 100 }));
}

/** 蒙特卡洛分位是抽样的日子,按下标线性插值到每一天 */
function interp(xs: number[], ys: number[], n: number): (number | null)[] {
  const out: (number | null)[] = Array(n).fill(null);
  for (let k = 0; k < xs.length - 1; k++) {
    for (let i = xs[k]; i <= xs[k + 1] && i + 1 < n; i++) {
      const t = xs[k + 1] === xs[k] ? 0 : (i - xs[k]) / (xs[k + 1] - xs[k]);
      out[i + 1] = (ys[k] + t * (ys[k + 1] - ys[k]) - 1) * 100;
    }
  }
  return out;
}

const pct = (v: number) => `${v >= 0 ? "+" : ""}${v.toFixed(1)}%`;

type Row = { date: string; a: number; b?: number; c?: number; wide?: [number, number]; mid?: [number, number]; dd: number };

/** 净值对比:策略 / 基准 / 对比,可叠蒙特卡洛分位带;下方一条回撤。颜色走 token,悬停看当天数值。 */
export function BetaDualChart({ strategy, strategyName = "策略", benchmark, compare, compareLabel = "对比", title = "净值", band, benchmarkName = "基准", showDrawdown = true }: {
  strategy: Pt[];
  strategyName?: string;
  benchmark?: Pt[];
  compare?: Pt[];
  compareLabel?: string;
  title?: string;
  benchmarkName?: string;
  band?: McBand | null;
  showDrawdown?: boolean;
}) {
  const rows = useMemo<Row[]>(() => {
    const a = toPct(strategy);
    const byDate = (d: Pt[]) => new Map(d.map((x) => [x.date, x.value]));
    const b = byDate(toPct(benchmark));
    const c = byDate(toPct(compare));
    const q = band && band.day_index.length > 1
      ? { p5: interp(band.day_index, band.p5, a.length), p25: interp(band.day_index, band.p25, a.length), p75: interp(band.day_index, band.p75, a.length), p95: interp(band.day_index, band.p95, a.length) }
      : null;
    let peak = -Infinity;
    return a.map((d, i) => {
      const nav = 1 + d.value / 100;
      peak = Math.max(peak, nav);
      const pair = (lo?: number | null, hi?: number | null) => (lo != null && hi != null ? ([lo, hi] as [number, number]) : undefined);
      return { date: d.date, a: d.value, b: b.get(d.date), c: c.get(d.date), dd: (nav / peak - 1) * 100,
        wide: pair(q?.p5[i], q?.p95[i]), mid: pair(q?.p25[i], q?.p75[i]) };
    });
  }, [strategy, benchmark, compare, band]);

  const gid = useId().replace(/:/g, "");
  const stops = useLeadStops(rows);
  if (!rows.length) return null;
  const hasB = rows.some((r) => r.b != null);
  const hasC = rows.some((r) => r.c != null);
  const hasBand = rows.some((r) => r.wide);
  const key = (color: string, text: string, dash = false) => (
    <span className="flex items-center gap-1.5">
      <i className="inline-block w-4 border-t-2" style={{ borderColor: color, borderStyle: dash ? "dashed" : "solid" }} />{text}
    </span>
  );
  const tick = { fontSize: 12, fill: "var(--muted-foreground)" };
  const tip = ({ active, payload }: { active?: boolean; payload?: readonly { payload?: Row }[] }) => {
    const r = active ? payload?.[0]?.payload : undefined;
    if (!r) return null;
    return (
      <div className="rounded-lg border border-border bg-popover px-2.5 py-1.5 text-xs shadow-md">
        <div className="mb-0.5 text-muted-foreground">{r.date}</div>
        <div className="font-mono tabular-nums">{strategyName} {pct(r.a)}</div>
        {r.b != null && <div className="font-mono tabular-nums">{benchmarkName} {pct(r.b)}</div>}
        {r.c != null && <div className="font-mono tabular-nums">{compareLabel} {pct(r.c)}</div>}
        <div className="font-mono tabular-nums text-muted-foreground">回撤 {r.dd.toFixed(1)}%</div>
      </div>
    );
  };
  return (
    <Panel title={title} source={
      <span className="flex flex-wrap gap-x-4 gap-y-1">
        {key("var(--primary)", strategyName)}
        {hasC && key("var(--chart-4)", compareLabel, true)}
        {hasB && key("var(--muted-foreground)", benchmarkName)}
        {hasBand && (
          <span className="flex items-center gap-1.5" title="把这段历史的日收益按块重排 1000 次得到的范围，只反映这段历史的波动和顺序风险">
            <i className="inline-block h-2.5 w-4 rounded-sm bg-primary/20" />重排历史的 5%–95% 范围
          </span>
        )}
      </span>
    }>
      <ResponsiveContainer width="100%" height={280}>
        <ComposedChart data={rows} syncId="nav" margin={{ top: 4, right: 8, left: 0, bottom: 0 }}>
          <XAxis dataKey="date" tick={tick} minTickGap={56} axisLine={false} tickLine={false} tickFormatter={(d: string) => d.slice(2, 7).replace("-", "/")} hide={showDrawdown} />
          <YAxis tick={tick} width={48} axisLine={false} tickLine={false} tickFormatter={(v: number) => `${v.toFixed(0)}%`} />
          <Tooltip content={tip} />
          <ReferenceLine y={0} stroke="var(--muted-foreground)" strokeOpacity={0.4} strokeDasharray="4 3" />
          {hasBand && <Area dataKey="wide" stroke="none" fill="var(--primary)" fillOpacity={0.09} isAnimationActive={false} activeDot={false} />}
          {hasBand && <Area dataKey="mid" stroke="none" fill="var(--primary)" fillOpacity={0.13} isAnimationActive={false} activeDot={false} />}
          {/* 只有策略和基准两条线时,中间填色:红 = 跑赢基准,绿 = 跑输 */}
          {stops && !hasC && !hasBand && <defs><linearGradient id={gid} x1="0" x2="1" y1="0" y2="0">{stops.map((s, i) => <stop key={i} offset={s.at} stopColor={s.c} />)}</linearGradient></defs>}
          {stops && !hasC && !hasBand && <Area dataKey={(r: Row) => [r.b!, r.a]} type="linear" stroke="none" fill={`url(#${gid})`} fillOpacity={0.14} isAnimationActive={false} activeDot={false} />}
          {hasB && <Line dataKey="b" stroke="var(--muted-foreground)" strokeWidth={1.25} dot={false} isAnimationActive={false} connectNulls />}
          {hasC && <Line dataKey="c" stroke="var(--chart-4)" strokeWidth={1.5} strokeDasharray="6 3" dot={false} isAnimationActive={false} connectNulls />}
          <Line dataKey="a" stroke="var(--primary)" strokeWidth={2} dot={false} isAnimationActive={false} />
        </ComposedChart>
      </ResponsiveContainer>
      {showDrawdown && (
        <>
          <div className="mt-1 text-xs text-muted-foreground">离前高跌了多少</div>
          <ResponsiveContainer width="100%" height={84}>
            <ComposedChart data={rows} syncId="nav" margin={{ top: 2, right: 8, left: 0, bottom: 0 }}>
              <XAxis dataKey="date" tick={tick} minTickGap={56} axisLine={false} tickLine={false} tickFormatter={(d: string) => d.slice(2, 7).replace("-", "/")} />
              <YAxis tick={tick} width={48} axisLine={false} tickLine={false} tickCount={3} tickFormatter={(v: number) => `${v.toFixed(0)}%`} />
              <Tooltip content={() => null} />
              <Area dataKey="dd" stroke="var(--down)" strokeWidth={1} fill="var(--down)" fillOpacity={0.18} isAnimationActive={false} />
            </ComposedChart>
          </ResponsiveContainer>
        </>
      )}
    </Panel>
  );
}
