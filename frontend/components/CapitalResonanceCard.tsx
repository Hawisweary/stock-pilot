"use client";

// 两路资金同一天都在买:大单净流入 + 龙虎榜净买入。大单单位是元,龙虎榜单位是万元
import { useEffect, useState } from "react";
import Link from "next/link";
import { Panel } from "@/components/PageShell";
import { cnDate } from "@/components/Shapes";

type Item = { code: string; name: string; l2_net_amount: number | null; lhb_net_buy: number | null; hsgt_net_amount: number | null };
const yi = (yuan: number | null) => (yuan == null ? "—" : Math.abs(yuan) >= 1e8 ? `${(yuan / 1e8).toFixed(2)} 亿` : `${(yuan / 1e4).toFixed(0)} 万`);

export function CapitalResonanceCard() {
  const [d, setD] = useState<{ items: Item[]; trade_date: string | null } | null>(null);
  useEffect(() => {
    fetch("/api/market/capital-resonance").then((r) => (r.ok ? r.json() : null)).then(setD).catch(() => {});
  }, []);
  if (!d) return null;
  const items = d.items ?? [];
  return (
    <Panel title={items.length ? `${items.length} 只股票大单和龙虎榜都在买` : "今天没有大单和龙虎榜都在买的股票"}
      sub={`${d.trade_date ? `${cnDate(d.trade_date)}。` : ""}两个来源各自独立，同一天都净买入才列出来；少见，只作参考`}>
      {items.length > 0 && (
        <table className="w-full text-sm">
          <thead><tr className="border-b border-border text-xs text-muted-foreground"><th className="pb-1.5 text-left font-normal">股票</th><th className="pb-1.5 text-right font-normal">大单净流入</th><th className="pb-1.5 text-right font-normal">龙虎榜净买入</th></tr></thead>
          <tbody>
            {items.map((i) => (
              <tr key={i.code} className="border-b border-border">
                <td className="py-1.5"><Link href={`/stocks/${i.code}`} className="hover:text-primary">{i.name} <span className="num text-xs text-muted-foreground">{i.code}</span></Link></td>
                <td className="num py-1.5 text-right">{yi(i.l2_net_amount)}</td>
                <td className="num py-1.5 text-right">{yi(i.lhb_net_buy == null ? null : i.lhb_net_buy * 1e4)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Panel>
  );
}
