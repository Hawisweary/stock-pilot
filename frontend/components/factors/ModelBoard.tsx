"use client";

// 机器学习模型给的排序:先说能不能信,再看它和 V5 评分差在哪
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Panel, Split } from "@/components/PageShell";
import { Histogram, PnlBars } from "@/components/MiniCharts";
import { api } from "@/lib/api";
import { useToast } from "@/lib/useToast";
import { btn, num, td, th } from "./common";

type Pred = { code: string; name: string; score: number; composite_v5?: number | null; model_version?: string; is_demo?: boolean };
type Gate = { approved?: boolean; metric_gate?: { mean_rank_ic?: number; min_mean_rank_ic?: number; full_mean_rank_ic?: number; total_folds?: number; recent_rank_ic?: number[] } };
type Valid = { has_runs?: boolean; predictions_approved?: boolean; recent_mean_rank_ic?: number | null; gate?: Gate; latest_run?: { test_window?: string } };
type Horizon = { horizon: number; pred_date: string; count: number };
const isDemo = (p: Pred) => p.is_demo ?? String(p.model_version ?? "").startsWith("demo_");

export function ModelBoard() {
  const toast = useToast();
  const [d, setD] = useState<{ enabled: boolean; validation?: Valid; predictions: Pred[]; horizon?: number; horizon_status?: Horizon[] } | null>(null);
  const [err, setErr] = useState(false);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => api.qlibPredictions(50).then((r) => setD(r as unknown as typeof d)).catch(() => setErr(true)), []);
  useEffect(() => { load(); }, [load]);
  if (err) return <p className="text-sm text-muted-foreground">现在取不到，稍后再来看。</p>;
  if (!d) return <div className="h-72 animate-pulse rounded-xl bg-[var(--hair)]" />;

  const v = d.validation, g = v?.gate?.metric_gate, ok = !!v?.predictions_approved;
  const preds = d.predictions ?? [];
  const when = d.horizon_status?.find((h) => h.horizon === d.horizon)?.pred_date;
  const v5 = preds.filter((p) => p.composite_v5 != null).map((p) => Number(p.composite_v5));
  const tied = preds.length > 1 && Number(preds[0].score).toFixed(1) === Number(preds[preds.length - 1].score).toFixed(1);
  const train = async () => {
    setBusy(true);
    try { await api.qlibTrain(); toast.success("已经开始训练，完成后刷新这页"); setTimeout(load, 3000); }
    catch (e) { toast.error(e instanceof Error ? e.message : "没启动成功"); }
    setBusy(false);
  };

  return (
    <>
      <Panel
        title={!v?.has_runs ? "模型还没检验过，排序先别当真" : ok ? "模型最近的预测合格，可以参考" : "模型最近的预测不合格，只能看看，不进选股"}
        sub={g ? `最近 ${g.recent_rank_ic?.length ?? 0} 次检验的平均预测力 ${num(g.mean_rank_ic)}，要到 ${num(g.min_mean_rank_ic, 2)} 才合格。${g.total_folds?.toLocaleString("zh-CN") ?? "—"} 次检验总平均 ${num(g.full_mean_rank_ic)}` : undefined}
        actions={d.enabled && <button type="button" onClick={train} disabled={busy} className={`${btn} ml-auto`}>{busy ? "在启动" : "重新训练"}</button>}
      >
        {!!g?.recent_rank_ic?.length && (
          <div className="max-w-[640px]">
            <PnlBars rows={g.recent_rank_ic.map((x, i) => ({ key: String(i), label: `第 ${i + 1} 次`, value: x }))} fmt={(x) => num(x)} />
            <p className="mt-2 text-xs text-muted-foreground">每次都是用过去的数据训练，再去猜没见过的一个月。正数是猜对方向，忽正忽负说明靠不住{v?.latest_run?.test_window ? `。最近一次检验的是 ${v.latest_run.test_window.replace("~", "到")}` : ""}。</p>
          </div>
        )}
      </Panel>
      {preds.length > 0 ? (
        <Split side={
          <Panel title={`里面 V5 到 60 分的只有 ${v5.filter((x) => x >= 60).length} 只`} sub="这些股票的 V5 综合分怎么分布。两边看法差得越多，越要自己再查一遍">
            <Histogram values={v5} markers={[{ at: 60, label: "60 分" }]} height={220} />
          </Panel>
        }>
          <Panel title={`模型分最高的 ${preds.length} 只`} sub={`${when ? `${when} 算的，` : ""}猜之后 ${d.horizon ?? 20} 天谁涨得多${tied ? "。它们并列满分，前后不代表高低" : ""}`}
            actions={<Link href="/backtest?strategy=ml_pred" className="ml-auto text-sm text-primary hover:underline">回测这个排序</Link>}>
            <div className="max-h-[560px] overflow-y-auto">
              <table className="w-full text-sm">
                <thead><tr className="border-b border-border text-xs text-muted-foreground"><th className={th}>股票</th><th className={th}>模型分</th><th className={th}>V5 分</th></tr></thead>
                <tbody>{preds.map((p) => (
                  <tr key={p.code} className="border-b border-border">
                    <td className={td}><Link href={`/stocks/${p.code}`} className="hover:text-primary">{p.name} <span className="text-xs text-muted-foreground">{p.code}</span></Link></td>
                    <td className={td}>{Number(p.score).toFixed(1)}{isDemo(p) && <span className="ml-1 text-xs text-muted-foreground">演示</span>}</td>
                    <td className={`${td} text-muted-foreground`}>{p.composite_v5 != null ? Number(p.composite_v5).toFixed(1) : "—"}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          </Panel>
        </Split>
      ) : <p className="text-sm text-muted-foreground">现在没有可看的排序{d.enabled ? "" : "，模型功能没有打开"}。{d.horizon_status?.length ? `上次算是 ${d.horizon_status[0].pred_date}。` : ""}</p>}
    </>
  );
}
