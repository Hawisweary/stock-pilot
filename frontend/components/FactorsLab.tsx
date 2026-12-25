"use client";

// 研究 › 因子 和 研究 › 模型与策略 的外壳:分页 + 取因子清单。内容在 components/factors/
import { useCallback, useEffect, useState, Suspense } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { SegTabs } from "@/components/PageShell";
import { BetaShell } from "@/components/BetaShell";
import { FactorLibrary } from "@/components/factors/FactorLibrary";
import { DimensionIc } from "@/components/factors/DimensionIc";
import { FactorAdmission } from "@/components/factors/FactorAdmission";
import { FactorCorrelation } from "@/components/factors/FactorCorrelation";
import { FactorCrowding } from "@/components/factors/FactorCrowding";
import { FactorMaker } from "@/components/factors/FactorMaker";
import { ModelsTabs } from "@/components/factors/ModelsTabs";
import { btn, rememberFactors, type Factor, type Health } from "@/components/factors/common";
import { api } from "@/lib/api";
import { useToast } from "@/lib/useToast";

const TABS = [
  { id: "library", label: "因子库" },
  { id: "ic", label: "V5 各维度" },
  { id: "correlation", label: "哪些值得留" },
  { id: "crowding", label: "拥不拥挤" },
  { id: "make", label: "做新因子" },
] as const;
type Tab = (typeof TABS)[number]["id"];
/** 旧链接:衰减并进因子库;写公式 / 合成 / 自动找并进“做新因子” */
const OLD: Record<string, Tab> = { decay: "library", custom: "make", merge: "make", gp: "make" };

function Factors() {
  const toast = useToast();
  const router = useRouter();
  const raw = useSearchParams().get("tab") ?? "library";
  const tab: Tab = OLD[raw] ?? TABS.find((t) => t.id === raw)?.id ?? "library";
  const [factors, setFactors] = useState<Factor[]>([]);
  const [health, setHealth] = useState<Health>({});
  const [err, setErr] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    setErr(false);
    api.factorsList().then((d) => { const fs = (d.factors || []) as unknown as Factor[]; rememberFactors(fs); setFactors(fs); }).catch(() => setErr(true));
    api.factorsHealth().then((d) => setHealth(d.factors || {})).catch(() => {});
  }, []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { if (raw === "ml") router.replace("/qlib"); }, [raw, router]);

  const compute = async (mode: "incremental" | "full") => {
    setBusy(true);
    try {
      const d = await api.factorsCompute(mode);
      toast.success(mode === "full" ? `全部重算完了，${d.factors_computed} 条` : `补了 ${d.cells_written ?? 0} 条，${d.stocks_touched ?? 0} 只股票`);
      load();
    } catch (e) { toast.error(e instanceof Error ? e.message : "没算成功"); }
    setBusy(false);
  };

  return (
    <BetaShell>
      <SegTabs tabs={[...TABS]} value={tab} onChange={(t) => router.push(`/factors?tab=${t}`)} />
      {tab === "library" && (err
        ? <p className="text-sm text-muted-foreground">因子清单取不到，后端可能在重启。<button type="button" onClick={load} className="ml-1 text-primary hover:underline">再试一次</button></p>
        : !factors.length ? <div className="h-96 animate-pulse rounded-xl bg-[var(--hair)]" />
        : (
          <>
            <FactorLibrary factors={factors} health={health} reload={load} />
            <div className="mt-6 flex flex-wrap items-center gap-2 border-t border-border pt-4 text-sm text-muted-foreground">
              <span className="mr-2">因子值每晚自动更新，着急可以手动来</span>
              <button type="button" onClick={() => compute("incremental")} disabled={busy} className={btn}>{busy ? "在算" : "只补新的"}</button>
              <button type="button" onClick={() => compute("full")} disabled={busy} className={btn}>全部重算</button>
            </div>
          </>
        ))}
      {tab === "ic" && <DimensionIc />}
      {tab === "correlation" && <><FactorAdmission /><FactorCorrelation factors={factors} /></>}
      {tab === "crowding" && <FactorCrowding />}
      {tab === "make" && <FactorMaker key={raw} start={raw === "merge" ? "merge" : raw === "gp" ? "search" : "formula"} reload={load} />}
    </BetaShell>
  );
}

export function FactorsLab({ mode = "factors" }: { mode?: "factors" | "ml" }) {
  if (mode === "ml") return <BetaShell><ModelsTabs /></BetaShell>;
  return (
    <Suspense fallback={<div className="h-64 animate-pulse rounded-xl bg-[var(--hair)]" />}>
      <Factors />
    </Suspense>
  );
}
