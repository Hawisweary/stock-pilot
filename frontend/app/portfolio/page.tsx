"use client";

import { useState, useEffect, useMemo, useRef, Suspense, Fragment } from "react";
import { useSearchParams } from "next/navigation";
import { Bell, AlertTriangle, Lock } from "lucide-react";
import { KpiStrip, PageHeader, Panel, SegTabs } from "@/components/PageShell";
import { LineCompare } from "@/components/LineCompare";
import { signed, tone } from "@/components/backtest/fmt";
import { useHashTab } from "@/lib/useHashTab";
import { BetaDualChart } from "@/components/BetaDualChart";
import { Skeleton, EmptyState } from "@/components/ui/data-ui";
import { api } from "@/lib/api";
import { PortfolioRiskPanel } from "@/components/PortfolioRiskPanel";
import { useToast } from "@/lib/useToast";
import type {
  PortfolioDetail, PortfolioSummary, PortfolioPosition, PositionPerf,
  PortfolioMetrics, PortfolioCompare, BuildPreview, PortfolioSettings,
  FeePreview, PricingContext,
} from "@/types/beta";
import {
  applyPortfolioPreset,
  applyStrategyDefaults,
  FALLBACK_STRATEGIES,
  LOOKBACK_STRATEGIES,
  strategyDescription,
  PORTFOLIO_PRESETS,
  type PortfolioPreset,
  type StrategyOption,
} from "@/lib/strategies";

type Tab = "holdings" | "journal" | "risk" | "perf" | "compare" | "settings";
const PF_TABS: { id: Tab; label: string }[] = [
  { id: "holdings", label: "持仓" },
  { id: "perf", label: "哪几只赚的" },
  { id: "risk", label: "风险" },
  { id: "journal", label: "交易记录" },
  { id: "compare", label: "和回测比" },
  { id: "settings", label: "建仓和设置" },
];
const yuanFull = (v?: number | null) => (v == null ? "—" : `${v < 0 ? "-" : ""}¥${Math.abs(v).toLocaleString("zh-CN", { maximumFractionDigits: 0 })}`);

export default function PortfolioPage() {
  return (
    <Suspense fallback={<Skeleton className="h-64 w-full" />}>
      <PortfolioInner />
    </Suspense>
  );
}

function PortfolioInner() {
  const sp = useSearchParams();
  const toast = useToast();
  const [pfs, setPfs] = useState<PortfolioSummary[]>([]);
  const [selected, setSelected] = useState<PortfolioDetail | null>(null);
  const [metrics, setMetrics] = useState<PortfolioMetrics | null>(null);
  const [tab, setTab] = useHashTab<Tab>(PF_TABS.map((t) => t.id), "holdings");
  const [expHold, setExpHold] = useState<string | null>(null);
  const [holdPerf, setHoldPerf] = useState<Record<string, PositionPerf>>({});
  const toggleHold = async (code: string, pid: number) => {
    if (expHold === code) { setExpHold(null); return; }
    setExpHold(code);
    if (!holdPerf[code]) {
      try { const p = await api.portfolioPositionPerf(pid, code); setHoldPerf((prev) => ({ ...prev, [code]: p })); }
      catch { /* ignore */ }
    }
  };
  const [tradeCode, setTradeCode] = useState("");
  const [tradeShares, setTradeShares] = useState(100);
  const [feePreview, setFeePreview] = useState<FeePreview | null>(null);
  const [pricingCtx, setPricingCtx] = useState<PricingContext | null>(null);
  const [searchQ, setSearchQ] = useState("");
  const [searchHits, setSearchHits] = useState<{ code: string; name: string }[]>([]);
  const [buildN, setBuildN] = useState(5);
  const [buildMin, setBuildMin] = useState(50);
  const [buildStrategy, setBuildStrategy] = useState("composite");
  const [buildComboId, setBuildComboId] = useState<number | "">("");
  const [buildLookback, setBuildLookback] = useState(20);
  const [buildSectorWindow, setBuildSectorWindow] = useState(5);
  const [buildPerSector, setBuildPerSector] = useState(2);
  const [buildStyle, setBuildStyle] = useState<"equal" | "weighted">("equal");
  const [strategies, setStrategies] = useState<StrategyOption[]>(FALLBACK_STRATEGIES);
  const [combinations, setCombinations] = useState<{ id: number; name: string }[]>([]);
  const [preview, setPreview] = useState<BuildPreview | null>(null);
  const [compare, setCompare] = useState<PortfolioCompare | null>(null);
  const [compareDays, setCompareDays] = useState(90);
  const [scoreAlerts, setScoreAlerts] = useState<{ stock_id: number; code: string; name: string; shares: number; composite_v5: number | null; score_label?: string; veto_status: string; trigger: string }[]>([]);
  const [replacingCode, setReplacingCode] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [hs300, setHs300] = useState<{ date: string; close: number }[]>([]);
  const [navSeries, setNavSeries] = useState<{ dates: string[]; nav: number[]; benchmark: (number | null)[]; base_value?: number | null } | null>(null);
  const [newName, setNewName] = useState("");
  const [createCash, setCreateCash] = useState(100000);
  const [settingsForm, setSettingsForm] = useState<Partial<PortfolioSettings>>({});
  const [journalFilter, setJournalFilter] = useState<"all" | "BUY" | "SELL">("all");
  const [rebalancePreview, setRebalancePreview] = useState<{
    due: boolean; days_left: number; schedule: string; strategy: string;
    execute_date?: string | null;
    preview_buy: { code: string; name: string; score: number; est_shares?: number | null }[];
    preview_sell: { code: string; name: string; shares: number }[];
    skip_next_rebalance: boolean; reason?: string;
  } | null>(null);
  const [skipBusy, setSkipBusy] = useState(false);
  const [turtlePreview, setTurtlePreview] = useState<{
    signal_count: number;
    monitored: number;
    signals: { code: string; name: string; shares: number; sellable_shares: number; price?: number; stop_price?: number; exit_reason?: string }[];
    lookback: number;
    exit_period: number;
  } | null>(null);
  const [turtleBusy, setTurtleBusy] = useState(false);

  const load = () => {
    api.portfolioList().then(setPfs).catch(() => toast.error("加载组合失败"));
    api.portfolioPricingContext().then(setPricingCtx).catch(() => {});
  };
  useEffect(() => { load(); }, []);
  useEffect(() => {
    fetch("/api/market/indices/kline?code=sh000300&period=daily&days=250").then((r) => r.json()).then((d) => setHs300(d.kline ?? [])).catch(() => {});
  }, []);

  useEffect(() => {
    const s = sp.get("strategy");
    if (!s) return;
    setBuildStrategy(s);
    const defs = applyStrategyDefaults(s, strategies);
    if (defs.top_n != null) setBuildN(defs.top_n);
    if (defs.min_score != null) setBuildMin(defs.min_score);
    if (defs.lookback != null) setBuildLookback(defs.lookback);
  }, [sp, strategies]);

  const urlPortfolioHandled = useRef(false);
  useEffect(() => {
    if (urlPortfolioHandled.current || pfs.length === 0) return;
    const idParam = sp.get("id");
    const pid = Number(idParam);
    urlPortfolioHandled.current = true;
    // 网址带 id 就开那个;没带就默认开第一个,页面一进来就有数字可看
    if (idParam && Number.isFinite(pid) && pfs.some((p) => p.id === pid)) select(pid);
    else if (!selected) select(pfs[0].id);
  }, [sp, pfs]);
  useEffect(() => {
    api.strategyList(true).then((r) => {
      if (r.strategies?.length) setStrategies(r.strategies);
    }).catch(() => {});
    api.factorCombinationsList().then((r) => {
      setCombinations(
        (r.combinations || []).map((c) => ({
          id: Number(c.id),
          name: String(c.name || `方案#${c.id}`),
        })).filter((c) => c.id > 0),
      );
    }).catch(() => {});
  }, []);
  useEffect(() => {
    const t = setInterval(() => {
      api.portfolioPricingContext().then(setPricingCtx).catch(() => {});
    }, 60_000);
    return () => clearInterval(t);
  }, []);

  useEffect(() => {
    if (!selected?.id) return;
    const ms = pricingCtx?.mode === "intraday" ? 30_000 : 120_000;
    const t = setInterval(() => {
      api.portfolioGet(selected.id).then((pf) => {
        setSelected(pf);
        if (pf.pricing) setPricingCtx(pf.pricing);
      }).catch(() => {});
    }, ms);
    return () => clearInterval(t);
  }, [selected?.id, pricingCtx?.mode]);

  useEffect(() => {
    if (searchQ.length < 1) { setSearchHits([]); return; }
    const t = setTimeout(() => {
      api.stockSearch(searchQ).then((r) => setSearchHits((r.results || []) as { code: string; name: string }[]));
    }, 300);
    return () => clearTimeout(t);
  }, [searchQ]);

  useEffect(() => {
    if (!selected?.id || !tradeCode || tradeShares < 100) { setFeePreview(null); return; }
    const t = setTimeout(() => {
      api.portfolioEstimateFees(selected.id, tradeCode, "buy", tradeShares)
        .then((r) => setFeePreview({
          cash_delta: r.cash_delta,
          commission: r.commission,
          tax: r.tax,
          price: r.price,
          price_label: r.price_label,
          quote_date: r.quote_date,
          price_source: r.price_source,
          can_trade: r.can_trade,
          block_reason: r.block_reason,
        }))
        .catch(() => setFeePreview(null));
    }, 400);
    return () => clearTimeout(t);
  }, [selected?.id, tradeCode, tradeShares]);

  const select = async (id: number) => {
    try {
      const pf = await api.portfolioGet(id);
      setSelected(pf);
      setNewName(pf.name);
      setSettingsForm(pf.settings || {});
      setBuildN(pf.settings?.default_top_n ?? 5);
      setBuildMin(pf.settings?.default_min_score ?? 50);
      setBuildStrategy(pf.settings?.default_strategy ?? "composite");
      setBuildComboId(pf.settings?.default_combination_id ?? "");
      setBuildLookback(pf.settings?.default_lookback ?? 20);
      setBuildSectorWindow(pf.settings?.default_sector_window ?? 5);
      setBuildPerSector(pf.settings?.default_per_sector ?? 2);
      setBuildStyle(pf.settings?.default_pos_style ?? "equal");
      setPreview(null);
      setCompare(null);
      setNavSeries(null);
      setScoreAlerts([]);
      setRebalancePreview(null);
      if (pf.pricing) setPricingCtx(pf.pricing);
      const m = await api.portfolioMetrics(id);
      setMetrics(m);
      api.portfolioNavSeries(id, 3650).then(setNavSeries).catch(() => {});
      api.portfolioScoreAlerts(id, 40).then((r) => setScoreAlerts(r.alerts)).catch(() => {});
      api.portfolioRebalancePreview(id).then(setRebalancePreview).catch(() => {});
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "加载失败");
    }
  };

  const create = async () => {
    await api.portfolioCreate("组合" + (pfs.length + 1), createCash);
    toast.success("已创建组合");
    load();
  };

  const doTrade = async (action: "buy" | "sell", code?: string, shares?: number) => {
    if (!selected) return;
    const c = code || tradeCode;
    const sh = shares ?? tradeShares;
    if (!c) { toast.error("请输入股票代码"); return; }
    if (sh < 100 || sh % 100 !== 0) { toast.error("数量须为 100 的整数倍"); return; }
    try {
      const r = await api.portfolioTrade(selected.id, { code: c, action, shares: sh });
      const fee = (Number(r.commission) || 0) + (Number(r.tax) || 0);
      const label = (r as { price_label?: string }).price_label;
      toast.success(`${action === "buy" ? "买入" : "卖出"} ${r.code} ${r.shares}股 @ ¥${Number(r.price).toFixed(2)}${label ? ` · ${label}` : ""} · 费用 ¥${fee.toFixed(2)}`);
      select(selected.id);
      load();
    } catch (e) { toast.error(e instanceof Error ? e.message : "交易失败"); }
  };

  const buildBody = () => ({
    top_n: buildN,
    min_score: buildMin,
    strategy: buildStrategy,
    pos_style: buildStyle,
    ...(buildStrategy === "factor_combination" && buildComboId
      ? { combination_id: Number(buildComboId) }
      : {}),
    ...(buildStrategy === "momentum" || buildStrategy === "turtle" ? { lookback: buildLookback } : {}),
    ...(buildStrategy === "sector_rotation" ? { sector_window: buildSectorWindow, per_sector: buildPerSector } : {}),
  });

  const runPreview = async () => {
    if (!selected) return;
    if (buildStrategy === "factor_combination" && !buildComboId) {
      toast.error("请选择合成因子方案");
      return;
    }
    try {
      setPreview(await api.portfolioBuildPreview(selected.id, buildBody()));
    } catch (e) { toast.error(e instanceof Error ? e.message : "预览失败"); }
  };

  const buildTop = async () => {
    if (!selected) return;
    if (buildStrategy === "factor_combination" && !buildComboId) {
      toast.error("请选择合成因子方案");
      return;
    }
    if (preview && !confirm(`确认建仓 ${preview.preview.length} 只？`)) return;
    try {
      const r = await api.portfolioBuildTop(selected.id, buildBody());
      const execDate = r.execute_date ?? "下一交易日";
      if (r.queued) {
        toast.success(`建仓计划已入队，${execDate} 9:30 开盘执行`);
      } else {
        toast.info(r.reason ?? "建仓计划未重复入队");
      }
      setPreview(null);
      select(selected.id);
      load();
    } catch (e) { toast.error(e instanceof Error ? e.message : "建仓失败"); }
  };

  const [execingPending, setExecingPending] = useState(false);
  const execPending = async () => {
    setExecingPending(true);
    try {
      const r = await api.portfolioExecutePending();
      if (r.executed > 0) {
        toast.success(`已执行 ${r.executed} 单待办建仓/调仓（含调仓 ${r.rebalances ?? 0}）`);
      } else {
        toast.info(r.reason ?? "暂无到期待办");
      }
      if (selected) select(selected.id);
      load();
    } catch (e) { toast.error(e instanceof Error ? e.message : "执行待办失败"); }
    finally { setExecingPending(false); }
  };

  const runCompare = async () => {
    if (!selected) return;
    try {
      setCompare(await api.portfolioCompare(selected.id, {
        days: compareDays, top_n: buildN, min_score: buildMin,
        strategy: buildStrategy, pos_style: buildStyle, rebalance: "weekly",
        lookback: buildLookback,
      }));
    } catch (e) { toast.error(e instanceof Error ? e.message : "对比失败"); }
  };

  const applyPreset = (preset: PortfolioPreset, syncSettings = false) => {
    const applied = applyPortfolioPreset(preset);
    setBuildStrategy(applied.buildStrategy);
    setBuildN(applied.buildN);
    setBuildMin(applied.buildMin);
    setBuildLookback(applied.buildLookback);
    setBuildSectorWindow(applied.buildSectorWindow);
    setBuildPerSector(applied.buildPerSector);
    setBuildStyle(applied.buildStyle);
    setSettingsForm((prev) => ({ ...prev, ...applied.settings }));
    setPreview(null);
    setTurtlePreview(null);
    if (syncSettings && selected) {
      if (preset.id === "turtle") {
        api.portfolioSyncTurtle(selected.id, {
          lookback: preset.lookback,
          top_n: preset.top_n,
          min_score: preset.min_score,
          rebalance_schedule: preset.rebalance_schedule,
        }).then(() => {
          toast.success(`已应用「${preset.label}」并保存为默认策略`);
          select(selected.id);
        }).catch((e) => toast.error(e instanceof Error ? e.message : "保存预设失败"));
      } else {
        api.portfolioUpdateSettings(selected.id, applied.settings).then(() => {
          toast.success(`已应用「${preset.label}」并保存为默认策略`);
          select(selected.id);
        }).catch((e) => toast.error(e instanceof Error ? e.message : "保存预设失败"));
      }
    } else {
      toast.success(`已应用预设「${preset.label}」`);
    }
  };

  const checkTurtleExits = async () => {
    if (!selected) return;
    setTurtleBusy(true);
    try {
      const r = await api.portfolioTurtleExitsPreview(selected.id);
      setTurtlePreview(r);
      if (r.signal_count === 0) {
        toast.success(`已检查 ${r.monitored} 只持仓，暂无出场信号`);
      } else {
        toast.info(`发现 ${r.signal_count} 只触发出场信号`);
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "检查失败");
    } finally {
      setTurtleBusy(false);
    }
  };

  const executeTurtleExits = async () => {
    if (!selected || !turtlePreview?.signal_count) return;
    if (!confirm(`确认卖出 ${turtlePreview.signal_count} 只触发出场信号的持仓？`)) return;
    setTurtleBusy(true);
    try {
      const r = await api.portfolioTurtleExits(selected.id);
      toast.success(`已执行出场，卖出 ${r.exited} 只`);
      setTurtlePreview(null);
      select(selected.id);
      load();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "执行失败");
    } finally {
      setTurtleBusy(false);
    }
  };

  const saveSettings = async () => {
    if (!selected) return;
    try {
      const pf = await api.portfolioUpdateSettings(selected.id, settingsForm);
      setSelected(pf);
      toast.success("设置已保存");
    } catch (e) { toast.error(e instanceof Error ? e.message : "保存失败"); }
  };

  const removePf = async (id: number) => {
    if (!confirm("删除组合？")) return;
    try {
      await api.portfolioDelete(id);
      setSelected(null);
      load();
    } catch (e) { toast.error(e instanceof Error ? e.message : "删除失败"); }
  };

  const positions = selected?.positions || [];
  const showTurtleTools =
    buildStrategy === "turtle" ||
    selected?.settings?.default_strategy === "turtle" ||
    positions.some((p) => p.turtle_stop_price != null);
  // 按收益从高到低排,谁好谁坏一眼看到
  const ranked = useMemo(() => pfs.map((p) => ({ ...p, ret: p.initial_cash ? (p.total_value / p.initial_cash - 1) * 100 : 0 })).sort((x, y) => y.ret - x.ret), [pfs]);
  const acctPct = selected ? selected.account_pnl_pct ?? selected.pnl_pct : null;
  // 收益从起始资金算起(和上面的百分比同一个口径),最后补上现在的总资产;只画大盘开市的日子
  const chart = useMemo(() => {
    if (!navSeries?.dates.length || !selected?.initial_cash) return null;
    const k = (navSeries.base_value ?? selected.initial_cash) / selected.initial_cash;
    const close = new Map(hs300.map((x) => [x.date.slice(0, 10), x.close]));
    const pts = navSeries.dates.map((d, i) => ({ date: d, value: navSeries.nav[i] * k - 100 })).filter((x) => !close.size || close.has(x.date));
    const lastBar = hs300.at(-1)?.date.slice(0, 10);
    if (lastBar && pts.length && lastBar > pts[pts.length - 1].date) pts.push({ date: lastBar, value: (selected.total_value / selected.initial_cash - 1) * 100 });
    const b0 = pts.length ? close.get(pts[0].date) : undefined;
    return { a: pts, b: b0 ? pts.map((x) => ({ date: x.date, value: (close.get(x.date)! / b0 - 1) * 100 })) : [] };
  }, [navSeries, hs300, selected]);
  const journal = (selected?.journal || []).filter((j) =>
    journalFilter === "all" ? true : j.action === journalFilter
  );
  type PendingOrder = { kind: string; code: string | null; name: string | null; shares: number | null; execute_date: string; reason: string | null };
  const pending: PendingOrder[] = ((selected as unknown as { pending_orders?: PendingOrder[] })?.pending_orders) || [];
  const kindLabel = (k: string) => ({ turtle_buy: "海龟买入", turtle_sell: "海龟出场", momentum_sell: "动量出场", rebalance: "调仓" }[k] || k);

  return (
    <div className="max-w-[1320px]">
      <PageHeader actions={
        creating ? (
          <form className="flex items-center gap-2 text-[13px]" onSubmit={(e) => { e.preventDefault(); create(); setCreating(false); }}>
            <label className="text-muted-foreground">初始资金 <input type="number" min={10000} step={10000} value={createCash} onChange={(e) => setCreateCash(+e.target.value)} autoFocus className="ml-1 w-28 rounded-lg border border-border bg-transparent px-2 py-1 font-mono" /></label>
            <button className="rounded-lg bg-primary px-3.5 py-1.5 font-medium text-primary-foreground hover:bg-primary/90">建立</button>
            <button type="button" onClick={() => setCreating(false)} className="px-1.5 text-muted-foreground hover:text-foreground">取消</button>
          </form>
        ) : <button onClick={() => setCreating(true)} className="afr-glass rounded-lg px-3.5 py-1.5 text-[13px] font-medium hover:text-primary">新建组合</button>
      } />

      <div className="grid grid-cols-[minmax(0,1fr)] gap-4 lg:grid-cols-[15.5rem_minmax(0,1fr)]">
        {/* 手机上用下拉,桌面用左侧列表 */}
        <select aria-label="选组合" value={selected?.id ?? ""} onChange={(e) => select(Number(e.target.value))} className="afr-glass w-full rounded-lg px-3 py-2.5 text-sm lg:hidden">
          {ranked.map((p) => <option key={p.id} value={p.id}>{p.name} {signed(p.ret)}</option>)}
        </select>
        <nav aria-label="组合列表" className="afr-glass hidden self-start rounded-panel p-2 lg:block">
          {ranked.map((p) => (
            <button key={p.id} onClick={() => select(p.id)} aria-current={selected?.id === p.id}
              className={`flex w-full items-center gap-2 rounded-lg px-3 py-1.5 text-left text-sm transition-colors ${selected?.id === p.id ? "bg-[var(--glass-strong)] font-semibold text-primary" : "hover:bg-[var(--glass-sel)]"}`}>
              <span className="min-w-0 flex-1 truncate">{p.name}</span>
              <span className={`num text-[13px] font-normal ${tone(p.ret)}`}>{signed(p.ret)}</span>
            </button>
          ))}
          {pfs.length === 0 && <div className="space-y-2 p-2">{[...Array(8)].map((_, i) => <Skeleton key={i} className="h-5" />)}</div>}
        </nav>

        {!selected ? <Skeleton className="h-[520px] w-full" /> : (
        <div className="min-w-0">
          <h2 className="mb-3 text-lg font-semibold leading-snug">
            {selected.name}{acctPct == null ? "" : acctPct >= 0 ? ` 赚了 ${acctPct.toFixed(1)}%` : ` 亏了 ${Math.abs(acctPct).toFixed(1)}%`}
            <span className="ml-2 text-[13px] font-normal text-muted-foreground">
              {selected.created_at?.slice(0, 10)} 建立{metrics ? ` · 跑了 ${metrics.days_running} 天` : ""} · {strategies.find((x) => x.id === selected.settings?.default_strategy)?.label ?? "手动"}
            </span>
          </h2>

          <KpiStrip items={[
            { label: "总资产", value: yuanFull(selected.total_value), sub: `现金 ${yuanFull(selected.cash)} · 起始 ${yuanFull(selected.initial_cash)}` },
            { label: "已平仓赚亏", value: <span className={tone(selected.realized_pnl)}>{yuanFull(selected.realized_pnl)}</span>,
              sub: metrics ? `${metrics.closed_trades} 笔，赚钱的占 ${metrics.win_rate_pct}%` : "" },
            { label: "手上持仓赚亏", value: <span className={tone(selected.unrealized_pnl)}>{yuanFull(selected.unrealized_pnl)}</span>,
              sub: `${positions.length} 只，合计 ${signed(selected.unrealized_pnl_pct)}` },
            { label: "最大回撤", value: metrics ? `${metrics.max_drawdown_pct.toFixed(1)}%` : "—", sub: "从最高点跌下来最多" },
          ]} />

          {rebalancePreview?.due && (
            <section aria-label="下次调仓" className="afr-glass mb-4 rounded-panel px-5 py-2.5 text-sm">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                <i className="h-2 w-2 shrink-0 rounded-full bg-amber-500" />
                <span className="min-w-0 flex-1">
                  {rebalancePreview.skip_next_rebalance ? "这次调仓已取消，到期后顺延一轮"
                    : <>{rebalancePreview.days_left === 0 ? "今天" : "明天"}收盘后定调仓计划，{rebalancePreview.execute_date ?? "下一个交易日"} 开盘成交：{
                      [rebalancePreview.preview_buy.length && `买 ${rebalancePreview.preview_buy.length} 只`, rebalancePreview.preview_sell.length && `卖 ${rebalancePreview.preview_sell.length} 只`].filter(Boolean).join("、") || "持仓不用变"}</>}
                </span>
                <button
                  disabled={skipBusy}
                  onClick={async () => {
                    setSkipBusy(true);
                    try {
                      const newSkip = !rebalancePreview.skip_next_rebalance;
                      await api.portfolioSkipRebalance(selected.id, newSkip);
                      setRebalancePreview((p) => p ? { ...p, skip_next_rebalance: newSkip } : p);
                      toast.success(newSkip ? "已取消本次调仓" : "已恢复本次调仓");
                    } catch { toast.error("操作失败"); }
                    finally { setSkipBusy(false); }
                  }}
                  className="shrink-0 rounded-lg border border-border px-3 py-1 text-[13px] hover:bg-[var(--glass-sel)] disabled:opacity-50"
                >{rebalancePreview.skip_next_rebalance ? "恢复调仓" : "取消这次"}</button>
              </div>
              {!rebalancePreview.skip_next_rebalance && rebalancePreview.preview_buy.length + rebalancePreview.preview_sell.length > 0 && (
                <details className="mt-1 pl-5 text-[13px]">
                  <summary className="cursor-pointer select-none text-muted-foreground hover:text-foreground">看是哪几只</summary>
                  <div className="grid gap-x-8 gap-y-2 pt-1.5 sm:grid-cols-2">
                    {([["买入", "text-up", rebalancePreview.preview_buy.map((x) => ({ ...x, n: x.est_shares }))], ["卖出", "text-down", rebalancePreview.preview_sell.map((x) => ({ ...x, n: x.shares }))]] as const).map(([label, cls, rows]) => rows.length > 0 && (
                      <ul key={label}>
                        {rows.map((x) => (
                          <li key={x.code} className="flex gap-2 py-0.5">
                            <span className={cls}>{label}</span><span className="flex-1">{x.name} <span className="num text-xs text-muted-foreground">{x.code}</span></span>
                            {x.n != null && <span className="num">{x.n} 股</span>}
                          </li>
                        ))}
                      </ul>
                    ))}
                  </div>
                </details>
              )}
            </section>
          )}
          <Panel title="和大盘比" source={chart?.b.length ? "从建立那天起的累计收益" : "累计收益"}>
            {!navSeries ? <Skeleton className="h-[300px] w-full" />
              : chart && chart.a.length > 1 ? <LineCompare a={chart.a} b={chart.b} aName="组合" bName="沪深 300" height={300} />
              : <p className="py-16 text-center text-sm text-muted-foreground">净值记录还不够画图，每天收盘后记一笔</p>}
          </Panel>

          <SegTabs tabs={PF_TABS} value={tab} onChange={setTab} />

          {tab === "holdings" && (
            <>
              {scoreAlerts.length > 0 && (
                <div className="rounded-md border border-amber-500/30 bg-amber-500/10 p-3 space-y-2">
                  <div className="text-xs font-medium text-amber-800 dark:text-amber-400 flex items-center gap-1">
                    <AlertTriangle className="h-3.5 w-3.5" /> 触发式调仓信号（{scoreAlerts.length} 只）
                  </div>
                  {scoreAlerts.map((a) => (
                    <div key={a.code} className="flex items-center justify-between text-xs gap-2">
                      <span>
                        <span className="font-mono font-bold">{a.code}</span>
                        <span className="ml-1 text-muted-foreground">{a.name}</span>
                        <span className="ml-2">
                          {a.trigger === "exclude"
                            ? <span className="text-destructive font-medium">强否决</span>
                            : <span className="text-amber-700 dark:text-amber-500">{a.score_label ?? "V5"} {a.composite_v5?.toFixed(1) ?? "—"}</span>}
                        </span>
                      </span>
                      <button
                        disabled={replacingCode === a.code}
                        onClick={async () => {
                          setReplacingCode(a.code);
                          try {
                            const r = await api.portfolioReplacePosition(selected.id, {
                              sell_code: a.code,
                              strategy: buildStrategy,
                              min_score: buildMin,
                            });
                            if (r.warning) toast.error(r.warning);
                            else toast.success(`已替换：卖出 ${r.sold.code}，买入 ${r.bought.code}（${r.bought.name}）${r.bought.shares}股`);
                            select(selected.id);
                          } catch (e) {
                            toast.error(e instanceof Error ? e.message : "替换失败");
                          } finally {
                            setReplacingCode(null);
                          }
                        }}
                        className="text-[10px] px-2 py-0.5 rounded border border-amber-500/40 text-amber-700 dark:text-amber-500 hover:bg-amber-500/10 disabled:opacity-50 whitespace-nowrap"
                      >
                        {replacingCode === a.code ? "替换中…" : "一键替换"}
                      </button>
                    </div>
                  ))}
                </div>
              )}
              <Panel title={`${positions.length} 只持仓`} source="点一行看这只从买入到现在的表现">
                {positions.length === 0 ? <p className="py-8 text-center text-sm text-muted-foreground">现在是空仓</p> : (
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[560px] text-[13px]">
                      <thead><tr className="border-b border-border text-right text-xs text-muted-foreground [&>th]:py-1.5 [&>th]:font-normal">
                        <th className="text-left">股票</th><th>股数</th><th>现价</th><th>成本</th>
                        {showTurtleTools && <th>止损价</th>}
                        <th>占比</th><th>赚亏</th><th className="w-12" aria-label="操作" />
                      </tr></thead>
                      <tbody>
                        {positions.map((p) => (
                          <Fragment key={p.code}>
                            <PositionRow
                              p={p}
                              showStop={showTurtleTools}
                              onSell={() => doTrade("sell", p.code, Math.min(p.sellable_shares, p.shares))}
                              onToggle={() => toggleHold(p.code, selected.id)}
                              expanded={expHold === p.code}
                            />
                            {expHold === p.code && (
                              <tr>
                                <td colSpan={showTurtleTools ? 8 : 7} className="bg-muted/20 px-3 py-2">
                                  {holdPerf[p.code]
                                    ? (holdPerf[p.code].error
                                        ? <p className="text-[11px] text-muted-foreground">{holdPerf[p.code].error}</p>
                                        : <PositionPerfDetail p={holdPerf[p.code]} />)
                                    : <div className="text-[11px] text-muted-foreground">加载中…</div>}
                                </td>
                              </tr>
                            )}
                          </Fragment>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </Panel>
              {pending.length > 0 && (
                <Panel title={`${pending.length} 笔等着成交`} source="收盘后生成，下一个交易日开盘成交">
                  <div className="text-[13px]">
                    {pending.map((o, i) => {
                      const buy = o.kind === "turtle_buy";
                      const sell = o.kind.endsWith("_sell");
                      return (
                        <div key={i} className="border-b border-border/50 py-1 flex justify-between gap-2 font-mono tabular-nums">
                          <span className={buy ? "text-up shrink-0" : sell ? "text-down shrink-0" : "shrink-0"}>
                            {kindLabel(o.kind)}
                          </span>
                          <span className="flex-1 text-muted-foreground truncate text-center">
                            {o.code ? `${o.code}${o.name ? " " + o.name : ""}${o.shares ? " ×" + o.shares : ""}` : "全组合调仓"}
                          </span>
                          <span className="shrink-0 text-muted-foreground">{o.execute_date} 开盘</span>
                        </div>
                      );
                    })}
                  </div>
                  <div className="mt-2 flex items-center gap-3">
                    <button type="button" onClick={execPending} disabled={execingPending} className="rounded-lg bg-primary px-3.5 py-1.5 text-[13px] font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-50">
                      {execingPending ? "执行中…" : "执行已到期的"}
                    </button>
                    <span className="text-xs text-muted-foreground">所有组合里到期的都会一起成交</span>
                  </div>
                </Panel>
              )}
            </>
          )}

          {tab === "journal" && (
            <Panel title="最近 50 笔交易" actions={
              <span className="ml-auto flex items-center gap-3 text-[13px]">
                <select aria-label="买卖方向" value={journalFilter} onChange={(e) => setJournalFilter(e.target.value as "all" | "BUY" | "SELL")} className="rounded-lg border border-border bg-transparent px-2 py-1">
                  <option value="all">全部</option><option value="BUY">只看买入</option><option value="SELL">只看卖出</option>
                </select>
                <a href={api.portfolioExportUrl(selected.id)} className="text-primary hover:underline">导出全部</a>
              </span>
            }>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[560px] text-[13px]">
                  <thead><tr className="border-b border-border text-left text-xs text-muted-foreground">
                    <th className="py-1.5 font-normal">日期</th><th className="font-normal">动作</th><th className="font-normal">股票</th>
                    <th className="text-right font-normal">股数</th><th className="text-right font-normal">价格</th><th className="text-right font-normal">费用</th>
                  </tr></thead>
                  <tbody>
                    {journal.map((j, i) => (
                      <tr key={i} className="border-b border-[var(--hair)] last:border-0">
                        <td className="num py-1.5 text-muted-foreground">{j.trade_date}</td>
                        <td className={j.action === "BUY" ? "text-up" : j.action === "SELL" ? "text-down" : "text-muted-foreground"}>{{ BUY: "买入", SELL: "卖出", DIVIDEND: "分红", BONUS: "送转" }[j.action as string] ?? j.action}</td>
                        <td>{(j as { name?: string }).name ?? ""} <span className="num text-xs text-muted-foreground">{j.code}</span></td>
                        <td className="num text-right">{j.shares}</td>
                        <td className="num text-right">{Number(j.price).toFixed(2)}</td>
                        <td className="num text-right text-muted-foreground">{j.commission != null ? ((j.commission || 0) + (j.tax || 0)).toFixed(2) : "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Panel>
          )}

          {tab === "risk" && selected && <PortfolioRiskPanel pid={selected.id} />}
          {tab === "perf" && selected && <PerformanceTab pid={selected.id} />}

          {tab === "compare" && (
            <div className="space-y-3">
              <div className="flex flex-wrap gap-2 items-end">
                <label className="text-xs">对比天数<input type="number" value={compareDays} onChange={(e) => setCompareDays(+e.target.value)} className="block w-20 border rounded px-1 mt-1" /></label>
                <BuildControls buildN={buildN} setBuildN={setBuildN} buildMin={buildMin} setBuildMin={setBuildMin}
                  buildStrategy={buildStrategy} setBuildStrategy={setBuildStrategy} buildStyle={buildStyle} setBuildStyle={setBuildStyle}
                  buildComboId={buildComboId} setBuildComboId={setBuildComboId} buildLookback={buildLookback} setBuildLookback={setBuildLookback}
                  buildSectorWindow={buildSectorWindow} setBuildSectorWindow={setBuildSectorWindow}
                  buildPerSector={buildPerSector} setBuildPerSector={setBuildPerSector}
                  strategies={strategies} combinations={combinations} hideBuild />
                <button onClick={runCompare} className="bg-primary text-primary-foreground text-xs px-3 py-1.5 rounded hover:bg-primary/90 transition-colors">运行对比</button>
              </div>
              {compare && !compare.error && (
                <>
                  <div className="grid grid-cols-3 gap-2 text-center text-xs">
                    <div className="bg-muted rounded p-2"><div className="font-bold font-mono tabular-nums text-primary">{compare.sim_return_pct}%</div>模拟盘</div>
                    <div className="bg-muted rounded p-2"><div className="font-bold font-mono tabular-nums">{compare.backtest_return_pct}%</div>回测</div>
                    <div className="bg-muted rounded p-2"><div className={`font-bold font-mono tabular-nums ${compare.gap_pct >= 0 ? "text-up" : "text-down"}`}>{compare.gap_pct}%</div>差距</div>
                  </div>
                  <BetaDualChart title="模拟盘 vs 回测" strategyName="模拟盘" benchmarkName="回测" strategy={compare.simulated_curve.map((p: {date:string;value:number}) => ({...p, value: p.value/100}))} benchmark={compare.backtest_curve.map((p: {date:string;value:number}) => ({...p, value: p.value/100}))} />
                  {compare.benchmark_curve && compare.benchmark_curve.length > 0 && (
                    <BetaDualChart title="回测 vs 等权基准" strategyName="回测" benchmarkName="等权基准" strategy={compare.backtest_curve.map((p: {date:string;value:number}) => ({...p, value: p.value/100}))} benchmark={compare.benchmark_curve.map((p: {date:string;value:number}) => ({...p, value: p.value/100}))} />
                  )}
                </>
              )}
            </div>
          )}
          {tab === "settings" && (
            <>
              <Panel title="按策略建仓" source="先预览，确认后下一个交易日开盘成交">
                <div className="space-y-3">
                  <div className="flex flex-wrap gap-1.5">
                    {PORTFOLIO_PRESETS.map((preset) => (
                      <button
                        key={preset.id}
                        type="button"
                        onClick={() => applyPreset(preset, false)}
                        className="text-[10px] px-2 py-1 rounded border hover:bg-muted"
                      >
                        {preset.label}
                      </button>
                    ))}
                    {buildStrategy === "turtle" && selected && (
                      <button
                        type="button"
                        onClick={() => applyPreset(PORTFOLIO_PRESETS.find((p) => p.id === "turtle")!, true)}
                        className="text-[10px] px-2 py-1 rounded border border-primary text-primary hover:bg-primary/5"
                      >
                        保存海龟预设
                      </button>
                    )}
                  </div>
                  <BuildControls buildN={buildN} setBuildN={setBuildN} buildMin={buildMin} setBuildMin={setBuildMin}
                    buildStrategy={buildStrategy} setBuildStrategy={setBuildStrategy} buildStyle={buildStyle} setBuildStyle={setBuildStyle}
                    buildComboId={buildComboId} setBuildComboId={setBuildComboId} buildLookback={buildLookback} setBuildLookback={setBuildLookback}
                    buildSectorWindow={buildSectorWindow} setBuildSectorWindow={setBuildSectorWindow}
                    buildPerSector={buildPerSector} setBuildPerSector={setBuildPerSector}
                    strategies={strategies} combinations={combinations}
                    onPreview={runPreview} onBuild={buildTop} />
                  {preview && (
                    <div className="border rounded p-2 text-[10px] bg-muted/50">
                      <div className="font-medium mb-1">建仓预览</div>
                      {preview.preview.map((p) => (
                        <div key={p.code} className="flex justify-between gap-2">
                          <span>{p.code} {p.name}</span>
                          <span className="text-right">{p.shares}股 · ¥{p.est_cost}{p.price_label ? <span className="text-muted-foreground ml-1">({p.quote_date})</span> : null}</span>
                        </div>
                      ))}
                    </div>
                  )}
                  {showTurtleTools && (
                    <div className="border rounded p-2 text-[10px] bg-muted/30 space-y-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">海龟止损</span>
                        <span className="text-muted-foreground">
                          lookback {buildLookback} · 每日收盘扫描 2N 止损，次日 9:30 开盘执行
                        </span>
                        <button
                          type="button"
                          disabled={turtleBusy}
                          onClick={checkTurtleExits}
                          className="border px-2 py-1 rounded bg-background disabled:opacity-50"
                        >
                          {turtleBusy ? "检查中…" : "检查出场"}
                        </button>
                        {turtlePreview && turtlePreview.signal_count > 0 && (
                          <button
                            type="button"
                            disabled={turtleBusy}
                            onClick={executeTurtleExits}
                            className="bg-amber-600 text-white px-2 py-1 rounded disabled:opacity-50"
                          >
                            执行卖出 ({turtlePreview.signal_count})
                          </button>
                        )}
                      </div>
                      {turtlePreview && (
                        <div className="space-y-1">
                          {turtlePreview.signals.length === 0 ? (
                            <p className="text-muted-foreground">监控 {turtlePreview.monitored} 只，暂无出场信号</p>
                          ) : (
                            turtlePreview.signals.map((s) => (
                              <div key={s.code} className="flex justify-between gap-2 text-amber-700 dark:text-amber-500">
                                <span>{s.code} {s.name}</span>
                                <span>
                                  {s.exit_reason === "stop" ? "2N止损" : s.exit_reason} · 可卖 {s.sellable_shares}股
                                  {s.stop_price != null ? ` · 止损 ¥${s.stop_price}` : ""}
                                </span>
                              </div>
                            ))
                          )}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </Panel>
              <Panel title="手动买卖">
                <TradePanel searchQ={searchQ} setSearchQ={setSearchQ} searchHits={searchHits} setSearchHits={setSearchHits}
                  tradeCode={tradeCode} setTradeCode={setTradeCode} tradeShares={tradeShares} setTradeShares={setTradeShares}
                  feePreview={feePreview} onBuy={() => doTrade("buy")} onSell={() => doTrade("sell")} />
              </Panel>
              <Panel title="调仓和风控规则">
              <div className="grid gap-3 text-xs sm:grid-cols-2 lg:grid-cols-3">
                <label>定时调仓
                  <select
                    value={settingsForm.rebalance_schedule || "none"}
                    disabled={settingsForm.default_strategy === "turtle"}
                    onChange={(e) => setSettingsForm({ ...settingsForm, rebalance_schedule: e.target.value as PortfolioSettings["rebalance_schedule"] })}
                    className="block w-full border rounded px-2 py-1 mt-1 disabled:opacity-60"
                  >
                    <option value="none">关闭</option><option value="weekly">每周</option><option value="monthly">每月</option>
                  </select>
                  {settingsForm.default_strategy === "turtle" && (
                    <span className="text-[10px] text-muted-foreground">海龟策略仅手动入场 + 日频止损，无定时调仓</span>
                  )}
                </label>
                <label>单票最大权重 %
                  <input type="number" value={settingsForm.max_weight_pct ?? 30} onChange={(e) => setSettingsForm({ ...settingsForm, max_weight_pct: +e.target.value })}
                    className="block w-full border rounded px-2 py-1 mt-1" />
                </label>
                <label>最低现金保留 %
                  <input type="number" value={settingsForm.min_cash_pct ?? 5} onChange={(e) => setSettingsForm({ ...settingsForm, min_cash_pct: +e.target.value })}
                    className="block w-full border rounded px-2 py-1 mt-1" />
                </label>
                <label>默认策略
                  <select value={settingsForm.default_strategy || "composite"} onChange={(e) => {
                    const id = e.target.value;
                    const defs = applyStrategyDefaults(id, strategies);
                    setSettingsForm({
                      ...settingsForm,
                      default_strategy: id,
                      ...(defs.top_n != null ? { default_top_n: defs.top_n } : {}),
                      ...(defs.min_score != null ? { default_min_score: defs.min_score } : {}),
                      ...(defs.lookback != null ? { default_lookback: defs.lookback } : {}),
                    });
                  }}
                    className="block w-full border rounded px-2 py-1 mt-1">
                    {strategies.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
                  </select>
                  {strategyDescription(settingsForm.default_strategy || "composite", strategies) && (
                    <span className="block mt-1 text-xs text-muted-foreground">
                      {strategyDescription(settingsForm.default_strategy || "composite", strategies)}
                    </span>
                  )}
                </label>
                {settingsForm.default_strategy === "factor_combination" && (
                  <label>默认合成方案
                    <select
                      value={settingsForm.default_combination_id ?? ""}
                      onChange={(e) => setSettingsForm({
                        ...settingsForm,
                        default_combination_id: e.target.value ? Number(e.target.value) : undefined,
                      })}
                      className="block w-full border rounded px-2 py-1 mt-1"
                    >
                      <option value="">请选择</option>
                      {combinations.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                    </select>
                  </label>
                )}
                {LOOKBACK_STRATEGIES.has(settingsForm.default_strategy || "") && (
                  <label>lookback
                    <input type="number" value={settingsForm.default_lookback ?? 20}
                      onChange={(e) => setSettingsForm({ ...settingsForm, default_lookback: +e.target.value })}
                      className="block w-full border rounded px-2 py-1 mt-1" min={5} max={250} />
                  </label>
                )}
                {settingsForm.default_strategy === "sector_rotation" && (
                  <>
                    <label>行业窗口(日)
                      <input type="number" value={settingsForm.default_sector_window ?? 5}
                        onChange={(e) => setSettingsForm({ ...settingsForm, default_sector_window: +e.target.value })}
                        className="block w-full border rounded px-2 py-1 mt-1" min={2} max={20} />
                    </label>
                    <label>每行业选股
                      <input type="number" value={settingsForm.default_per_sector ?? 2}
                        onChange={(e) => setSettingsForm({ ...settingsForm, default_per_sector: +e.target.value })}
                        className="block w-full border rounded px-2 py-1 mt-1" min={1} max={5} />
                    </label>
                  </>
                )}
                <label>默认 Top N<input type="number" value={settingsForm.default_top_n ?? 5} onChange={(e) => setSettingsForm({ ...settingsForm, default_top_n: +e.target.value })} className="block w-full border rounded px-2 py-1 mt-1" /></label>
                <label>默认最低分<input type="number" value={settingsForm.default_min_score ?? 50} onChange={(e) => setSettingsForm({ ...settingsForm, default_min_score: +e.target.value })} className="block w-full border rounded px-2 py-1 mt-1" /></label>
                <label>默认定权
                  <select value={settingsForm.default_pos_style || "equal"} onChange={(e) => setSettingsForm({ ...settingsForm, default_pos_style: e.target.value as "equal" | "weighted" })}
                    className="block w-full border rounded px-2 py-1 mt-1">
                    <option value="equal">等权</option><option value="weighted">按分加权</option>
                  </select>
                </label>
                {selected.settings?.last_rebalance_date && (
                  <p className="text-muted-foreground sm:col-span-full">上次调仓：{selected.settings.last_rebalance_date}</p>
                )}
                <button onClick={saveSettings} className="justify-self-start rounded-lg bg-primary px-4 py-1.5 text-[13px] font-medium text-primary-foreground hover:bg-primary/90">保存设置</button>
              </div>
              </Panel>
              <Panel title="组合本身">
                <div className="flex flex-wrap items-center gap-2 text-[13px]">
                  <input aria-label="组合名字" value={newName} onChange={(e) => setNewName(e.target.value)} className="rounded-lg border border-border bg-transparent px-2.5 py-1.5" />
                  <button disabled={!newName.trim() || newName.trim() === selected.name} onClick={async () => { await api.portfolioRename(selected.id, newName.trim()); select(selected.id); load(); }}
                    className="rounded-lg border border-border px-3 py-1.5 hover:bg-[var(--glass-sel)] disabled:opacity-50">改名</button>
                  <button onClick={() => removePf(selected.id)} className="ml-auto rounded-lg px-3 py-1.5 text-destructive hover:bg-destructive/10">删除这个组合</button>
                </div>
              </Panel>
            </>
          )}

          {pricingCtx && (
            <p className="text-xs text-muted-foreground">
              {pricingCtx.session_label} · 库里行情到 {pricingCtx.latest_quote_date} · 现价优先用实时价，成交加 {(pricingCtx.slippage_pct * 100).toFixed(1)}% 滑点
              {pricingCtx.block_reason ? ` · ${pricingCtx.block_reason}` : ""}
            </p>
          )}
        </div>
        )}
      </div>
    </div>
  );
}

function BuildControls(props: {
  buildN: number; setBuildN: (n: number) => void;
  buildMin: number; setBuildMin: (n: number) => void;
  buildStrategy: string; setBuildStrategy: (s: string) => void;
  buildComboId: number | ""; setBuildComboId: (v: number | "") => void;
  buildLookback: number; setBuildLookback: (n: number) => void;
  buildSectorWindow: number; setBuildSectorWindow: (n: number) => void;
  buildPerSector: number; setBuildPerSector: (n: number) => void;
  buildStyle: "equal" | "weighted"; setBuildStyle: (s: "equal" | "weighted") => void;
  strategies: StrategyOption[];
  combinations: { id: number; name: string }[];
  onPreview?: () => void; onBuild?: () => void; hideBuild?: boolean;
}) {
  const {
    buildN, setBuildN, buildMin, setBuildMin, buildStrategy, setBuildStrategy,
    buildComboId, setBuildComboId, buildLookback, setBuildLookback,
    buildSectorWindow, setBuildSectorWindow, buildPerSector, setBuildPerSector,
    buildStyle, setBuildStyle, strategies, combinations, onPreview, onBuild, hideBuild,
  } = props;
  const onStrategyChange = (id: string) => {
    setBuildStrategy(id);
    const defs = applyStrategyDefaults(id, strategies);
    if (defs.top_n != null) setBuildN(defs.top_n);
    if (defs.min_score != null) setBuildMin(defs.min_score);
    if (defs.lookback != null) setBuildLookback(defs.lookback);
  };
  return (
    <div className="flex flex-wrap gap-2 items-end border-t pt-2">
      <label className="text-xs">Top N<input type="number" value={buildN} onChange={(e) => setBuildN(+e.target.value)} className="block w-16 border rounded px-1 mt-1" min={1} max={50} /></label>
      <label className="text-xs">最低分<input type="number" value={buildMin} onChange={(e) => setBuildMin(+e.target.value)} className="block w-16 border rounded px-1 mt-1" /></label>
      <label className="text-xs">策略
        <select value={buildStrategy} onChange={(e) => onStrategyChange(e.target.value)} className="block border rounded px-1 mt-1 text-xs">
          {strategies.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
        </select>
      </label>
      {strategyDescription(buildStrategy, strategies) && (
        <span className="basis-full text-xs text-muted-foreground">{strategyDescription(buildStrategy, strategies)}</span>
      )}
      {buildStrategy === "factor_combination" && (
        <label className="text-xs">合成方案
          <select value={buildComboId} onChange={(e) => setBuildComboId(e.target.value ? Number(e.target.value) : "")} className="block border rounded px-1 mt-1 text-xs max-w-[140px]">
            <option value="">请选择</option>
            {combinations.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </label>
      )}
      {LOOKBACK_STRATEGIES.has(buildStrategy) && (
        <label className="text-xs">lookback
          <input type="number" value={buildLookback} onChange={(e) => setBuildLookback(+e.target.value)} className="block w-16 border rounded px-1 mt-1" min={5} max={250} />
        </label>
      )}
      {buildStrategy === "sector_rotation" && (
        <>
          <label className="text-xs">窗口
            <input type="number" value={buildSectorWindow} onChange={(e) => setBuildSectorWindow(+e.target.value)} className="block w-12 border rounded px-1 mt-1" min={2} max={20} />
          </label>
          <label className="text-xs">每行业
            <input type="number" value={buildPerSector} onChange={(e) => setBuildPerSector(+e.target.value)} className="block w-12 border rounded px-1 mt-1" min={1} max={5} />
          </label>
        </>
      )}
      <label className="text-xs">权重
        <select value={buildStyle} onChange={(e) => setBuildStyle(e.target.value as "equal" | "weighted")} className="block border rounded px-1 mt-1 text-xs">
          <option value="equal">等权</option><option value="weighted">按分加权</option>
        </select>
      </label>
      {onPreview && <button onClick={onPreview} className="border text-xs px-2 py-1.5 rounded">预览</button>}
      {!hideBuild && onBuild && <button onClick={onBuild} className="bg-primary text-primary-foreground text-xs px-2 py-1.5 rounded hover:bg-primary/90 transition-colors">Top N 建仓</button>}
    </div>
  );
}

function TradePanel(props: {
  searchQ: string; setSearchQ: (s: string) => void;
  searchHits: { code: string; name: string }[]; setSearchHits: (h: { code: string; name: string }[]) => void;
  tradeCode: string; setTradeCode: (s: string) => void;
  tradeShares: number; setTradeShares: (n: number) => void;
  feePreview: FeePreview | null;
  onBuy: () => void; onSell: () => void;
}) {
  const { searchQ, setSearchQ, searchHits, setSearchHits, tradeCode, setTradeCode, tradeShares, setTradeShares, feePreview, onBuy, onSell } = props;
  return (
    <div className="space-y-2">
      <div className="relative">
        <input placeholder="搜索股票…" value={searchQ} onChange={(e) => setSearchQ(e.target.value)} className="w-full border rounded px-2 py-1 text-sm" />
        {searchHits.length > 0 && (
          <div className="absolute z-10 bg-background border rounded shadow max-h-32 overflow-auto w-full">
            {searchHits.map((h) => (
              <button key={h.code} className="block w-full text-left px-2 py-1 text-xs hover:bg-muted"
                onClick={() => { setTradeCode(h.code); setSearchQ(h.name); setSearchHits([]); }}>{h.code} {h.name}</button>
            ))}
          </div>
        )}
      </div>
      <div className="flex gap-2 items-center">
        <input placeholder="代码" value={tradeCode} onChange={(e) => setTradeCode(e.target.value)} className="min-w-0 flex-1 border rounded px-2 py-1 text-sm" />
        <input type="number" value={tradeShares} onChange={(e) => setTradeShares(+e.target.value)} step={100} min={100} className="w-20 border rounded px-2 py-1 text-sm" />
        <button onClick={onBuy} className="text-white px-2 py-1 text-sm rounded" style={{ background: "var(--up)" }}>买</button>
        <button onClick={onSell} className="text-white px-2 py-1 text-sm rounded" style={{ background: "var(--down)" }}>卖</button>
      </div>
      {feePreview && tradeCode && (
        <div className="text-[10px] text-muted-foreground space-y-0.5">
          {feePreview.price_label && <p>{feePreview.price_label}{feePreview.quote_date ? ` · 行情日 ${feePreview.quote_date}` : ""}</p>}
          <p>预估：佣金 ¥{feePreview.commission.toFixed(2)} · 合计扣款 ¥{Math.abs(feePreview.cash_delta).toFixed(2)}</p>
          {feePreview.can_trade === false && feePreview.block_reason && (
            <p className="text-amber-700 dark:text-amber-500">当前不可成交：{feePreview.block_reason}</p>
          )}
        </div>
      )}
    </div>
  );
}

function PositionRow({ p, showStop, onSell, onToggle, expanded }: { p: PortfolioPosition; showStop?: boolean; onSell: () => void; onToggle?: () => void; expanded?: boolean }) {
  const belowStop = p.turtle_stop_price != null && p.price != null && p.price < p.turtle_stop_price;
  // 含买入成本的赚亏,和上面"手上持仓赚亏"同一个口径
  const pct = p.pnl_pct;
  return (
    <tr className={`border-b border-[var(--hair)] text-right last:border-0 [&>td]:py-1.5 ${onToggle ? "cursor-pointer hover:bg-[var(--glass-sel)]" : ""} ${expanded ? "bg-[var(--glass-sel)]" : ""}`} onClick={onToggle}>
      <td className="text-left">{p.name ?? ""} <span className="num text-xs text-muted-foreground">{p.code}</span></td>
      <td className="num">
        {p.shares}
        {p.t1_locked > 0 && <span className="ml-1 inline-flex items-center text-amber-600 dark:text-amber-500" title={`今天买的 ${p.t1_locked} 股明天才能卖`}><Lock className="h-3 w-3" /></span>}
      </td>
      <td className="num">
        {p.price != null ? Number(p.price).toFixed(2) : "—"}
        {p.price_source !== "realtime" && p.quote_date && <span className="ml-1 font-sans text-xs text-muted-foreground">{p.quote_date.slice(5).replace("-", "/")} 收盘</span>}
      </td>
      <td className="num text-muted-foreground">{p.avg_cost?.toFixed(2)}</td>
      {showStop && <td className={`num ${belowStop ? "font-medium text-amber-700 dark:text-amber-500" : "text-muted-foreground"}`}>{p.turtle_stop_price != null ? p.turtle_stop_price.toFixed(2) : "—"}</td>}
      <td className="num">{p.weight_pct?.toFixed(1)}%</td>
      <td className={`num ${tone(pct)}`}>{signed(pct)}</td>
      <td>{p.sellable_shares >= 100 && <button onClick={(e) => { e.stopPropagation(); onSell(); }} aria-label={`卖出 ${p.name ?? p.code}`} className="rounded-md px-2 py-0.5 text-[13px] text-primary hover:underline">卖出</button>}</td>
    </tr>
  );
}

// ========== 表现分析 tab(组合级归因 + 单票展开)==========
function PerformanceTab({ pid }: { pid: number }) {
  const [attr, setAttr] = useState<Awaited<ReturnType<typeof api.portfolioAttribution>> | null>(null);
  const [loading, setLoading] = useState(true);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [perf, setPerf] = useState<Record<string, PositionPerf>>({});

  useEffect(() => {
    setLoading(true);
    api.portfolioAttribution(pid).then(setAttr).catch(() => setAttr(null)).finally(() => setLoading(false));
  }, [pid]);

  const toggle = async (code: string) => {
    if (expanded === code) { setExpanded(null); return; }
    setExpanded(code);
    if (!perf[code]) {
      try { const p = await api.portfolioPositionPerf(pid, code); setPerf((prev) => ({ ...prev, [code]: p })); }
      catch { /* ignore */ }
    }
  };

  if (loading) return <div className="space-y-2">{[...Array(6)].map((_, i) => <Skeleton key={i} className="h-8" />)}</div>;
  if (!attr || !attr.rows?.length) return <EmptyState title="暂无表现数据" hint="建仓后即可分析每只持仓的贡献与超额" />;

  const maxAbs = Math.max(...attr.rows.map((r) => Math.abs(r.contribution_pp)), 0.01);
  return (
    <Panel title={`${attr.winners.length} 只帮忙，${attr.losers.length} 只拖累`} source="每只买过的股给总收益加减了几个百分点，点开看走势">
      <div className="divide-y divide-[var(--hair)]">
        {attr.rows.map((r) => {
          const up = r.total_pnl >= 0;
          const w = Math.abs(r.contribution_pp) / maxAbs * 100;
          const p = perf[r.code];
          return (
            <div key={r.code}>
              <button onClick={() => toggle(r.code)} className="w-full flex items-center gap-2 rounded-md px-1 py-1.5 text-left text-[13px] hover:bg-[var(--glass-sel)]">
                <span className="w-28 shrink-0 truncate sm:w-40">{r.name} <span className="num text-xs text-muted-foreground">{r.code}</span></span>
                <span className="w-10 shrink-0 text-xs text-muted-foreground">{r.still_held ? "" : "已卖"}</span>
                <div className="flex-1 h-2.5 min-w-[40px]">
                  <div className={`h-full rounded ${up ? "bg-up" : "bg-down"}`} style={{ width: `${w}%` }} />
                </div>
                <span className={`w-16 text-right font-mono tabular-nums shrink-0 ${up ? "text-up" : "text-down"}`}>{up ? "+" : ""}{r.contribution_pp.toFixed(2)}</span>
                <span className="w-20 text-right font-mono tabular-nums text-muted-foreground shrink-0 hidden sm:block">{yuanFull(r.total_pnl)}</span>
              </button>
              {expanded === r.code && (
                <div className="px-3 pb-3 pt-1 bg-muted/20">
                  {p ? (p.error ? <p className="text-[11px] text-muted-foreground">{p.error}</p> : <PositionPerfDetail p={p} />)
                     : <div className="text-[11px] text-muted-foreground py-2">加载中…</div>}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </Panel>
  );
}

function PositionPerfDetail({ p }: { p: PositionPerf }) {
  const cell = (label: string, val: string, tone?: "up" | "down") => (
    <div>
      <div className="text-[9px] text-muted-foreground uppercase tracking-wide">{label}</div>
      <div className={`text-xs font-mono tabular-nums ${tone === "up" ? "text-up" : tone === "down" ? "text-down" : ""}`}>{val}</div>
    </div>
  );
  const sr = p.stock_return_pct;
  return (
    <div className="space-y-2">
      <div className="text-[10px] text-muted-foreground font-mono">
        {p.buy_date} → {p.closed ? `${p.end_date}(已平仓)` : "至今"}
      </div>
      <div className="grid grid-cols-4 gap-2">
        {cell("持有天数", `${p.hold_days}天`)}
        {cell("本票收益", `${sr >= 0 ? "+" : ""}${sr}%`, sr >= 0 ? "up" : "down")}
        {cell("区间最高", `+${p.peak_pct}%`, "up")}
        {cell("从峰值回撤", `${p.drawdown_from_peak_pct}%`, p.drawdown_from_peak_pct < 0 ? "down" : undefined)}
        {p.excess_vs_csi300_pp != null && cell("超沪深300", `${p.excess_vs_csi300_pp >= 0 ? "+" : ""}${p.excess_vs_csi300_pp}pp`, p.excess_vs_csi300_pp >= 0 ? "up" : "down")}
        {p.excess_vs_pool_pp != null && cell("超自选池", `${p.excess_vs_pool_pp >= 0 ? "+" : ""}${p.excess_vs_pool_pp}pp`, p.excess_vs_pool_pp >= 0 ? "up" : "down")}
        {p.csi300_return_pct != null && cell("同期沪深300", `${p.csi300_return_pct >= 0 ? "+" : ""}${p.csi300_return_pct}%`)}
        {p.pool_return_pct != null && cell("同期自选池", `${p.pool_return_pct >= 0 ? "+" : ""}${p.pool_return_pct}%`)}
      </div>
      {p.curve.length > 1 && (
        <BetaDualChart title={`${p.name} vs 沪深300(从买入日算)`} strategyName={p.name} benchmarkName="沪深300"
          strategy={p.curve.map((c) => ({ date: c.date, value: c.v / 100 }))}
          benchmark={p.csi300_curve.map((c) => ({ date: c.date, value: c.v / 100 }))} />
      )}
    </div>
  );
}
