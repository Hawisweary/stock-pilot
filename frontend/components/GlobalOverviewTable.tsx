"use client";
import { useEffect, useState, useCallback } from "react";
import { X } from "lucide-react";
import { Switch } from "@/components/PageShell";
import { KLineChart } from "@/components/KLineChart";

type Item = {
  ticker: string; name: string; last: number | null; is_yield?: boolean;
  chg_1d?: number | null; chg_1w?: number | null; chg_1m?: number | null; chg_ytd?: number | null;
  bp_1d?: number | null;
};
type Group = { group: string; items: Item[] };
type Bar = { trade_date: string; open: number; high: number; low: number; close: number; volume: number | null };
type Freq = "D" | "W" | "M" | "Y";

type SortKey = "chg_1d" | "chg_1w" | "chg_1m" | "chg_ytd";
const COLS: { key: SortKey; label: string }[] = [
  { key: "chg_1d", label: "日" }, { key: "chg_1w", label: "周" },
  { key: "chg_1m", label: "月" }, { key: "chg_ytd", label: "年初至今" },
];
const color = (v?: number | null) => v == null ? "var(--muted-foreground)" : v > 0 ? "var(--up)" : v < 0 ? "var(--down)" : "var(--muted-foreground)";
const pct = (v?: number | null) => v == null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(2)}%`;
const fmtLast = (v?: number | null) => v == null ? "—" : v.toLocaleString("zh-CN", { maximumFractionDigits: 2 });

export function GlobalOverviewTable() {
  const [groups, setGroups] = useState<Group[] | null>(null);
  const [asOf, setAsOf] = useState<string | null>(null);
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 } | null>(null);
  const [sel, setSel] = useState<Item | null>(null);

  useEffect(() => {
    fetch("/api/global/overview").then((r) => r.json()).then((d) => {
      setGroups(d.groups ?? []); setAsOf(d.as_of ?? null);
    }).catch(() => setGroups([]));
  }, []);

  const sortItems = useCallback((items: Item[]) => {
    if (!sort) return items;
    return [...items].sort((a, b) => {
      const av = a[sort.key], bv = b[sort.key];
      if (av == null) return 1; if (bv == null) return -1;
      return (bv - av) * sort.dir;
    });
  }, [sort]);
  const clickSort = (k: SortKey) =>
    setSort((s) => s?.key === k ? (s.dir === -1 ? { key: k, dir: 1 } : null) : { key: k, dir: -1 });

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">点一行看 K 线，点表头排序。{asOf ? `数据到 ${asOf}。` : ""}</p>

      {groups == null ? (
        <div className="animate-pulse h-96 bg-muted rounded" />
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-x-10 gap-y-8">
          {groups.map((g) => (
            <div key={g.group} className="overflow-x-auto">
              <h3 className="mb-1 text-base font-semibold">{g.group}</h3>
              <table className="w-full text-sm">
                <thead className="text-xs text-muted-foreground">
                  <tr>
                    <th className="pb-2 pt-1 text-left font-normal">名称</th>
                    <th className="pb-2 pl-3 pt-1 text-right font-normal">{g.group === "美债收益率" ? "利率" : "最新"}</th>
                    {COLS.map((c) => (
                      <th key={c.key} onClick={() => clickSort(c.key)}
                        className="pb-2 pl-3 pt-1 text-right font-normal cursor-pointer select-none hover:text-foreground">
                        {c.label}{sort?.key === c.key ? (sort.dir === -1 ? " ↓" : " ↑") : ""}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {sortItems(g.items).map((r) => (
                    <tr key={r.ticker} onClick={() => setSel(r)}
                      className="cursor-pointer border-t border-[var(--hair)] hover:bg-[var(--glass)]">
                      <td className="sticky left-0 whitespace-nowrap bg-background/90 py-2 pr-1 md:static md:bg-transparent">{r.name}</td>
                      <td className="num py-2 pl-3 text-right">
                        {fmtLast(r.last)}{r.is_yield && r.last != null ? "%" : ""}</td>
                      {COLS.map((c) => (
                        <td key={c.key} className="num py-2 pl-3 text-right" style={{ color: color(r[c.key]) }}>
                          {pct(r[c.key])}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
        </div>
      )}

      {sel && <KlineModal item={sel} onClose={() => setSel(null)} />}
    </div>
  );
}

function KlineModal({ item, onClose }: { item: Item; onClose: () => void }) {
  const [bars, setBars] = useState<Bar[] | null>(null);
  const [freq, setFreq] = useState<Freq>("D");
  useEffect(() => {
    setBars(null);
    fetch(`/api/us/${encodeURIComponent(item.ticker)}/klines?freq=${freq}&adjust=false`)
      .then((r) => r.json()).then((j) => setBars(j.bars ?? [])).catch(() => setBars([]));
  }, [item.ticker, freq]);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" onClick={onClose}>
      <div className="w-full max-w-4xl rounded-2xl bg-background p-5 shadow-xl" onClick={(e) => e.stopPropagation()}>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <div className="text-base font-bold">{item.name}</div>
            <div className="num text-xs text-muted-foreground">{item.ticker}{bars?.length ? `，到 ${bars[bars.length - 1].trade_date}` : ""}</div>
          </div>
          <div className="flex items-center gap-2">
            <Switch<Freq> label="K 线周期" value={freq} onChange={setFreq} options={[{ id: "D", label: "日线" }, { id: "W", label: "周线" }, { id: "M", label: "月线" }, { id: "Y", label: "年线" }]} />
            <button type="button" aria-label="关掉" onClick={onClose} className="rounded-full p-1.5 hover:bg-[var(--hair)]"><X className="h-4 w-4" /></button>
          </div>
        </div>
        {bars == null ? (
          <div className="animate-pulse h-80 bg-muted rounded" />
        ) : bars.length > 1 ? (
          <KLineChart data={bars.map((b) => ({ date: b.trade_date, open: b.open, high: b.high, low: b.low, close: b.close, volume: b.volume ?? undefined }))}
            height={400} initialVisibleBars={freq === "Y" ? undefined : 130} />
        ) : <div className="text-xs text-muted-foreground py-16 text-center">还没有 K 线数据</div>}
      </div>
    </div>
  );
}
