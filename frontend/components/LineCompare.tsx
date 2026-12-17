"use client";

import { useId, useMemo } from "react";
import { Area, CartesianGrid, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useLeadStops } from "@/lib/leadFill";

type Pt = { date: string; value: number };
type Row = { date: string; a: number; b?: number };
const pct = (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(1)}%`;

/** 两条累计收益线:主角用主色,对照用灰,中间填色(红 = 主角领先,绿 = 落后)。线名写在线尾;悬停看当天数值。 */
export function LineCompare({ a, b = [], aName, bName, height = 340 }: {
  a: Pt[]; b?: Pt[]; aName: string; bName?: string; height?: number;
}) {
  const rows = useMemo<Row[]>(() => {
    const m = new Map(b.map((p) => [p.date, p.value]));
    return a.map((p) => ({ date: p.date, a: p.value, b: m.get(p.date) }));
  }, [a, b]);
  const gid = useId().replace(/:/g, "");
  const stops = useLeadStops(rows);
  if (rows.length < 2) return null;
  const last = rows.length - 1;
  const lastB = rows[last].b;
  // 两个线尾太近时把文字上下错开
  const vals = rows.flatMap((r) => (r.b == null ? [r.a, 0] : [r.a, r.b, 0]));
  const span = Math.max(...vals) - Math.min(...vals) || 1;
  const near = lastB != null && Math.abs(rows[last].a - lastB) / span < 0.06;
  const aUp = lastB == null || rows[last].a >= lastB;
  const endLabel = (name: string, v: number | undefined, color: string, dy: number, bold = false) =>
    function EndLabel(props: { x?: number | string; y?: number | string; index?: number }) {
      if (props.index !== last || v == null) return <g />;
      return (
        <text x={Number(props.x) + 8} y={Number(props.y) + 4 + dy} fontSize={12} fontWeight={bold ? 600 : 400} fill={color}>
          {name} {pct(v)}
        </text>
      );
    };
  const tick = { fontSize: 12, fill: "var(--muted-foreground)" };
  return (
    <ResponsiveContainer width="100%" height={height}>
      <ComposedChart data={rows} margin={{ top: 8, right: 112, left: 0, bottom: 0 }}>
        {stops && <defs><linearGradient id={gid} x1="0" x2="1" y1="0" y2="0">{stops.map((s, i) => <stop key={i} offset={s.at} stopColor={s.c} />)}</linearGradient></defs>}
        <CartesianGrid vertical={false} stroke="var(--hair)" />
        <XAxis dataKey="date" tick={tick} minTickGap={64} axisLine={false} tickLine={false} tickFormatter={(d: string) => `${Number(d.slice(5, 7))} 月 ${Number(d.slice(8, 10))} 日`} />
        <YAxis tick={tick} width={46} axisLine={false} tickLine={false} tickFormatter={(v: number) => `${v}%`} />
        <ReferenceLine y={0} stroke="var(--muted-foreground)" strokeOpacity={0.45} />
        <Tooltip
          cursor={{ stroke: "var(--muted-foreground)", strokeOpacity: 0.35 }}
          content={({ active, payload }: { active?: boolean; payload?: readonly { payload?: Row }[] }) => {
            const r = active ? payload?.[0]?.payload : undefined;
            if (!r) return null;
            return (
              <div className="rounded-lg border border-border bg-popover px-2.5 py-1.5 text-xs shadow-md">
                <div className="mb-0.5 text-muted-foreground">{r.date}</div>
                <div className="num">{aName} {pct(r.a)}</div>
                {r.b != null && <div className="num text-muted-foreground">{bName} {pct(r.b)}</div>}
              </div>
            );
          }}
        />
        {stops && <Area dataKey={(r: Row) => [r.b!, r.a]} type="linear" stroke="none" fill={`url(#${gid})`} fillOpacity={0.14} isAnimationActive={false} activeDot={false} />}
        {bName && <Line dataKey="b" stroke="var(--muted-foreground)" strokeOpacity={0.75} strokeWidth={1.5} dot={false} isAnimationActive={false} connectNulls
          label={endLabel(bName, lastB, "var(--muted-foreground)", near ? (aUp ? 8 : -8) : 0)} />}
        <Line dataKey="a" stroke="var(--primary)" strokeWidth={2.25} dot={false} isAnimationActive={false}
          label={endLabel(aName, rows[last].a, "var(--primary)", near ? (aUp ? -8 : 8) : 0, true)} />
      </ComposedChart>
    </ResponsiveContainer>
  );
}
