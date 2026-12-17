"use client";

// 质量看板:数据里哪些数字看着不对劲、各是什么问题、波动最大的是谁
import { useEffect, useState } from "react";
import Link from "next/link";
import { RefreshCw } from "lucide-react";
import { Panel, Split } from "@/components/PageShell";
import { HBars } from "@/components/MiniCharts";
import { cnDate } from "@/components/Shapes";
import { api } from "@/lib/api";
import { formatDataQualityFlag } from "@/lib/dataQualityLabels";
import { useToast } from "@/lib/useToast";

type Summary = Awaited<ReturnType<typeof api.getDataQualitySummary>>;
type Vol = Awaited<ReturnType<typeof api.getVolatilityForecast>>;
const LEVELS = [["critical", "严重", "#b45309"], ["warning", "要留意", "#f59e0b"], ["info", "提示", "#fcd34d"]] as const;
const name = (r: { stock_id: number; code?: string; name?: string }) => r.code
  ? <><Link href={`/stocks/${r.code}`} className="hover:text-primary hover:underline">{r.name || r.code}</Link> <span className="num text-xs text-muted-foreground">{r.code}</span></>
  : <span className="text-muted-foreground">编号 {r.stock_id}，没有代码</span>;

export function DataQualityDashboard() {
  const toast = useToast();
  const [date, setDate] = useState("");
  const [sum, setSum] = useState<Summary | null>(null);
  const [vol, setVol] = useState<Vol | null>(null);
  const [state, setState] = useState<"load" | "ok" | "err">("load");
  const [busy, setBusy] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let on = true;
    setState("load");
    api.getDataQualitySummary(date || undefined).then((d) => { if (on) { setSum(d); setState("ok"); } }).catch(() => { if (on) { setSum(null); setState("err"); } });
    api.getVolatilityForecast(date || undefined).then((d) => { if (on) setVol(d); }).catch(() => { if (on) setVol(null); });
    return () => { on = false; };
  }, [date, tick]);

  const run = async (id: string, label: string, f: () => Promise<unknown>) => {
    setBusy(id);
    try { await f(); toast.success(`${label}跑完了`); setTick((t) => t + 1); }
    catch (e: unknown) { toast.error(e instanceof Error ? e.message : `${label}没跑成`); }
    finally { setBusy(null); }
  };
  const ops = [
    { id: "dq", label: "重新检查数据", note: "把当天的行情、估值、财报过一遍", f: () => api.detectDataQuality(date || undefined) },
    { id: "regime", label: "更新市场状态", note: "结果在 A 股页的“估值与状态”", f: () => api.syncMarketRegime(date || undefined) },
    { id: "vol", label: "更新波动预测", note: "每只股票未来 20 天大概多颠", f: () => api.syncVolatilityForecast(date || undefined) },
  ];

  const total = sum?.total_alerts ?? 0;
  const bad = sum?.by_severity.critical ?? 0;
  const flags = new Map<string, number>();
  sum?.top_alerts.forEach((a) => a.flags.forEach((f) => flags.set(f, (flags.get(f) ?? 0) + 1)));
  const flagRows = [...flags].sort((a, b) => b[1] - a[1]).map(([k, v]) => ({ key: k, label: formatDataQualityFlag(k), value: v, color: "#f59e0b" }));
  const top = vol?.top_volatility ?? [];

  return (
    <Split side={
      <>
        <Panel title="手动跑一遍" sub="平时每天自动跑">
          <ul>{ops.map((o) => (
            <li key={o.id} className="flex items-center gap-3 border-b border-border py-2.5 text-sm">
              <span className="min-w-0 flex-1"><span className="block">{o.label}</span><span className="block text-xs text-muted-foreground">{o.note}</span></span>
              <button type="button" disabled={busy !== null} onClick={() => run(o.id, o.label, o.f)} className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border border-border px-3 py-1 hover:border-primary hover:text-primary disabled:opacity-50">
                <RefreshCw className={`h-3.5 w-3.5 ${busy === o.id ? "animate-spin" : ""}`} />{busy === o.id ? "在跑" : "跑"}
              </button>
            </li>
          ))}</ul>
        </Panel>
        {top.length > 0 && (
          <Panel title="接下来可能最颠的 20 只" sub={`预测的每天涨跌幅度，全部股票平均 ${(vol!.avg_forecast_vol_20 * 100).toFixed(1)}%`}>
            <HBars rows={top.map((r) => ({ key: String(r.stock_id), label: r.name || r.code || String(r.stock_id), value: r.forecast_vol_20 * 100 }))} fmt={(v) => `${v.toFixed(1)}%`} />
          </Panel>
        )}
      </>
    }>
      <Panel
        title={state === "load" ? "在查" : state === "err" ? "没取到检查结果" : total ? `${total} 只股票的数据看着不对劲，${bad} 只严重` : "没有发现不对劲的数据"}
        sub={sum?.trade_date ? `${cnDate(sum.trade_date)}检查的。有的是真的大涨大跌，有的是数据错了，要点进去看` : undefined}
        actions={<input type="date" value={date} onChange={(e) => setDate(e.target.value)} aria-label="看哪一天的检查结果" className="ml-auto rounded-full border border-border bg-[var(--glass)] px-3 py-1 text-sm" />}
      >
        {sum && total > 0 && (
          <>
            <div className="flex h-3 gap-0.5 overflow-hidden rounded-full">
              {LEVELS.map(([k, , c]) => sum.by_severity[k] ? <i key={k} style={{ flex: sum.by_severity[k], background: c }} /> : null)}
            </div>
            <div className="mt-2 flex flex-wrap gap-x-6 gap-y-1 text-sm">
              {LEVELS.map(([k, l, c]) => <span key={k} className="inline-flex items-center gap-1.5"><i className="h-2 w-2 rounded-full" style={{ background: c }} />{l} <b className="num">{sum.by_severity[k] ?? 0}</b></span>)}
            </div>
          </>
        )}
      </Panel>
      {sum && sum.top_alerts.length > 0 && (
        <>
          <Panel title={`最该先看的 ${sum.top_alerts.length} 只`}>
            <ul className="text-sm">
              {sum.top_alerts.map((a) => {
                const lv = LEVELS.find(([k]) => k === a.severity) ?? LEVELS[2];
                return (
                  <li key={a.stock_id} className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 border-b border-[var(--hair)] py-2 sm:grid-cols-[11em_minmax(0,1fr)_auto]">
                    <span>{name(a)}</span>
                    <span className="text-muted-foreground max-sm:order-3 max-sm:col-span-2 max-sm:text-[13px]">{a.flags.map(formatDataQualityFlag).join("、")}</span>
                    <span className="inline-flex items-center gap-1.5 whitespace-nowrap"><i className="h-2 w-2 rounded-full" style={{ background: lv[2] }} />{lv[1]}</span>
                  </li>
                );
              })}
            </ul>
          </Panel>
          <Panel title="这些股票里，哪种问题最多" sub="一只股票可以有几种">
            <HBars rows={flagRows} fmt={(v) => `${v} 只`} />
          </Panel>
        </>
      )}
    </Split>
  );
}
