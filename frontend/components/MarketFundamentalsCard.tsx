"use client";

import { useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";
import { fetchMarketFundamentals, type MarketFundamentals } from "@/lib/marketExtras";

export function MarketFundamentalsCard({ stockId }: { stockId: number }) {
  const [data, setData] = useState<MarketFundamentals | null>(null);

  useEffect(() => {
    if (!stockId) return;
    fetchMarketFundamentals(stockId).then(setData).catch(() => setData(null));
  }, [stockId]);

  if (!data || data.error) return null;
  const items = [
    { label: "净资产收益率", value: data.roe, suffix: "%" },
    { label: "毛利率", value: data.gm, suffix: "%" },
    { label: "净利率", value: data.nm, suffix: "%" },
    { label: "营收三年年均增长", value: data.revenue_cagr_3y, suffix: "%" },
    { label: "净利润三年年均增长", value: data.profit_cagr_3y, suffix: "%" },
  ].filter((x) => x.value != null);

  if (!items.length) return null;

  return (
    <Panel title="盈利能力和增长">
      <dl className="text-[13px]">
        {items.map((it) => (
          <div key={it.label} className="flex justify-between border-b border-[var(--hair)] py-1.5 last:border-0"><dt className="text-muted-foreground">{it.label}</dt><dd className="num">{Number(it.value).toFixed(1)}{it.suffix}</dd></div>
        ))}
      </dl>
    </Panel>
  );
}
