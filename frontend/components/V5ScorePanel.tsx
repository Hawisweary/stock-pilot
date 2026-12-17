"use client";

import { useCallback, useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";
import { cnDate, Dots, PositionHist } from "@/components/Shapes";
import { ValuationPercentileBar } from "@/components/ValuationPercentileBar";

type Tiers = Record<string, number | null>;
interface V5Data {
  score?: number | null;
  composite_v5?: number | null;
  calc_date?: string;
  veto_status?: string;
  veto_reasons?: string[];
  market_regime_label?: string;
  regime_guidance?: { regime_label?: string; max_position?: number };
  tiers?: Tiers;
  labels?: Record<string, string>;
  missing_dims?: string[];
  effective_weights?: Record<string, number>;
  breakdown?: {
    tiers?: Tiers; veto_reasons?: string[]; missing_dims?: string[]; effective_weights?: Record<string, number>;
    market_regime_label?: string; regime_guidance?: { regime_label?: string; max_position?: number };
  };
}

const DIMS = ["quality", "valuation", "fundamental", "capital", "industry", "market_env", "technical", "policy", "news", "mood"];
const VETO: Record<string, string> = { exclude: "回避", discount: "打折", reduce: "减仓" };

const BINS = 34;
/** 个股 V5 评分:总分 → 在全市场分布里的位置 → 十项各在哪一档(按权重从大到小)。不装框,放在走势图右边 */
export function V5ScorePanel({ stockId }: { stockId: number }) {
  const [data, setData] = useState<V5Data | null>(null);
  const [state, setState] = useState<"loading" | "ok" | "error">("loading");
  const [pool, setPool] = useState<{ beats: number; at: number; counts: number[] } | null>(null);

  const load = useCallback(() => {
    if (!stockId) return;
    setState("loading");
    fetch(`/api/v5/scores/${stockId}`, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((r) => { setData(r.v5 ?? null); setState(r.v5 ? "ok" : "error"); })
      .catch(() => { setData(null); setState("error"); });
  }, [stockId]);

  useEffect(() => {
    load();
    fetch("/api/scores/percentile-ranks", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((r: { ranks?: Record<string, { raw: number; percentile: number }> } | null) => {
        const me = r?.ranks?.[String(stockId)];
        if (!r?.ranks || !me) return setPool(null);
        const bin = (v: number) => Math.max(0, Math.min(BINS - 1, Math.floor((v / 100) * BINS)));
        const counts = Array.from({ length: BINS }, () => 0);
        // 正好 0 分的是被剔除的股票,数量多会把其他柱子压平,不画
        for (const x of Object.values(r.ranks)) if (x.raw > 0) counts[bin(x.raw)] += 1;
        setPool({ beats: me.percentile, at: bin(me.raw), counts });
      })
      .catch(() => {});
  }, [load, stockId]);

  if (state !== "ok" || !data) {
    return (
      <Panel title="V5 评分">
        <p className="text-sm text-muted-foreground">
          {state === "loading" ? "加载中…" : <>还没有这只股票的评分。<button type="button" onClick={load} className="text-primary hover:underline">再试一次</button></>}
        </p>
      </Panel>
    );
  }

  const b = data.breakdown ?? {};
  const tiers = b.tiers ?? data.tiers ?? {};
  const labels = data.labels ?? {};
  const weights = b.effective_weights ?? data.effective_weights ?? {};
  const score = data.score ?? data.composite_v5;
  const reasons = data.veto_reasons ?? b.veto_reasons ?? [];
  const veto = data.veto_status ?? "ok";
  const regime = data.market_regime_label ?? b.market_regime_label ?? data.regime_guidance?.regime_label;
  const maxPos = (data.regime_guidance ?? b.regime_guidance)?.max_position;
  const dims = [...DIMS].sort((x, y) => (weights[y] ?? 0) - (weights[x] ?? 0));

  return (
    <section aria-label="V5 评分" className="mb-7 min-w-0">
      <div className="flex items-center gap-3.5">
        <b className="num text-[46px] font-semibold leading-none tracking-[-0.03em]">{score?.toFixed(1) ?? "—"}</b>
        <div className="text-[13px] leading-snug text-muted-foreground">
          <h2 className="font-medium text-foreground">V5 评分</h2>
          {pool ? `比 ${pool.beats.toFixed(0)}% 的股票高` : "满分 100"}
        </div>
      </div>
      {veto !== "ok" && (
        <p className="mt-2 text-sm text-amber-700 dark:text-amber-500">{VETO[veto] ?? "减仓"}{reasons.length > 0 && `：${reasons.join("；")}`}</p>
      )}
      {pool && <div className="mt-3"><PositionHist counts={pool.counts} at={pool.at} from="0 分" to="100 分" label={`全部股票的分数分布，它高过 ${pool.beats.toFixed(0)}%`} /></div>}

      <div className="mt-3 grid grid-cols-[4.8em_3.4em_1fr] text-xs text-muted-foreground">
        <span /><span>权重</span><span className="flex justify-between"><span>差</span><span>好</span></span>
      </div>
      <ul>
        {dims.map((k) => (
          <li key={k} className="grid h-[25px] grid-cols-[4.8em_3.4em_1fr] items-center text-[13px]">
            <span>{labels[k] ?? k}</span>
            <span className="num text-xs text-muted-foreground">{weights[k] != null ? `${Math.round(weights[k] * 100)}%` : ""}</span>
            <Dots value={tiers[k]} />
          </li>
        ))}
      </ul>
      <p className="mt-2 text-xs text-muted-foreground">
        {data.calc_date && <>{cnDate(data.calc_date)}的评分。</>}{regime && <>大盘现在是“{regime}”{maxPos != null && `，建议总仓位不超过 ${Math.round(maxPos * 100)}%`}。</>}
      </p>
      <ValuationPercentileBar stockId={stockId} />
    </section>
  );
}
