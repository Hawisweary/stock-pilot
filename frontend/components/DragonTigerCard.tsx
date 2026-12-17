"use client";

// 龙虎榜:谁被买得最多、谁被卖得最多,一眼看出来;原因和全部明细收在下面
import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { Panel } from "@/components/PageShell";
import { PnlBars } from "@/components/MiniCharts";
import { cnDate } from "@/components/Shapes";
import { fetchDragonTigerDaily, type LhbRecord } from "@/lib/signals";

function formatPct(v: number | null | undefined): string {
  if (v == null || Number.isNaN(Number(v))) return "—";
  return `${Number(v) > 0 ? "+" : ""}${Number(v).toFixed(2)}%`;
}
const pctClass = (v: number | null | undefined) => (v == null || v === 0 ? "text-muted-foreground" : v > 0 ? "text-up" : "text-down");
/** 万元 → 好读的数 */
const wan = (v: number) => `${v > 0 ? "+" : ""}${Math.abs(v) >= 1e4 ? `${(v / 1e4).toFixed(1)} 亿` : `${v.toFixed(0)} 万`}`;

export function DragonTigerCard({ refreshKey = 0 }: { refreshKey?: number }) {
  const router = useRouter();
  const [day, setDay] = useState("");
  const [shown, setShown] = useState("");
  const [items, setItems] = useState<LhbRecord[]>([]);
  const [note, setNote] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let dead = false;
    setLoading(true);
    fetchDragonTigerDaily(day || new Date().toISOString().slice(0, 10), 200, refreshKey > 0)
      .then((r) => { if (!dead) { setItems(r.items || []); setShown(r.date || day); setNote(r.items?.length ? null : r.error ?? null); } })
      .catch(() => { if (!dead) { setItems([]); setNote("现在取不到，稍后再试"); } })
      .finally(() => { if (!dead) setLoading(false); });
    return () => { dead = true; };
  }, [day, refreshKey]);

  // 同一只可能因为几个原因上榜;“连续三日”的金额是三天合计,有当天的就用当天的
  const one = new Map<string, LhbRecord>();
  [...items].sort((a, b) => Number(/连续/.test(a.reason || "")) - Number(/连续/.test(b.reason || ""))).forEach((r) => { if (r.code && r.net_buy != null && !one.has(r.code)) one.set(r.code, r); });
  const ranked = [...one.values()].sort((a, b) => b.net_buy! - a.net_buy!);
  const buy = ranked.filter((r) => r.net_buy! > 0).slice(0, 8);
  const sell = ranked.filter((r) => r.net_buy! < 0).slice(-8);
  const rows = [...buy, ...sell].map((r) => ({ key: r.code!, label: r.name || r.code!, value: r.net_buy!, title: `${r.name} ${formatPct(r.change_pct)}，${r.reason ?? ""}` }));

  return (
    <Panel
      title={buy[0] ? `龙虎榜上${buy[0].name}被买得最多，净买 ${wan(buy[0].net_buy!).slice(1)}` : "龙虎榜"}
      sub={`${shown ? `${cnDate(shown)}，${one.size} 只上榜。` : ""}席位买入减卖出，列出买得最多和卖得最多的各 8 只`}
      actions={<input type="date" value={day || shown} onChange={(e) => setDay(e.target.value)} aria-label="看哪一天" className="ml-auto rounded-lg border border-border bg-transparent px-2.5 py-1 text-sm" />}
    >
      {loading && !items.length ? <div className="h-40 animate-pulse rounded-xl bg-[var(--hair)]" />
        : !rows.length ? <p className="text-sm text-muted-foreground">{note ?? "这天没有龙虎榜，可能是休市或还没公布。"}</p>
        : (
          <>
            <PnlBars rows={rows} onPick={(k) => router.push(`/stocks/${k}`)} fmt={wan} />
            <details className="mt-3 text-sm">
              <summary className="cursor-pointer text-muted-foreground hover:text-foreground">全部 {items.length} 条上榜记录和原因</summary>
              <div className="mt-2 max-h-[420px] overflow-auto">
                <table className="w-full min-w-[560px]">
                  <tbody>
                    {items.map((r, i) => (
                      <tr key={i} className="border-b border-border">
                        <td className="py-1.5 pr-3">{r.code ? <Link href={`/stocks/${r.code}`} className="hover:text-primary">{r.name} <span className="num text-xs text-muted-foreground">{r.code}</span></Link> : r.name}</td>
                        <td className={`num py-1.5 pr-3 text-right ${pctClass(r.change_pct)}`}>{formatPct(r.change_pct)}</td>
                        <td className={`num py-1.5 pr-4 text-right ${pctClass(r.net_buy)}`}>{r.net_buy != null ? wan(r.net_buy) : "—"}</td>
                        <td className="py-1.5 text-muted-foreground">{r.reason || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          </>
        )}
    </Panel>
  );
}

/** 个股页龙虎榜区块 */
export function DragonTigerStockPanel({ code }: { code: string }) {
  const [pickDate, setPickDate] = useState("");
  const [records, setRecords] = useState<LhbRecord[]>([]);
  const [source, setSource] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    if (!code) return;
    setLoading(true);
    setError(null);
    try {
      const { fetchDragonTiger } = await import("@/lib/signals");
      const res = await fetchDragonTiger(code, {
        date: pickDate || undefined,
        days: pickDate ? undefined : 60,
        limit: 10,
      });
      setRecords(res.records || []);
      setSource(res.source ?? null);
      setError(res.error ?? null);
    } catch (e) {
      setRecords([]);
      setError(e instanceof Error ? e.message : "加载失败");
    } finally {
      setLoading(false);
    }
  }, [code, pickDate]);

  useEffect(() => {
    load();
  }, [load]);

  const detail = records[0];

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2 flex-wrap">
        <input
          type="date"
          value={pickDate}
          onChange={(e) => setPickDate(e.target.value)}
          className="text-xs border border-border rounded px-2 py-0.5 h-6"
          placeholder="指定日期"
        />
        <button
          type="button"
          onClick={() => setPickDate("")}
          className="text-xs text-muted-foreground hover:text-foreground"
        >
          历史上榜
        </button>
        {source && <span className="text-xs text-muted-foreground">{source}</span>}
      </div>
      {loading ? (
        <p className="text-xs text-muted-foreground animate-pulse py-2">加载中…</p>
      ) : error && !records.length ? (
        <p className="text-xs text-muted-foreground py-2">{error}</p>
      ) : !records.length ? (
        <p className="text-xs text-muted-foreground py-2">暂无龙虎榜记录</p>
      ) : (
        <>
          {records.map((r, i) => (
            <div key={`${r.date}-${i}`} className="text-xs border-b last:border-0 py-1.5 space-y-0.5">
              <div className="flex flex-wrap gap-x-2">
                <span className="font-medium">{r.date}</span>
                {r.change_pct != null && (
                  <span className={pctClass(r.change_pct)}>{formatPct(r.change_pct)}</span>
                )}
                {r.net_buy != null && (
                  <span className={pctClass(r.net_buy)}>净买 {r.net_buy} 万</span>
                )}
              </div>
              {r.reason && <p className="text-muted-foreground line-clamp-2">{r.reason}</p>}
            </div>
          ))}
          {detail?.seats && detail.seats.length > 0 && (
            <div className="mt-2 border-t pt-2">
              <p className="text-xs font-medium text-muted-foreground mb-1">营业部席位（{detail.date}）</p>
              <div className="space-y-1 max-h-36 overflow-y-auto">
                {detail.seats.map((s, i) => (
                  <div key={i} className="flex justify-between gap-2 text-xs">
                    <span className="truncate">
                      <span className={s.side === "buy" ? "text-up" : "text-down"}>
                        {s.side === "buy" ? "买" : "卖"}
                      </span>{" "}
                      {s.name}
                    </span>
                    <span className="shrink-0 tabular-nums">
                      {s.net_amount != null ? `${s.net_amount}万` : "—"}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
