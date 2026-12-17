"use client";

// A 股 ETF 详情:价格走势、折溢价、重仓
import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { HBars } from "@/components/MiniCharts";
import { KpiStrip, Panel, Split } from "@/components/PageShell";
import { SimpleLines } from "@/components/SimpleLines";
import { Facts, QuoteHead } from "@/components/UsBits";
import { big } from "@/components/QuoteTable";

type Quote = { trade_date: string; close: number | null; pct_chg: number | null; amount: number | null };
type Holding = { symbol: string; name?: string | null; ratio: number | null; mkv: number | null };
type Detail = {
  code: string; ts_code: string; name: string;
  quotes: Quote[];
  info?: Record<string, unknown> & { error?: string };
  nav?: { nav_date: string; unit_nav: number | null }[] | { error?: string };
  nav_latest?: { nav_date: string; unit_nav: number | null };
  premium_pct?: number | null;
  portfolio?: { end_date?: string | null; holdings?: Holding[]; error?: string; reason?: string };
  error?: string;
};

const fmtDate = (d?: string) => (d && d.length === 8 ? `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6, 8)}` : d ?? "—");

export default function EtfDetailPage() {
  const { code } = useParams<{ code: string }>();
  const [d, setD] = useState<Detail | null>(null);
  useEffect(() => {
    let on = true;
    fetch(`/api/etf/${code}`).then((r) => r.json()).then((j) => { if (on) setD(j); }).catch(() => { if (on) setD({ error: "加载失败" } as Detail); });
    return () => { on = false; };
  }, [code]);
  if (!d) return <p className="text-sm text-muted-foreground">加载中…</p>;
  if (d.error) return <p className="text-sm text-muted-foreground">没找到 {code} 这只 ETF。</p>;

  const info = d.info && !d.info.error ? d.info : null;
  const s = (k: string) => (info?.[k] as string | undefined) ?? null;
  const holdings = d.portfolio && !d.portfolio.error ? d.portfolio.holdings ?? [] : [];
  const sum = holdings.reduce((t, h) => t + (h.ratio ?? 0), 0);
  const last = d.quotes[d.quotes.length - 1], first = d.quotes.find((q) => q.close != null);
  const run = last?.close && first?.close ? (last.close / first.close - 1) * 100 : null;
  const pre = d.premium_pct;

  return (
    <div>
      <QuoteHead back="/etf" backLabel="A 股 ETF" name={d.name} meta={[d.ts_code, s("fund_type")]} price={last?.close?.toFixed(3) ?? "—"} chg={last?.pct_chg ?? null} date={last?.trade_date} />
      <KpiStrip items={[
        { label: "比净值贵还是便宜", value: pre != null ? `${pre > 0 ? "贵" : pre < 0 ? "便宜" : "一样"} ${Math.abs(pre)}%` : "—", sub: "买贵了等于先亏一点" },
        { label: "每份净值", value: d.nav_latest?.unit_nav ?? "—", sub: d.nav_latest ? fmtDate(d.nav_latest.nav_date) : undefined },
        { label: "当天成交额", value: big(last?.amount != null ? last.amount * 1000 : null), sub: "元" },
        { label: "一年费率", value: info?.m_fee != null ? `${(Number(info.m_fee) + Number(info.c_fee ?? 0)).toFixed(2)}%` : "—", sub: info?.m_fee != null ? `管理 ${info.m_fee}%，托管 ${info.c_fee ?? "—"}%` : undefined },
      ]} />
      <Split side={
        <Panel title="基本信息">
          {info ? <Facts rows={[["管理人", s("management")], ["托管人", s("custodian")], ["跟踪", s("benchmark")], ["投资方式", s("invest_type")], ["发行份额", info.issue_amount != null ? `${info.issue_amount} 亿份` : null], ["成立", s("found_date") && fmtDate(s("found_date")!)], ["上市", s("list_date") && fmtDate(s("list_date")!)]]} /> : <p className="text-sm text-muted-foreground">这次没取到。</p>}
        </Panel>
      }>
        <Panel title={run != null ? `近 ${d.quotes.length} 个交易日${run >= 0 ? "涨" : "跌"}了 ${Math.abs(run).toFixed(1)}%` : "价格走势"}>
          <SimpleLines data={d.quotes.map((q) => ({ date: q.trade_date, close: q.close }))} lines={[{ key: "close", name: "收盘价", color: "var(--primary)" }]} fmt={(v) => v.toFixed(2)} height={280} right={96} />
        </Panel>
        <Panel title={holdings.length ? `前 ${holdings.length} 只重仓占 ${sum.toFixed(0)}%` : "重仓股"} sub={d.portfolio?.end_date ? `${fmtDate(d.portfolio.end_date)} 的季报` : undefined}>
          {holdings.length ? <HBars rows={holdings.map((h) => ({ key: h.symbol, label: h.name ?? h.symbol, value: h.ratio ?? 0, sub: h.symbol.split(".")[0] }))} fmt={(v) => `${v.toFixed(1)}%`} /> : <p className="text-sm text-muted-foreground">{d.portfolio?.reason ?? "这次没取到持仓。"}</p>}
        </Panel>
      </Split>
    </div>
  );
}
