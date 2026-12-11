"use client";

import { useEffect, useState } from "react";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/card";
import { Scale } from "lucide-react";
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, ReferenceLine } from "recharts";

interface Side {
  error?: string;
  name: string;
  freq: string;
  date: string;
  erp_pct: number;
  pct_10y: number | null;
  label: "偏贵" | "中性" | "偏便宜" | null;
  mean_10y_pct: number;
  pe_ttm: number;
  earnings_yield_pct: number;
  bond_10y_pct: number;
  earnings_end?: string;
  stale_months?: number;
  source: string;
  series: { date: string; erp_pct: number; pct_10y: number | null }[];
}

interface Payload {
  cn?: Side;
  us?: Side;
  note: string;
}

const LABEL_STYLE: Record<string, string> = {
  偏贵: "bg-orange-500/15 text-orange-700 dark:text-orange-300",
  中性: "bg-muted text-muted-foreground",
  偏便宜: "bg-sky-500/15 text-sky-700 dark:text-sky-300",
};

/** D29.9:股权风险溢价 = 指数盈利收益率 − 10 年国债。只做估值刻度,不是择时信号。 */
export function ErpCard() {
  const [data, setData] = useState<Payload | null>(null);
  const [tab, setTab] = useState<"cn" | "us">("cn");

  useEffect(() => {
    fetch(`/api/market/erp`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => setData(d))
      .catch(() => {});
  }, []);

  if (!data) return null;
  const sides = (["cn", "us"] as const).filter((k) => data[k] && !data[k]!.error);
  if (sides.length === 0) return null;
  const k = sides.includes(tab) ? tab : sides[0];
  const s = data[k]!;
  const chart = s.series.map((p) => ({ date: p.date.slice(2), erp: p.erp_pct }));

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-sm flex items-center gap-2">
          <Scale className="h-4 w-4" /> 股权风险溢价
          <span className="ml-auto flex gap-1">
            {sides.map((x) => (
              <button key={x} onClick={() => setTab(x)}
                className={`rounded px-2 py-0.5 text-[11px] font-normal ${x === k ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:bg-accent"}`}>
                {data[x]!.name}
              </button>
            ))}
          </span>
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-2 text-xs">
        <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <span className="text-2xl font-mono tabular-nums">{s.erp_pct.toFixed(2)}%</span>
          {s.label && <span className={`rounded px-2 py-0.5 ${LABEL_STYLE[s.label]}`}>{s.label}</span>}
          <span className="text-muted-foreground">
            10 年分位 {s.pct_10y == null ? "--" : `${(s.pct_10y * 100).toFixed(0)}%`} · 10 年均值 {s.mean_10y_pct}%
          </span>
          <span className="text-muted-foreground">截至 {s.date}({s.freq}度)</span>
        </div>
        <div className="text-muted-foreground">
          盈利收益率 {s.earnings_yield_pct}%(PE {s.pe_ttm})− 10 年国债 {s.bond_10y_pct}%
        </div>
        {s.stale_months != null && s.stale_months > 2 && (
          <div className="text-amber-700 dark:text-amber-500">
            数据滞后 {s.stale_months} 个月(盈利到 {s.earnings_end}),只能看历史位置,不代表现在
          </div>
        )}
        <div className="h-40">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={chart} margin={{ top: 4, right: 8, left: -12, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" className="stroke-border" />
              <XAxis dataKey="date" tick={{ fontSize: 10 }} minTickGap={40} />
              <YAxis tick={{ fontSize: 10 }} unit="%" width={44} />
              <Tooltip formatter={(v) => [`${v}%`, "ERP"]} />
              <ReferenceLine y={s.mean_10y_pct} stroke="#94a3b8" strokeDasharray="4 4" />
              <Line type="monotone" dataKey="erp" stroke="#2563eb" dot={false} strokeWidth={1.5} />
            </LineChart>
          </ResponsiveContainer>
        </div>
        <p className="text-[11px] text-muted-foreground leading-relaxed">
          分位低于 20% 记"偏贵",高于 80% 记"偏便宜"。{data.note} 来源:{s.source}。
        </p>
      </CardContent>
    </Card>
  );
}
