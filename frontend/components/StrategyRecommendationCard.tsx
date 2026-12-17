"use client";

// 哪种行情里哪种策略表现好:策略 × 市场状态的色块表,现在这种行情的那一列标出来
import { useEffect, useState } from "react";
import Link from "next/link";
import { Panel } from "@/components/PageShell";
import { cnDate } from "@/components/Shapes";
import { signed, tone } from "@/components/backtest/fmt";
import { api } from "@/lib/api";
import { FALLBACK_STRATEGIES } from "@/lib/strategies";

type Cell = { sample_days?: number; sharpe?: number | null; total_return_pct?: number | null; ann_return_pct?: number | null; max_drawdown_pct?: number | null; sample_sufficient?: boolean };
type Matrix = { as_of_date?: string; bucket_order?: string[]; bucket_labels?: Record<string, string>; matrix?: Record<string, Record<string, Cell>> };
type Rec = {
  trade_date?: string;
  market?: { regime_bucket?: string; regime_bucket_label?: string; guidance?: { max_position?: number; note?: string } };
  recommendation?: { primary?: { strategy?: string; label?: string; sim_portfolio?: { portfolio_id?: number } | null } };
};
type Hit = { sample_count?: number; hit_rate_pct?: number | null; avg_excess_return_pct?: number | null };
type Switch = { trade_date?: string; prev_bucket_label?: string; new_bucket_label?: string; prev_strategy?: string; new_strategy?: string; bucket_changed?: boolean };
type Monitor = { hit_rate_h5?: Hit; hit_rate_h20?: Hit; recent_switches?: Switch[] };

const name = (id?: string) => (id === "composite" ? "V5 综合" : FALLBACK_STRATEGIES.find((s) => s.id === id)?.label ?? id ?? "—");
/** 夏普 ±2 最深 */
const bg = (v: number) => `color-mix(in oklab, var(${v >= 0 ? "--up" : "--down"}) ${(6 + Math.min(1, Math.abs(v) / 2) * 44).toFixed(0)}%, transparent)`;

export function StrategyRecommendationCard() {
  const [m, setM] = useState<Matrix | null>(null);
  const [rec, setRec] = useState<Rec | null>(null);
  const [mon, setMon] = useState<Monitor | null>(null);
  useEffect(() => {
    api.getStrategyRegimeMatrix(false).then((d) => setM(d as unknown as Matrix)).catch(() => {});
    api.getCurrentRecommendation().then((d) => setRec(d as Rec)).catch(() => {});
    api.getRecommendationMonitoring(365).then((d) => setMon(d as Monitor)).catch(() => {});
  }, []);
  if (!m?.matrix) return null;

  const cur = rec?.market?.regime_bucket;
  const curName = rec?.market?.regime_bucket_label ?? (cur ? m.bucket_labels?.[cur] : undefined);
  const val = (s: string) => (cur ? m.matrix![s]?.[cur] : undefined);
  const rows = Object.keys(m.matrix).sort((a, b) => (val(b)?.sharpe ?? -99) - (val(a)?.sharpe ?? -99));
  const rule = rec?.recommendation?.primary;
  const ruleCell = rule?.strategy ? val(rule.strategy) : undefined;
  const best = val(rows[0]);
  const sameAsBest = rule?.strategy === rows[0];
  const pos = rec?.market?.guidance;
  const hit = mon?.hit_rate_h20?.sample_count ? mon.hit_rate_h20 : undefined;

  return (
    <Panel
      title={cur && best ? `${curName}的行情里，过去${name(rows[0])}表现最好` : "哪种行情里哪种策略表现好"}
      sub={`每格是夏普，即赚到的收益除以波动，红好绿差。历史回测${m.as_of_date ? `，算到 ${m.as_of_date}` : ""}，没扣掉挑选策略的运气成分`}
    >
      <div className="overflow-x-auto">
        <table className="w-full min-w-[560px] table-fixed border-separate border-spacing-[2px] text-sm">
          <thead>
            <tr className="text-xs text-muted-foreground">
              <th className="w-[7em] pb-1 text-left font-normal">策略</th>
              {(m.bucket_order ?? []).map((b) => <th key={b} className={`pb-1 text-center ${b === cur ? "font-semibold text-primary" : "font-normal"}`}>{m.bucket_labels?.[b]}{b === cur && "（现在）"}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map((s) => (
              <tr key={s}>
                <td className="w-[8em] whitespace-nowrap pr-3">{name(s)}</td>
                {(m.bucket_order ?? []).map((b) => {
                  const c = m.matrix![s]?.[b];
                  const ok = c?.sharpe != null && c.sample_sufficient !== false;
                  return (
                    <td key={b} title={c ? `${c.sample_days ?? 0} 天，累计 ${signed(c.total_return_pct)}，最大回撤 ${c.max_drawdown_pct ?? "—"}%` : undefined}
                      className={`num h-9 rounded-md text-center ${b === cur ? "font-semibold shadow-[inset_0_0_0_1.5px_var(--primary)]" : ""}`} style={ok ? { background: bg(c!.sharpe!) } : undefined}>
                      {ok ? c!.sharpe!.toFixed(2) : <span className="text-muted-foreground">天数太少</span>}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rule && (
        <p className="mt-3 max-w-[78ch] text-sm leading-relaxed">
          系统按固定规则选的是<b className="font-semibold">{rule.label ?? name(rule.strategy)}</b>
          {ruleCell && <>，它在同样行情里累计 <span className={`num ${tone(ruleCell.total_return_pct)}`}>{signed(ruleCell.total_return_pct)}</span>{sameAsBest ? "" : `，不是历史上最好的，${name(rows[0])}是 ${signed(best?.total_return_pct)}`}</>}。
          {pos?.max_position != null && `仓位上限 ${Math.round(pos.max_position * 100)}%，${pos.note}。`}
          {hit && `过去一年 ${hit.sample_count} 次选择，之后 20 天跑赢中证 800 的占 ${hit.hit_rate_pct}%，平均${(hit.avg_excess_return_pct ?? 0) >= 0 ? "多赚" : "少赚"} ${Math.abs(hit.avg_excess_return_pct ?? 0).toFixed(1)}%。`}
          {" "}<Link className="whitespace-nowrap text-primary hover:underline" href={rule.sim_portfolio?.portfolio_id ? `/portfolio?id=${rule.sim_portfolio.portfolio_id}` : `/backtest?strategy=${encodeURIComponent(rule.strategy ?? "")}`}>{rule.sim_portfolio?.portfolio_id ? "看它的模拟组合" : "去回测它"}</Link>
        </p>
      )}
      {!!mon?.recent_switches?.length && (
        <details className="mt-3 text-sm">
          <summary className="cursor-pointer text-muted-foreground hover:text-foreground">以前什么时候换过策略</summary>
          <ul className="mt-2 max-w-[640px]">
            {mon.recent_switches.slice(0, 8).map((sw, idx) => (
              <li key={`${sw.trade_date}-${idx}`} className="grid grid-cols-[5.5em_1fr_1fr] gap-3 border-b border-border py-1.5">
                <span className="num text-muted-foreground">{sw.trade_date ? cnDate(sw.trade_date) : ""}</span>
                <span>{sw.prev_bucket_label} → {sw.new_bucket_label}</span>
                <span>{sw.prev_strategy === sw.new_strategy ? `还是${name(sw.new_strategy)}` : `${name(sw.prev_strategy)} → ${name(sw.new_strategy)}`}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </Panel>
  );
}
