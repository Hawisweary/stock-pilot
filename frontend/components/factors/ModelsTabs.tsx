"use client";

// 研究 › 模型与策略:模型排序 / 策略体检 / 实验记录 / Alpha158 基线
import { useEffect, useState } from "react";
import { SegTabs } from "@/components/PageShell";
import { useHashTab } from "@/lib/useHashTab";
import { Baseline } from "./Baseline";
import { ExperimentLog, type Log } from "./ExperimentLog";
import { ModelBoard } from "./ModelBoard";
import { StrategyCheck } from "./StrategyCheck";

const TABS = [{ id: "board", label: "模型排序" }, { id: "strategies", label: "策略体检" }, { id: "log", label: "实验记录" }, { id: "baseline", label: "Alpha158 基线" }] as const;
type Tab = (typeof TABS)[number]["id"];

export function ModelsTabs() {
  const [tab, setTab] = useHashTab<Tab>(TABS.map((t) => t.id), "board");
  const [d, setD] = useState<Log | null>(null);
  const [err, setErr] = useState(false);
  const [picked, setPicked] = useState<string | null>(null);
  const need = (tab === "log" || tab === "baseline") && !d;
  useEffect(() => {
    if (need) fetch("/api/research/experiments").then((r) => (r.ok ? r.json() : Promise.reject())).then(setD).catch(() => setErr(true));
  }, [need]);
  return (
    <>
      <SegTabs tabs={[...TABS]} value={tab} onChange={setTab} />
      {tab === "board" ? <ModelBoard />
        : tab === "strategies" ? <StrategyCheck />
        : err && !d ? <p className="text-sm text-muted-foreground">实验记录取不到，后端可能在重启，过一会儿刷新。</p>
        : !d ? <div className="h-72 animate-pulse rounded-xl bg-[var(--hair)]" />
        : tab === "log" ? <ExperimentLog d={d} picked={picked} onPick={setPicked} />
        : <Baseline d={d} onOpen={() => { setPicked(d.baseline.id); setTab("log"); }} />}
    </>
  );
}
