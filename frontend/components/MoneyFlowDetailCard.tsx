"use client";

import { useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";
import { tone } from "@/components/backtest/fmt";

interface L2Row {
  trade_date: string;
  buy_sm_amount: number | null;
  sell_sm_amount: number | null;
  buy_md_amount: number | null;
  sell_md_amount: number | null;
  buy_lg_amount: number | null;
  sell_lg_amount: number | null;
  buy_elg_amount: number | null;
  sell_elg_amount: number | null;
  net_mf_amount: number | null;
}

interface DcRow {
  trade_date: string;
  net_amount: number | null;
  net_amount_rate: number | null;
  buy_elg_amount: number | null;
  buy_lg_amount: number | null;
  buy_md_amount: number | null;
  buy_sm_amount: number | null;
}

export function MoneyFlowDetailCard({ stockId }: { stockId: number }) {
  const [l2, setL2] = useState<L2Row[]>([]);
  const [dc, setDc] = useState<DcRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<"l2" | "dc">("l2");

  useEffect(() => {
    if (!stockId) return;
    setLoading(true);
    fetch(`/api/stocks/${stockId}/moneyflow-detail`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        setL2(d?.l2 ?? []);
        setDc(d?.dc ?? []);
      })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [stockId]);

  if (loading) return null;
  if (l2.length === 0 && dc.length === 0) return null;

  const a = l2[0], b = dc[0];
  const net = (x?: number | null, y?: number | null) => (x == null && y == null ? null : (x ?? 0) - (y ?? 0));
  const use = tab === "l2" && a ? "l2" : b ? "dc" : "l2";
  const rows: [string, number | null][] = use === "l2"
    ? [["超大单", net(a.buy_elg_amount, a.sell_elg_amount)], ["大单", net(a.buy_lg_amount, a.sell_lg_amount)], ["中单", net(a.buy_md_amount, a.sell_md_amount)], ["小单", net(a.buy_sm_amount, a.sell_sm_amount)]]
    : [["超大单", b.buy_elg_amount], ["大单", b.buy_lg_amount], ["中单", b.buy_md_amount], ["小单", b.buy_sm_amount]];
  const total = use === "l2" ? a.net_mf_amount : b.net_amount;
  const max = Math.max(1, ...rows.map(([, v]) => Math.abs(v ?? 0)));
  return (
    <Panel
      title="谁在买，谁在卖"
      source={(use === "l2" ? a : b).trade_date}
      actions={l2.length > 0 && dc.length > 0 && (
        <span className="flex gap-0.5">
          {([["l2", "交易所"], ["dc", "东方财富"]] as const).map(([k, label]) => (
            <button key={k} onClick={() => setTab(k)} aria-pressed={use === k}
              className={`rounded-lg px-2.5 py-1 text-[13px] ${use === k ? "bg-[var(--glass-sel)] font-medium text-primary" : "text-muted-foreground hover:text-foreground"}`}>{label}</button>
          ))}
        </span>
      )}
    >
      {rows.map(([name, v]) => (
        <div key={name} className="flex items-center gap-3 py-1 text-[13px]">
          <span className="w-12 shrink-0">{name}</span>
          <span className="relative h-2.5 flex-1">
            <i className="absolute inset-y-[-3px] left-1/2 w-px bg-border" />
            {v != null && v !== 0 && <i className={`absolute inset-y-0 ${v > 0 ? "left-1/2 rounded-r-full bg-up" : "right-1/2 rounded-l-full bg-down"}`} style={{ width: `${(Math.abs(v) / max) * 50}%` }} />}
          </span>
          <span className={`num w-20 shrink-0 text-right ${tone(v)}`}>{yi(v)}</span>
        </div>
      ))}
      <p className="mt-2 text-xs text-muted-foreground">
        {use === "l2"
          ? <>买入减卖出。交易所另外按“谁主动成交”算的净额是 {yi(total)}，和上面四项算法不同，加起来对不上是正常的。</>
          : <>买入减卖出。东方财富口径的主力净额是 {yi(total)}。</>}
      </p>
    </Panel>
  );
}

const yi = (v: number | null | undefined) => (v == null ? "—" : `${v > 0 ? "+" : ""}${(v / 1e8).toFixed(2)} 亿`);
