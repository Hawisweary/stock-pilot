"use client";

// 股债性价比:股票的盈利收益率减十年国债利率。只说贵还是便宜,不是买卖信号
import { useEffect, useState } from "react";
import { Panel, Switch } from "@/components/PageShell";
import { Scale } from "@/components/Shapes";
import { SimpleLines } from "@/components/SimpleLines";

type Side = {
  error?: string; name: string; date: string; erp_pct: number; pct_10y: number | null; label: string | null; mean_10y_pct: number;
  pe_ttm: number; earnings_yield_pct: number; bond_10y_pct: number; earnings_end?: string; stale_months?: number; source: string;
  series: { date: string; erp_pct: number }[];
};

export function ErpCard() {
  const [d, setD] = useState<{ cn?: Side; us?: Side } | null>(null);
  const [tab, setTab] = useState<"cn" | "us">("cn");
  useEffect(() => {
    fetch("/api/market/erp").then((r) => (r.ok ? r.json() : null)).then(setD).catch(() => {});
  }, []);
  const ids = (["cn", "us"] as const).filter((k) => typeof d?.[k]?.erp_pct === "number");
  if (!ids.length) return null;
  const s = d![ids.includes(tab) ? tab : ids[0]]!;
  const p = s.pct_10y == null ? null : s.pct_10y * 100;
  return (
    <Panel
      title={`${s.name.replace(/(\d)$/, "$1 ")}现在${s.label === "中性" || !s.label ? "不算贵也不算便宜" : s.label}`}
      sub={`股债性价比 ${s.erp_pct.toFixed(2)}%：盈利收益率 ${s.earnings_yield_pct}%（市盈率 ${s.pe_ttm}）减十年国债 ${s.bond_10y_pct}%`}
      actions={ids.length > 1 && <span className="ml-auto"><Switch label="哪个市场" value={tab} onChange={setTab} options={ids.map((k) => ({ id: k, label: d![k]!.name }))} /></span>}
    >
      {p != null && <div className="mb-4 max-w-[420px]"><Scale at={p} from="比过去十年都贵" to="比过去十年都便宜" label={`比过去十年 ${p.toFixed(0)}% 的时候便宜`} /></div>}
      <SimpleLines data={s.series.map((x) => ({ date: x.date, v: x.erp_pct }))} lines={[{ key: "v", name: "", color: "var(--primary)" }]} fmt={(v) => `${v.toFixed(1)}%`} refAt={s.mean_10y_pct} refName="十年平均" right={52} />
      <p className="mt-2 text-xs text-muted-foreground">
        截至 {s.date}。{s.stale_months != null && s.stale_months > 2 && `盈利数据只到 ${s.earnings_end}，晚了 ${s.stale_months} 个月，只能看历史位置。`}
        检验过，不能用来决定什么时候买卖。来源：{s.source.split(/[;；]/)[0]}
      </p>
    </Panel>
  );
}
