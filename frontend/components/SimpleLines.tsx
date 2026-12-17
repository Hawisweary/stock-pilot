"use client";

// 普通走势图:一到两条线,线名写在线尾,和 LineCompare 同一套外观。需要“谁领先”的红绿填色时用 LineCompare
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

export type LineDef = { key: string; name: string; color: string };
type Row = { date: string } & Record<string, number | string | null>;

export function SimpleLines({ data, lines, fmt = (v) => v.toFixed(1), height = 220, refAt, refName, right = 96, zero = false }: {
  data: Row[];
  lines: LineDef[];
  fmt?: (v: number) => string;
  height?: number;
  /** 一条横的参考线,比如十年平均 */
  refAt?: number;
  refName?: string;
  /** 右边给线名留多宽 */
  right?: number;
  /** 纵轴从 0 开始 */
  zero?: boolean;
}) {
  if (data.length < 2) return null;
  const lastOf = (k: string) => { for (let i = data.length - 1; i >= 0; i--) if (typeof data[i][k] === "number") return i; return -1; };
  const ends = lines.map((l) => ({ k: l.key, i: lastOf(l.key), v: Number(data[Math.max(0, lastOf(l.key))][l.key]) }));
  const vals = data.flatMap((r) => lines.map((l) => r[l.key])).filter((v): v is number => typeof v === "number");
  const near = ends.length === 2 && Math.abs(ends[0].v - ends[1].v) / (Math.max(...vals) - Math.min(...vals) || 1) < 0.1;
  const tick = { fontSize: 12, fill: "var(--muted-foreground)" };
  return (
    <ResponsiveContainer width="100%" height={height}>
      <LineChart data={data} margin={{ top: 8, right, left: 0, bottom: 0 }}>
        <CartesianGrid vertical={false} stroke="var(--hair)" />
        <XAxis dataKey="date" tick={tick} minTickGap={56} axisLine={false} tickLine={false}
          tickFormatter={(d: string) => (String(data[0].date).slice(0, 4) === String(data[data.length - 1].date).slice(0, 4) ? `${Number(d.slice(5, 7))} 月 ${Number(d.slice(8, 10))} 日` : `${d.slice(0, 4)}-${d.slice(5, 7)}`)} />
        <YAxis tick={tick} width={50} axisLine={false} tickLine={false} tickFormatter={fmt} domain={zero ? [0, "auto"] : ["auto", "auto"]} />
        {refAt != null && <ReferenceLine y={refAt} stroke="var(--muted-foreground)" strokeOpacity={0.6} strokeDasharray="4 3" label={refName ? { value: refName, position: "insideBottomRight", fontSize: 12, fill: "var(--muted-foreground)" } : undefined} />}
        <Tooltip cursor={{ stroke: "var(--muted-foreground)", strokeOpacity: 0.35 }}
          content={({ active, payload }: { active?: boolean; payload?: readonly { payload?: Row }[] }) => {
            const r = active ? payload?.[0]?.payload : undefined;
            if (!r) return null;
            return (
              <div className="rounded-lg border border-border bg-popover px-2.5 py-1.5 text-xs shadow-md">
                <div className="mb-0.5 text-muted-foreground">{r.date}</div>
                {lines.map((l) => typeof r[l.key] === "number" && <div key={l.key} className="num">{l.name} {fmt(r[l.key] as number)}</div>)}
              </div>
            );
          }} />
        {lines.map((l, n) => {
          const dy = near ? (ends[n].v >= ends[1 - n].v ? -8 : 8) : 0;
          return (
            <Line key={l.key} dataKey={l.key} stroke={l.color} strokeWidth={n ? 1.5 : 2.25} dot={false} isAnimationActive={false} connectNulls
              label={(p: { x?: number | string; y?: number | string; index?: number }) => p.index === ends[n].i
                ? <text key={l.key} x={Number(p.x) + 8} y={Number(p.y) + 4 + dy} fontSize={12} fontWeight={n ? 400 : 600} fill={l.color}>{l.name} {fmt(ends[n].v)}</text>
                : <g key={`${l.key}-${p.index}`} />} />
          );
        })}
      </LineChart>
    </ResponsiveContainer>
  );
}
