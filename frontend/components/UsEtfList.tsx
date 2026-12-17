"use client";
import { useEffect, useState } from "react";
import { Chg, QuoteTable, big } from "@/components/QuoteTable";

type Row = {
  ticker: string; name?: string | null; category?: string | null; fund_family?: string | null;
  aum?: number | null; expense_ratio?: number | null; close?: number | null; chg?: number | null;
};
type Sort = "aum" | "pct_chg" | "expense" | "close";

export function UsEtfList() {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [asOf, setAsOf] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<Sort>("aum");

  useEffect(() => {
    let on = true;
    const t = setTimeout(() => {
      const p = new URLSearchParams({ sort, limit: "300" });
      if (q.trim()) p.set("q", q.trim());
      fetch(`/api/us-etf/list?${p}`).then((r) => r.json()).then((d) => { if (on) { setRows(d.etfs ?? []); setAsOf(d.as_of ?? null); } }).catch(() => { if (on) setRows([]); });
    }, 250);
    return () => { on = false; clearTimeout(t); };
  }, [q, sort]);

  return (
    <QuoteTable<Row, Sort> title={rows ? `${rows.length} 只交易活跃的美股 ETF` : "美股 ETF"} sub={asOf ? `收盘数据到 ${asOf}，点表头排序` : undefined}
      rows={rows} rowKey={(r) => r.ticker} href={(r) => `/us-etf/${r.ticker}`} name={(r) => r.name || r.ticker} code={(r) => r.ticker}
      sort={sort} onSort={setSort} q={q} onQ={setQ} hint="查代码、名称或类别" empty="还没有美股 ETF 数据。"
      cols={[
        { label: "类别", left: true, cell: (r) => r.category || "—", className: "text-muted-foreground", wide: true },
        { label: "规模，美元", sort: "aum", cell: (r) => big(r.aum) },
        { label: "一年费率", sort: "expense", cell: (r) => (r.expense_ratio != null ? `${r.expense_ratio}%` : "—"), className: "text-muted-foreground", wide: true },
        { label: "最新价", sort: "close", cell: (r) => r.close?.toFixed(2) ?? "—" },
        { label: "涨跌幅", sort: "pct_chg", cell: (r) => <Chg v={r.chg} greenUp /> },
      ]} />
  );
}
