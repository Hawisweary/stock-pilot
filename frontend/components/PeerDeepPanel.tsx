"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { api, DeepPeersResponse } from "@/lib/api";
import { Panel } from "@/components/PageShell";

type P = { code?: string; name?: string; market_cap?: number | null; pe_ttm?: number | null; pb?: number | null; roe?: number | null; composite_v5?: number | null; is_current?: boolean };
const n = (v: number | null | undefined, d = 1) => (v != null ? Number(v).toFixed(d) : "—");

/** 同行对比:这只放第一行,下面是市值相近的同行,按 V5 从高到低 */
export function PeerDeepPanel({ stockId }: { stockId: number }) {
  const [data, setData] = useState<DeepPeersResponse | null>(null);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    if (!stockId) return;
    setLoading(true);
    api.getDeepPeers(stockId).then(setData).catch(() => setData(null)).finally(() => setLoading(false));
  }, [stockId]);

  if (loading) return <Panel title="同行对比"><p className="text-sm text-muted-foreground">加载中…</p></Panel>;
  if (!data || data.error || !data.peers.length) {
    return <Panel title="同行对比"><p className="text-sm text-muted-foreground">{data?.error || "没有找到可以比的同行"}</p></Panel>;
  }
  const self = data.self as P;
  const peers = (data.peers as P[]).slice().sort((a, b) => (b.composite_v5 ?? -1) - (a.composite_v5 ?? -1)).slice(0, 12);
  const rank = self.composite_v5 != null ? (data.peers as P[]).filter((p) => (p.composite_v5 ?? -1) > self.composite_v5!).length + 1 : null;
  return (
    <Panel
      title={rank != null ? `V5 评分在 ${data.peer_count + 1} 家里排第 ${rank}` : "同行对比"}
      source={`${data.industry}，${data.peer_basis === "nearest" ? `市值最接近的 ${data.peer_count} 家` : `市值相差一半以内的 ${data.peer_count} 家`}`}
    >
      <div className="overflow-x-auto">
        <table className="w-full min-w-[520px] text-[13px]">
          <thead><tr className="border-b border-border text-right text-xs text-muted-foreground [&>th]:py-1.5 [&>th]:font-normal">
            <th className="text-left">股票</th><th>V5 评分</th><th>市盈率</th><th>市净率</th><th>净资产收益率</th><th>市值</th>
          </tr></thead>
          <tbody>
            {[{ ...self, is_current: true }, ...peers].map((p) => (
              <tr key={p.code} className={`border-b border-[var(--hair)] text-right last:border-0 [&>td]:py-1.5 ${p.is_current ? "font-medium" : ""}`}>
                <td className="text-left">
                  {p.is_current ? p.name : <Link href={`/stocks/${p.code}`} className="hover:text-primary hover:underline">{p.name}</Link>}
                  <span className="num ml-1 text-xs font-normal text-muted-foreground">{p.code}</span>
                  {p.is_current && <span className="ml-1 text-xs font-normal text-primary">这只</span>}
                </td>
                <td className="num">{n(p.composite_v5)}</td>
                <td className="num">{p.pe_ttm != null && p.pe_ttm < 0 ? "亏损" : n(p.pe_ttm)}</td>
                <td className="num">{n(p.pb, 2)}</td>
                <td className="num">{p.roe != null ? `${n(p.roe)}%` : "—"}</td>
                <td className="num">{p.market_cap != null ? `${Math.round(p.market_cap).toLocaleString()} 亿` : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
