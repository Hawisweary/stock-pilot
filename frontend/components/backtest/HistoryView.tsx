"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useToast } from "@/lib/useToast";
import type { BacktestResult } from "@/types/beta";
import { HBars } from "@/components/MiniCharts";
import { Panel } from "@/components/PageShell";
import { EmptyState, ErrorState, Skeleton } from "@/components/ui/data-ui";
import { ResultView } from "./ResultView";
import { RollingView, ScanView, WalkView } from "./RobustViews";
import { signed, tone } from "./fmt";

const TYPE: Record<string, string> = { single: "单次", rolling: "滚动窗口", scan: "参数扫描", walkforward: "样本外" };
type Run = Awaited<ReturnType<typeof api.backtestHistory>>["runs"][number];
type Detail = Awaited<ReturnType<typeof api.backtestHistoryDetail>>;

const kv = (o?: Record<string, unknown> | null) =>
  Object.entries(o ?? {}).filter(([, v]) => v !== null && v !== undefined).map(([k, v]) => `${k}=${String(v)}`).join("  ");

/** 最近 30 次回测:点一行看当时的完整结果;勾两个以上比收益 */
export function HistoryView({ labelOf }: { labelOf: (id: string) => string }) {
  const toast = useToast();
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [err, setErr] = useState(false);
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [detail, setDetail] = useState<Detail | null>(null);

  const load = () => { setErr(false); api.backtestHistory(30).then((d) => setRuns(d.runs)).catch(() => setErr(true)); };
  useEffect(load, []);

  const open = (id: number) => {
    if (detail?.id === id) { setDetail(null); return; }
    api.backtestHistoryDetail(id).then((d) => {
      if (d.error) throw new Error(d.error);
      setDetail(d);
    }).catch((e) => toast.error(e instanceof Error ? e.message : "读取失败"));
  };
  const toggle = (id: number) => setSel((p) => { const n = new Set(p); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  if (err) return <ErrorState message="读取历史失败" onRetry={load} />;
  if (!runs) return <Skeleton className="h-64" />;
  if (!runs.length) return <EmptyState title="还没有回测记录" hint="到「单次回测」跑一次，结果会自动存到这里" />;
  const picked = runs.filter((r) => sel.has(r.id));
  const strat = (r: Run) => labelOf(String(r.params?.strategy ?? ""));
  return (
    <>
      <Panel title={`最近 ${runs.length} 次`} source="点一行看当时的完整结果；勾两个以上可以比收益">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[560px] text-sm">
            <thead><tr className="text-left text-xs text-muted-foreground">
              <th className="w-8" /><th className="pb-1.5 font-normal">时间</th><th className="pb-1.5 font-normal">类型</th><th className="pb-1.5 font-normal">策略</th>
              <th className="pb-1.5 text-right font-normal">天数</th><th className="pb-1.5 text-right font-normal">收益</th><th className="pb-1.5 text-right font-normal">夏普</th>
            </tr></thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.id} onClick={() => open(r.id)} className={`cursor-pointer border-t border-border hover:bg-[var(--hair)] ${detail?.id === r.id ? "bg-[var(--hair)]" : ""}`}>
                  <td className="py-2 pl-1" onClick={(e) => e.stopPropagation()}>
                    <input type="checkbox" aria-label={`选中 #${r.id}`} checked={sel.has(r.id)} onChange={() => toggle(r.id)} />
                  </td>
                  <td className="font-mono text-xs tabular-nums text-muted-foreground">{String(r.created_at).slice(5, 16).replace("T", " ")}</td>
                  <td>{TYPE[r.run_type ?? "single"] ?? r.run_type}</td>
                  <td><button type="button" className="text-left hover:underline" onClick={(e) => { e.stopPropagation(); open(r.id); }}>{strat(r)}</button></td>
                  <td className="text-right font-mono tabular-nums">{String(r.params?.days ?? r.params?.window ?? r.params?.train_days ?? "—")}</td>
                  <td className={`text-right font-mono tabular-nums ${tone(r.total_return_pct)}`}>{signed(r.total_return_pct)}</td>
                  <td className="pr-1 text-right font-mono tabular-nums">{r.sharpe == null ? "—" : Number(r.sharpe).toFixed(2)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
      {picked.length > 1 && (
        <Panel title={`选中 ${picked.length} 次的收益`} source="天数、股票池不同的不能直接比">
          <HBars rows={[...picked].sort((a, b) => (b.total_return_pct ?? 0) - (a.total_return_pct ?? 0)).map((r) => ({
            key: String(r.id), label: strat(r), value: r.total_return_pct ?? 0,
            sub: `${String(r.params?.days ?? r.params?.window ?? r.params?.train_days ?? "—")} 天 · 夏普 ${r.sharpe == null ? "—" : Number(r.sharpe).toFixed(2)}`, color: (r.total_return_pct ?? 0) >= 0 ? "var(--up)" : "var(--down)",
          }))} fmt={(v) => signed(v)} />
        </Panel>
      )}
      {detail && (
        <section aria-label="回测详情">
          <h2 className="mb-2 mt-6 text-lg font-semibold">{labelOf(String(detail.params?.strategy ?? ""))} · {TYPE[detail.run_type] ?? detail.run_type}
            <span className="ml-2 text-xs font-normal text-muted-foreground">#{detail.id} · {detail.created_at.slice(0, 16).replace("T", " ")}</span></h2>
          {detail.run_type === "rolling" ? <RollingView data={detail.result} />
            : detail.run_type === "scan" ? <ScanView data={detail.result} />
            : detail.run_type === "walkforward" ? <WalkView data={detail.result} />
            : <ResultView key={detail.id} name={labelOf(String(detail.params?.strategy ?? ""))} result={detail.result as BacktestResult} />}
          <details className="mb-4 text-xs text-muted-foreground">
            <summary className="cursor-pointer hover:text-foreground">参数和复现信息</summary>
            <p className="mt-1.5 break-all font-mono">{kv(detail.params)}</p>
            <p className="mt-1 break-all font-mono">{kv(detail.meta) || "旧记录，没有复现信息"}</p>
          </details>
        </section>
      )}
    </>
  );
}
