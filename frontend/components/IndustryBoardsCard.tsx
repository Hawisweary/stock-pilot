"use client";

// 行业今天怎么走:31 个申万一级行业的色块图;要看估值和成交切到表格
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Panel, Switch } from "@/components/PageShell";
import { HeatGrid } from "@/components/Shapes";
import { signed, tone } from "@/components/backtest/fmt";
import { fetchBoards, type BoardRow, type BoardsResponse } from "@/lib/market";

type Col = "change_pct" | "turnover_rate" | "pe_ratio" | "pb_ratio" | "market_cap" | "amount";
const yi = (v: number) => (v >= 1e12 ? `${(v / 1e12).toFixed(2)} 万亿` : `${(v / 1e8).toFixed(0)} 亿`);
const COLS: { k: Col; label: string; fmt: (b: BoardRow) => React.ReactNode }[] = [
  { k: "change_pct", label: "涨跌", fmt: (b) => <span className={tone(b.change_pct)}>{signed(b.change_pct, 2)}</span> },
  { k: "turnover_rate", label: "换手率", fmt: (b) => `${b.turnover_rate.toFixed(1)}%` },
  { k: "pe_ratio", label: "市盈率", fmt: (b) => (b.pe_ratio > 0 ? b.pe_ratio.toFixed(1) : "—") },
  { k: "pb_ratio", label: "市净率", fmt: (b) => (b.pb_ratio > 0 ? b.pb_ratio.toFixed(2) : "—") },
  { k: "market_cap", label: "总市值", fmt: (b) => yi(b.market_cap) },
  { k: "amount", label: "成交额", fmt: (b) => yi(b.amount) },
];
const href = (name: string) => `/stocks?ind=${encodeURIComponent(name)}`;

export function IndustryBoardsCard({ refreshKey = 0 }: { refreshKey?: number }) {
  const [data, setData] = useState<BoardsResponse | null>(null);
  const [err, setErr] = useState(false);
  const [view, setView] = useState<"heat" | "table">("heat");
  const [sort, setSort] = useState<{ k: Col; desc: boolean }>({ k: "change_pct", desc: true });

  const load = useCallback((force: boolean) => fetchBoards({ force }).then((d) => { setData(d); setErr(false); }).catch(() => setErr(true)), []);
  useEffect(() => {
    load(refreshKey > 0);
    const t = setInterval(() => load(false), 60_000);
    return () => clearInterval(t);
  }, [load, refreshKey]);

  const rows = [...(data?.all_boards ?? [])].sort((a, b) => (sort.desc ? b[sort.k] - a[sort.k] : a[sort.k] - b[sort.k]));
  if (!rows.length) return <Panel title="行业涨跌">{err || data ? <p className="text-sm text-muted-foreground">今天的行业数据还没出来，过一会儿会自动再试。</p> : <div className="h-64 animate-pulse rounded-xl bg-[var(--hair)]" />}</Panel>;
  const byChg = [...rows].sort((a, b) => b.change_pct - a.change_pct);

  return (
    <Panel
      title={`${data!.up_count} 个行业涨，${data!.down_count} 个跌，${byChg[0].name}涨得最多`}
      sub="申万一级行业。点一个行业，看里面的股票"
      actions={<span className="ml-auto"><Switch label="色块还是表格" value={view} onChange={setView} options={[{ id: "heat", label: "色块" }, { id: "table", label: "表格" }]} /></span>}
    >
      {view === "heat" ? (
        <HeatGrid dense full={4} digits={2} rows={byChg.map((b) => ({ key: b.code, label: b.name, value: b.change_pct, href: href(b.name) }))} />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[620px] text-sm">
            <thead>
              <tr className="border-b border-border text-xs text-muted-foreground">
                <th className="pb-1.5 text-left font-normal">行业</th>
                {COLS.map((c) => (
                  <th key={c.k} className="pb-1.5 text-right font-normal" aria-sort={sort.k === c.k ? (sort.desc ? "descending" : "ascending") : undefined}>
                    <button type="button" onClick={() => setSort((s) => ({ k: c.k, desc: s.k === c.k ? !s.desc : true }))} className={sort.k === c.k ? "font-medium text-foreground" : "hover:text-foreground"}>{c.label}{sort.k === c.k ? (sort.desc ? " ↓" : " ↑") : ""}</button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((b) => (
                <tr key={b.code} className="border-b border-border">
                  <td className="py-1.5"><Link href={href(b.name)} className="hover:text-primary">{b.name}</Link></td>
                  {COLS.map((c) => <td key={c.k} className="num py-1.5 text-right">{c.fmt(b)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
