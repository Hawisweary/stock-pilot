"use client";

import { useEffect, useState } from "react";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/card";
import { Thermometer } from "lucide-react";
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from "recharts";

interface Point {
  trade_date: string;
  spot: number | null;
  iv30: number | null;
  iv90: number | null;
  iv30_pctl: number | null;
  rv20: number | null;
  vrp: number | null;
  term_slope: number | null;
}

interface Item {
  opt_code: string;
  underlying: string;
  name: string;
  latest: Point & { temperature: string | null };
  history: Point[];
}

const pct = (v: number | null | undefined, d = 1) => (v == null ? "--" : `${(v * 100).toFixed(d)}%`);
const pts = (v: number | null | undefined) =>
  v == null ? "--" : `${v >= 0 ? "+" : ""}${(v * 100).toFixed(1)}`;

const TEMP_STYLE: Record<string, string> = {
  偏冷: "bg-sky-500/15 text-sky-700 dark:text-sky-300",
  正常: "bg-muted text-muted-foreground",
  偏热: "bg-orange-500/15 text-orange-700 dark:text-orange-300",
};

export function VolTemperatureCard() {
  const [items, setItems] = useState<Item[]>([]);
  const [active, setActive] = useState(0);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    fetch(`/api/market/vol-temperature?days=260`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => setItems(d?.items ?? []))
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  if (loading || items.length === 0) return null;
  const it = items[Math.min(active, items.length - 1)];
  const l = it.latest;
  const chart = it.history.map((p) => ({
    date: p.trade_date.slice(2),
    iv30: p.iv30 == null ? null : +(p.iv30 * 100).toFixed(2),
    rv20: p.rv20 == null ? null : +(p.rv20 * 100).toFixed(2),
  }));

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-sm flex items-center gap-2">
          <Thermometer className="h-4 w-4" /> 波动率温度
          <span className="ml-auto flex gap-1">
            {items.map((x, i) => (
              <button
                key={x.opt_code}
                onClick={() => setActive(i)}
                className={`rounded px-2 py-0.5 text-[11px] font-normal ${
                  i === active ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:bg-accent"
                }`}
              >
                {x.name}
              </button>
            ))}
          </span>
        </CardTitle>
      </CardHeader>
      <CardContent className="pt-0 space-y-3">
        <div className="flex items-baseline gap-3">
          <div>
            <div className="text-[10px] text-muted-foreground">30 天隐含波动率 · {l.trade_date}</div>
            <div className="text-2xl font-semibold font-mono">{pct(l.iv30)}</div>
          </div>
          {l.temperature && (
            <span className={`rounded-md px-2 py-0.5 text-xs ${TEMP_STYLE[l.temperature] ?? ""}`}>
              {l.temperature} · 近一年 {l.iv30_pctl == null ? "--" : `${l.iv30_pctl.toFixed(0)}`} 分位
            </span>
          )}
        </div>
        <div className="grid grid-cols-3 gap-2 text-xs">
          {[
            { label: "20 日已实现波动", value: pct(l.rv20) },
            { label: "VRP(隐含 − 已实现)", value: pts(l.vrp) },
            { label: "期限斜率(30 − 90 天)", value: pts(l.term_slope) },
          ].map((c) => (
            <div key={c.label} className="rounded-md bg-muted/40 px-2 py-1.5">
              <div className="text-[10px] text-muted-foreground mb-0.5">{c.label}</div>
              <div className="font-mono font-semibold">{c.value}</div>
            </div>
          ))}
        </div>
        <div className="h-40">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={chart} margin={{ top: 4, right: 8, bottom: 0, left: -16 }}>
              <CartesianGrid strokeDasharray="3 3" className="stroke-border" />
              <XAxis dataKey="date" tick={{ fontSize: 10 }} minTickGap={40} />
              <YAxis tick={{ fontSize: 10 }} unit="%" domain={["auto", "auto"]} />
              <Tooltip formatter={(v: any, n: any) => [`${v}%`, n === "iv30" ? "隐含波动率" : "已实现波动"] as any} />
              <Line type="monotone" dataKey="iv30" stroke="#f97316" dot={false} strokeWidth={1.5} connectNulls />
              <Line type="monotone" dataKey="rv20" stroke="#64748b" dot={false} strokeWidth={1.2} connectNulls />
            </LineChart>
          </ResponsiveContainer>
        </div>
        <p className="text-[10px] text-muted-foreground leading-relaxed">
          橙线 30 天平值隐含波动率,灰线标的 20 日已实现波动;VRP 为正表示期权比实际波动贵。
          用于判断风险高低和仓位,不是涨跌信号:隐含波动率对未来波动有预测力,对方向基本没有。
        </p>
      </CardContent>
    </Card>
  );
}
