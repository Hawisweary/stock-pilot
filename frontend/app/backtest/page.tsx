"use client";

import { useState, useEffect, Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { BetaShell, BetaTabs, BETA_TABS } from "@/components/BetaShell";
import { BetaDualChart } from "@/components/BetaDualChart";
import { api } from "@/lib/api";
import { useToast } from "@/lib/useToast";
import { BACKTEST_PRESETS, type BacktestParams, type BacktestResult, type ExecutionStats, type MonteCarloStats, type OverfitStats } from "@/types/beta";
import { OverfitPanel } from "@/components/OverfitPanel";
import { ExecutionPanel } from "@/components/ExecutionPanel";
import type { McBand } from "@/components/BetaDualChart";
import { FALLBACK_STRATEGIES, LOOKBACK_STRATEGIES } from "@/lib/strategies";
import {
  BarChart, Bar, XAxis, YAxis, Tooltip, Legend, ResponsiveContainer, ReferenceLine, Cell,
} from "recharts";
import { BacktestProgress } from "@/components/BacktestProgress";
import { MonthlyHeatmap } from "@/components/MonthlyHeatmap";
import { HoldingsPie } from "@/components/HoldingsPie";
import { Filter } from "lucide-react";

type Tab = "single" | "rolling" | "scan" | "walkforward" | "history";

const RUN_TYPE_LABEL: Record<string, string> = { single: "单次", rolling: "滚动窗口", scan: "参数扫描", walkforward: "Walk-forward" };

const EXTRA_BACKTEST = [
  { v: "ml_pred", l: "ML 预测（实验）" },
];

export default function BacktestPage() {
  return (
    <Suspense fallback={<div className="p-8 animate-pulse bg-muted rounded h-64" />}>
      <BacktestInner />
    </Suspense>
  );
}

function BacktestInner() {
  const sp = useSearchParams();
  const toast = useToast();
  const [tab, setTab] = useState<Tab>("single");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<BacktestResult | null>(null);
  const [rolling, setRolling] = useState<Record<string, unknown> | null>(null);
  const [scan, setScan] = useState<Record<string, unknown> | null>(null);
  const [walk, setWalk] = useState<Record<string, unknown> | null>(null);
  const [scanGrid, setScanGrid] = useState({ top_n: "3,5,8,10,15", min_score: "40,50,60" });
  const [compareResult, setCompareResult] = useState<BacktestResult | null>(null);
  const [comparing, setComparing] = useState(false);
  const [history, setHistory] = useState<{ runs: Record<string, unknown>[] } | null>(null);
  const [selectedRuns, setSelectedRuns] = useState<Set<string>>(new Set());
  const [runDetail, setRunDetail] = useState<Record<string, unknown> | null>(null);
  const [combinations, setCombinations] = useState<Record<string, unknown>[]>([]);
  const [strategies, setStrategies] = useState<{ v: string; l: string; d?: string }[]>([
    ...FALLBACK_STRATEGIES.map((s) => ({ v: s.id, l: s.label, d: s.description })),
    ...EXTRA_BACKTEST,
  ]);
  const [portfolioId, setPortfolioId] = useState("");
  const [params, setParams] = useState<BacktestParams>({
    days: 90, top_n: 5, lookback: 20, pos_style: "equal", strategy: sp.get("strategy") || "composite",
    min_score: sp.get("min_score") ? +sp.get("min_score")! : 50,
    rebalance: "weekly", apply_costs: true, apply_t1: true, engine: "python",
    benchmark_mode: "equal", sector_window: 5,
    combination_id: sp.get("combination_id") ? +sp.get("combination_id")! : undefined,
  });
  const fromScreener = !!sp.get("from_screener");

  useEffect(() => {
    const s = sp.get("strategy");
    const cid = sp.get("combination_id");
    const ms = sp.get("min_score");
    if (s || cid || ms) {
      setParams((p) => ({
        ...p,
        ...(s ? { strategy: s } : {}),
        ...(cid ? { combination_id: +cid } : {}),
        ...(ms ? { min_score: +ms } : {}),
      }));
    }
  }, [sp]);

  useEffect(() => {
    api.factorCombinationsList().then((d) => setCombinations(d.combinations || [])).catch(() => {});
    api.strategyList(false).then((r) => {
      if (r.strategies?.length) {
        setStrategies([
          ...r.strategies.map((s) => ({ v: s.id, l: s.label, d: s.description })),
          ...EXTRA_BACKTEST,
        ]);
      }
    }).catch(() => {});
  }, []);

  const loadHistory = () => api.backtestHistory(30).then(setHistory).catch(() => {});
  const openRun = (id: string) => {
    if (runDetail && String(runDetail.id) === id) { setRunDetail(null); return; }
    api.backtestHistoryDetail(id).then((d) => {
      if (d.error) throw new Error(d.error);
      setRunDetail(d as unknown as Record<string, unknown>);
    }).catch((e) => toast.error(e instanceof Error ? e.message : "读取失败"));
  };

  useEffect(() => { if (tab === "history") loadHistory(); }, [tab]);

  const run = async () => {
    setLoading(true);
    setResult(null);
    try {
      const data = await api.backtestRun({ ...params, engine: "python", save: true });
      if (data.error) throw new Error(data.error);
      setResult(data);
    } catch (e) {
      const msg = e instanceof Error ? e.message : "回测失败";
      setResult({ error: msg });
      toast.error(msg);
    }
    setLoading(false);
  };

  const runCompare = async () => {
    setComparing(true);
    setCompareResult(null);
    try {
      const data = await api.backtestRun({ ...params, engine: "python", save: false });
      if (data.error) throw new Error(data.error);
      setCompareResult(data);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "对比回测失败");
    }
    setComparing(false);
  };

  const runRolling = async () => {
    setLoading(true);
    try {
      const data = await api.backtestRolling({
        window: params.days, step: 20, top_n: params.top_n, min_score: params.min_score, strategy: params.strategy,
      });
      if (data.error) throw new Error(String(data.error));
      setRolling(data);
    } catch (e) { toast.error(e instanceof Error ? e.message : "失败"); }
    setLoading(false);
  };

  const runScan = async () => {
    setLoading(true);
    try {
      setScan(await api.backtestScan(params.days, params.strategy, scanGrid.top_n, scanGrid.min_score));
    } catch (e) { toast.error(e instanceof Error ? e.message : "失败"); }
    setLoading(false);
  };

  const runWalk = async () => {
    setLoading(true);
    try {
      const data = await api.backtestWalkForward(60, 20, params.strategy);
      if (data.error) throw new Error(String(data.error));
      setWalk(data);
    } catch (e) { toast.error(e instanceof Error ? e.message : "失败"); }
    setLoading(false);
  };

  const importPortfolio = async () => {
    const pid = +portfolioId;
    if (!pid) { toast.error("请输入组合 ID"); return; }
    try {
      const r = await api.portfolioBuildTop(pid, {
        top_n: params.top_n || 5,
        min_score: params.min_score || 50,
        strategy: params.strategy,
      });
      if (r.error) throw new Error(String(r.error));
      toast.success(`已导入组合 #${pid}，建仓 ${r.count} 只`);
    } catch (e) { toast.error(e instanceof Error ? e.message : "导入失败"); }
  };

  return (
    <BetaShell title="回测系统" subtitle="默认综合分 Top N · 含成本与 T+1">
      <BetaTabs active="backtest" tabs={BETA_TABS} />

      <div className="flex gap-2 flex-wrap">
        {(["single", "rolling", "scan", "walkforward", "history"] as Tab[]).map((t) => (
          <button key={t} onClick={() => setTab(t)}
            className={`px-3 py-1 text-xs rounded ${tab === t ? "bg-primary text-primary-foreground" : "bg-muted"}`}>
            {{ single: "策略回测", rolling: "滚动窗口", scan: "参数扫描", walkforward: "Walk-forward", history: "历史" }[t]}
          </button>
        ))}
      </div>

      {fromScreener && (
        <div className="rounded-md border border-primary/20 bg-primary/5 px-4 py-2 text-sm text-primary flex items-center gap-2">
          <Filter className="h-3.5 w-3.5 shrink-0" />
          <span>已从选股筛选导入参数：最低分 <strong className="font-mono">{params.min_score}</strong> · 策略 <strong>{params.strategy}</strong></span>
        </div>
      )}

      <Card>
        <CardHeader><CardTitle className="text-base">参数</CardTitle></CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap gap-2">
            {BACKTEST_PRESETS.map((p) => (
              <button key={p.id} onClick={() => setParams({ ...params, ...p.params })}
                className="text-[10px] px-2 py-1 rounded border hover:bg-muted">{p.label}</button>
            ))}
          </div>
          <div className="flex flex-wrap gap-3 items-end">
            <label className="text-xs">策略
              <select className="block mt-1 border rounded px-2 py-1 text-sm" value={params.strategy}
                onChange={(e) => setParams({ ...params, strategy: e.target.value })}>
                {strategies.map((s) => <option key={s.v} value={s.v}>{s.l}</option>)}
              </select>
              {strategies.find((s) => s.v === params.strategy)?.d && (
                <span className="block mt-1 max-w-xs text-[11px] text-gray-500">
                  {strategies.find((s) => s.v === params.strategy)?.d}
                </span>
              )}
            </label>
            {params.strategy === "factor_combination" && (
              <label className="text-xs">合成方案
                <select className="block mt-1 border rounded px-2 py-1 text-sm min-w-[140px]"
                  value={params.combination_id ?? ""}
                  onChange={(e) => setParams({ ...params, combination_id: e.target.value ? +e.target.value : undefined })}>
                  <option value="">选择方案</option>
                  {combinations.map((c) => (
                    <option key={String(c.id)} value={String(c.id)}>
                      #{String(c.id)} {String(c.name)} ({String(c.output_factor_id || "-")})
                    </option>
                  ))}
                </select>
              </label>
            )}
            {[["days", "天数", 90], ["top_n", "Top N", 5], ["min_score", "最低分", 50]].map(([k, l, d]) => (
              <label key={k} className="text-xs">{l}
                <input type="number" className="block w-20 mt-1 border rounded px-2 py-1 text-sm"
                  value={(params as Record<string, number>)[k] ?? d}
                  onChange={(e) => setParams({ ...params, [k]: +e.target.value })} />
              </label>
            ))}
            {tab === "scan" && (
              <>
                <label className="text-xs" title="逗号分隔;不同取值越多,过拟合检验越可靠(PBO 要至少 10 组结果不同)">Top N 列表
                  <input className="block w-32 mt-1 border rounded px-2 py-1 text-sm font-mono" value={scanGrid.top_n}
                    onChange={(e) => setScanGrid({ ...scanGrid, top_n: e.target.value })} />
                </label>
                <label className="text-xs" title="逗号分隔;只对用综合分的策略有效">最低分列表
                  <input className="block w-32 mt-1 border rounded px-2 py-1 text-sm font-mono" value={scanGrid.min_score}
                    onChange={(e) => setScanGrid({ ...scanGrid, min_score: e.target.value })} />
                </label>
              </>
            )}
            <label className="text-xs" title="按每个调仓日当时的指数成分选股(避免用现在的成分回测过去)">股票池
              <select className="block mt-1 border rounded px-2 py-1 text-sm" value={params.universe || "all"}
                onChange={(e) => {
                  const u = e.target.value as NonNullable<BacktestParams["universe"]>;
                  setParams({ ...params, universe: u, benchmark_mode: u === "all" && params.benchmark_mode === "index" ? "equal" : params.benchmark_mode });
                }}>
                <option value="all">全市场</option>
                <option value="csi300">沪深300 成分</option>
                <option value="csi500">中证500 成分</option>
                <option value="csi800">中证800 成分</option>
                <option value="csi1000">中证1000 成分</option>
              </select>
            </label>
            <label className="text-xs">基准
              <select className="block mt-1 border rounded px-2 py-1 text-sm" value={params.benchmark_mode || "equal"}
                onChange={(e) => setParams({ ...params, benchmark_mode: e.target.value as NonNullable<BacktestParams["benchmark_mode"]> })}>
                <option value="equal">{params.universe && params.universe !== "all" ? "成分等权" : "等权池"}</option>
                <option value="csi300">沪深300</option>
                {params.universe && params.universe !== "all" && <option value="index">该指数</option>}
              </select>
            </label>
            {LOOKBACK_STRATEGIES.has(params.strategy || "") && (
              <label className="text-xs">lookback
                <input type="number" className="block w-20 mt-1 border rounded px-2 py-1 text-sm"
                  value={params.lookback ?? 20}
                  onChange={(e) => setParams({ ...params, lookback: +e.target.value })} />
              </label>
            )}
            {params.strategy === "sector_rotation" && (
              <label className="text-xs">行业窗口
                <input type="number" className="block w-16 mt-1 border rounded px-2 py-1 text-sm"
                  value={params.sector_window ?? 5}
                  onChange={(e) => setParams({ ...params, sector_window: +e.target.value })} />
              </label>
            )}
            {tab === "single" && (
              <>
                <label className="text-xs" title="初始资金(元);小资金买不起高价股整手,大资金受成交量限制">初始资金
                  <input type="number" className="block w-28 mt-1 border rounded px-2 py-1 text-sm"
                    value={params.initial_cash ?? 100000}
                    onChange={(e) => setParams({ ...params, initial_cash: +e.target.value || 100000 })} />
                </label>
                <label className="text-xs" title="单只股票一天最多买到当日成交额的百分之几;空 = 不限(默认)">成交量上限 %
                  <input type="number" step="1" min="0" max="100" className="block w-20 mt-1 border rounded px-2 py-1 text-sm"
                    value={params.volume_cap_pct != null ? params.volume_cap_pct * 100 : ""} placeholder="不限"
                    onChange={(e) => setParams({ ...params, volume_cap_pct: e.target.value ? +e.target.value / 100 : undefined })} />
                </label>
                <label className="text-xs" title="平方根冲击:额外滑点 = k × 20 日波动率 × √(下单额 / 20 日均成交额);空 = 不计(默认)。k 未校准">冲击系数 k
                  <input type="number" step="0.1" min="0" max="5" className="block w-20 mt-1 border rounded px-2 py-1 text-sm"
                    value={params.impact_k ?? ""} placeholder="不计"
                    onChange={(e) => setParams({ ...params, impact_k: e.target.value ? +e.target.value : undefined })} />
                </label>
              </>
            )}
            <label className="text-xs">调仓
              <select className="block mt-1 border rounded px-2 py-1 text-sm" value={params.rebalance}
                onChange={(e) => setParams({ ...params, rebalance: e.target.value })}>
                <option value="daily">日</option><option value="weekly">周</option><option value="monthly">月</option>
              </select>
            </label>
            <span className="text-xs self-end pb-2 px-2 py-1 rounded bg-muted text-muted-foreground">
              引擎 Python（默认）
            </span>
            <button disabled={loading} onClick={() => tab === "single" ? run() : tab === "rolling" ? runRolling() : tab === "scan" ? runScan() : tab === "walkforward" ? runWalk() : loadHistory()}
              className="rounded bg-primary text-primary-foreground px-4 py-2 text-sm disabled:opacity-50">
              {loading ? "运行中…" : "运行"}
            </button>
            <span className="text-[11px] text-muted-foreground self-center">每次运行自动存入"历史"</span>
            {tab === "single" && result && !result.error && (
              <button disabled={comparing} onClick={runCompare}
                className="rounded border border-amber-500/50 text-amber-700 dark:text-amber-500 px-4 py-2 text-sm disabled:opacity-50">
                {comparing ? "对比中…" : "对比回测 B"}
              </button>
            )}
          </div>
          <p className="text-[10px] text-muted-foreground leading-relaxed">
            回测统一使用 Python 引擎（全策略、CSI300 基准、交易明细）。
            Rust 回测依赖非开源 qars3，当前环境未安装，已在系统状态中标记为禁用。
          </p>
        </CardContent>
      </Card>

      <BacktestProgress days={params.days ?? 90} active={loading && tab === "single"} />

      {tab === "single" && result?.error && <p className="text-destructive text-sm">{result.error}</p>}
      {tab === "single" && result && !result.error && (
        <>
          {result.meta?.warnings?.length ? (
            <div className="text-xs text-amber-700 dark:text-amber-500 bg-amber-500/10 rounded p-2">{result.meta.warnings.join(" · ")}</div>
          ) : null}
          <ExecutionPanel exec={result.execution as ExecutionStats | null | undefined}
            mc={result.monte_carlo as MonteCarloStats | null | undefined} />
          {(result.engine || result.rust_fallback) && (
            <p className="text-xs text-muted-foreground">
              引擎: {String(result.engine ?? (typeof result.params?.engine === "string" ? result.params.engine : "python"))}
              {result.rust_fallback ? "（Rust 不可用，已 fallback Python）" : ""}
              {result.elapsed_ms != null ? ` · ${result.elapsed_ms}ms` : ""}
            </p>
          )}
          <div className="grid grid-cols-3 md:grid-cols-6 gap-2">
            {[
              ["总收益", `${result.total_return_pct}%`],
              ["夏普", String(result.sharpe)],
              ["回撤", `${result.max_drawdown_pct}%`],
              ["基准", result.benchmark ? `${result.benchmark.return_pct}%` : "-"],
              ["超额", result.excess_return_pct != null ? `${result.excess_return_pct}%` : "-"],
              ["胜率", `${result.win_rate_pct}%`],
            ].map(([l, v]) => (
              <Card key={l}><CardContent className="p-2 text-center"><div className="font-bold font-mono tabular-nums">{v}</div><div className="text-[10px] text-muted-foreground">{l}</div></CardContent></Card>
            ))}
          </div>
          {compareResult && !compareResult.error && (
            <div className="rounded-md border border-amber-500/30 bg-amber-500/10 p-3 text-xs space-y-1">
              <p className="font-medium text-amber-800 dark:text-amber-400">策略 B 对比结果</p>
              <div className="flex flex-wrap gap-4 text-amber-700 dark:text-amber-500">
                {[
                  ["总收益", `${compareResult.total_return_pct}%`],
                  ["夏普", String(compareResult.sharpe)],
                  ["回撤", `${compareResult.max_drawdown_pct}%`],
                  ["胜率", `${compareResult.win_rate_pct}%`],
                ].map(([l, v]) => (
                  <span key={l}><strong className="font-mono tabular-nums">{v}</strong> {l}</span>
                ))}
              </div>
            </div>
          )}
          {result.daily_values && (
            <BetaDualChart
              strategy={result.daily_values}
              benchmark={result.benchmark_curve}
              compare={compareResult?.daily_values}
              compareLabel={`B: ${compareResult?.total_return_pct ?? ""}%`}
              band={(result.monte_carlo as (MonteCarloStats & { band?: McBand }) | null | undefined)?.band ?? null}
            />
          )}
          {result.current_holdings && result.current_holdings.length > 0 && (
            <Card>
              <CardContent className="p-4">
                <HoldingsPie
                  holdings={result.current_holdings}
                  title="回测末期持仓分布"
                />
              </CardContent>
            </Card>
          )}
          {result.daily_values && result.daily_values.length > 20 && (
            <Card>
              <CardContent className="p-4">
                <MonthlyHeatmap daily={result.daily_values} />
              </CardContent>
            </Card>
          )}
          <Card>
            <CardHeader><CardTitle className="text-sm">导入模拟盘</CardTitle></CardHeader>
            <CardContent className="flex gap-2 items-center">
              <input placeholder="组合 ID" value={portfolioId} onChange={(e) => setPortfolioId(e.target.value)}
                className="border rounded px-2 py-1 text-sm w-24" />
              <button onClick={importPortfolio} className="text-sm bg-primary text-primary-foreground px-3 py-1 rounded hover:bg-primary/90 transition-colors">按 Top N 建仓</button>
            </CardContent>
          </Card>
        </>
      )}

      {tab === "rolling" && rolling && !rolling.error && (
        <Card><CardContent className="p-4 text-sm space-y-2">
          <p>窗口 {String(rolling.windows)} · 胜率 {String(rolling.win_rate)}% · 均收益 {String(rolling.avg_return)}%</p>
          {rolling.psr != null && (
            <p className="text-xs text-muted-foreground" title="概率夏普 PSR:按整条连续净值的日收益,考虑偏度、峰度和长度,真实夏普大于 0 的概率;≥ 0.95 才算显著">
              整段夏普 &gt; 0 的概率(PSR){" "}
              <span className={`font-mono ${Number(rolling.psr) >= 0.95 ? "text-emerald-600 dark:text-emerald-400" : "text-amber-600 dark:text-amber-400"}`}>{Number(rolling.psr).toFixed(3)}</span>
            </p>
          )}
          <table className="w-full text-xs"><tbody>
            {(rolling.window_results as Record<string, unknown>[] || []).map((w, i) => (
              <tr key={i} className="border-b border-border"><td className="py-1">{String(w.period)}</td><td className="font-mono tabular-nums">{String(w.return_pct)}%</td></tr>
            ))}
          </tbody></table>
        </CardContent></Card>
      )}

      {tab === "scan" && scan && (
        <Card><CardContent className="p-4 text-xs space-y-3">
          <OverfitPanel data={scan.overfit as OverfitStats | null | undefined} />
          <table className="w-full"><thead><tr><th>TopN</th><th>最低分</th><th>收益</th><th>Sharpe</th></tr></thead>
            <tbody>{(scan.results as Record<string, unknown>[] || []).map((r, i) => (
              <tr key={i} className="border-b border-border font-mono tabular-nums"><td>{String(r.top_n)}</td><td>{String(r.min_score)}</td><td>{String(r.total_return_pct)}%</td><td>{String(r.sharpe)}</td></tr>
            ))}</tbody></table>
        </CardContent></Card>
      )}

      {tab === "walkforward" && walk && !walk.error && (
        <Card><CardContent className="p-4 text-sm">
          <p>样本外收益: {String(walk.test_return_pct)}% · Sharpe {String(walk.test_sharpe)}</p>
          {walk.train_end ? <p className="text-xs text-muted-foreground">训练截至 {String(walk.train_end)} · 测试 {String(walk.test_period)}(训练、测试不重叠)</p> : null}
          <p className="text-xs text-muted-foreground">最优参数 Top{String((walk.best_params as Record<string, unknown>)?.top_n)} / 最低分 {(walk.best_params as Record<string, unknown>)?.min_score as number}</p>
          <OverfitPanel data={walk.in_sample_overfit as OverfitStats | null | undefined} title="训练窗挑参数的过拟合检验" />
        </CardContent></Card>
      )}

      {tab === "history" && history && (
        <div className="space-y-4">
          <Card><CardContent className="p-4 text-xs space-y-1">
            {history.runs.map((r) => {
              const rid = String(r.id);
              const strategy = (r.params as Record<string, unknown>)?.strategy as string;
              const checked = selectedRuns.has(rid);
              return (
                <div key={rid} className="border-b border-border py-1 flex items-center gap-2">
                  <input type="checkbox" checked={checked} onChange={() => {
                    setSelectedRuns((prev) => {
                      const next = new Set(prev);
                      if (next.has(rid)) next.delete(rid); else next.add(rid);
                      return next;
                    });
                  }} />
                  <button type="button" onClick={() => openRun(rid)} className="flex-1 text-left font-mono text-[11px] hover:underline">
                    #{rid} {String(r.created_at).slice(0, 16).replace("T", " ")} · {RUN_TYPE_LABEL[String(r.run_type || "single")] || String(r.run_type)} · {strategy}
                  </button>
                  <span className={`font-mono tabular-nums ${Number(r.total_return_pct) >= 0 ? "text-up" : "text-down"}`}>
                    {r.total_return_pct == null ? "—" : `${String(r.total_return_pct)}%`} / Sharpe {r.sharpe == null ? "—" : Number(r.sharpe).toFixed(2)}
                  </span>
                </div>
              );
            })}
          </CardContent></Card>
          {runDetail && (() => {
            const res = (runDetail.result || {}) as Record<string, unknown>;
            const meta = (runDetail.meta || {}) as Record<string, unknown>;
            const dv = res.daily_values as { date: string; value: number }[] | undefined;
            return (
              <Card>
                <CardHeader><CardTitle className="text-sm">
                  #{String(runDetail.id)} · {RUN_TYPE_LABEL[String(runDetail.run_type)] || String(runDetail.run_type)} · {String(runDetail.created_at).replace("T", " ")}
                </CardTitle></CardHeader>
                <CardContent className="space-y-3 text-xs">
                  <div>
                    <p className="text-muted-foreground mb-1">参数</p>
                    <p className="font-mono break-all">{Object.entries((runDetail.params || {}) as Record<string, unknown>)
                      .filter(([, v]) => v !== null && v !== undefined).map(([k, v]) => `${k}=${String(v)}`).join("  ")}</p>
                  </div>
                  <div>
                    <p className="text-muted-foreground mb-1">复现信息</p>
                    <p className="font-mono break-all">{Object.keys(meta).length ? Object.entries(meta).map(([k, v]) => `${k}=${String(v)}`).join("  ") : "旧记录,没有"}</p>
                  </div>
                  {dv && dv.length > 1 && (
                    <BetaDualChart strategy={dv} benchmark={res.benchmark_curve as { date: string; value: number }[] | undefined} />
                  )}
                </CardContent>
              </Card>
            );
          })()}
          {selectedRuns.size > 0 && (() => {
            const chartData = history.runs
              .filter((r) => selectedRuns.has(String(r.id)))
              .map((r) => ({
                name: `#${r.id} ${(r.params as Record<string, unknown>)?.strategy || ""}`,
                total_return_pct: Number(r.total_return_pct),
                sharpe: Number(r.sharpe),
              }));
            return (
              <Card>
                <CardHeader><CardTitle className="text-sm">对比：选中 {selectedRuns.size} 个回测</CardTitle></CardHeader>
                <CardContent>
                  <ResponsiveContainer width="100%" height={220}>
                    <BarChart data={chartData} margin={{ top: 4, right: 8, left: -16, bottom: 40 }}>
                      <XAxis dataKey="name" tick={{ fontSize: 10 }} angle={-20} textAnchor="end" interval={0} />
                      <YAxis tick={{ fontSize: 10 }} />
                      <Tooltip formatter={((v: number, n: string) => [n === "sharpe" ? v.toFixed(2) : `${v}%`, n === "sharpe" ? "Sharpe" : "总收益"]) as any} />
                      <Legend wrapperStyle={{ fontSize: 10 }} />
                      <ReferenceLine y={0} stroke="var(--border)" />
                      <Bar dataKey="total_return_pct" name="总收益%" radius={[3,3,0,0]}>
                        {chartData.map((d, i) => (
                          <Cell key={i} fill={d.total_return_pct >= 0 ? "var(--up)" : "var(--down)"} />
                        ))}
                      </Bar>
                      <Bar dataKey="sharpe" name="Sharpe" fill="var(--primary)" radius={[3,3,0,0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </CardContent>
              </Card>
            );
          })()}
        </div>
      )}
    </BetaShell>
  );
}
