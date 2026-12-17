"use client";

// 主要指数的技术读数:一张表,RSI 用位置条
import { useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";
import { signed, tone } from "@/components/backtest/fmt";
import { fetchMarketIndices, type MarketIndicesResponse } from "@/lib/market";

const th = "pb-1.5 text-right font-normal first:text-left";
const td = "num py-2 text-right first:text-left";

export function MarketIndexCard({ refreshKey = 0 }: { refreshKey?: number }) {
  const [d, setD] = useState<MarketIndicesResponse | null>(null);
  const [err, setErr] = useState(false);
  useEffect(() => {
    const load = () => fetchMarketIndices({ force: true }).then((x) => { setD(x); setErr(false); }).catch(() => setErr(true));
    load();
    const t = setInterval(load, 90_000);
    return () => clearInterval(t);
  }, [refreshKey]);
  const rows = d?.indices ?? [];
  if (!rows.length) return <Panel title="主要指数的技术读数">{err || d ? <p className="text-sm text-muted-foreground">现在取不到指数数据，一分半钟后自动再试。</p> : <div className="h-40 animate-pulse rounded-xl bg-[var(--hair)]" />}</Panel>;
  const n = (s: string) => rows.filter((r) => r.signal === s).length;
  return (
    <Panel title={`${rows.length} 个指数里 ${n("偏多")} 个偏多，${n("偏空")} 个偏空`}
      sub={`按均线、RSI 和 MACD 一起判断。${d?.quote_mode === "realtime" ? "点位是实时的，" : ""}技术读数按 ${d?.as_of_trade_date ?? "最近一天"} 收盘算`}>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[640px] text-sm">
          <thead><tr className="border-b border-border text-xs text-muted-foreground">
            <th className={th}>指数</th><th className={th}>点位</th><th className={th}>当天</th><th className={th}>5 天</th><th className={th}>20 天</th>
            <th className={`${th} w-[190px] pl-8 !text-left`}>RSI，30 以下超卖，70 以上过热</th><th className={th}>5 日线和 20 日线</th><th className={th}>判断</th>
          </tr></thead>
          <tbody>
            {rows.map((r) => {
              const day = r.change_1d_pct ?? r.change_pct_today;
              return (
                <tr key={r.code} className="border-b border-border">
                  <td className={td}>{r.name}</td>
                  <td className={td}>{(r.last ?? r.close)?.toLocaleString("zh-CN", { maximumFractionDigits: 2 }) ?? "—"}</td>
                  {[day, r.change_5d_pct, r.change_20d_pct].map((v, i) => <td key={i} className={`${td} ${tone(v)}`}>{signed(v, 2)}</td>)}
                  <td className="py-2 pl-8">{r.rsi14 != null && (
                    <span className="flex items-center gap-2.5">
                      <span className="relative h-1.5 w-[110px] rounded-full bg-[var(--hair)]"><i className="absolute inset-y-0 bg-foreground/15" style={{ left: "30%", width: "40%" }} /><i className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full bg-primary" style={{ left: `${Math.max(3, Math.min(97, r.rsi14))}%` }} /></span>
                      <span className="num">{r.rsi14.toFixed(0)}</span>
                    </span>
                  )}</td>
                  <td className={td}>{r.ma5 != null && r.ma20 != null ? (r.ma5 > r.ma20 ? "短线在上" : "短线在下") : "—"}</td>
                  <td className={`${td} ${r.signal === "偏多" ? "text-up" : r.signal === "偏空" ? "text-down" : "text-muted-foreground"}`}>{r.signal}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
