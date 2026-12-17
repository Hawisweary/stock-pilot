"use client";

import { useEffect, useState, useRef } from "react";
import {
  api,
  clearCache,
  DataStatus,
  FetchLogStep,
  FetchStepStatusEntry,
  pollFetchUntilDone,
} from "@/lib/api";
import { useToast } from "@/lib/useToast";
import { MarketOpsButtons } from "@/components/MarketOpsButtons";
import Link from "next/link";
import { KpiStrip, Panel, Split, Switch } from "@/components/PageShell";
import { HBars } from "@/components/MiniCharts";
import { cnDate } from "@/components/Shapes";

const LOG_STEPS: { key: string; label: string }[] = [
  { key: "quotes", label: "行情" },
  { key: "financials", label: "财报" },
  { key: "financials_quarterly", label: "季报" },
  { key: "indicators", label: "指标" },
  { key: "valuation", label: "估值" },
];

/** 一只股票最近一次抓取:哪几步没成、为什么。都成了返回空 */
function stepIssues(logs?: Record<string, FetchLogStep>, st?: Record<string, FetchStepStatusEntry>): string[] {
  return LOG_STEPS.flatMap(({ key, label }) => {
    const s = st?.[key];
    if (s?.status === "skipped") return s.message === "circuit_breaker" ? [`${label}连着失败，先停了`] : [];
    if (s?.status === "error") return [`${label}没成${s.message ? `，${s.message}` : ""}`];
    const l = logs?.[key];
    return l?.status === "error" ? [`${label}没成${l.error_message ? `，${l.error_message}` : ""}`] : [];
  });
}

export function DataManage() {
  const toast = useToast();
  const [statusMap, setStatusMap] = useState<Record<number, DataStatus>>({});
  const [stocks, setStocks] = useState<DataStatus[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshMsg, setRefreshMsg] = useState("");
  const [fetchAllLoading, setFetchAllLoading] = useState(false);
  const [fetchingIds, setFetchingIds] = useState<Set<number>>(new Set());
  const [logSummary, setLogSummary] = useState<Record<number, Record<string, FetchLogStep>>>({});
  const [stepStatusMap, setStepStatusMap] = useState<
    Record<number, Record<string, FetchStepStatusEntry>>
  >({});
  const [word, setWord] = useState("");
  const [view, setView] = useState<"behind" | "broken">("behind");
  const [all, setAll] = useState(false);
  const pollAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    loadData();
    return () => pollAbortRef.current?.abort();
  }, []);

  const loadData = async () => {
    setLoading(true);
    try {
      const [data, logsRes, stepRes] = await Promise.all([
        api.dataStatus(),
        api.fetchLogsSummary().catch(() => ({ summary: {} })),
        api.fetchStepStatus().catch(() => ({ summary: {} })),
      ]);
      setStocks(data);
      setLogSummary(logsRes.summary || {});
      setStepStatusMap(stepRes.summary || {});
      const map: Record<number, DataStatus> = {};
      for (const s of data) {
        map[s.stock_id] = s;
      }
      setStatusMap(map);
    } catch (e) {
      console.error(e);
      toast.error("加载数据状态失败");
    }
    setLoading(false);
  };

  const fetchStock = async (s: DataStatus) => {
    if (fetchingIds.has(s.stock_id)) return;
    setFetchingIds((prev) => new Set(prev).add(s.stock_id));
    setRefreshMsg(`正在抓取 ${s.code}…`);
    try {
      const result = await api.fetchStock(s.stock_id, {
        onProgress: () => setRefreshMsg(`正在抓取 ${s.code}…`),
      });
      const msg = `${s.code}：行情 ${result.quotes_count} 条，财报 ${result.financials_count} 条`;
      if (result.status === "partial") {
        const detail = (result.errors || []).map((e) => e.step).join(", ");
        toast.info(`部分成功 — ${msg}${detail ? `（失败: ${detail}）` : ""}`);
      } else {
        toast.success(`更新成功 — ${msg}`);
      }
      await loadData();
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : String(e);
      toast.error(`抓取失败: ${msg}`);
      setRefreshMsg(`抓取异常: ${msg}`);
    } finally {
      setFetchingIds((prev) => {
        const next = new Set(prev);
        next.delete(s.stock_id);
        return next;
      });
      setTimeout(() => setRefreshMsg(""), 3000);
    }
  };

  const handleFetchAll = async (mode: "incremental" | "full") => {
    pollAbortRef.current?.abort();
    const ac = new AbortController();
    pollAbortRef.current = ac;

    const label = mode === "full" ? "全部重抓" : "抓最新数据";
    setFetchAllLoading(true);
    setRefreshMsg(`${label}开始了…`);
    try {
      const result = await api.fetchAll(mode);
      if (result.warning) {
        toast.info(result.warning);
      }
      if (result.status === "already_running") {
        setRefreshMsg(`抓取进行中 ${result.progress || ""}`);
      } else if (result.count === 0) {
        toast.error(result.message || "没有可抓取的股票");
        return;
      }

      const finalStatus = await pollFetchUntilDone(
        (p) => setRefreshMsg(`${label} ${p}`),
        2000,
        ac.signal,
      );
      const progressStr = finalStatus?.progress || "";
      const m = progressStr.match(/(\d+)\/(\d+)/);
      const parsedDone = m ? parseInt(m[1], 10) : 0;
      const total =
        finalStatus?.total ?? (m ? parseInt(m[2], 10) : 0);
      const processed = finalStatus?.processed ?? parsedDone;
      const success = finalStatus?.success ?? parsedDone;
      const batchError = finalStatus?.error?.trim();

      if (batchError === "poll_timeout_background_running") {
        const prog = finalStatus.progress || `${processed}/${total}`;
        toast.info(
          `抓取仍在后台进行（${prog}），页面轮询已结束。请稍后刷新本页查看进度，勿重复点击。`,
        );
        setRefreshMsg(`后台抓取中 ${prog}`);
      } else if (batchError) {
        toast.error(batchError);
        setRefreshMsg(batchError);
      } else if (total > 0 && processed < total) {
        toast.error(`批量抓取未完成：仅处理 ${processed}/${total}`);
        setRefreshMsg(`仅处理 ${processed}/${total}，${total - processed} 只未跑完`);
      } else if (total > 0 && success < total) {
        toast.info(
          `${mode === "full" ? "全部重抓" : "抓最新数据"}抓取结束：${success}/${total} 完全成功，${total - success} 只有步骤失败或部分成功。请点“重算 V5 评分”更新评分。`,
        );
        setRefreshMsg("");
      } else {
        toast.success(
          mode === "incremental"
            ? `抓最新数据完成（${success}/${total}），请点“重算 V5 评分”更新评分`
            : `全部重抓完成（${success}/${total}），请点“重算 V5 评分”更新评分`,
        );
        setRefreshMsg("");
      }
      await loadData();
    } catch (e: unknown) {
      if (e instanceof DOMException && e.name === "AbortError") return;
      const msg = e instanceof Error ? e.message : String(e);
      toast.error(`批量抓取失败: ${msg}`);
      setRefreshMsg(`批量抓取失败: ${msg}`);
    } finally {
      setFetchAllLoading(false);
      pollAbortRef.current = null;
      setTimeout(() => setRefreshMsg(""), 3000);
    }
  };

  const handleRecalculate = async () => {
    setRefreshMsg("V5 评分计算中…");
    try {
      const data = await api.computeV5Scores();
      const n = (data as { computed?: number }).computed ?? (data as { updated?: number }).updated;
      toast.success(`V5 重算完成${n != null ? `：${n} 只` : ""}`);
      await loadData();
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : String(e);
      toast.error(`V5 重算失败: ${msg}`);
    } finally {
      setRefreshMsg("");
    }
  };

  const dateOf = (s: DataStatus) => (statusMap[s.stock_id] || s).last_quote_date || "";
  const cnt = new Map<string, number>();
  stocks.forEach((s) => cnt.set(dateOf(s), (cnt.get(dateOf(s)) ?? 0) + 1));
  const latest = [...cnt.keys()].filter(Boolean).sort().pop() ?? "";
  const atLatest = cnt.get(latest) ?? 0;
  const dateRows = [...cnt].sort((a, b) => b[0].localeCompare(a[0])).slice(0, 8)
    .map(([d, n]) => ({ key: d || "none", label: d ? cnDate(d) : "还没有行情", value: n, color: d === latest ? undefined : "#f59e0b" }));
  const issues = new Map(stocks.map((s) => [s.stock_id, stepIssues(logSummary[s.stock_id], stepStatusMap[s.stock_id])]));
  const broken = stocks.filter((s) => issues.get(s.stock_id)!.length);
  const behind = stocks.filter((s) => dateOf(s) !== latest);
  const w = word.trim().toLowerCase();
  const table = (w ? stocks : view === "behind" ? behind : broken).filter((s) => !w || s.code.includes(w) || s.name.toLowerCase().includes(w));

  const jobs = [
    { id: "inc", label: "抓最新的数据", note: "平时用这个，只补缺的几天", act: "开始", run: () => handleFetchAll("incremental") },
    { id: "full", label: "全部重新抓", note: "财报季或者数据坏了才用，要跑很久", act: "开始", run: () => handleFetchAll("full") },
    { id: "v5", label: "重算 V5 评分", note: "抓完数据再点，分数才会变", act: "重算", run: handleRecalculate },
  ];

  if (loading) return <p className="text-sm text-muted-foreground">加载中…</p>;
  return (
    <div>
      <KpiStrip
        items={[
          { label: "跟踪的股票", value: stocks.length.toLocaleString("zh-CN") },
          { label: "最新行情", value: latest || "—" },
          { label: "已经到最新一天", value: stocks.length ? `${((atLatest / stocks.length) * 100).toFixed(1)}%` : "—", sub: `还差 ${behind.length.toLocaleString("zh-CN")} 只，可能是停牌` },
          { label: "上次没抓成", value: broken.length ? <span className="text-amber-600 dark:text-amber-400">{broken.length.toLocaleString("zh-CN")}</span> : "0", sub: "有一步出错或先停了" },
        ]}
      />
      <Split side={
        <>
          <Panel title="手动更新" sub={refreshMsg ? <span className="text-primary">{refreshMsg}</span> : "平时每天自动跑"}>
            <ul>{jobs.map((j) => (
              <li key={j.id} className="flex items-center gap-4 border-b border-border py-2.5 text-sm">
                <span className="min-w-0 flex-1"><span className="block">{j.label}</span><span className="block text-xs text-muted-foreground">{j.note}</span></span>
                <button type="button" disabled={fetchAllLoading} onClick={j.run} className="whitespace-nowrap rounded-full border border-border px-3 py-1 hover:border-primary hover:text-primary disabled:opacity-50">{j.act}</button>
              </li>
            ))}</ul>
            <MarketOpsButtons ops={["macro", "v5", "fusion", "ths", "review"]} onMacroSynced={() => setRefreshMsg("宏观数据更新好了")} onV5Synced={() => setRefreshMsg("评分要用的数据更新好了")} />
          </Panel>
        </>
      }>
        <Panel title={behind.length ? `${behind.length.toLocaleString("zh-CN")} 只股票的行情没到最新一天` : "所有股票的行情都到最新一天了"} sub="最近 8 个日期各停着多少只，蓝色是最新一天">
          <HBars rows={dateRows} fmt={(v) => `${v.toLocaleString("zh-CN")} 只`} />
        </Panel>
        <Panel title={w ? `查到 ${table.length.toLocaleString("zh-CN")} 只` : view === "behind" ? "行情落后的股票" : "上次没抓成的股票"}
          actions={
            <span className="ml-auto flex flex-wrap items-center gap-2">
              <input value={word} onChange={(e) => setWord(e.target.value)} placeholder="查一只股票" aria-label="查一只股票" className="w-40 rounded-full border border-border bg-[var(--glass)] px-3.5 py-1 text-sm" />
              <Switch label="看哪些股票" value={view} onChange={setView} options={[{ id: "behind", label: "落后的" }, { id: "broken", label: "没抓成的" }]} />
            </span>
          }>
          <ul className="text-sm">
            {table.slice(0, all ? undefined : 30).map((s) => {
              const busy = fetchingIds.has(s.stock_id), bad = issues.get(s.stock_id)!;
              return (
                <li key={s.stock_id} className="flex items-center gap-4 border-b border-[var(--hair)] py-1.5">
                  <span className="w-[10.5em] shrink-0"><Link href={`/stocks/${s.code}`} className="hover:text-primary hover:underline">{s.name}</Link> <span className="num text-xs text-muted-foreground">{s.code}</span></span>
                  <span className="min-w-0 flex-1 truncate text-[13px] text-muted-foreground" title={bad.join("；")}>{dateOf(s) ? `到 ${dateOf(s)}` : "还没有行情"}{bad.length ? <span className="text-amber-700 dark:text-amber-500">；{bad.join("；")}</span> : ""}</span>
                  <button type="button" onClick={() => fetchStock(s)} disabled={busy || fetchAllLoading} className="whitespace-nowrap text-primary hover:underline disabled:opacity-50">{busy ? "在抓" : "抓这只"}</button>
                </li>
              );
            })}
          </ul>
          {!table.length && <p className="text-sm text-muted-foreground">{w ? "没有这只股票。" : "没有。"}</p>}
          {!all && table.length > 30 && <button type="button" onClick={() => setAll(true)} className="mt-2 text-sm text-primary hover:underline">看全部 {table.length.toLocaleString("zh-CN")} 只</button>}
        </Panel>
      </Split>
    </div>
  );
}
