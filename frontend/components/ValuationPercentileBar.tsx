"use client";

import { useEffect, useState } from "react";

interface ValData {
  available: boolean;
  industry?: string;
  industry_sample_n?: number;
  pe?: number;
  pb?: number;
  pe_cheap_pct?: number;
  pb_cheap_pct?: number;
}

/** 估值在同行里的位置:越靠右越便宜,中线是同行中位 */
export function ValuationPercentileBar({ stockId }: { stockId: number }) {
  const [d, setD] = useState<ValData | null>(null);
  useEffect(() => {
    if (!stockId) return;
    fetch(`/api/v5/valuation-percentile/${stockId}`).then((r) => (r.ok ? r.json() : null)).then(setD).catch(() => {});
  }, [stockId]);
  if (!d?.available) return null;
  const rows = [["市盈率", d.pe_cheap_pct, d.pe], ["市净率", d.pb_cheap_pct, d.pb]].filter((r) => r[1] != null) as [string, number, number | undefined][];
  if (!rows.length) return null;
  return (
    <div className="mt-3 border-t border-[var(--hair)] pt-3">
      <div className="mb-1 text-[13px]">和{d.industry ?? "全市场"}{d.industry_sample_n ? ` ${d.industry_sample_n} 只` : ""}比，估值贵不贵</div>
      {rows.map(([name, pct]) => (
        <div key={name} className="flex items-center gap-2 py-1 text-[13px]">
          <span className="w-12 shrink-0 text-muted-foreground">{name}</span>
          <span className="relative h-1.5 flex-1 rounded-full bg-[var(--hair)]">
            <i className="absolute inset-y-[-2px] left-1/2 w-px bg-border" />
            <i className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-[var(--background)] bg-primary" style={{ left: `${Math.max(2, Math.min(98, pct))}%` }} />
          </span>
          <span className="w-24 shrink-0 text-right text-xs">比 <span className="num">{pct.toFixed(0)}%</span> 便宜</span>
        </div>
      ))}
    </div>
  );
}
