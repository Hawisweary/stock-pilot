"use client";

import { useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";
import { cnDate } from "@/components/Shapes";

interface Forecast {
  period_end_date: string;
  ann_date: string;
  type: string;
  p_change_min: number | null;
  p_change_max: number | null;
  net_profit_min: number | null;
  net_profit_max: number | null;
  summary: string;
  change_reason: string;
}

interface Express {
  period_end_date: string;
  ann_date: string;
  revenue: number | null;
  n_income: number | null;
  diluted_eps: number | null;
  diluted_roe: number | null;
  yoy_sales: number | null;
  yoy_dedu_np: number | null;
  perf_summary: string;
}

const GOOD = ["预增", "略增", "扭亏", "续盈"];
const QUARTER: Record<string, string> = { "03": "一季报", "06": "半年报", "09": "三季报", "12": "年报" };
const period = (d: string) => { const s = d.replace(/-/g, ""); return `${s.slice(0, 4)} ${QUARTER[s.slice(4, 6)] ?? ""}`; };
const day = (d: string) => cnDate(d.includes("-") ? d : `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6, 8)}`);

function fmtYi(v: number | null): string {
  if (v == null) return "--";
  return `${(v / 1e8).toFixed(2)} 亿`;
}

function fmtPct(v: number | null): string {
  if (v == null) return "--";
  return `${v >= 0 ? "+" : ""}${v.toFixed(1)}%`;
}

export function EarningsAlertsCard({ stockId }: { stockId: number }) {
  const [forecast, setForecast] = useState<Forecast[]>([]);
  const [express, setExpress] = useState<Express[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!stockId) return;
    setLoading(true);
    fetch(`/api/stocks/${stockId}/earnings-alerts`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        setForecast(d?.forecast ?? []);
        setExpress(d?.express ?? []);
      })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [stockId]);

  if (loading) return null;
  if (forecast.length === 0 && express.length === 0) return null;

  return (
    <Panel title="业绩预告和快报" sub="公司提前说的大概数，正式财报可能不同">
      <ul className="text-sm">
        {forecast.map((f, i) => (
          <li key={`f${i}`} className="border-t border-[var(--hair)] py-2.5 first:border-0 first:pt-0">
            <div className="flex flex-wrap items-baseline gap-x-2">
              <span className="font-medium">{period(f.period_end_date)}预告</span>
              <span className={GOOD.includes(f.type) ? "text-up" : "text-down"}>{f.type}</span>
              <span className="num">{fmtPct(f.p_change_min)} 到 {fmtPct(f.p_change_max)}</span>
              <span className="ml-auto text-xs text-muted-foreground">{day(f.ann_date)}</span>
            </div>
            {f.net_profit_min != null && <p className="text-[13px] text-muted-foreground">净利润 {fmtYi(f.net_profit_min * 1e4)} 到 {fmtYi((f.net_profit_max ?? f.net_profit_min) * 1e4)}</p>}
            {f.change_reason && <p className="line-clamp-2 text-[13px] text-muted-foreground" title={f.change_reason}>{f.change_reason}</p>}
          </li>
        ))}
        {express.map((e, i) => (
          <li key={`e${i}`} className="border-t border-[var(--hair)] py-2.5 first:border-0 first:pt-0">
            <div className="flex flex-wrap items-baseline gap-x-2">
              <span className="font-medium">{period(e.period_end_date)}快报</span>
              <span className="ml-auto text-xs text-muted-foreground">{day(e.ann_date)}</span>
            </div>
            <p className="text-[13px] text-muted-foreground">
              营收 {fmtYi(e.revenue)}（同比 {fmtPct(e.yoy_sales)}），净利润 {fmtYi(e.n_income)}（同比 {fmtPct(e.yoy_dedu_np)}）
            </p>
          </li>
        ))}
      </ul>
    </Panel>
  );
}
