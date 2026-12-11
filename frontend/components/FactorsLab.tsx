"use client";

import { Panel, SourceTag } from "@/components/PageShell";
import { HBars } from "@/components/MiniCharts";
import { useState, useEffect, Suspense } from "react";
import { useSearchParams, useRouter } from "next/navigation";
import Link from "next/link";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { BetaShell } from "@/components/BetaShell";
import { api } from "@/lib/api";
import { useToast } from "@/lib/useToast";
import type { FactorIcRow, IcHeatmap } from "@/types/beta";
import {
  LineChart, Line, XAxis, YAxis, Tooltip, ReferenceLine, ResponsiveContainer, CartesianGrid,
  ScatterChart, Scatter, ZAxis,
} from "recharts";

import { AlertTriangle, CheckCircle2, Zap, RotateCw } from "lucide-react";
import { V5_IC_LABELS, V5_IC_TO_STRATEGY } from "@/lib/v5Strategies";
import { factorDescription } from "@/lib/factorDescriptions";

const IC_LABELS = V5_IC_LABELS;
const SCORE_TO_STRATEGY = V5_IC_TO_STRATEGY;

const ML_SCORE_DISCLAIMER =
  "该分数为实验性排序信号，未经样本外周期验证，不构成投资建议，请结合 V5 综合判断。非 demo 版本亦不代表已通过有效性验证。";

function mlRowIsDemo(p: Record<string, unknown>): boolean {
  if (typeof p.is_demo === "boolean") return p.is_demo;
  const mv = String(p.model_version ?? "");
  return mv.startsWith("demo_");
}

function FactorsLabInner({ mode }: { mode: "factors" | "ml" }) {
  const toast = useToast();
  const router = useRouter();
  const sp = useSearchParams();
  // 模型与策略(/qlib)只显示 ML 内容;因子页的旧链接 ?tab=ml 跳到 /qlib
  const tab = mode === "ml" ? "ml" : sp.get("tab") || "library";

  const [factors, setFactors] = useState<Record<string, unknown>[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [analysis, setAnalysis] = useState<Record<string, unknown> | null>(null);
  const [values, setValues] = useState<Record<string, unknown>[]>([]);
  const [computing, setComputing] = useState(false);
  const [forwardDays, setForwardDays] = useState(20);
  const [icData, setIcData] = useState<{ factors: Record<string, FactorIcRow> } | null>(null);
  const [heatmap, setHeatmap] = useState<IcHeatmap | null>(null);
  const [corr, setCorr] = useState<{ matrix: Record<string, Record<string, number>>; factors: string[] } | null>(null);
  const [customName, setCustomName] = useState("");
  const [customFormula, setCustomFormula] = useState("0.5*F002 + 0.3*F008 + 0.2*F009");
  const [customList, setCustomList] = useState<{ factor_id: string; name: string; formula: string }[]>([]);
  const [decay, setDecay] = useState<Record<string, unknown> | null>(null);
  const [icReview, setIcReview] = useState<Record<string, unknown> | null>(null);
  const [merging, setMerging] = useState(false);
  const [mergeResult, setMergeResult] = useState<Record<string, unknown> | null>(null);
  const [combinations, setCombinations] = useState<Record<string, unknown>[]>([]);
  const [comboName, setComboName] = useState("my_combo");
  const [comboMethod, setComboMethod] = useState("equal");
  const [comboFactors, setComboFactors] = useState("F010,F011,F012,F013");
  const [savingCombo, setSavingCombo] = useState(false);
  const [exprValid, setExprValid] = useState<{ valid?: boolean; kind?: string; error?: string } | null>(null);
  const [gpRunning, setGpRunning] = useState(false);
  const [gpWinners, setGpWinners] = useState<Record<string, unknown>[]>([]);
  const [gpReport, setGpReport] = useState<Record<string, unknown> | null>(null);
  const [mlPreds, setMlPreds] = useState<Record<string, unknown>[]>([]);
  const [mlValidation, setMlValidation] = useState<Record<string, unknown> | null>(null);
  const [mlEnabled, setMlEnabled] = useState(false);
  const [mlTraining, setMlTraining] = useState(false);
  const [loadError, setLoadError] = useState(false);
  const [health, setHealth] = useState<Record<string, { status: string; mean_ic: number | null; ir: number | null }>>({});
  const [decayedCount, setDecayedCount] = useState(0);

  const loadFactors = () => {
    setLoadError(false);
    api.factorsList()
      .then((d) => setFactors(d.factors || []))
      .catch(() => setLoadError(true));
    api.customFactorsList().then((d) => setCustomList(d.factors || [])).catch(() => {});
    api.factorsHealth().then((d) => { setHealth(d.factors || {}); setDecayedCount(d.decayed_count || 0); }).catch(() => {});
  };

  useEffect(() => { loadFactors(); }, []);

  const HEALTH_COLOR: Record<string, string> = {
    strong: "bg-primary", weak: "bg-amber-500", decayed: "bg-destructive", unknown: "bg-muted-foreground/40",
  };
  const HEALTH_LABEL: Record<string, string> = {
    strong: "有效(显著IC)", weak: "减弱(边际)", decayed: "已衰减(IC失效)", unknown: "样本不足",
  };

  useEffect(() => {
    if (tab === "ic") {
      api.factorIc(60, 20).then(setIcData).catch(() => {});
      api.factorIcHeatmap(60).then(setHeatmap).catch(() => {});
    }
    if (tab === "correlation") api.factorCorrelation().then(setCorr).catch(() => {});
    if (tab === "decay" && selected) {
      let tries = 0;
      const fetchDecay = () => {
        api.factorDecay(selected, forwardDays).then((d) => {
          setDecay(d);
          // pending: 后台子进程正在算(~18s),轮询直到出结果
          if ((d as { pending?: boolean })?.pending && tries < 10) {
            tries++;
            setTimeout(fetchDecay, 4000);
          }
        }).catch(() => setDecay(null));
      };
      fetchDecay();
    }
    if (tab === "merge") {
      // IC 复核按需在后台子进程算(4 因子 × 240 日期),没算好返回 pending,隔几秒再取
      let tries = 0;
      const fetchReview = () => {
        api.icReview().then((d) => {
          setIcReview(d);
          if ((d as { pending?: boolean })?.pending && tries < 60) {
            tries++;
            setTimeout(fetchReview, 5000);
          }
        }).catch(() => setIcReview(null));
      };
      fetchReview();
      api.factorCombinationsList().then((d) => setCombinations(d.combinations || [])).catch(() => {});
    }
    if (tab === "ml") {
      api.qlibPredictions(30).then((r) => {
        setMlEnabled(!!r.enabled);
        setMlPreds(r.predictions || []);
        setMlValidation((r.validation as Record<string, unknown>) || null);
      }).catch(() => {});
    }
    if (tab === "gp") {
      api.factorGpRuns(10).then((r) => {
        const last = r.runs?.[0];
        if (last?.candidates) setGpWinners(last.candidates as Record<string, unknown>[]);
        setGpReport((last?.report as Record<string, unknown>) || null);
      }).catch(() => {});
    }
  }, [tab, selected, forwardDays]);

  const computeAll = async () => {
    setComputing(true);
    try {
      const d = await api.factorsCompute("full");
      toast.success(`因子计算完成: ${d.factors_computed} 条${d.backfill ? "（含历史）" : ""}`);
      api.factorsList().then((r) => setFactors(r.factors || []));
    } catch (e) { toast.error(e instanceof Error ? e.message : "计算失败"); }
    setComputing(false);
  };

  const computeIncremental = async () => {
    setComputing(true);
    try {
      const d = await api.factorsCompute("incremental");
      toast.success(`增量更新: ${d.cells_written ?? 0} 条 (${d.stocks_touched ?? 0} 股)`);
      api.factorsList().then((r) => setFactors(r.factors || []));
    } catch (e) { toast.error(e instanceof Error ? e.message : "增量失败"); }
    setComputing(false);
  };

  const neutralizeSelected = async () => {
    if (!selected) return;
    try {
      const d = await api.factorNeutralize(selected);
      if (d.error) throw new Error(d.error);
      toast.success(`中性化完成 → ${d.output_factor_id}`);
      api.factorsList().then((r) => setFactors(r.factors || []));
    } catch (e) { toast.error(e instanceof Error ? e.message : "中性化失败"); }
  };

  const selectFactor = async (fid: string) => {
    setSelected(fid);
    try {
      const [a, v] = await Promise.all([
        api.factorAnalysis(fid, forwardDays),
        api.factorValues(fid),
      ]);
      setAnalysis(a);
      setValues(v.values || []);
    } catch (e) {
      setAnalysis(null);
      setValues([]);
      toast.error(`${fid}: ${e instanceof Error ? e.message : "加载失败"}`);
    }
  };

  useEffect(() => { if (selected) selectFactor(selected); }, [forwardDays]);

  const createCustom = async () => {
    try {
      const isTs = customFormula.includes("$") || /Mean|Std|Ref|Delta|Rank/.test(customFormula);
      const r = isTs
        ? await api.computeFactorExpression(customName || "expr", customFormula)
        : await api.createCustomFactor(customName, customFormula);
      if (r.error) throw new Error(r.error);
      toast.success(`已创建 ${r.factor_id}`);
      api.customFactorsList().then((d) => setCustomList(d.factors || []));
      api.factorsList().then((d) => setFactors(d.factors || []));
    } catch (e) { toast.error(e instanceof Error ? e.message : "创建失败"); }
  };

  const validateExpr = async () => {
    const r = await api.validateFactorExpression(customFormula);
    setExprValid(r);
    if (r.valid) toast.success(`公式有效 (${r.kind})`);
    else toast.error(r.error || "无效");
  };

  const runGp = async () => {
    setGpRunning(true);
    try {
      const r = await api.factorGpRun({ population: 8, generations: 4 });
      if (r.error) throw new Error(r.error);
      setGpWinners((r.winners as Record<string, unknown>[]) || []);
      setGpReport((r.report as Record<string, unknown>) || null);
      toast.success(`GP 完成: ${r.winners?.length ?? 0} 候选`);
      api.factorsList().then((d) => setFactors(d.factors || []));
    } catch (e) { toast.error(e instanceof Error ? e.message : "GP 失败"); }
    setGpRunning(false);
  };

  const trainMl = async () => {
    setMlTraining(true);
    try {
      const r = await api.qlibTrain();
      toast.success(`训练已提交: ${r.job_id || r.status}`);
      setTimeout(() => api.qlibPredictions(30).then((x) => setMlPreds(x.predictions || [])), 3000);
    } catch (e) { toast.error(e instanceof Error ? e.message : "训练失败"); }
    setMlTraining(false);
  };

  const goBacktest = (strategy: string) => {
    router.push(`/backtest?strategy=${strategy}`);
  };

  const runPresetMerge = async () => {
    setMerging(true);
    try {
      const r = await api.factorMergePreset();
      if (r.error) throw new Error(String(r.error));
      setMergeResult(r);
      toast.success(`合成完成 ${r.success_count}/${r.presets_run}`);
      api.factorsList().then((d) => setFactors(d.factors || []));
      api.icReview().then(setIcReview).catch(() => {});
      api.factorCombinationsList().then((d) => setCombinations(d.combinations || [])).catch(() => {});
    } catch (e) { toast.error(e instanceof Error ? e.message : "合成失败"); }
    setMerging(false);
  };

  const saveCombination = async () => {
    setSavingCombo(true);
    try {
      const factor_ids = comboFactors.split(",").map((s) => s.trim()).filter(Boolean);
      const r = await api.createFactorCombination({
        name: comboName,
        factor_ids,
        weight_method: comboMethod,
        materialize: true,
      });
      if (r.error) throw new Error(String(r.error));
      const m = (r.materialize || {}) as { output_factor_id?: string; weights_mode?: string;
        history_ic?: { mean_ic: number | null; nw_t: number | null; n_eff: number } | null;
        walk_forward?: { first_weighted_date?: string } };
      const hic = m.history_ic;
      toast.success(
        `方案 #${r.id} → ${r.output_factor_id || m.output_factor_id}`
        + (m.weights_mode === "walk_forward" ? ` · 逐日滚动定权(${m.walk_forward?.first_weighted_date ?? "-"} 起有值)` : "")
        + (hic ? ` · 历史 IC ${hic.mean_ic} / NW t ${hic.nw_t ?? "-"}(有效样本 ${hic.n_eff})` : ""),
      );
      api.factorCombinationsList().then((d) => setCombinations(d.combinations || []));
      api.factorsList().then((d) => setFactors(d.factors || []));
    } catch (e) { toast.error(e instanceof Error ? e.message : "保存失败"); }
    setSavingCombo(false);
  };

  const setTab = (t: string) => router.push(t === "ml" ? "/qlib" : `/factors?tab=${t}`);
  useEffect(() => {
    if (mode === "factors" && sp.get("tab") === "ml") router.replace("/qlib");
  }, [mode, sp, router]);

  const factor = factors.find((f) => f.factor_id === selected);

  return (
    <BetaShell title="因子实验室" subtitle="因子库 · IC 分析 · 自定义因子 · 相关矩阵">

      {mode === "factors" && (
      <div className="flex gap-2 flex-wrap">
        {[
          ["library", "因子库"],
          ["ic", "IC 分析"],
          ["custom", "表达式"],
          ["gp", "因子挖掘"],
          ["correlation", "相关矩阵"],
          ["decay", "IC 衰减"],
          ["merge", "因子合成"],
        ].map(([id, label]) => (
          <button key={id} onClick={() => setTab(id)}
            className={`px-3 py-1 text-xs rounded ${tab === id ? "bg-primary text-primary-foreground" : "bg-muted"}`}>
            {label}
          </button>
        ))}
        <button onClick={computeIncremental} disabled={computing}
          className="text-xs bg-muted px-3 py-1 rounded disabled:opacity-50 inline-flex items-center gap-1">
          <Zap className="h-3 w-3" /> {computing ? "…" : "增量"}
        </button>
        <button onClick={computeAll} disabled={computing}
          className="text-xs bg-primary text-primary-foreground px-3 py-1 rounded disabled:opacity-50 inline-flex items-center gap-1">
          <RotateCw className={`h-3 w-3 ${computing ? "animate-spin" : ""}`} /> {computing ? "计算中…" : "全量计算"}
        </button>
      </div>
      )}

      {tab === "library" && (
        <>
          {loadError && (
            <div className="rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs flex items-center justify-between">
              <span>因子列表加载失败（后端可能正在重启）</span>
              <button onClick={loadFactors} className="border rounded px-2 py-0.5 hover:bg-muted">重试</button>
            </div>
          )}
          {!loadError && factors.length === 0 && (
            <p className="text-xs text-muted-foreground py-2">加载中…</p>
          )}
          {/* 因子衰减告警 + 图例 */}
          <div className="flex items-center justify-between text-[11px] text-muted-foreground flex-wrap gap-2">
            <div className="flex items-center gap-3">
              {(["strong", "weak", "decayed", "unknown"] as const).map((s) => (
                <span key={s} className="flex items-center gap-1">
                  <span className={`inline-block w-2 h-2 rounded-full ${HEALTH_COLOR[s]}`} />
                  {HEALTH_LABEL[s]}
                </span>
              ))}
            </div>
            {decayedCount > 0 && (
              <span className="text-destructive font-medium inline-flex items-center gap-1"><AlertTriangle className="h-3.5 w-3.5" /> {decayedCount} 个因子已衰减</span>
            )}
          </div>
          {(() => {
            const withIc = factors
              .map((f) => ({ f, h: health[f.factor_id as string] }))
              .filter((x) => x.h?.mean_ic != null)
              .sort((a, b) => Math.abs(b.h!.mean_ic!) - Math.abs(a.h!.mean_ic!))
              .slice(0, 15);
            const cats = new Map<string, Record<string, unknown>[]>();
            // 只有一两个因子的小类别并起来:F001–F008 是 V5 各维度分,其余归“其他单因子”
            const catN = new Map<string, number>();
            factors.forEach((f) => { const c = (f.category as string) || "其他"; catN.set(c, (catN.get(c) ?? 0) + 1); });
            const groupOf = (f: Record<string, unknown>) => {
              const c = (f.category as string) || "其他";
              if ((catN.get(c) ?? 0) >= 3) return c;
              return /^F00[1-8]$/.test(f.factor_id as string) ? "V5 维度分" : "其他单因子";
            };
            factors.forEach((f) => { const c = groupOf(f); cats.set(c, [...(cats.get(c) ?? []), f]); });
            const tone: Record<string, string> = { strong: "var(--primary)", weak: "#f59e0b", decayed: "#ef4444", unknown: "var(--muted-foreground)" };
            return (
              <>
                <Panel title="IC 绝对值最大的 15 个因子" source={<SourceTag>{withIc.length ? "点一条看详情" : "还没有 IC 数据"}</SourceTag>} className="!mb-2">
                  {withIc.length ? (
                    <HBars
                      rows={withIc.map(({ f, h }) => ({ key: f.factor_id as string, label: `${f.factor_id} ${f.name}`, value: h!.mean_ic!, sub: h!.ir != null ? `IR ${h!.ir}` : undefined, color: tone[h!.status] ?? tone.unknown }))}
                      fmt={(v) => v.toFixed(3)}
                      onPick={(k) => selectFactor(k)}
                      picked={selected}
                    />
                  ) : <p className="text-xs text-muted-foreground">因子健康数据还没算出来(“全量计算”后会有)。</p>}
                </Panel>
                <div className="space-y-2">
                  {[...cats.entries()].map(([c, fs], ci) => (
                    <details key={c} open={ci === 0} className="afr-glass rounded-2xl px-3 py-2">
                      <summary className="cursor-pointer select-none text-sm font-medium">
                        {c} <span className="ml-1 text-xs font-normal text-muted-foreground">{fs.length} 个
                          {(["strong", "weak", "decayed"] as const).map((st) => {
                            const n = fs.filter((f) => health[f.factor_id as string]?.status === st).length;
                            return n ? <span key={st} className="ml-2">· {HEALTH_LABEL[st]} {n}</span> : null;
                          })}
                        </span>
                      </summary>
                      <div className="mt-2 grid grid-cols-1 gap-x-4 sm:grid-cols-2 xl:grid-cols-3">
                        {fs.map((f) => {
                          const h = health[f.factor_id as string];
                          const st = h?.status || "unknown";
                          return (
                            <button key={f.factor_id as string} onClick={() => selectFactor(f.factor_id as string)}
                              title={factorDescription(f)}
                              className={`flex items-center gap-2 rounded-lg px-2 py-1 text-left text-xs hover:bg-[var(--glass-strong)] ${selected === f.factor_id ? "bg-[var(--glass-strong)] font-medium" : ""}`}>
                              <span className={`inline-block h-2 w-2 shrink-0 rounded-full ${HEALTH_COLOR[st]}`} />
                              <span className="w-14 shrink-0 font-mono text-muted-foreground">{f.factor_id as string}</span>
                              <span className="flex-1 truncate">{f.name as string}</span>
                              {h?.mean_ic != null && <span className="font-mono tabular-nums text-muted-foreground">{h.mean_ic.toFixed(3)}</span>}
                            </button>
                          );
                        })}
                      </div>
                    </details>
                  ))}
                </div>
              </>
            );
          })()}
          {factor && (
            <div className="rounded-md bg-muted/40 px-3 py-2 text-xs text-muted-foreground leading-relaxed">
              <span className="font-mono text-foreground">{factor.factor_id as string}</span>
              <span className="font-medium text-foreground ml-1">{factor.name as string}</span>
              <span className="ml-1">({factor.category as string})</span>
              {factor.category === "合成" && <span className="ml-1 text-amber-700 dark:text-amber-500">研究用,未经准入</span>}
              {" "}— {factorDescription(factor)}
            </div>
          )}
          {analysis && factor && (
            <div className="grid md:grid-cols-2 gap-4">
              <Card>
                <CardHeader className="flex flex-row justify-between items-center">
                  <CardTitle className="text-sm">{factor.name as string} IC</CardTitle>
                  <div className="flex gap-2">
                    <button type="button" onClick={neutralizeSelected}
                      className="text-[10px] text-muted-foreground hover:text-primary">中性化</button>
                    <Link href={`/backtest?strategy=${SCORE_TO_STRATEGY[factor.name as string] || "composite"}`}
                      className="text-[10px] text-primary">→ 回测</Link>
                  </div>
                </CardHeader>
                <CardContent className="text-xs space-y-2">
                  <label>未来收益
                    <select value={forwardDays} onChange={(e) => setForwardDays(+e.target.value)} className="ml-1 border rounded">
                      {[5, 10, 20, 60].map((n) => <option key={n} value={n}>{n}日</option>)}
                    </select>
                  </label>
                  <p>
                    Mean IC {String(analysis.mean_ic)} · IR {String(analysis.ir)}
                    {analysis.survivorship_adjusted && <span className="text-muted-foreground ml-1">· 幸存者校正</span>}
                  </p>
                  {analysis.ic_significance && typeof analysis.ic_significance === "object" && (
                    <p>
                      {(analysis.ic_significance as Record<string, unknown>).t_stat_naive != null && (
                        <span className="text-muted-foreground">
                          NW t={String((analysis.ic_significance as Record<string, unknown>).t_stat ?? "样本不足")}
                          (按天 t={String((analysis.ic_significance as Record<string, unknown>).t_stat_naive)},有效样本 {String((analysis.ic_significance as Record<string, unknown>).n_eff)}) ·{" "}
                        </span>
                      )}
                      p={String((analysis.ic_significance as Record<string, unknown>).p_value ?? "-")}
                      {(analysis.ic_significance as Record<string, unknown>).significance
                        ? ` ${(analysis.ic_significance as Record<string, unknown>).significance}`
                        : ""}
                      {(analysis.ic_significance as Record<string, unknown>).fdr_q != null && (
                        <span className="text-muted-foreground"> · FDR q={String((analysis.ic_significance as Record<string, unknown>).fdr_q)}</span>
                      )}
                    </p>
                  )}
                  {Array.isArray(analysis.ic) && (analysis.ic as { date: string; ic: number }[]).length > 0 && (
                    <div className="mt-2">
                      <p className="text-muted-foreground mb-1">IC 序列（近 {(analysis.ic as unknown[]).length} 期）</p>
                      <div className="flex items-end gap-px h-16 border rounded p-1 bg-muted/20">
                        {(analysis.ic as { ic: number }[]).slice(-30).map((pt, i) => (
                          <div key={i} title={String(pt.ic)}
                            className="flex-1 min-w-[2px]"
                            style={{ height: `${Math.min(100, Math.abs(pt.ic) * 200)}%`, background: pt.ic >= 0 ? "var(--up)" : "var(--down)" }} />
                        ))}
                      </div>
                    </div>
                  )}
                  {analysis.layer && typeof analysis.layer === "object" && (
                    <p className="mt-1">分层 Top {String((analysis.layer as Record<string, unknown>).top_avg)}% / Bottom {String((analysis.layer as Record<string, unknown>).bottom_avg)}% · 差 {(analysis.layer as Record<string, unknown>).spread as number}%</p>
                  )}
                  {analysis.turnover && typeof analysis.turnover === "object" && (analysis.turnover as Record<string, unknown>).daily_avg_turnover != null && (
                    <p>Top20% 日均换手 {((Number((analysis.turnover as Record<string, unknown>).daily_avg_turnover) * 100).toFixed(1))}%</p>
                  )}
                </CardContent>
              </Card>
              <Card>
                <CardHeader><CardTitle className="text-sm">Top 20 截面值</CardTitle></CardHeader>
                <CardContent className="max-h-48 overflow-auto text-xs">
                  {values.slice(0, 20).map((v, i) => (
                    <div key={i} className="flex justify-between border-b py-0.5">
                      <span>{v.code as string} {v.name as string}</span><span>{Number(v.value).toFixed(1)}</span>
                    </div>
                  ))}
                </CardContent>
              </Card>
              {analysis.monotonicity && typeof analysis.monotonicity === "object" && (
                <Card>
                  <CardHeader><CardTitle className="text-sm">分组单调性（5 组）</CardTitle></CardHeader>
                  <CardContent className="text-xs">
                    <p className="mb-2">
                      Spearman {(analysis.monotonicity as Record<string, unknown>).spearman != null
                        ? String((analysis.monotonicity as Record<string, unknown>).spearman)
                        : "-"}
                      {(analysis.monotonicity as Record<string, unknown>).monotonic === true && " · 单调 ✓"}
                    </p>
                    {Array.isArray((analysis.monotonicity as Record<string, unknown>).group_returns) && (
                      <div className="flex items-end gap-1 h-20 border rounded p-1 bg-muted/20">
                        {((analysis.monotonicity as Record<string, unknown>).group_returns as (number | null)[]).map((r, i) => (
                          <div key={i} className="flex-1 flex flex-col items-center justify-end h-full">
                            <div
                              className="w-full"
                              style={{ height: `${Math.min(100, Math.abs(r ?? 0) * 8)}%`, minHeight: r != null ? 2 : 0, background: (r ?? 0) >= 0 ? "var(--up)" : "var(--down)" }}
                              title={r != null ? `${r}%` : "-"}
                            />
                            <span className="text-[9px] text-muted-foreground">G{i + 1}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </CardContent>
                </Card>
              )}
              {analysis.long_short && typeof analysis.long_short === "object" && Array.isArray((analysis.long_short as Record<string, unknown>).cumulative) && (
                <Card>
                  <CardHeader><CardTitle className="text-sm">多空净值（Top20% − Bottom20%）</CardTitle></CardHeader>
                  <CardContent className="text-xs">
                    <p className="mb-2">
                      累计 {(analysis.long_short as Record<string, unknown>).total_return_pct != null
                        ? `${(analysis.long_short as Record<string, unknown>).total_return_pct}%`
                        : "-"}
                      <span className="text-muted-foreground"> · {(analysis.long_short as Record<string, unknown>).n_periods as number} 期</span>
                    </p>
                    <div className="flex items-end gap-px h-16 border rounded p-1 bg-muted/20">
                      {((analysis.long_short as Record<string, unknown>).cumulative as { nav: number }[]).slice(-40).map((pt, i, arr) => {
                        const min = Math.min(...arr.map((x) => x.nav));
                        const max = Math.max(...arr.map((x) => x.nav));
                        const span = max - min || 0.01;
                        const h = ((pt.nav - min) / span) * 100;
                        return (
                          <div key={i} title={String(pt.nav)}
                            className="flex-1 min-w-[2px] bg-primary/70"
                            style={{ height: `${Math.max(4, h)}%` }} />
                        );
                      })}
                    </div>
                  </CardContent>
                </Card>
              )}
            </div>
          )}
        </>
      )}

      {tab === "ic" && icData && (
        <div className="space-y-4">
          <div className="grid md:grid-cols-2 gap-3">
            {Object.entries(icData.factors || {}).map(([k, v]) => (
              <Card key={k}>
                <CardContent className="p-3 text-xs">
                  <div className="flex justify-between">
                    <span className="font-medium">{IC_LABELS[k] || k}</span>
                    <button onClick={() => goBacktest(SCORE_TO_STRATEGY[k] || "composite")} className="text-primary">回测 →</button>
                  </div>
                  <p className="mt-1">IC {v.mean_ic} · IR {v.ir} · 正向率 {(v.ic_positive_ratio * 100).toFixed(0)}%</p>
                  {v.significance && (
                    <p className="text-muted-foreground">
                      NW t {v.significance.nw_t ?? "样本不足"} · 有效样本 {v.significance.n_eff}
                      {v.significance.significant ? " · 显著" : ""}(按天 IR 不代表显著)
                    </p>
                  )}
                </CardContent>
              </Card>
            ))}
          </div>
          {heatmap && (
            <Card>
              <CardHeader><CardTitle className="text-sm">IC 热力矩阵（Mean IC）</CardTitle></CardHeader>
              <CardContent className="overflow-x-auto">
                <table className="text-[10px]">
                  <thead>
                    <tr>
                      <th className="p-1" />
                      {heatmap.forward_days.map((d) => <th key={d} className="p-1">{d}日</th>)}
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(heatmap.matrix).map(([row, cols]) => (
                      <tr key={row}>
                        <td className="p-1 font-medium">{IC_LABELS[row] || row}</td>
                        {heatmap.forward_days.map((d) => {
                          const v = cols[String(d)] ?? 0;
                          const intensity = Math.min(1, Math.abs(v) * 5);
                          const pct = ((0.1 + intensity * 0.6) * 100).toFixed(0);
                          const bg = `color-mix(in oklab, var(${v >= 0 ? "--up" : "--down"}) ${pct}%, transparent)`;
                          return <td key={d} className="p-1 text-center font-mono tabular-nums" style={{ background: bg }}>{v.toFixed(3)}</td>;
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </CardContent>
            </Card>
          )}
        </div>
      )}

      {tab === "custom" && (
        <Card>
          <CardHeader><CardTitle className="text-sm">表达式因子</CardTitle></CardHeader>
          <CardContent className="space-y-3 text-sm">
            <p className="text-xs text-muted-foreground">
              截面: F001*0.5+F002*0.5 · 时序: Mean($adj_close,20), Delta($volume,5), Rank(Delta($adj_close,1))
            </p>
            <input placeholder="名称" value={customName} onChange={(e) => setCustomName(e.target.value)} className="border rounded px-2 py-1 w-full" />
            <input placeholder="公式" value={customFormula} onChange={(e) => setCustomFormula(e.target.value)} className="border rounded px-2 py-1 w-full font-mono text-xs" />
            <div className="flex gap-2">
              <button onClick={validateExpr} className="border px-3 py-1 rounded text-xs">校验</button>
              <button onClick={createCustom} className="bg-primary text-primary-foreground px-3 py-1 rounded text-sm">创建并计算</button>
            </div>
            {exprValid && (
              <p className={`text-xs ${exprValid.valid ? "text-primary" : "text-destructive"}`}>
                {exprValid.valid ? `✓ ${exprValid.kind}` : exprValid.error}
              </p>
            )}
            <ul className="text-xs space-y-1">{customList.map((c) => (
              <li key={c.factor_id} className="border-b py-1"><span className="font-mono">{c.factor_id}</span> {c.name}: {c.formula}</li>
            ))}</ul>
          </CardContent>
        </Card>
      )}

      {tab === "gp" && (
        <Card>
          <CardHeader><CardTitle className="text-sm">遗传规划因子挖掘</CardTitle></CardHeader>
          <CardContent className="text-xs space-y-3">
            <p className="text-muted-foreground">
              随机搜索时序表达式模板。按时间切段:前段挑选(按 Rank IC 的 NW t 排名),后 30% 检验;前几名只看检验段结果。
              全部候选(含落选)记入运行明细;结果研究用,未经准入。
            </p>
            {gpReport && (() => {
              const sel = gpReport.select as { start: string; end: string; days: number } | undefined;
              const tst = gpReport.test as { start: string; end: string; days: number } | undefined;
              const sb = gpReport.selection_bias as { n_trials: number; expected_max_t_null: number; t_minus_expected_max: number; dsr_ref: number } | undefined;
              return (
                <div className="rounded border p-2 bg-muted/30 space-y-0.5">
                  {sel && tst && <p>挑选段 {sel.start} ~ {sel.end}({sel.days} 天)· 检验段 {tst.start} ~ {tst.end}({tst.days} 天)</p>}
                  {sb && (
                    <p className="text-muted-foreground">
                      本轮试了 {sb.n_trials} 个公式:全无效时最好那个的 t 期望约 {sb.expected_max_t_null},第一名挑选段 t 扣掉后剩 {sb.t_minus_expected_max}
                      · DSR(参考){sb.dsr_ref} · 多重检验门槛 t ≥ {String(gpReport.bonferroni_t ?? "-")}
                    </p>
                  )}
                </div>
              );
            })()}
            <button onClick={runGp} disabled={gpRunning}
              className="bg-primary text-primary-foreground px-3 py-1 rounded disabled:opacity-50">
              {gpRunning ? "挖掘中…" : "运行 GP 搜索"}
            </button>
            {gpWinners.length > 0 && (
              <table className="w-full">
                <thead><tr>
                  <th className="text-left p-1">因子</th><th className="text-left p-1">公式</th>
                  <th className="text-right p-1">挑选段 NW t</th><th className="text-right p-1">检验段 IC</th>
                  <th className="text-right p-1">检验段 NW t</th><th className="text-right p-1">有效样本</th><th className="text-left p-1">结论</th>
                  <th className="text-left p-1">历史值(可回测)</th>
                </tr></thead>
                <tbody>
                  {gpWinners.map((w, i) => (
                    <tr key={String(w.factor_id ?? w.formula ?? i)} className="border-t">
                      <td className="p-1 font-mono">{String(w.factor_id ?? "-")}</td>
                      <td className="p-1 font-mono">{String(w.formula_used ?? w.formula)}</td>
                      {w.test_nw_t !== undefined ? (
                        <>
                          <td className="p-1 text-right">{String(w.sel_nw_t ?? "-")}</td>
                          <td className="p-1 text-right">{String(w.test_mean_ic ?? "-")}</td>
                          <td className="p-1 text-right">{String(w.test_nw_t ?? "-")}</td>
                          <td className="p-1 text-right">{String(w.test_n_eff ?? "-")}</td>
                          <td className="p-1">
                            {w.test_significant_bonferroni ? "检验段显著(过多重检验)" : w.test_significant ? "检验段显著(未过多重检验)" : "检验段不显著"}
                          </td>
                          <td className="p-1 text-muted-foreground">
                            {(() => {
                              const h = w.history as { rows?: number; start?: string; end?: string; error?: string } | undefined;
                              if (!h) return w.test_significant ? "未补" : "只有最新一天(检验段不显著不补)";
                              if (h.error) return `补历史失败:${h.error}`;
                              return `${h.rows} 行,${h.start}~${h.end}(检验段起,样本外)`;
                            })()}
                          </td>
                        </>
                      ) : (
                        <td className="p-1 text-muted-foreground" colSpan={6}>旧记录(样本内 IC {String(w.mean_ic)},不可信)</td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </CardContent>
        </Card>
      )}

      {tab === "ml" && (
        <Card>
          <CardHeader className="flex flex-row justify-between">
            <CardTitle className="text-sm">Qlib / ML 预测</CardTitle>
            <Link href="/backtest?strategy=ml_pred" className="text-[10px] text-primary">ml_pred 回测 →</Link>
          </CardHeader>
          <CardContent className="text-xs space-y-3">
            <button onClick={trainMl} disabled={mlTraining || !mlEnabled}
              className="bg-primary text-primary-foreground px-3 py-1 rounded disabled:opacity-50">
              {mlTraining ? "提交中…" : "触发训练"}
            </button>
            {!mlEnabled && <p className="text-muted-foreground">AFR_QLIB_ENABLED=false</p>}
            {mlValidation?.has_runs && (
              <p className="text-[10px] text-muted-foreground">
                近窗验证 RankIC（均值）：
                <span className="font-mono font-semibold text-foreground">
                  {mlValidation.recent_mean_rank_ic != null ? String(mlValidation.recent_mean_rank_ic) : "—"}
                </span>
                {mlValidation.recent_rank_ic_std != null && (
                  <> · σ={String(mlValidation.recent_rank_ic_std)}</>
                )}
                {" · "}
                门控：
                <span className={mlValidation.predictions_approved ? "text-primary font-semibold" : "text-amber-700 dark:text-amber-500"}>
                  {(mlValidation.gate as { approved?: boolean })?.approved ? "已放行" : "未放行（仅展示）"}
                </span>
                {" · "}
                状态：{String(mlValidation.validation_status ?? "experimental")}
                {mlValidation.latest_run && typeof mlValidation.latest_run === "object" && (
                  <>
                    {" · "}
                    最近折 {String((mlValidation.latest_run as { test_window?: string }).test_window ?? "")}
                  </>
                )}
              </p>
            )}
            {mlValidation && !mlValidation.has_runs && (
              <p className="text-[10px] text-amber-700">尚无 Walk-Forward 验证记录；触发训练（H20 WF）后此处显示 OOS RankIC。</p>
            )}
            <p className="text-[10px] text-muted-foreground leading-snug">{ML_SCORE_DISCLAIMER}</p>
            <table className="w-full">
              <thead>
                <tr>
                  <th className="text-left p-1">代码</th>
                  <th className="text-left p-1">名称</th>
                  <th className="text-right p-1" title={ML_SCORE_DISCLAIMER}>ML分</th>
                  <th className="text-left p-1">版本</th>
                  <th className="text-right p-1">V5分</th>
                </tr>
              </thead>
              <tbody>
                {mlPreds.map((p) => {
                  const demo = mlRowIsDemo(p);
                  const mv = p.model_version != null ? String(p.model_version) : "—";
                  return (
                    <tr key={String(p.code)} className="border-t">
                      <td className="p-1 font-mono">{String(p.code)}</td>
                      <td className="p-1">{String(p.name)}</td>
                      <td
                        className={`p-1 text-right font-bold ${demo ? "bg-muted/60 border border-dashed border-muted-foreground/40 rounded" : ""}`}
                        title={ML_SCORE_DISCLAIMER}
                      >
                        {Number(p.score).toFixed(1)}
                        {demo && (
                          <span className="ml-1 text-[9px] font-normal text-muted-foreground align-middle">Demo</span>
                        )}
                      </td>
                      <td className="p-1 font-mono text-[10px] text-muted-foreground truncate max-w-[7rem]" title={mv}>
                        {mv}
                      </td>
                      <td className="p-1 text-right text-primary font-mono tabular-nums">{p.composite_v5 != null ? Number(p.composite_v5).toFixed(1) : "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {mlPreds.length > 1 && mlPreds.some((p) => p.composite_v5 != null) && (() => {
              const scatterData = mlPreds
                .filter((p) => p.composite_v5 != null)
                .map((p) => ({ ml: Number(p.score), v5: Number(p.composite_v5), name: String(p.code) }));
              return (
                <div className="mt-3">
                  <p className="text-muted-foreground mb-1">ML分 vs V5分 散点</p>
                  <ResponsiveContainer width="100%" height={200}>
                    <ScatterChart margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
                      <XAxis dataKey="ml" name="ML分" tick={{ fontSize: 9 }} label={{ value: "ML", position: "insideBottomRight", offset: -4, fontSize: 9 }} type="number" />
                      <YAxis dataKey="v5" name="V5分" tick={{ fontSize: 9 }} label={{ value: "V5", angle: -90, position: "insideLeft", offset: 8, fontSize: 9 }} type="number" />
                      <ZAxis range={[30, 30]} />
                      <Tooltip cursor={{ strokeDasharray: "3 3" }} content={({ payload }) => {
                        const d = payload?.[0]?.payload;
                        if (!d) return null;
                        return <div className="bg-white border rounded p-1 text-[10px]">{d.name}: ML {d.ml?.toFixed(1)} / V5 {d.v5?.toFixed(1)}</div>;
                      }} />
                      <Scatter data={scatterData} fill="var(--primary)" opacity={0.7} />
                    </ScatterChart>
                  </ResponsiveContainer>
                </div>
              );
            })()}
          </CardContent>
        </Card>
      )}

      {tab === "decay" && (
        <Card>
          <CardHeader><CardTitle className="text-sm">IC 衰减（lag 分析）</CardTitle></CardHeader>
          <CardContent className="text-xs space-y-3">
            <p className="text-muted-foreground">先在「因子库」选择因子；样本不足时 API 返回 insufficient_sample</p>
            <div className="flex flex-wrap gap-2">
              {factors.slice(0, 8).map((f) => (
                <button key={f.factor_id as string} onClick={() => setSelected(f.factor_id as string)}
                  className={`px-2 py-1 rounded border ${selected === f.factor_id ? "border-primary" : ""}`}>
                  {f.factor_id as string}
                </button>
              ))}
            </div>
            {decay?.error ? (
              <p className="text-amber-700">{String(decay.error)}{decay.reason ? `: ${String(decay.reason)}` : ""}</p>
            ) : decay?.lags ? (() => {
              const lagData = (decay.lags as { lag: number; mean_ic: number | null; n_periods: number }[])
                .map((r) => ({ lag: r.lag, ic: r.mean_ic != null ? Number(r.mean_ic.toFixed(4)) : null, n: r.n_periods }));
              return (
                <div>
                  <ResponsiveContainer width="100%" height={200}>
                    <LineChart data={lagData} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                      <XAxis dataKey="lag" tick={{ fontSize: 10 }} label={{ value: "lag(日)", position: "insideBottomRight", offset: -4, fontSize: 9 }} />
                      <YAxis tick={{ fontSize: 10 }} domain={["auto", "auto"]} />
                      <Tooltip formatter={((v: number) => [v.toFixed(4), "Mean IC"]) as any} labelFormatter={((l: unknown) => `Lag ${l}日`) as any} />
                      <ReferenceLine y={0} stroke="#888" strokeDasharray="3 3" />
                      <Line type="monotone" dataKey="ic" stroke="var(--primary)" dot={{ r: 4 }} strokeWidth={2} connectNulls />
                    </LineChart>
                  </ResponsiveContainer>
                  <table className="w-full text-left mt-2">
                    <thead><tr><th className="p-1">Lag</th><th className="p-1">Mean IC</th><th className="p-1">N</th></tr></thead>
                    <tbody>
                      {lagData.map((row) => (
                        <tr key={row.lag}><td className="p-1">{row.lag}日</td><td className="p-1">{row.ic ?? "-"}</td><td className="p-1">{row.n}</td></tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              );
            })() : (decay as { pending?: boolean })?.pending ? (
              <p className="text-muted-foreground">衰减分析后台计算中(约 20 秒），完成后自动显示…</p>
            ) : selected ? (
              <p>加载中…</p>
            ) : (
              <p>请选择因子</p>
            )}
          </CardContent>
        </Card>
      )}

      {tab === "merge" && (
        <Card>
          <CardHeader><CardTitle className="text-sm">预设因子合成（F010-F013 技术面）</CardTitle></CardHeader>
          <CardContent className="text-xs space-y-3">
            {icReview && !icReview.pending ? (
              <div className="rounded border p-2 bg-muted/30">
                <p className="inline-flex items-center gap-1">IC 稳定性复核(只作提醒,不挡合成)：
                  {icReview.ic_stable_ready
                    ? <span className="inline-flex items-center gap-1 text-primary"><CheckCircle2 className="h-3.5 w-3.5" />稳定</span>
                    : <span className="inline-flex items-center gap-1 text-amber-700 dark:text-amber-500"><AlertTriangle className="h-3.5 w-3.5" />未达标</span>}
                  <span className="text-muted-foreground">（稳定因子 {String(icReview.stable_count)}/{String(icReview.min_stable_required)}）</span></p>
                <p className="text-muted-foreground">{String(icReview.rule ?? "")} · 最近 {String(icReview.max_dates ?? "")} 个日期</p>
                <ul className="mt-1 space-y-0.5">
                  {((icReview.factors as { factor_id: string; mean_ic: number | null; nw_t: number | null; n_eff: number | null; status: string }[]) || []).map((f) => (
                    <li key={f.factor_id} className="font-mono">
                      {f.factor_id} IC {f.mean_ic ?? "-"} · NW t {f.nw_t ?? "-"} · 有效样本 {f.n_eff ?? "-"} ·{" "}
                      {f.status === "stable" ? "✓ 稳定" : f.status === "insufficient_sample" ? "样本不足" : "不显著"}
                    </li>
                  ))}
                </ul>
              </div>
            ) : (
              <p>IC 稳定性复核后台计算中(约几分钟)…</p>
            )}
            <p className="text-muted-foreground">等权 / IC_IR / 滚动最优各生成一个合成因子(需 AFR_FACTOR_MERGE_ENABLED=true)。每晚不再自动跑,要用时在这里手动运行;结果是研究用、未经准入(IC_IR 权重在样本内定的)</p>
            <button onClick={runPresetMerge} disabled={merging}
              className="bg-primary text-primary-foreground px-3 py-1 rounded text-sm disabled:opacity-50">
              {merging ? "合成中…" : "运行预设合成"}
            </button>
            {mergeResult?.results && (
              <ul className="space-y-1">
                {(mergeResult.results as { preset: string; factor_id?: string; merged_count?: number; error?: string;
                  oos?: { fit_end?: string; test_start?: string; test?: { ic_ir: { mean_ic: number | null; nw_t: number | null; n_eff: number }; equal: { mean_ic: number | null; nw_t: number | null } } | null } }[]).map((r) => (
                  <li key={r.preset} className="border-b py-1">
                    {r.error ? `${r.preset}: ${r.error}` : `${r.preset} → ${r.factor_id} (${r.merged_count} 只)`}
                    {r.oos?.test && (
                      <span className="block text-muted-foreground">
                        权重用 {r.oos.fit_end} 之前的数据定;检验段({r.oos.test_start} 起)IC_IR 合成 IC {String(r.oos.test.ic_ir.mean_ic)} / NW t {String(r.oos.test.ic_ir.nw_t ?? "-")}(有效样本 {r.oos.test.ic_ir.n_eff})vs 等权 IC {String(r.oos.test.equal.mean_ic)} / NW t {String(r.oos.test.equal.nw_t ?? "-")}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            )}
            <div className="border-t pt-3 space-y-2">
              <p className="font-medium">保存合成方案（持久化 + 历史回填）</p>
              <input className="border rounded px-2 py-1 w-full text-xs" placeholder="方案名称" value={comboName} onChange={(e) => setComboName(e.target.value)} />
              <input className="border rounded px-2 py-1 w-full font-mono text-xs" placeholder="F010,F011,..." value={comboFactors} onChange={(e) => setComboFactors(e.target.value)} />
              <select className="border rounded px-2 py-1 text-xs" value={comboMethod} onChange={(e) => setComboMethod(e.target.value)}>
                <option value="equal">等权</option>
                <option value="ic_ir">IC_IR</option>
                <option value="rolling_optimal">滚动最优</option>
              </select>
              <button onClick={saveCombination} disabled={savingCombo}
                className="bg-primary text-primary-foreground px-3 py-1 rounded text-sm disabled:opacity-50">
                {savingCombo ? "保存中…" : "保存方案"}
              </button>
            </div>
            {combinations.length > 0 && (
              <ul className="space-y-1 border-t pt-2">
                <p className="font-medium">已保存方案</p>
                {combinations.map((c) => (
                  <li key={String(c.id)} className="flex justify-between items-center border-b py-1">
                    <span>
                      #{String(c.id)} {String(c.name)} → {String(c.output_factor_id || "-")}
                      <span className="text-muted-foreground ml-1">({String(c.weight_method)})</span>
                    </span>
                    <Link href={`/backtest?strategy=factor_combination&combination_id=${c.id}`}
                      className="text-primary text-[10px]">回测 →</Link>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      )}

      {tab === "correlation" && corr && (
        <Card>
          <CardHeader><CardTitle className="text-sm">因子相关矩阵</CardTitle></CardHeader>
          <CardContent className="overflow-x-auto text-[10px]">
            <table>
              <thead><tr><th />{corr.factors.map((f) => <th key={f} className="p-1">{f}</th>)}</tr></thead>
              <tbody>
                {corr.factors.map((a) => (
                  <tr key={a}><td className="p-1 font-mono">{a}</td>
                    {corr.factors.map((b) => {
                      const v = corr.matrix[a]?.[b];
                      return <td key={b} className="p-1 text-center">{v != null ? v.toFixed(2) : "-"}</td>;
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      )}
    </BetaShell>
  );
}

export function FactorsLab({ mode = "factors" }: { mode?: "factors" | "ml" }) {
  return (
    <Suspense fallback={<div className="p-8 animate-pulse bg-muted rounded h-64" />}>
      <FactorsLabInner mode={mode} />
    </Suspense>
  );
}
