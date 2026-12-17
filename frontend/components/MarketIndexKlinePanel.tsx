"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Panel, Switch } from "@/components/PageShell";
import { KLineChart } from "@/components/KLineChart";
import {
  fetchMarketIndexKline,
  MARKET_INDEX_OPTIONS,
  type IndexKlineBar,
  type MarketIndexCode,
} from "@/lib/market";

type Period = "daily" | "weekly";

function toChartBars(rows: IndexKlineBar[]) {
  return rows
    .filter((b) => b.close != null && b.open != null)
    .map((b) => ({
      date: b.date,
      open: Number(b.open),
      high: Number(b.high ?? b.close),
      low: Number(b.low ?? b.close),
      close: Number(b.close),
    }));
}

export function MarketIndexKlinePanel({ refreshKey = 0 }: { refreshKey?: number }) {
  const [indexCode, setIndexCode] = useState<MarketIndexCode>(MARKET_INDEX_OPTIONS[0].code);
  const [period, setPeriod] = useState<Period>("daily");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [kline, setKline] = useState<IndexKlineBar[]>([]);
  const [title, setTitle] = useState<string>(MARKET_INDEX_OPTIONS[0].name);
  const [asOfDate, setAsOfDate] = useState<string | null>(null);

  const days = 250;

  const load = useCallback(async (force = false) => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchMarketIndexKline(indexCode, period, days, { force });
      if (res.error && !res.kline?.length) {
        setError(res.error);
        setKline([]);
      } else {
        setTitle(res.name || indexCode);
        setKline(res.kline || []);
        setAsOfDate(res.as_of_trade_date ?? res.kline?.at(-1)?.date ?? null);
        if (res.error) setError(res.error);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载 K 线失败");
      setKline([]);
    } finally {
      setLoading(false);
    }
  }, [indexCode, period, days]);

  useEffect(() => {
    load(true);
    const t = setInterval(() => load(true), 90_000);
    return () => clearInterval(t);
  }, [load, refreshKey]);

  const chartData = useMemo(() => toChartBars(kline), [kline]);
  const indexLabel = MARKET_INDEX_OPTIONS.find((o) => o.code === indexCode)?.name ?? title;

  return (
    <Panel glass
      title={`${indexLabel} K 线`}
      sub={`${period === "daily" ? "每根一天" : "每根一周"}，最近 ${days} 根${asOfDate ? `，到 ${asOfDate}` : ""}`}
      actions={
        <span className="ml-auto flex flex-wrap gap-2">
          <Switch label="哪个指数" value={indexCode} onChange={setIndexCode} options={MARKET_INDEX_OPTIONS.map((o) => ({ id: o.code, label: o.name }))} />
          <Switch label="日线还是周线" value={period} onChange={setPeriod} options={[{ id: "daily", label: "日线" }, { id: "weekly", label: "周线" }]} />
        </span>
      }
    >
      {chartData.length ? (
        <div className={loading ? "opacity-60" : ""}><KLineChart data={chartData} height={400} /></div>
      ) : loading ? (
        <div className="h-[400px] animate-pulse rounded-xl bg-[var(--hair)]" />
      ) : (
        <p className="py-8 text-center text-sm text-muted-foreground">{error ?? "这个指数还没有 K 线数据。"}</p>
      )}
    </Panel>
  );
}
