"use client";

import { useState, useCallback, useEffect } from "react";
import { RefreshCw } from "lucide-react";
import { syncWatchlistQuotes } from "@/lib/market";
import { useToast } from "@/lib/useToast";
import { PageHeader, KpiStrip, SegTabs } from "@/components/PageShell";
import { IndexBoard, loadCnIndex } from "@/components/IndexBoard";
import { useHashTab } from "@/lib/useHashTab";
import { LimitStatsCard } from "@/components/LimitStatsCard";
import { MarketIndexCard } from "@/components/MarketIndexCard";
import { MarketIndexKlinePanel } from "@/components/MarketIndexKlinePanel";
import { MacroIndicatorsPanel } from "@/components/MacroIndicatorsPanel";
import { SectorRotationCard } from "@/components/SectorRotationCard";
import { DragonTigerCard } from "@/components/DragonTigerCard";
import { ThsHotspotsCard } from "@/components/ThsHotspotsCard";
import { HsgtTop10Card } from "@/components/HsgtTop10Card";
import { CapitalResonanceCard } from "@/components/CapitalResonanceCard";
import { MarketOpsButtons } from "@/components/MarketOpsButtons";
import { IndustryBoardsCard } from "@/components/IndustryBoardsCard";
import { TradeCalendarCard } from "@/components/TradeCalendarCard";
import { MarketRegimeTimelineCard } from "@/components/MarketRegimeTimelineCard";
import { MarketRegimeCard } from "@/components/MarketRegimeCard";
import { RegimeLayersCompareCard } from "@/components/RegimeLayersCompareCard";
import { RegimeValidationCard } from "@/components/RegimeValidationCard";
import { StrategyRecommendationCard } from "@/components/StrategyRecommendationCard";
import { StrategyRegimeMatrixCard } from "@/components/StrategyRegimeMatrixCard";
import { MarketBreadthCard } from "@/components/MarketBreadthCard";
import { VolTemperatureCard } from "@/components/VolTemperatureCard";
import { ErpCard } from "@/components/ErpCard";

const CN_INDICES = [
  { code: "sh000001", name: "上证指数" },
  { code: "sz399001", name: "深证成指" },
  { code: "sz399006", name: "创业板指" },
  { code: "sh000300", name: "沪深 300" },
  { code: "sh000905", name: "中证 500" },
  { code: "sh000852", name: "中证 1000" },
];

const TABS = [
  { id: "flow", label: "资金与异动" },
  { id: "sector", label: "行业与热点" },
  { id: "regime", label: "估值与状态" },
  { id: "macro", label: "宏观" },
  { id: "tech", label: "K 线与技术面" },
  { id: "ops", label: "数据操作" },
] as const;
type TabId = (typeof TABS)[number]["id"];

type Kpis = {
  erp?: { erp_pct: number; label: string; date: string };
  limit?: { limit_up: number; limit_down: number; up_over_5pct: number; down_over_5pct: number; total: number };
  env?: { environment: string; environment_comment?: string; as_of_trade_date?: string };
};

export default function MarketPage() {
  const toast = useToast();
  const [refreshKey, setRefreshKey] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const [tab, setTab] = useHashTab<TabId>(TABS.map((t) => t.id), "flow");
  const [k, setK] = useState<Kpis>({});

  useEffect(() => {
    fetch("/api/market/erp").then((r) => r.json()).then((d) => typeof d?.cn?.erp_pct === "number" && setK((s) => ({ ...s, erp: d.cn }))).catch(() => {});
    fetch("/api/market/limit-stats").then((r) => r.json()).then((d) => typeof d?.limit_up === "number" && setK((s) => ({ ...s, limit: d }))).catch(() => {});
    fetch("/api/market/indices").then((r) => r.json()).then((d) => d?.environment && setK((s) => ({ ...s, env: d }))).catch(() => {});
  }, [refreshKey]);

  const handleRefresh = useCallback(() => {
    setRefreshing(true);
    setRefreshKey((x) => x + 1);
    syncWatchlistQuotes()
      .then(() => toast.success("行情已同步"))
      .catch(() => toast.error("行情同步失败"));
    setTimeout(() => setRefreshing(false), 1200);
  }, [toast]);

  return (
    <div>
      <PageHeader
        asof={k.env?.as_of_trade_date}
        actions={
          <button
            onClick={handleRefresh}
            disabled={refreshing}
            className="afr-glass inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-sm text-muted-foreground transition-colors hover:text-foreground disabled:opacity-50"
          >
            <RefreshCw className={`h-4 w-4 ${refreshing ? "animate-spin" : ""}`} />
            {refreshing ? "刷新中…" : "全部刷新"}
          </button>
        }
      />

      <KpiStrip
        items={[
          { label: "股债性价比 ERP", value: k.erp ? `${k.erp.erp_pct.toFixed(2)}%` : "—", sub: k.erp ? `${k.erp.label} · 沪深 300 · ${k.erp.date}` : "" },
          { label: "涨停 / 跌停", value: k.limit ? <><span className="text-up">{k.limit.limit_up}</span> / <span className="text-down">{k.limit.limit_down}</span></> : "—", sub: k.limit ? `共 ${k.limit.total} 只` : "" },
          { label: "涨超 5% / 跌超 5%", value: k.limit ? <><span className="text-up">{k.limit.up_over_5pct}</span> / <span className="text-down">{k.limit.down_over_5pct}</span></> : "—", sub: "当天" },
          { label: "市场环境", value: k.env?.environment ?? "—", sub: k.env?.environment_comment ?? "" },
        ]}
      />

      <IndexBoard items={CN_INDICES} load={loadCnIndex} defaultIndex={3} source="日线" />

      <SegTabs tabs={[...TABS]} value={tab} onChange={setTab} />

      <div className="space-y-4">
        {tab === "flow" && (
          <>
            <LimitStatsCard refreshKey={refreshKey} />
            <DragonTigerCard refreshKey={refreshKey} />
            <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
              <HsgtTop10Card />
              <CapitalResonanceCard />
            </div>
          </>
        )}
        {tab === "sector" && (
          <>
            <IndustryBoardsCard refreshKey={refreshKey} />
            <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
              <SectorRotationCard refreshKey={refreshKey} />
              <ThsHotspotsCard refreshKey={refreshKey} />
            </div>
            <MarketBreadthCard />
          </>
        )}
        {tab === "regime" && (
          <>
            <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
              <ErpCard />
              <VolTemperatureCard />
            </div>
            <MarketRegimeTimelineCard />
            <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
              <MarketRegimeCard />
              <RegimeLayersCompareCard />
            </div>
            <StrategyRecommendationCard />
            <StrategyRegimeMatrixCard />
            <RegimeValidationCard />
          </>
        )}
        {tab === "macro" && <MacroIndicatorsPanel refreshKey={refreshKey} />}
        {tab === "tech" && (
          <>
            <MarketIndexCard refreshKey={refreshKey} />
            <MarketIndexKlinePanel refreshKey={refreshKey} />
          </>
        )}
        {tab === "ops" && (
          <>
            <MarketOpsButtons
              ops={["macro", "v5", "fusion", "ths", "review"]}
              onThsSynced={() => setRefreshKey((x) => x + 1)}
              onMacroSynced={() => setRefreshKey((x) => x + 1)}
              onV5Synced={() => setRefreshKey((x) => x + 1)}
            />
            <TradeCalendarCard />
          </>
        )}
      </div>
    </div>
  );
}
