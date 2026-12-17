"use client";

import { useCallback, useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";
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

/** 个股 V5 评分:总分 + 全市场位置 + 十项分别加分还是扣分(按权重从大到小) */
export function V5ScorePanel({ stockId }: { stockId: number }) {
  const [data, setData] = useState<V5Data | null>(null);
  const [state, setState] = useState<"loading" | "ok" | "error">("loading");
  const [beats, setBeats] = useState<number | null>(null);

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
      .then((r) => setBeats(r?.ranks?.[String(stockId)]?.percentile ?? null))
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
    <Panel title="V5 评分" source={data.calc_date}>
      <div className="flex items-baseline gap-3">
        <span className="num text-[32px] font-semibold leading-none">{score?.toFixed(1) ?? "—"}</span>
        <span className="text-sm text-muted-foreground">{beats != null ? `满分 100，比 ${beats.toFixed(0)}% 的股票高` : "满分 100"}</span>
      </div>
      {veto !== "ok" && (
        <p className="mt-2 text-sm text-amber-700 dark:text-amber-500">{VETO[veto] ?? "减仓"}{reasons.length > 0 && `：${reasons.join("；")}`}</p>
      )}

      <ul className="mt-3">
        {dims.map((k) => {
          const t = tiers[k];
          return (
            <li key={k} className="flex items-center gap-2 py-[3px] text-[13px]">
              <span className="w-16 shrink-0">{labels[k] ?? k}</span>
              <span className="w-9 shrink-0 text-right text-xs text-muted-foreground">{weights[k] != null ? `${Math.round(weights[k] * 100)}%` : ""}</span>
              <span className="relative h-2.5 flex-1">
                <i className="absolute inset-y-[-3px] left-1/2 w-px bg-border" />
                {t != null && t !== 0 && (
                  <i className={`absolute inset-y-0 ${t > 0 ? "left-1/2 rounded-r-full bg-up" : "right-1/2 rounded-l-full bg-down"}`} style={{ width: `${Math.min(Math.abs(t), 2) * 25}%` }} />
                )}
              </span>
              <span className={`num w-8 shrink-0 text-right ${t == null || t === 0 ? "text-muted-foreground" : t > 0 ? "text-up" : "text-down"}`}>
                {t == null ? "缺" : t > 0 ? `+${t}` : t}
              </span>
            </li>
          );
        })}
      </ul>
      <p className="mt-1 text-xs text-muted-foreground">
        每项从 -2 到 +2，百分数是它在总分里的权重。{regime && <>现在大盘是“{regime}”{maxPos != null && `，建议总仓位不超过 ${Math.round(maxPos * 100)}%`}。</>}
      </p>
      <ValuationPercentileBar stockId={stockId} />
    </Panel>
  );
}
