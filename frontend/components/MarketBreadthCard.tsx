"use client";

// 新高新低:同一天创新高和创新低的股票各有多少。大盘涨但新低更多,说明只有少数股票在撑
import { useEffect, useState } from "react";
import { Panel, Switch } from "@/components/PageShell";
import { SimpleLines } from "@/components/SimpleLines";
import { cnDate } from "@/components/Shapes";

type Row = { trade_date: string } & Record<`${"high" | "low"}${20 | 60 | 120}`, number | null>;
const WINS = [{ id: 20, label: "20 天" }, { id: 60, label: "60 天" }, { id: 120, label: "120 天" }] as const;

export function MarketBreadthCard() {
  const [rows, setRows] = useState<Row[]>([]);
  const [win, setWin] = useState<20 | 60 | 120>(60);
  useEffect(() => {
    fetch("/api/market/breadth?days=120").then((r) => (r.ok ? r.json() : null)).then((d) => setRows(d?.high_low ?? [])).catch(() => {});
  }, []);
  if (rows.length < 2) return null;
  const l = rows[rows.length - 1];
  const hi = l[`high${win}`] ?? 0, lo = l[`low${win}`] ?? 0;
  return (
    <Panel
      title={hi >= lo ? `创 ${win} 天新高的有 ${hi} 只，多于创新低的 ${lo} 只` : `创 ${win} 天新低的有 ${lo} 只，多于创新高的 ${hi} 只`}
      sub={`${cnDate(l.trade_date)}，不算停牌的。大盘在涨而新低更多，说明只有少数股票在撑`}
      actions={<span className="ml-auto"><Switch label="多少天的新高新低" value={win} onChange={setWin} options={WINS} /></span>}
    >
      <SimpleLines zero fmt={(v) => v.toLocaleString("zh-CN", { maximumFractionDigits: 0 })} data={rows.map((r) => ({ date: r.trade_date, hi: r[`high${win}`], lo: r[`low${win}`] }))}
        lines={[{ key: "hi", name: "新高", color: "var(--up)" }, { key: "lo", name: "新低", color: "var(--down)" }]} />
    </Panel>
  );
}
