"use client";

// V5 各维度的分有没有预测力:行是维度,列是看多少天以后
import { useEffect, useState } from "react";
import Link from "next/link";
import { Panel } from "@/components/PageShell";
import { api } from "@/lib/api";
import { V5_IC_LABELS, V5_IC_TO_STRATEGY } from "@/lib/v5Strategies";
import type { FactorIcRow, IcHeatmap } from "@/types/beta";
import { icBg, num } from "./common";

const DIMS = ["composite_v5", "fundamental", "quality", "valuation", "technical", "capital", "industry", "market_env", "policy", "news", "mood"];

export function DimensionIc() {
  const [ic, setIc] = useState<Record<string, FactorIcRow> | null>(null);
  const [hm, setHm] = useState<IcHeatmap | null>(null);
  const [err, setErr] = useState(false);
  useEffect(() => {
    api.factorIc(60, 20).then((d) => setIc(d.factors ?? {})).catch(() => setErr(true));
    api.factorIcHeatmap(60).then(setHm).catch(() => {});
  }, []);
  if (err) return <p className="text-sm text-muted-foreground">现在取不到，稍后再来看。</p>;
  if (!ic) return <div className="h-72 animate-pulse rounded-xl bg-[var(--hair)]" />;
  const rows = DIMS.filter((d) => ic[d]).sort((a, b) => Math.abs(ic[b].mean_ic) - Math.abs(ic[a].mean_ic));
  if (!rows.length) return <p className="text-sm text-muted-foreground">评分的天数还不够，算不出来。</p>;
  const sig = rows.filter((d) => ic[d].significance?.significant && ic[d].significance?.sample_ok !== false);
  const days = hm?.forward_days ?? [];
  const hasSig = rows.some((d) => ic[d].significance);
  return (
    <Panel
      title={!hasSig ? "各维度的分和之后的涨跌有没有关系" : sig.length ? `${sig.slice(0, 3).map((d) => V5_IC_LABELS[d]).join("、")}的分和之后的涨跌有关` : "近 60 天里，没有哪个维度能确定有用"}
      sub="每格是分数和之后涨跌的相关程度。蓝色：分高的之后涨得多；橙色：分高的反而涨得少。颜色越深越明显">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[620px] border-separate border-spacing-[2px] text-sm">
          <thead><tr className="text-xs text-muted-foreground">
            <th className="w-[7em] pb-1 text-left font-normal">维度</th>
            {days.map((d) => <th key={d} className="pb-1 text-center font-normal">{d} 天后</th>)}
            <th className="pb-1 text-right font-normal">方向为正的天数</th>
            {hasSig && <><th className="pb-1 text-right font-normal">t 值</th><th className="pb-1 text-right font-normal">独立样本</th></>}
            <th />
          </tr></thead>
          <tbody>
            {rows.map((d) => (
              <tr key={d}>
                <td className="whitespace-nowrap">{V5_IC_LABELS[d] ?? d}</td>
                {days.map((h) => {
                  const v = hm?.matrix[d]?.[String(h)];
                  return <td key={h} className="num h-9 rounded-md text-center" style={v == null ? undefined : { background: icBg(v) }}>{num(v)}</td>;
                })}
                <td className="num text-right">{(ic[d].ic_positive_ratio * 100).toFixed(0)}%</td>
                {hasSig && <><td className={`num text-right ${ic[d].significance?.significant ? "font-semibold" : "text-muted-foreground"}`}>{num(ic[d].significance?.nw_t, 1)}</td><td className="num text-right text-muted-foreground">{num(ic[d].significance?.n_eff, 0)}</td></>}
                <td className="whitespace-nowrap pl-5 text-right"><Link href={`/backtest?strategy=${V5_IC_TO_STRATEGY[d] ?? "composite"}`} className="text-primary hover:underline">回测</Link></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-3 max-w-[78ch] text-xs text-muted-foreground">用最近 60 个交易日的评分算。相邻几天的结果大半重叠，真正独立的样本很少，所以 t 值到 2 以上才算数，只看颜色深浅会高估。</p>
    </Panel>
  );
}
