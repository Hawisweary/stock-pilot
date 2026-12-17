"use client";

import { useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";
import {
  fetchBlockTrade,
  fetchDividends,
  fetchMargin,
  fetchShareholders,
  fetchUnlock,
} from "@/lib/signals";
import { DragonTigerStockPanel } from "@/components/DragonTigerCard";

type Tab = "margin" | "dragon" | "unlock" | "block" | "holders" | "dividend";

const TABS: { id: Tab; label: string }[] = [
  { id: "margin", label: "融资融券" },
  { id: "dragon", label: "龙虎榜" },
  { id: "unlock", label: "限售解禁" },
  { id: "block", label: "大宗交易" },
  { id: "holders", label: "股东户数" },
  { id: "dividend", label: "分红" },
];

type Row = Record<string, unknown>;
const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : null);
const yi = (v: unknown) => (num(v) != null ? `${(num(v)! / 1e8).toFixed(2)} 亿` : "—");
const pct = (v: unknown, d = 1) => (num(v) != null ? `${num(v)! > 0 ? "+" : ""}${num(v)!.toFixed(d)}%` : "—");

/** 每种信号显示哪几列:表头、取值 */
const COLS: Record<Exclude<Tab, "dragon">, [string, (r: Row) => string][]> = {
  margin: [["日期", (r) => String(r.date ?? "—")], ["融资余额", (r) => yi(r.margin_balance)], ["当天融资买入", (r) => yi(r.margin_buy)]],
  unlock: [["解禁日", (r) => String(r.date ?? "—")], ["股数", (r) => (num(r.shares) != null ? `${(num(r.shares)! / 1e4).toFixed(0)} 万` : "—")], ["占比", (r) => (num(r.ratio) != null ? `${num(r.ratio)!.toFixed(2)}%` : "—")]],
  block: [["日期", (r) => String(r["日期"] ?? r.date ?? "—")], ["成交价", (r) => num(r["成交价"])?.toFixed(2) ?? "—"], ["比当天收盘价", (r) => (num(r["折溢率%"]) ? pct(r["折溢率%"], 2) : "平价")]],
  holders: [["截止日", (r) => String(r["截止日"] ?? r.date ?? "—")], ["股东户数", (r) => num(r["股东户数"])?.toLocaleString() ?? "—"], ["比上期", (r) => pct(r["增减%"])]],
  dividend: [["除息日", (r) => String(r.date ?? "—")], ["每 10 股派现", (r) => (num(r.cash_div) != null ? `${num(r.cash_div)!.toFixed(2)} 元` : "—")]],
};
const EMPTY: Record<Exclude<Tab, "dragon">, string> = {
  margin: "没有融资融券数据", unlock: "未来 90 天没有限售股解禁", block: "最近没有大宗交易", holders: "没有股东户数数据", dividend: "没有分红记录",
};

function Rows({ rows, tab }: { rows: Row[]; tab: Exclude<Tab, "dragon"> }) {
  if (!rows.length) return <p className="py-2 text-sm text-muted-foreground">{EMPTY[tab]}</p>;
  const key = (r: Row) => String(r.date ?? r["日期"] ?? r["截止日"] ?? "");
  const sorted = [...rows].sort((a, b) => key(b).localeCompare(key(a))).slice(0, 8);
  return (
    <table className="w-full text-[13px]">
      <thead><tr className="border-b border-border text-right text-xs text-muted-foreground [&>th]:py-1.5 [&>th]:font-normal [&>th:first-child]:text-left">
        {COLS[tab].map(([h]) => <th key={h}>{h}</th>)}
      </tr></thead>
      <tbody>{sorted.map((r, i) => (
        <tr key={i} className="num border-b border-[var(--hair)] text-right last:border-0 [&>td]:py-1.5 [&>td:first-child]:text-left">
          {COLS[tab].map(([h, f]) => <td key={h}>{f(r)}</td>)}
        </tr>
      ))}</tbody>
    </table>
  );
}

export function StockMarketSignalsPanel({ code }: { code: string }) {
  const [tab, setTab] = useState<Tab>("margin");
  const [payload, setPayload] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!code) return;
    if (tab === "dragon") {
      setPayload(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    const loaders: Record<Exclude<Tab, "dragon">, () => Promise<unknown>> = {
      margin: () => fetchMargin(code),
      unlock: () => fetchUnlock(code),
      block: () => fetchBlockTrade(code),
      holders: () => fetchShareholders(code),
      dividend: () => fetchDividends(code),
    };
    loaders[tab]()
      .then(setPayload)
      .catch(() => setPayload(null))
      .finally(() => setLoading(false));
  }, [code, tab]);

  let body: React.ReactNode = null;
  const p = payload as Record<string, unknown> | null;
  if (loading) body = <p className="py-2 text-sm text-muted-foreground">加载中…</p>;
  else if (tab === "dragon") body = <DragonTigerStockPanel code={code} />;
  else body = <Rows tab={tab} rows={((p?.history ?? p?.unlocks ?? p?.trades) as Row[] | undefined) ?? []} />;

  return (
    <Panel title="交易所公开数据">
      <div className="mb-2 flex flex-wrap gap-1">
        {TABS.map((t) => (
          <button key={t.id} type="button" onClick={() => setTab(t.id)} aria-pressed={tab === t.id}
            className={`rounded-lg px-2.5 py-1 text-[13px] ${tab === t.id ? "bg-[var(--glass-sel)] font-medium text-primary" : "text-muted-foreground hover:text-foreground"}`}>
            {t.label}
          </button>
        ))}
      </div>
      {body}
    </Panel>
  );
}
