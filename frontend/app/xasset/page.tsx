"use client";

import { useEffect, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from "recharts";
import { RefreshCw } from "lucide-react";

type Series = {
  id: string; name: string; kind: string; source: string; error?: string;
  last_date?: string; last?: number; chg_1?: number | null; chg_5?: number | null; chg_20?: number | null;
  chg_unit?: string; pct_1y?: number | null; age_days?: number; stale?: boolean; spark?: number[];
  pairs?: { group: string; sign: string }[];
};
type Signal = { x: string; name?: string; target: string; direction: string; text: string; t: string;
  now?: { date: string; chg_pct: number; pct: number } | null; stale?: boolean };
type Overview = { as_of: string; generated_at: string; categories: { name: string; series: Series[] }[];
  signals: Signal[]; note: string; errors: number };

const fmtNum = (v?: number) => v == null ? "–" : Math.abs(v) >= 1e9 ? (v / 1e9).toFixed(1) + "B"
  : Math.abs(v) >= 1000 ? v.toLocaleString(undefined, { maximumFractionDigits: 0 }) : v.toFixed(v < 10 ? 3 : 2);
const fmtChg = (v?: number | null, unit = "%") => v == null ? "–" : `${v > 0 ? "+" : ""}${v}${unit === "%" ? "%" : ""}`;
const tone = (v?: number | null) => v == null || v === 0 ? "text-muted-foreground" : v > 0 ? "text-red-500" : "text-green-600";

function Spark({ data }: { data?: number[] }) {
  if (!data || data.length < 2) return <div className="h-8" />;
  const lo = Math.min(...data), hi = Math.max(...data), W = 120, H = 32;
  const pts = data.map((v, i) => `${(i / (data.length - 1)) * W},${H - ((v - lo) / (hi - lo || 1)) * (H - 2) - 1}`).join(" ");
  return <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-8" preserveAspectRatio="none">
    <polyline points={pts} fill="none" stroke="#2563eb" strokeWidth={1.2} vectorEffect="non-scaling-stroke" />
  </svg>;
}

export default function XassetPage() {
  const [data, setData] = useState<Overview | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [detail, setDetail] = useState<{ id: string; name: string; history: [string, number][] } | null>(null);

  const load = (force = false) => {
    setLoading(true);
    fetch(`/api/market/xasset${force ? "?force=true" : ""}`)
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((d) => { setData(d); setErr(null); })
      .catch((e) => setErr(`加载失败 ${e}`))
      .finally(() => setLoading(false));
  };
  useEffect(() => load(), []);
  useEffect(() => {
    if (!sel) return;
    fetch(`/api/market/xasset/${sel}`).then((r) => r.json()).then(setDetail).catch(() => setDetail(null));
  }, [sel]);

  return (
    <div className="space-y-4 p-4 max-w-7xl mx-auto">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-semibold">跨资产</h1>
          <p className="text-xs text-muted-foreground">期货、运价、海外商品、加密、波动率和地缘风险。只读版:每天第一次打开时从公开接口拉取,之后读缓存。</p>
        </div>
        <button onClick={() => load(true)} disabled={loading}
          className="text-xs flex items-center gap-1 px-2 py-1 rounded border border-border hover:bg-muted disabled:opacity-50">
          <RefreshCw className={`h-3 w-3 ${loading ? "animate-spin" : ""}`} />{loading ? "加载中…" : "重新拉取"}
        </button>
      </div>
      {err && <div className="text-sm text-red-500">{err}</div>}
      {loading && !data && <div className="text-sm text-muted-foreground">第一次加载要并发拉取 36 个序列,约 10 秒…</div>}

      {data && (
        <>
          <Card>
            <CardHeader className="pb-2"><CardTitle className="text-sm">研究里样本外通过的信号(只展示,不择时)</CardTitle></CardHeader>
            <CardContent className="grid md:grid-cols-3 gap-3">
              {data.signals.map((s) => (
                <div key={s.x} className="rounded border border-border p-2 space-y-1">
                  <div className="text-xs font-medium">{s.name} → {s.target} <span className="text-muted-foreground">({s.direction === "+" ? "同向" : "反向"})</span></div>
                  <div className="text-[11px] text-muted-foreground">{s.text}</div>
                  {s.now ? (
                    <div className="text-xs">
                      最近 {s.now.date}:<b className={tone(s.now.chg_pct)}>{fmtChg(s.now.chg_pct)}</b>
                      <span className="text-muted-foreground">,幅度超过近 3 年 {(s.now.pct * 100).toFixed(0)}% 的交易日</span>
                      {s.stale && <span className="text-red-500"> · 数据过期</span>}
                    </div>
                  ) : <div className="text-xs text-muted-foreground">没有数据</div>}
                  <div className="text-[10px] text-muted-foreground">t 值:{s.t}</div>
                </div>
              ))}
            </CardContent>
          </Card>

          {data.categories.map((c) => (
            <div key={c.name} className="space-y-2">
              <div className="text-sm font-medium">{c.name}</div>
              <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-2">
                {c.series.map((s) => (
                  <button key={s.id} onClick={() => setSel(s.id === sel ? null : s.id)}
                    className={`text-left rounded-md border bg-card p-2 hover:border-blue-400 ${sel === s.id ? "border-blue-500" : "border-border"}`}>
                    <div className="flex items-center justify-between gap-1">
                      <div className="text-[11px] truncate" title={s.name}>{s.name}</div>
                      {s.stale && <span className="text-[9px] px-1 rounded bg-red-50 text-red-600">过期</span>}
                    </div>
                    {s.error ? <div className="text-[10px] text-red-500 mt-1 line-clamp-2">{s.error}</div> : (
                      <>
                        <div className="flex items-baseline justify-between">
                          <span className="text-sm font-semibold tabular-nums">{fmtNum(s.last)}</span>
                          <span className={`text-xs tabular-nums ${tone(s.chg_1)}`}>{fmtChg(s.chg_1, s.chg_unit)}</span>
                        </div>
                        <Spark data={s.spark} />
                        <div className="flex justify-between gap-1 text-[10px] text-muted-foreground tabular-nums whitespace-nowrap">
                          <span title="20 个交易日变化">20日 {fmtChg(s.chg_20 == null ? null : Math.round(s.chg_20 * 10) / 10, s.chg_unit)}</span>
                          <span title="近 1 年分位(0–100)">分位 {s.pct_1y == null ? "–" : (s.pct_1y * 100).toFixed(0)}</span>
                        </div>
                        <div className="text-[9px] text-muted-foreground">{s.last_date}</div>
                      </>
                    )}
                  </button>
                ))}
              </div>
              {c.series.some((s) => s.id === sel) && detail && detail.id === sel && (
                <Card>
                  <CardHeader className="pb-1"><CardTitle className="text-sm">{detail.name} · 近 3 年</CardTitle></CardHeader>
                  <CardContent>
                    <div className="h-64">
                      <ResponsiveContainer width="100%" height="100%">
                        <LineChart data={detail.history.map(([d, v]) => ({ d, v }))}>
                          <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                          <XAxis dataKey="d" tick={{ fontSize: 10 }} minTickGap={40} />
                          <YAxis tick={{ fontSize: 10 }} domain={["auto", "auto"]} width={60} />
                          <Tooltip formatter={(v) => [v, detail.name]} />
                          <Line type="monotone" dataKey="v" stroke="#2563eb" dot={false} strokeWidth={1.5} isAnimationActive={false} />
                        </LineChart>
                      </ResponsiveContainer>
                    </div>
                    {(c.series.find((s) => s.id === sel)?.pairs?.length ?? 0) > 0 && (
                      <div className="text-[11px] text-muted-foreground mt-2">
                        研究里对应的股票组:{c.series.find((s) => s.id === sel)!.pairs!.map((p) => `${p.group}(${p.sign === "+" ? "同向" : p.sign === "-" ? "反向" : "不预设"})`).join("、")}
                      </div>
                    )}
                  </CardContent>
                </Card>
              )}
            </div>
          ))}
          <div className="text-[10px] text-muted-foreground">{data.note} 数据日期 {data.as_of}(北京),生成于 {data.generated_at}。</div>
        </>
      )}
    </div>
  );
}
