"use client";

// 行业强弱:近 5 天行业平均涨跌减去全部股票平均,从中间往两边画。点一个行业看里面的股票
import { useEffect, useState } from "react";
import Link from "next/link";
import { Panel } from "@/components/PageShell";
import { PnlBars } from "@/components/MiniCharts";
import { cnDate } from "@/components/Shapes";
import { signed, tone } from "@/components/backtest/fmt";
import { api } from "@/lib/api";
import { fetchSectorRotation, type SectorRotationResponse } from "@/lib/marketExtras";

export function SectorRotationCard({ refreshKey = 0 }: { refreshKey?: number }) {
  const [data, setData] = useState<SectorRotationResponse | null>(null);
  const [pick, setPick] = useState<string | null>(null);
  const [pfs, setPfs] = useState<{ id: number; name: string }[]>([]);
  const [pf, setPf] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  useEffect(() => {
    fetchSectorRotation(refreshKey > 0).then(setData).catch(() => setData(null));
  }, [refreshKey]);
  useEffect(() => {
    api.portfolioList().then((r) => { setPfs(r.map((p) => ({ id: p.id, name: p.name }))); setPf(r[0]?.id ?? null); }).catch(() => {});
  }, []);

  if (!data?.all?.length) return null;
  const rows = [...data.all].sort((a, b) => b.rel_strength - a.rel_strength);
  const cur = rows.find((r) => r.industry === pick) ?? rows[0];
  const days = data.window_trading_days ?? 5;

  const sync = async () => {
    const t = pfs.find((p) => p.id === pf);
    if (!t) return;
    setBusy(true);
    setMsg(null);
    try {
      const r = await api.portfolioSyncSectorRotation(t.id, { window_days: days, per_sector: 2, top_n: 10 });
      setMsg(`“${t.name}”已改成行业轮动策略，预计买 ${r.preview_buy?.length ?? 0} 只、卖 ${r.preview_sell_codes?.length ?? 0} 只`);
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "没设置成功");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Panel
      title={`近 ${days} 天${rows[0].industry}最强，${rows[rows.length - 1].industry}最弱`}
      sub={`${data.base_trade_date && data.as_of_trade_date ? `${cnDate(data.base_trade_date)}到 ${cnDate(data.as_of_trade_date)}。` : ""}行业平均涨跌减去全部股票平均（${signed(data.pool_avg_return_5d, 2)}），单位是百分点`}
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-x-10 gap-y-6 lg:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
        <PnlBars rows={rows.map((r) => ({ key: r.industry, label: r.industry, value: r.rel_strength, title: `${r.industry}，平均 ${signed(r.avg_return_5d, 2)}，${r.stock_count} 只` }))}
          fmt={(v) => `${v > 0 ? "+" : ""}${v.toFixed(1)}`} picked={cur.industry} onPick={setPick} />
        <div className="lg:border-l lg:border-border lg:pl-8">
          <h3 className="text-sm font-semibold">{cur.industry} {cur.stock_count} 只，平均 <span className={`num ${tone(cur.avg_return_5d)}`}>{signed(cur.avg_return_5d, 2)}</span></h3>
          <table className="mt-2 w-full text-sm">
            <thead><tr className="border-b border-border text-xs text-muted-foreground"><th className="pb-1.5 text-left font-normal">股票</th><th className="pb-1.5 text-right font-normal">评分</th><th className="pb-1.5 text-right font-normal">近 {days} 天</th></tr></thead>
            <tbody>
              {cur.stocks.slice(0, 15).map((s) => (
                <tr key={s.stock_id} className="border-b border-border">
                  <td className="py-1.5"><Link href={`/stocks/${s.stock_id}`} className="hover:text-primary">{s.name} <span className="num text-xs text-muted-foreground">{s.code}</span></Link></td>
                  <td className="num py-1.5 text-right text-muted-foreground">{(s.score ?? s.composite_v5)?.toFixed(1) ?? "—"}</td>
                  <td className={`num py-1.5 text-right ${tone(s.return_5d)}`}>{signed(s.return_5d, 2)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <Link href={`/stocks?ind=${encodeURIComponent(cur.industry)}`} className="mt-2 inline-block text-sm text-primary hover:underline">看全部 {cur.stock_count} 只</Link>
          {pfs.length > 0 && (
            <details className="mt-5 text-sm">
              <summary className="cursor-pointer text-muted-foreground hover:text-foreground">让一个模拟组合按这个策略调仓</summary>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <select value={pf ?? ""} onChange={(e) => setPf(Number(e.target.value))} aria-label="哪个组合" className="rounded-lg border border-border bg-transparent px-2.5 py-1">{pfs.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
                <button type="button" onClick={sync} disabled={busy} className="rounded-full border border-border px-3 py-1 hover:border-primary hover:text-primary disabled:opacity-50">{busy ? "设置中" : "设置"}</button>
              </div>
              {msg && <p className="mt-1.5 text-muted-foreground">{msg}</p>}
            </details>
          )}
        </div>
      </div>
    </Panel>
  );
}
