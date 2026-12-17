"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { ArrowDown, ArrowUp, MoreHorizontal, Search } from "lucide-react";
import { Panel } from "@/components/PageShell";
import { ScoreBands } from "@/components/ScoreBands";
import { signed, tone } from "@/components/backtest/fmt";

export type Quote = { price: number; change_pct: number; pe_ttm?: number; market_cap?: number };
type Row = { id: number; code: string; name: string; industry?: string; industry_sw?: string; industry_sw2?: string; concepts?: string[]; composite_v5?: number | null; veto_status?: string | null };
export type Band = "all" | "high" | "mid" | "low" | "veto";
type SortKey = "score" | "change" | "pe" | "cap";

const inBand: Record<Band, (r: Row) => boolean> = {
  all: () => true,
  high: (r) => (r.composite_v5 ?? -1) >= 60,
  mid: (r) => r.composite_v5 != null && r.composite_v5 >= 40 && r.composite_v5 < 60,
  low: (r) => r.composite_v5 != null && r.composite_v5 < 40,
  veto: (r) => r.veto_status === "exclude",
};
const PAGE = 50;

/** 股票清单:搜索(代码 / 名称 / 概念)、按行业和评分筛、按列排序。列里只放能直接比较的数,别的点进个股页看。 */
export function StockList({ rows, quotes, band, onBand, busyId, actions }: {
  rows: Row[];
  quotes: Map<string, Quote>;
  band: Band;
  onBand: (b: Band) => void;
  busyId: number | null;
  actions: { label: string; danger?: boolean; run: (r: Row) => void }[];
}) {
  const [q, setQ] = useState("");
  const [ind, setInd] = useState(() => (typeof window === "undefined" ? "" : new URLSearchParams(window.location.search).get("ind") ?? ""));  // 从 A 股页点行业过来
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: "score", desc: true });
  const [page, setPage] = useState(1);
  const [menu, setMenu] = useState<number | null>(null);
  useEffect(() => setPage(1), [q, ind, band, sort]);

  const industries = useMemo(() => [...new Set(rows.map((r) => r.industry_sw).filter(Boolean) as string[])].sort((a, b) => a.localeCompare(b, "zh")), [rows]);
  const rank = useMemo(() => {
    const s = rows.filter((r) => r.composite_v5 != null).sort((a, b) => b.composite_v5! - a.composite_v5!);
    const m = new Map<number, number>();
    s.forEach((r, i) => m.set(r.id, i > 0 && s[i - 1].composite_v5 === r.composite_v5 ? m.get(s[i - 1].id)! : i + 1));
    return m;
  }, [rows]);

  // 搜索和行业先筛,分数段上的个数跟着变
  const base = useMemo(() => {
    const k = q.trim().toLowerCase();
    return rows.filter((r) => (!ind || r.industry_sw === ind) && (!k || r.code.includes(k) || r.name.toLowerCase().includes(k) || r.concepts?.some((c) => c.toLowerCase().includes(k))));
  }, [rows, q, ind]);
  const counts = useMemo(() => Object.fromEntries((Object.keys(inBand) as Band[]).map((b) => [b, base.filter(inBand[b]).length])) as Record<Band, number>, [base]);
  const shown = useMemo(() => {
    const val = (r: Row): number | null => {
      const x = quotes.get(r.code);
      if (sort.key === "score") return r.composite_v5 ?? null;
      if (!x?.price) return null;
      if (sort.key === "change") return x.change_pct;
      if (sort.key === "pe") return x.pe_ttm && x.pe_ttm > 0 ? x.pe_ttm : null; // 亏损的没法比，排最后
      return x.market_cap || null;
    };
    return base.filter(inBand[band]).sort((a, b) => {
      const x = val(a), y = val(b);
      if (x == null || y == null) return x == null && y == null ? 0 : x == null ? 1 : -1; // 没数的永远排最后
      return sort.desc ? y - x : x - y;
    });
  }, [base, band, sort, quotes]);

  const pages = Math.max(1, Math.ceil(shown.length / PAGE));
  const p = Math.min(page, pages);
  const Th = ({ k, children }: { k: SortKey; children: React.ReactNode }) => {
    const on = sort.key === k;
    return (
      <th aria-sort={on ? (sort.desc ? "descending" : "ascending") : undefined}>
        <button onClick={() => setSort({ key: k, desc: on ? !sort.desc : k !== "pe" })} className={`inline-flex items-center gap-0.5 hover:text-foreground ${on ? "font-medium text-foreground" : ""}`}>
          {children}{on && (sort.desc ? <ArrowDown className="h-3 w-3" /> : <ArrowUp className="h-3 w-3" />)}
        </button>
      </th>
    );
  };

  return (
    <>
      <ScoreBands scores={base.map((r) => r.composite_v5).filter((v): v is number => v != null)} counts={counts} band={band} onBand={onBand} />
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <label className="afr-glass flex h-10 w-full items-center gap-2 rounded-full px-4 sm:w-72">
          <Search className="h-4 w-4 shrink-0 text-muted-foreground" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="代码、名称或概念" aria-label="搜索股票" className="w-full bg-transparent text-sm outline-none placeholder:text-muted-foreground" />
        </label>
        <select value={ind} onChange={(e) => setInd(e.target.value)} aria-label="行业" className="afr-glass h-10 rounded-full px-4 text-sm">
          <option value="">全部行业</option>
          {industries.map((i) => <option key={i}>{i}</option>)}
        </select>
        <span className="ml-auto text-[13px] text-muted-foreground">{shown.length.toLocaleString()} 只</span>
      </div>

      <Panel>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[620px] text-[13px] sm:min-w-[720px]">
            <thead>
              <tr className="border-b border-border text-right text-xs text-muted-foreground [&>th]:py-1.5 [&>th]:font-normal">
                <th className="text-left">股票</th><th className="hidden text-left sm:table-cell">行业</th>
                <Th k="score">V5 评分</Th><th>排名</th><th>现价</th><Th k="change">今天</Th><Th k="pe">市盈率</Th><Th k="cap">市值</Th>
                <th className="w-10" aria-label="更多操作" />
              </tr>
            </thead>
            <tbody>
              {shown.slice((p - 1) * PAGE, p * PAGE).map((r) => {
                const x = quotes.get(r.code);
                const live = x && x.price > 0 ? x : null;
                return (
                  <tr key={r.id} className="border-b border-[var(--hair)] text-right last:border-0 hover:bg-[var(--glass-sel)] [&>td]:py-2">
                    <td className="text-left">
                      <Link href={`/stocks/${r.code}`} className="hover:text-primary hover:underline">{r.name}</Link>
                      <span className="num ml-1.5 text-xs text-muted-foreground">{r.code}</span>
                      {r.veto_status === "exclude" && <span className="ml-1.5 text-xs text-amber-700 dark:text-amber-500">要回避</span>}
                      {r.veto_status === "reduce" && <span className="ml-1.5 text-xs text-amber-700 dark:text-amber-500">建议减仓</span>}
                    </td>
                    <td className="hidden text-left text-muted-foreground sm:table-cell">{[r.industry_sw ?? r.industry, r.industry_sw2].filter((v, i, a) => v && a.indexOf(v) === i).join(" › ") || "—"}</td>
                    <td>
                      <span className="inline-flex items-center gap-2">
                        <span className="hidden h-1.5 w-16 overflow-hidden rounded-full bg-[var(--hair)] md:block"><i className="block h-full rounded-full bg-primary" style={{ width: `${r.composite_v5 ?? 0}%` }} /></span>
                        <span className="num w-9 font-medium">{r.composite_v5 != null ? r.composite_v5.toFixed(1) : "—"}</span>
                      </span>
                    </td>
                    <td className="num text-muted-foreground">{rank.get(r.id)?.toLocaleString() ?? "—"}</td>
                    <td className="num">{live ? live.price.toFixed(2) : "—"}</td>
                    <td className={`num ${tone(live?.change_pct)}`}>{signed(live?.change_pct, 2)}</td>
                    <td className="num">{live?.pe_ttm ? (live.pe_ttm < 0 ? "亏损" : live.pe_ttm.toFixed(1)) : "—"}</td>
                    <td className="num">{live?.market_cap ? `${Math.round(live.market_cap).toLocaleString()} 亿` : "—"}</td>
                    <td className="relative">
                      <RowMenu open={menu === r.id} busy={busyId === r.id} name={r.name} onToggle={() => setMenu(menu === r.id ? null : r.id)} onClose={() => setMenu(null)}
                        items={actions.map((a) => ({ ...a, run: () => { setMenu(null); a.run(r); } }))} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {shown.length === 0 && <p className="py-8 text-center text-sm text-muted-foreground">没有符合条件的股票，换个词或把筛选放宽。</p>}
        {pages > 1 && (
          <div className="mt-3 flex items-center justify-between text-[13px] text-muted-foreground">
            <span>第 {p} 页，共 {pages} 页</span>
            <span className="flex gap-2">
              {([["上一页", p - 1, p <= 1], ["下一页", p + 1, p >= pages]] as const).map(([label, to, off]) => (
                <button key={label} disabled={off} onClick={() => setPage(to)} className="rounded-lg border border-border px-3 py-1 hover:bg-[var(--glass-sel)] disabled:opacity-40">{label}</button>
              ))}
            </span>
          </div>
        )}
      </Panel>
    </>
  );
}

function RowMenu({ open, busy, name, onToggle, onClose, items }: { open: boolean; busy: boolean; name: string; onToggle: () => void; onClose: () => void; items: { label: string; danger?: boolean; run: () => void }[] }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const out = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) onClose(); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("mousedown", out);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", out); document.removeEventListener("keydown", esc); };
  }, [open, onClose]);
  return (
    <div ref={ref} className="inline-block">
      <button onClick={onToggle} disabled={busy} aria-label={`${name} 的更多操作`} aria-haspopup="menu" aria-expanded={open} className="rounded-lg p-1 text-muted-foreground hover:bg-[var(--hair)] hover:text-foreground">
        <MoreHorizontal className={`h-4 w-4 ${busy ? "animate-pulse" : ""}`} />
      </button>
      {open && (
        <div role="menu" className="absolute right-0 top-9 z-20 w-32 rounded-xl border border-border bg-popover p-1 text-left shadow-lg">
          {items.map((a) => (
            <button key={a.label} role="menuitem" onClick={a.run} className={`block w-full rounded-lg px-3 py-1.5 text-left hover:bg-[var(--hair)] ${a.danger ? "text-destructive" : ""}`}>{a.label}</button>
          ))}
        </div>
      )}
    </div>
  );
}
