"use client";

import { useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";
import { signed, tone } from "@/components/backtest/fmt";

type Q = {
  period_end_date: string; report_type: string; revenue: number | null; net_profit_parent: number | null;
  revenue_yoy: number | null; revenue_yoy_reliable: boolean; profit_yoy: number | null; profit_yoy_reliable: boolean;
};
const yi = (v: number | null) => (v == null ? "—" : `${(v / 1e8).toLocaleString("zh-CN", { maximumFractionDigits: Math.abs(v) < 1e9 ? 2 : 0 })} 亿`);
const name = (q: Q) => `${q.period_end_date.slice(2, 4)}Q${q.report_type.slice(1)}`;

function headline(qs: Q[]) {
  const last = qs[qs.length - 1];
  const g = last.profit_yoy_reliable ? last.profit_yoy : null;
  if (g == null) return last.net_profit_parent != null && last.net_profit_parent < 0 ? `${name(last)} 亏损 ${yi(-last.net_profit_parent)}` : "每季营收和利润";
  const up = g >= 0;
  let n = 0;
  for (let i = qs.length - 1; i >= 0 && qs[i].profit_yoy_reliable && qs[i].profit_yoy != null && qs[i].profit_yoy! >= 0 === up; i--) n++;
  const word = up ? "增长" : "下降";
  return n >= 3 ? `利润连续 ${n} 个季度${word}，最近一季${word} ${Math.abs(g).toFixed(0)}%` : `${name(last)} 净利润${word} ${Math.abs(g).toFixed(0)}%`;
}

/** 单季营收(浅)叠净利润(深),柱顶写净利润同比;亏损的季度往下画 */
export function QuarterBars({ stockId, className = "" }: { stockId: number; className?: string }) {
  const [qs, setQs] = useState<Q[] | null>(null);
  useEffect(() => {
    if (!stockId) return;
    fetch(`/api/stocks/${stockId}/quarterly`).then((r) => r.json()).then((d) => setQs(d.quarters ?? [])).catch(() => setQs([]));
  }, [stockId]);
  if (!qs) return <Panel className={className} title="每季营收和利润"><div className="h-[250px]" /></Panel>;
  if (!qs.length) return <Panel className={className} title="每季营收和利润"><p className="text-sm text-muted-foreground">还没有这只股票的季报。</p></Panel>;

  const hi = Math.max(1, ...qs.map((q) => Math.max(q.revenue ?? 0, q.net_profit_parent ?? 0)));
  const lo = Math.min(0, ...qs.map((q) => q.net_profit_parent ?? 0));
  const H = (v: number) => (Math.abs(v) / (hi - lo)) * 100;
  const zero = H(lo);
  return (
    <Panel className={className} title={headline(qs)} sub={
      <span className="flex flex-wrap items-center gap-x-3">
        <span><i className="mr-1 inline-block h-2.5 w-2.5 rounded-[3px] bg-primary/30" />单季营收</span>
        <span><i className="mr-1 inline-block h-2.5 w-2.5 rounded-[3px] bg-primary" />其中净利润</span>
        <span>柱子上面的数是净利润和去年同季比</span>
      </span>
    }>
      <div className="flex gap-[6px] sm:gap-4">
        {qs.map((q, i) => {
          const last = i === qs.length - 1;
          const np = q.net_profit_parent ?? 0, rev = Math.max(q.revenue ?? 0, 0);
          const g = q.profit_yoy_reliable ? q.profit_yoy : null;
          return (
            <div key={q.period_end_date} className="group min-w-0 flex-1 text-center"
              title={`${name(q)}：营收 ${yi(q.revenue)}（同比 ${q.revenue_yoy_reliable ? signed(q.revenue_yoy) : "—"}），净利润 ${yi(q.net_profit_parent)}（同比 ${signed(g)}）`}>
              <div className="relative mt-5 h-[200px]">
                <i className="absolute inset-x-0 rounded-t-[4px] bg-primary/30 transition-colors group-hover:bg-primary/40" style={{ bottom: `${zero}%`, height: `${H(rev)}%` }} />
                {np !== 0 && <i className={`absolute inset-x-0 ${np > 0 ? "rounded-t-[4px] bg-primary" : "rounded-b-[4px] bg-down"}`} style={np > 0 ? { bottom: `${zero}%`, height: `max(2px, ${H(np)}%)` } : { top: `${100 - zero}%`, height: `max(2px, ${H(np)}%)` }} />}
                <i className="absolute inset-x-[-3px] border-t border-border sm:inset-x-[-8px]" style={{ bottom: `${zero}%` }} />
                <span className={`num absolute inset-x-[-8px] text-[11px] font-semibold sm:text-xs ${g == null ? "text-muted-foreground" : tone(g)}`} style={{ bottom: `calc(${zero + H(Math.max(rev, np, 0))}% + 3px)` }}>{g == null ? "—" : signed(g, 0)}</span>
              </div>
              <div className={`mt-1.5 text-xs ${last ? "font-semibold" : "text-muted-foreground"}`}>{name(q)}</div>
            </div>
          );
        })}
      </div>
    </Panel>
  );
}
