"use client";

import { useEffect, useState } from "react";
import { PageHeader, KpiStrip, Panel, SegTabs, SourceTag } from "@/components/PageShell";
import { MarketGlobe, type GlobalItem } from "@/components/MarketGlobe";
import { useHashTab } from "@/lib/useHashTab";
import { GlobalOverviewTable } from "@/components/GlobalOverviewTable";
import { XassetBoard } from "@/components/XassetBoard";

const TABS = [
  { id: "table", label: "全球行情表" },
  { id: "xasset", label: "跨资产信号" },
] as const;
type TabId = (typeof TABS)[number]["id"];

const pct = (v?: number | null) => (v == null ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`);
const tone = (v?: number | null) => (v == null ? "" : v >= 0 ? "text-up" : "text-down");

export default function GlobalPage() {
  const [tab, setTab] = useHashTab<TabId>(TABS.map((t) => t.id), "table");
  const [items, setItems] = useState<GlobalItem[]>([]);
  const [asOf, setAsOf] = useState<string | null>(null);

  useEffect(() => {
    fetch("/api/global/overview").then((r) => r.json()).then((d) => {
      setItems((d.groups ?? []).flatMap((g: { items: GlobalItem[] }) => g.items));
      setAsOf(d.as_of ?? null);
    }).catch(() => {});
  }, []);

  const by = Object.fromEntries(items.map((i) => [i.ticker, i]));
  const eq = items.filter((i) => ["^GSPC", "^IXIC", "^DJI", "^N225", "^HSI", "000001.SS", "^FTSE", "^GDAXI", "^FCHI", "^STOXX50E", "^KS11", "^BSESN"].includes(i.ticker));
  const ups = eq.filter((i) => (i.chg_1d ?? 0) > 0).length;
  const gold = by["GC=F"], oil = by["CL=F"], btc = by["BTC-USD"];

  return (
    <div>
      <PageHeader asof={asOf ?? undefined} />
      <KpiStrip
        items={[
          { label: "全球主要股指 · 当天上涨", value: eq.length ? `${ups} / ${eq.length}` : "—", sub: "按各市场最近一个交易日" },
          { label: "黄金", value: <span className={tone(gold?.chg_1d)}>{pct(gold?.chg_1d)}</span>, sub: gold?.last != null ? `${gold.last.toFixed(1)} 美元/盎司` : "" },
          { label: "WTI 原油", value: <span className={tone(oil?.chg_1d)}>{pct(oil?.chg_1d)}</span>, sub: oil?.last != null ? `${oil.last.toFixed(2)} 美元/桶` : "" },
          { label: "比特币", value: <span className={tone(btc?.chg_1d)}>{pct(btc?.chg_1d)}</span>, sub: btc?.last != null ? `${Math.round(btc.last).toLocaleString("zh-CN")} 美元` : "" },
        ]}
      />
      <Panel title="全球股市地图" source={<SourceTag>指数日线 · 2 小时缓存</SourceTag>} className="mb-4">
        <MarketGlobe items={items} asOf={asOf} />
      </Panel>
      <SegTabs tabs={[...TABS]} value={tab} onChange={setTab} />
      {tab === "table" ? <GlobalOverviewTable /> : <XassetBoard />}
    </div>
  );
}
