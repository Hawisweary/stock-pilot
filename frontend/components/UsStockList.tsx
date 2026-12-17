"use client";
import { useEffect, useState } from "react";
import { Chg, QuoteTable, big } from "@/components/QuoteTable";

type Row = { ticker: string; name?: string | null; exchange?: string; close?: number | null; chg?: number | null; volume?: number | null };
type Sort = "dollar_vol" | "pct_chg" | "close" | "volume";

export function UsStockList() {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [asOf, setAsOf] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<Sort>("dollar_vol");

  useEffect(() => {
    let on = true;
    const t = setTimeout(() => {
      const p = new URLSearchParams({ sort, limit: "3000" });
      if (q.trim()) p.set("q", q.trim());
      fetch(`/api/us/list?${p}`).then((r) => r.json()).then((d) => { if (on) { setRows(d.stocks ?? []); setAsOf(d.as_of ?? null); } }).catch(() => { if (on) setRows([]); });
    }, 250);
    return () => { on = false; clearTimeout(t); };
  }, [q, sort]);

  return (
    <QuoteTable<Row, Sort> title={rows ? `${rows.length.toLocaleString("zh-CN")} 只美股` : "美股"} sub={asOf ? `收盘数据到 ${asOf}，点表头排序` : undefined}
      rows={rows} rowKey={(r) => r.ticker} href={(r) => `/us/${r.ticker}`} name={(r) => r.name || r.ticker} code={(r) => r.ticker}
      sort={sort} onSort={setSort} q={q} onQ={setQ} hint="查代码或名称" empty="还没有美股数据。"
      cols={[
        { label: "最新价", sort: "close", cell: (r) => r.close?.toFixed(2) ?? "—" },
        { label: "涨跌幅", sort: "pct_chg", cell: (r) => <Chg v={r.chg} greenUp /> },
        { label: "成交额", sort: "dollar_vol", cell: (r) => (r.close != null && r.volume != null ? big(r.close * r.volume) : "—") },
        { label: "成交量", sort: "volume", cell: (r) => big(r.volume), className: "text-muted-foreground", wide: true },
        { label: "交易所", cell: (r) => r.exchange || "—", className: "text-xs text-muted-foreground", wide: true },
      ]} />
  );
}
