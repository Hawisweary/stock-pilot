"use client";

import { useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";
import { signed, tone } from "@/components/backtest/fmt";

interface Surprise {
  period_end_date: string;
  actual_growth: number | null;
  guided_growth: number | null;
  surprise_pct: number | null;
}

/** 年报每股收益比分析师年初预期高还是低。同行估值分位在 V5 评分面板里,这里不重复。 */
export function AlphaFactorsCard({ stockId }: { stockId: number }) {
  const [rows, setRows] = useState<Surprise[]>([]);
  useEffect(() => {
    if (!stockId) return;
    fetch(`/api/stocks/${stockId}/alpha-factors`).then((r) => (r.ok ? r.json() : null)).then((d) => setRows(d?.earnings_surprise ?? [])).catch(() => {});
  }, [stockId]);
  if (!rows.length) return null;
  return (
    <Panel title="业绩比预期好还是差" source="年报每股收益，和年初分析师预期比">
      {rows.map((s) => (
        <div key={s.period_end_date} className="flex items-baseline gap-3 py-1 text-[13px]">
          <span className="num">{s.period_end_date.slice(0, 4)}</span>
          <span className="flex-1 text-muted-foreground">实际 {s.actual_growth?.toFixed(2) ?? "—"}，预期 {s.guided_growth?.toFixed(2) ?? "—"}</span>
          <span className={`num ${tone(s.surprise_pct)}`}>{signed(s.surprise_pct)}</span>
        </div>
      ))}
    </Panel>
  );
}
