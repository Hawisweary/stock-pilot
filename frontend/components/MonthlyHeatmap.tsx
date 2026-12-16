"use client";

type Pt = { date: string; value: number };

/** 没有后端月度收益时从净值算:本月最后一天 ÷ 上月最后一天(第一个月从起点算) */
function fromDaily(daily: Pt[]): Record<string, number> {
  const last = new Map<string, number>();
  daily.forEach((p) => last.set(p.date.slice(0, 7), p.value));
  const out: Record<string, number> = {};
  let base = daily[0]?.value ?? 0;
  for (const [m, v] of last) {
    if (base > 0) out[m] = (v / base - 1) * 100;
    base = v;
  }
  return out;
}

const bg = (r: number) =>
  `color-mix(in oklab, var(${r >= 0 ? "--up" : "--down"}) ${Math.round(Math.min(1, Math.abs(r) / 12) * 55 + (Math.abs(r) < 0.05 ? 0 : 8))}%, transparent)`;

/** 月度收益:一行一年,红涨绿跌,颜色越深幅度越大 */
export function MonthlyHeatmap({ daily, monthly }: { daily?: Pt[]; monthly?: Record<string, number> }) {
  const src = monthly && Object.keys(monthly).length ? monthly : fromDaily(daily ?? []);
  const years = [...new Set(Object.keys(src).map((k) => k.slice(0, 4)))].sort();
  if (!years.length) return null;
  const cell = (v: number | undefined, key: string, bold = false) => (
    <td key={key} className={`h-9 rounded-md text-center font-mono tabular-nums ${bold ? "font-semibold" : ""}`}
      style={v == null ? undefined : { background: bg(v) }}>
      {v == null ? <span className="text-muted-foreground/40">·</span> : `${v > 0 ? "+" : ""}${v.toFixed(1)}`}
    </td>
  );
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[620px] border-separate border-spacing-1 text-xs">
        <thead>
          <tr className="text-muted-foreground">
            <th className="w-12 text-left font-normal">%</th>
            {Array.from({ length: 12 }, (_, i) => <th key={i} className="font-normal">{i + 1} 月</th>)}
            <th className="font-normal">合计</th>
          </tr>
        </thead>
        <tbody>
          {years.map((y) => {
            const ms = Array.from({ length: 12 }, (_, i) => src[`${y}-${String(i + 1).padStart(2, "0")}`] as number | undefined);
            const total = (ms.reduce<number>((a, r) => a * (1 + (r ?? 0) / 100), 1) - 1) * 100;
            return (
              <tr key={y}>
                <td className="text-muted-foreground">{y}</td>
                {ms.map((v, i) => cell(v, `${y}-${i}`))}
                {cell(total, `${y}-t`, true)}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
