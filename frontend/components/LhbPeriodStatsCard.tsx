"use client";

import { useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";
import { signed, tone } from "@/components/backtest/fmt";

interface PeriodRow {
  period: string;
  last_lhb_date: string;
  lhb_count: number | null;
  lhb_net_amount: number | null;
  inst_net_amount: number | null;
  chg_1m: number | null;
  chg_3m: number | null;
  chg_6m: number | null;
  chg_1y: number | null;
}

const PERIOD_LABEL: Record<string, string> = { "1m": "近 1 月", "3m": "近 3 月", "6m": "近 6 月", "1y": "近 1 年" };
const CHG_KEY: Record<string, keyof PeriodRow> = { "1m": "chg_1m", "3m": "chg_3m", "6m": "chg_6m", "1y": "chg_1y" };

const wan = (v: number | null) => (v == null ? "—" : `${v > 0 ? "+" : ""}${(v / 1e4).toLocaleString("zh-CN", { maximumFractionDigits: 0 })} 万`);

export function LhbPeriodStatsCard({ stockId }: { stockId: number }) {
  const [periods, setPeriods] = useState<PeriodRow[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!stockId) return;
    setLoading(true);
    fetch(`/api/stocks/${stockId}/lhb-period-stats`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => setPeriods(d?.periods ?? []))
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [stockId]);

  if (loading || periods.length === 0) return null;

  return (
    <Panel title="龙虎榜" sub={`最近一次上榜 ${periods[0]?.last_lhb_date ?? "—"}`}>
      <div className="overflow-x-auto"><table className="w-full min-w-[420px] text-[13px]">
        <thead><tr className="border-b border-border text-right text-xs text-muted-foreground [&>th]:py-1.5 [&>th]:font-normal [&>th:first-child]:text-left">
          <th>时间</th><th>上榜次数</th><th>龙虎榜净买入</th><th>机构净买入</th><th>期间涨跌</th>
        </tr></thead>
        <tbody>
          {periods.map((p) => {
            const chg = p[CHG_KEY[p.period]] as number | null;
            return (
              <tr key={p.period} className="border-b border-[var(--hair)] text-right last:border-0 [&>td]:py-1.5 [&>td:first-child]:text-left">
                <td>{PERIOD_LABEL[p.period] ?? p.period}</td>
                <td className="num">{p.lhb_count ?? "—"}</td>
                <td className={`num ${tone(p.lhb_net_amount)}`}>{wan(p.lhb_net_amount)}</td>
                <td className={`num ${tone(p.inst_net_amount)}`}>{wan(p.inst_net_amount)}</td>
                <td className={`num ${tone(chg)}`}>{signed(chg)}</td>
              </tr>
            );
          })}
        </tbody>
      </table></div>
    </Panel>
  );
}
