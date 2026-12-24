"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { AlertTriangle } from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/lib/useToast";
import { useHashTab } from "@/lib/useHashTab";
import { FALLBACK_STRATEGIES, LOOKBACK_STRATEGIES } from "@/lib/strategies";
import { BACKTEST_PRESETS, type BacktestParams, type BacktestResult, type BetaHealth } from "@/types/beta";
import { BacktestProgress } from "@/components/BacktestProgress";
import { PageHeader, Panel, SegTabs } from "@/components/PageShell";
import { ResultView } from "@/components/backtest/ResultView";
import { RollingView, ScanView, WalkView } from "@/components/backtest/RobustViews";
import { HistoryView } from "@/components/backtest/HistoryView";

type Tab = "single" | "rolling" | "scan" | "walkforward" | "history";
const IDS = ["single", "rolling", "scan", "walkforward", "history"] as const;
const TABS: { id: Tab; label: string }[] = [
  { id: "single", label: "单次回测" },
  { id: "rolling", label: "滚动窗口" },
  { id: "scan", label: "参数扫描" },
  { id: "walkforward", label: "样本外" },
  { id: "history", label: "历史" },
];
const ABOUT: Record<Tab, string> = {
  single: "按一套参数跑一段历史：赚多少、比基准多多少、中途亏多深。已扣佣金、印花税和滑点，信号次日开盘成交，遵守 T+1。",
  rolling: "同一套参数，每隔 20 个交易日换一个起点各跑一段，看是不是只在某一段历史里灵。",
  scan: "持股数和最低分各试几个值，看结果是一片都好，还是只有一格碰巧好。最多 48 组。",
  walkforward: "用前 60 个交易日挑参数，再拿后面没看过的 20 个交易日检验。",
  history: "每次运行都会自动存下来，最近 30 次在这里。",
};
const HINT: Record<Tab, string> = {
  single: "全市场 250 天大约 20 秒", rolling: "大约 20 秒", scan: "每组参数约 1–3 秒", walkforward: "要先在训练段扫一遍参数，大约 20 秒", history: "",
};
type Any = Record<string, unknown>;
type Strat = { v: string; l: string; d?: string; topN?: number; minScore?: number; rebalance?: string; bench?: string };
/** 反转策略的最低分是"近 20 日至少跌了百分之几",不是 0–100 分 */
const REVERSAL = "reversal";

export default function BacktestPage() {
  return (
    <Suspense fallback={<div className="h-64 animate-pulse rounded-panel bg-muted" />}>
      <BacktestInner />
    </Suspense>
  );
}

const CTRL = "mt-1 block h-9 rounded-lg border border-border bg-[var(--glass-strong)] px-2.5 text-sm";

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return <label className="text-xs text-muted-foreground" title={hint}>{label}{children}</label>;
}

function NumField({ label, hint, value, onChange, placeholder, width = "w-20", ...rest }: {
  label: string; hint?: string; value: number | ""; onChange: (v: number | undefined) => void; placeholder?: string; width?: string; step?: string; min?: string; max?: string;
}) {
  return (
    <Field label={label} hint={hint}>
      <input type="number" className={`${CTRL} ${width} font-mono tabular-nums text-foreground`} value={value} placeholder={placeholder} {...rest}
        onChange={(e) => onChange(e.target.value === "" ? undefined : +e.target.value)} />
    </Field>
  );
}

function BacktestInner() {
  const sp = useSearchParams();
  const toast = useToast();
  const [tab, setTab] = useHashTab<Tab>(IDS, "single");
  const [running, setRunning] = useState<Tab | null>(null);
  const [result, setResult] = useState<BacktestResult | null>(null);
  const [ran, setRan] = useState<BacktestParams | null>(null);   // 屏幕上这次结果用的参数;表单之后可能又改过
  const [compare, setCompare] = useState<{ r: BacktestResult; label: string } | null>(null);
  const [robust, setRobust] = useState<Partial<Record<Tab, Any>>>({});
  const [err, setErr] = useState<{ tab: Tab; msg: string } | null>(null);
  const [grid, setGrid] = useState({ top_n: "3,5,8,10,15", min_score: "40,50,60" });
  const [combos, setCombos] = useState<Any[]>([]);
  const [health, setHealth] = useState<BetaHealth | null>(null);
  const [strategies, setStrategies] = useState<Strat[]>([
    ...FALLBACK_STRATEGIES.map((s) => ({ v: s.id, l: s.label, d: s.description, topN: s.default_top_n, minScore: s.default_min_score, rebalance: s.default_rebalance, bench: s.benchmark_name })),
    { v: "ml_pred", l: "ML 预测(实验)" },
  ]);
  const [params, setParams] = useState<BacktestParams>({
    days: 90, top_n: 5, lookback: 20, pos_style: "equal", strategy: sp.get("strategy") || "composite",
    min_score: sp.get("min_score") ? +sp.get("min_score")! : 50,
    rebalance: "weekly", apply_costs: true, apply_t1: true, engine: "python",
    benchmark_mode: "auto", sector_window: 5,
    combination_id: sp.get("combination_id") ? +sp.get("combination_id")! : undefined,
  });
  const set = (p: Partial<BacktestParams>) => setParams((old) => ({ ...old, ...p }));

  useEffect(() => {
    const s = sp.get("strategy"), cid = sp.get("combination_id"), ms = sp.get("min_score");
    if (s || cid || ms) set({ ...(s ? { strategy: s } : {}), ...(cid ? { combination_id: +cid } : {}), ...(ms ? { min_score: +ms } : {}) });
  }, [sp]);

  useEffect(() => {
    api.getBetaHealth().then(setHealth).catch(() => {});
    api.factorCombinationsList().then((d) => setCombos(d.combinations || [])).catch(() => {});
    api.strategyList(false).then((r) => {
      if (r.strategies?.length) setStrategies([...r.strategies.map((s) => ({ v: s.id, l: s.label, d: s.description, topN: s.default_top_n, minScore: s.default_min_score, rebalance: s.default_rebalance, bench: s.benchmark_name })), { v: "ml_pred", l: "ML 预测(实验)" }]);
    }).catch(() => {});
  }, []);

  const styleBench = strategies.find((s) => s.v === params.strategy)?.bench;
  const labelOf = (id: string) => strategies.find((s) => s.v === id)?.l ?? (id || "—");
  const strat = strategies.find((s) => s.v === params.strategy);
  /** 换策略时带出它自己的默认值:各策略的最低分含义不同,沿用上一个的 50 分会一只都选不出来 */
  const pickStrategy = (id: string) => {
    const s = strategies.find((x) => x.v === id);
    set({ strategy: id, min_score: s?.minScore ?? 50, ...(s?.topN ? { top_n: s.topN } : {}), ...(s?.rebalance ? { rebalance: s.rebalance } : {}) });
    setGrid((g) => ({ ...g, min_score: id === REVERSAL ? "0,10,20,30" : "40,50,60" }));
  };
  const scoreLabel = params.strategy === REVERSAL ? "至少跌 %" : "最低分";
  const scoreHint = params.strategy === REVERSAL ? "近 20 个交易日至少跌了百分之几才选" : "只对按分数选股的策略有效";
  const pool = params.universe && params.universe !== "all";

  const guard = async (t: Tab, fn: () => Promise<void>) => {
    if (params.strategy === "factor_combination" && !params.combination_id) { toast.error("先选一个合成方案"); return; }
    setRunning(t); setErr(null);
    try { await fn(); } catch (e) { setErr({ tab: t, msg: e instanceof Error ? e.message : "运行失败" }); }
    setRunning(null);
  };
  const runSingle = () => guard("single", async () => {
    setResult(null); setCompare(null);
    const d = await api.backtestRun({ ...params, engine: "python", save: true });
    if (d.error) throw new Error(d.error);
    setResult(d); setRan(params);
  });
  const runCompare = () => guard("single", async () => {
    const d = await api.backtestRun({ ...params, engine: "python", save: false });
    if (d.error) throw new Error(d.error);
    setCompare({ r: d, label: `B:${labelOf(params.strategy || "")} ${params.days} 天 ${params.top_n} 只` });
  });
  const runRobust = (t: Tab) => guard(t, async () => {
    const d: Any = t === "rolling"
      ? await api.backtestRolling({ window: params.days, step: 20, top_n: params.top_n, min_score: params.min_score, strategy: params.strategy })
      : t === "scan" ? await api.backtestScan(params.days, params.strategy, grid.top_n, grid.min_score)
      : await api.backtestWalkForward(60, 20, params.strategy);
    if (d.error) throw new Error(String(d.error));
    setRobust((old) => ({ ...old, [t]: d }));
  });

  const busy = running !== null;
  const issues = (health?.issues ?? []).filter((i) => i.level !== "info");

  return (
    <div className="max-w-[1320px]">
      <PageHeader asof={health?.latest_quote_date} />
      {health && !health.backtest_ready && (
        <p className="mb-7 flex items-center gap-2 rounded-xl bg-amber-500/[0.16] px-4 py-2.5 text-sm">
          <AlertTriangle className="h-4 w-4 shrink-0" />行情还不够跑回测，现在只有 {health.trade_days} 个交易日。
        </p>
      )}
      <SegTabs tabs={TABS} value={tab} onChange={setTab} />
      <p className="mb-4 max-w-[72ch] text-sm text-muted-foreground">{ABOUT[tab]}</p>

      {tab !== "history" && (
        <Panel glass>
          {sp.get("from_screener") && (
            <p className="mb-3 text-xs text-primary">已从选股页带入:{labelOf(params.strategy || "")},最低 <span className="font-mono">{params.min_score}</span> 分</p>
          )}
          <div className="flex flex-wrap items-end gap-x-3 gap-y-3">
            <Field label="策略">
              <select className={`${CTRL} max-w-[14em] text-foreground`} value={params.strategy} onChange={(e) => pickStrategy(e.target.value)}>
                {!strat && params.strategy && <option value={params.strategy}>{params.strategy}</option>}
                {strategies.map((s) => <option key={s.v} value={s.v}>{s.l}</option>)}
              </select>
            </Field>
            {params.strategy === "factor_combination" && (
              <Field label="合成方案">
                <select className={`${CTRL} max-w-[16em] text-foreground`} value={params.combination_id ?? ""} onChange={(e) => set({ combination_id: e.target.value ? +e.target.value : undefined })}>
                  <option value="">选择方案</option>
                  {combos.map((c) => <option key={String(c.id)} value={String(c.id)}>#{String(c.id)} {String(c.name)}</option>)}
                </select>
              </Field>
            )}
            {tab !== "walkforward" && (
              <NumField label={tab === "rolling" ? "每段天数" : "天数"} hint="交易日,250 约一年" value={params.days ?? ""} onChange={(v) => set({ days: v })} min="20" />
            )}
            {(tab === "single" || tab === "rolling") && <NumField label="持股数" value={params.top_n ?? ""} onChange={(v) => set({ top_n: v })} min="1" />}
            {tab === "rolling" && <NumField label={scoreLabel} hint={scoreHint} value={params.min_score ?? ""} onChange={(v) => set({ min_score: v })} />}
            {tab === "single" && (
              <>
                <Field label="调仓">
                  <select className={`${CTRL} text-foreground`} value={params.rebalance} onChange={(e) => set({ rebalance: e.target.value })}>
                    <option value="daily">每天</option><option value="weekly">每周</option><option value="monthly">每月</option><option value="none">只按策略信号</option>
                  </select>
                </Field>
                <Field label="股票池" hint="指数成分按每个调仓日当时的名单算，不用现在的成分回测过去">
                  <select className={`${CTRL} text-foreground`} value={params.universe || "all"} onChange={(e) => {
                    const u = e.target.value as NonNullable<BacktestParams["universe"]>;
                    set({ universe: u, benchmark_mode: u === "all" && params.benchmark_mode === "index" ? "auto" : params.benchmark_mode });
                  }}>
                    <option value="all">全市场</option><option value="csi300">沪深300</option><option value="csi500">中证500</option>
                    <option value="csi800">中证800</option><option value="csi1000">中证1000</option>
                  </select>
                </Field>
              </>
            )}
            {tab === "scan" && (
              <>
                <Field label="持股数(逗号分隔)" hint="取值越多，过拟合检验越可靠，至少要 10 组结果不同">
                  <input className={`${CTRL} w-36 font-mono text-foreground`} value={grid.top_n} onChange={(e) => setGrid({ ...grid, top_n: e.target.value })} />
                </Field>
                <Field label={`${scoreLabel}(逗号分隔)`} hint={scoreHint}>
                  <input className={`${CTRL} w-36 font-mono text-foreground`} value={grid.min_score} onChange={(e) => setGrid({ ...grid, min_score: e.target.value })} />
                </Field>
              </>
            )}
            <button type="button" disabled={busy} onClick={tab === "single" ? runSingle : () => runRobust(tab)}
              className="h-9 rounded-full bg-primary px-6 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-50">
              {running === tab ? "运行中" : "运行"}
            </button>
            {tab === "single" && result && (
              <button type="button" disabled={busy} onClick={runCompare} title="改好参数后点这里，新结果叠在当前结果上比"
                className="h-9 rounded-full border border-border px-4 text-sm hover:bg-[var(--hair)] disabled:opacity-50">叠加对比</button>
            )}
            {tab === "single" && compare && (
              <button type="button" onClick={() => setCompare(null)} className="h-9 px-1 text-xs text-muted-foreground hover:text-foreground">去掉对比</button>
            )}
          </div>
          {strat?.d && <p className="mt-2.5 max-w-[80ch] text-xs text-muted-foreground">{strat.d}</p>}
          {tab === "single" && (
            <details className="mt-3">
              <summary className="cursor-pointer text-xs text-muted-foreground hover:text-foreground">更多设置</summary>
              <div className="mt-3 flex flex-wrap items-end gap-3">
                <Field label="套用方案">
                  <select className={`${CTRL} text-foreground`} value="" onChange={(e) => { const p = BACKTEST_PRESETS.find((x) => x.id === e.target.value); if (p) set(p.params); }}>
                    <option value="">选一个常用方案</option>
                    {BACKTEST_PRESETS.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
                  </select>
                </Field>
                <NumField label={scoreLabel} hint={scoreHint} value={params.min_score ?? ""} onChange={(v) => set({ min_score: v })} />
                <Field label="基准">
                  <select className={`${CTRL} text-foreground`} value={params.benchmark_mode || "auto"} onChange={(e) => set({ benchmark_mode: e.target.value as NonNullable<BacktestParams["benchmark_mode"]> })}>
                    <option value="auto">{pool ? "跟股票池一致" : `按策略风格${styleBench ? `（${styleBench}）` : ""}`}</option><option value="csi300">沪深300</option><option value="csi500">中证500</option><option value="csi1000">中证1000</option><option value="dividend">中证红利</option><option value="equal">{pool ? "成分等权" : "全市场等权"}</option>
                  </select>
                </Field>
                {LOOKBACK_STRATEGIES.has(params.strategy || "") && <NumField label="回看天数" value={params.lookback ?? ""} onChange={(v) => set({ lookback: v })} />}
                {params.strategy === "sector_rotation" && <NumField label="行业回看天数" value={params.sector_window ?? ""} onChange={(v) => set({ sector_window: v })} />}
                <NumField label="初始资金(元)" hint="小资金买不起高价股整手，大资金受成交量限制" width="w-32" placeholder="100000" value={params.initial_cash ?? ""} onChange={(v) => set({ initial_cash: v })} />
                <NumField label="成交量上限 %" hint="单只一天最多买到当日成交额的百分之几；空 = 不限" placeholder="不限" min="0" max="100" width="w-24"
                  value={params.volume_cap_pct != null ? Math.round(params.volume_cap_pct * 1e4) / 100 : ""} onChange={(v) => set({ volume_cap_pct: v ? v / 100 : undefined })} />
                <NumField label="冲击系数" hint="额外滑点 = 系数 × 20 日波动率 × √(下单额 / 20 日均成交额);空 = 不计。系数没有校准过" placeholder="不计" step="0.1" min="0" max="5" width="w-24"
                  value={params.impact_k ?? ""} onChange={(v) => set({ impact_k: v || undefined })} />
              </div>
            </details>
          )}
        </Panel>
      )}

      <BacktestProgress active={running === tab} hint={HINT[tab]} />

      {err?.tab === tab && running !== tab && (
        <p role="alert" className="mb-4 rounded-[14px] border border-destructive/40 bg-destructive/5 px-4 py-2.5 text-sm">没跑成:{err.msg}</p>
      )}

      {tab === "single" && result && ran && (
        <>
          <ResultView result={result} name={labelOf(ran.strategy || "")} compare={compare?.r} compareLabel={compare?.label} />
          <ToPortfolio params={ran} label={labelOf(ran.strategy || "")} />
        </>
      )}
      {tab === "rolling" && robust.rolling && <RollingView data={robust.rolling} />}
      {tab === "scan" && robust.scan && <ScanView data={robust.scan} />}
      {tab === "walkforward" && robust.walkforward && <WalkView data={robust.walkforward} />}
      {tab === "history" && <HistoryView labelOf={labelOf} />}

      {tab !== "history" && issues.length > 0 && (
        <details className="mb-4 text-xs text-muted-foreground">
          <summary className="cursor-pointer hover:text-foreground">数据提示 {issues.length} 条</summary>
          <ul className="mt-1.5 space-y-1">{issues.slice(0, 6).map((i, k) => <li key={k}>[{i.module}] {i.msg}</li>)}</ul>
        </details>
      )}
    </div>
  );
}

/** 把当前参数用到一个模拟组合(会立刻按 Top N 建仓,所以要再确认一次) */
function ToPortfolio({ params, label }: { params: BacktestParams; label: string }) {
  const toast = useToast();
  const [list, setList] = useState<{ id: number; name: string }[] | null>(null);
  const [pid, setPid] = useState("");
  const [busy, setBusy] = useState(false);
  const load = () => { if (!list) api.portfolioList().then(setList).catch(() => toast.error("读取组合失败")); };
  const go = async () => {
    const p = list?.find((x) => String(x.id) === pid);
    if (!p || !window.confirm(`按「${label}」给模拟组合「${p.name}」建仓 ${params.top_n ?? 5} 只?会马上生成买入。`)) return;
    setBusy(true);
    try {
      const r = await api.portfolioBuildTop(p.id, { top_n: params.top_n || 5, min_score: params.min_score ?? 50, strategy: params.strategy });
      if (r.error) throw new Error(String(r.error));
      toast.success(`「${p.name}」已建仓 ${r.count} 只`);
    } catch (e) { toast.error(e instanceof Error ? e.message : "建仓失败"); }
    setBusy(false);
  };
  return (
    <details className="mb-4 text-sm" onToggle={(e) => { if (e.currentTarget.open) load(); }}>
      <summary className="cursor-pointer text-xs text-muted-foreground hover:text-foreground">用这套参数给模拟组合建仓</summary>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <select aria-label="模拟组合" className="h-9 rounded-lg border border-border bg-[var(--glass-strong)] px-2.5 text-sm" value={pid} onChange={(e) => setPid(e.target.value)}>
          <option value="">{list ? "选一个组合" : "读取中"}</option>
          {list?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
        <button type="button" disabled={!pid || busy} onClick={go} className="h-9 rounded-full border border-border px-4 text-sm hover:bg-[var(--hair)] disabled:opacity-50">建仓</button>
      </div>
    </details>
  );
}
