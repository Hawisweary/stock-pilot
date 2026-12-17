"use client";

import { useEffect, useState } from "react";
import { PageHeader, KpiStrip, SegTabs } from "@/components/PageShell";
import { IndexBoard, makeGlobalLoader } from "@/components/IndexBoard";
import { useHashTab } from "@/lib/useHashTab";
import { UsStockList } from "@/components/UsStockList";
import { UsEtfList } from "@/components/UsEtfList";
import type { GlobalItem } from "@/components/MarketGlobe";

const US_INDICES = [
  { code: "^GSPC", name: "标普 500" },
  { code: "^IXIC", name: "纳斯达克" },
  { code: "^NDX", name: "纳斯达克 100" },
  { code: "^DJI", name: "道琼斯" },
  { code: "^RUT", name: "罗素 2000" },
  { code: "^VIX", name: "VIX 波动率" },
];

const loadUs = makeGlobalLoader(US_INDICES.map((i) => i.code));

const TABS = [
  { id: "stocks", label: "股票" },
  { id: "etf", label: "ETF" },
] as const;
type TabId = (typeof TABS)[number]["id"];

type Erp = { erp_pct: number; label: string; date: string; stale_months?: number };

const pct = (v?: number | null) => (v == null ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`);

export default function UsPage() {
  const [tab, setTab] = useHashTab<TabId>(TABS.map((t) => t.id), "stocks");
  const [g, setG] = useState<Record<string, GlobalItem>>({});
  const [asOf, setAsOf] = useState<string | null>(null);
  const [erp, setErp] = useState<Erp | null>(null);

  useEffect(() => {
    fetch("/api/global/overview").then((r) => r.json()).then((d) => {
      const m: Record<string, GlobalItem> = {};
      (d.groups ?? []).forEach((gr: { items: GlobalItem[] }) => gr.items.forEach((it) => { m[it.ticker] = it; }));
      setG(m); setAsOf(d.as_of ?? null);
    }).catch(() => {});
    fetch("/api/market/erp").then((r) => r.json()).then((d) => typeof d?.us?.erp_pct === "number" && setErp(d.us)).catch(() => {});
  }, []);

  const spx = g["^GSPC"], tnx = g["^TNX"], dxy = g["DX-Y.NYB"];
  const usColor = (v?: number | null) => (v == null ? "" : v >= 0 ? "text-down" : "text-up");

  return (
    <div>
      <PageHeader asof={asOf ?? undefined} />
      <KpiStrip
        items={[
          { label: "标普 500 近一个月", value: <span className={usColor(spx?.chg_1m)}>{pct(spx?.chg_1m)}</span>, sub: spx ? `今年 ${pct(spx.chg_ytd)}` : "" },
          { label: "10 年美债", value: tnx?.last != null ? `${tnx.last.toFixed(2)}%` : "—", sub: tnx?.last != null && tnx.chg_1m != null ? `近一个月 ${(() => { const c = tnx.last! - tnx.last! / (1 + tnx.chg_1m! / 100); return `${c >= 0 ? "+" : ""}${c.toFixed(2)}`; })()} 个百分点` : "" },
          { label: "美元指数", value: dxy?.last != null ? dxy.last.toFixed(2) : "—", sub: dxy ? `近一个月 ${pct(dxy.chg_1m)}` : "" },
          { label: "股债性价比", value: erp ? `${erp.erp_pct.toFixed(2)}%` : "—", sub: erp ? `${erp.label}，${erp.date.slice(0, 7)} 的数据${erp.stale_months ? `，旧了 ${erp.stale_months} 个月` : ""}` : "" },
        ]}
      />
      <IndexBoard items={US_INDICES} load={loadUs} source="日线，涨绿跌红" greenUp />
      <SegTabs tabs={[...TABS]} value={tab} onChange={setTab} />
      {tab === "stocks" ? <UsStockList /> : <UsEtfList />}
    </div>
  );
}
