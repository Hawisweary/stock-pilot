"use client";

// 沪深股通十大成交:外资通道当天成交额最大的股票。净买入交易所已不公布,只画成交额
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Panel, Switch } from "@/components/PageShell";
import { HBars } from "@/components/MiniCharts";
import { cnDate } from "@/components/Shapes";

type Row = { code: string; name: string; close: number | null; amount: number | null };
type Resp = { trade_date: string | null; sh: Row[]; sz: Row[] };

export function HsgtTop10Card() {
  const router = useRouter();
  const [d, setD] = useState<Resp | null>(null);
  const [side, setSide] = useState<"sh" | "sz">("sh");
  useEffect(() => {
    fetch("/api/market/hsgt-top10").then((r) => (r.ok ? r.json() : null)).then(setD).catch(() => {});
  }, []);
  const rows = (d?.[side] ?? []).filter((r) => r.amount != null);
  if (!d || !(d.sh?.length || d.sz?.length)) return null;
  return (
    <Panel title="外资通道成交最多的 10 只" sub={`${d.trade_date ? `${cnDate(d.trade_date)}。` : ""}买和卖加在一起的成交额；净买入交易所不再公布`}
      actions={<span className="ml-auto"><Switch label="沪股通还是深股通" value={side} onChange={setSide} options={[{ id: "sh", label: "沪股通" }, { id: "sz", label: "深股通" }]} /></span>}>
      <HBars rows={rows.map((r) => ({ key: r.code, label: r.name, value: r.amount! }))} fmt={(v) => `${(v / 1e8).toFixed(1)} 亿`} onPick={(k) => router.push(`/stocks/${k}`)} />
    </Panel>
  );
}
