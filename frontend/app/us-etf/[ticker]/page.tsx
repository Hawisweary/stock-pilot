"use client";

// 美股 ETF:价格和走势,买了哪些股票、偏哪些行业
import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import { InfoDot } from "@/components/InfoDot";
import { HBars } from "@/components/MiniCharts";
import { KpiStrip, Panel, Split } from "@/components/PageShell";
import { Facts, Intro, QuoteHead, UsKline } from "@/components/UsBits";
import { big } from "@/components/QuoteTable";

type Detail = {
  ticker: string; name?: string | null; category?: string | null; fund_family?: string | null;
  quotes: { trade_date: string; close: number | null }[];
  profile?: {
    aum?: number | null; expense_ratio?: number | null; yield?: number | null;
    ytd_return?: number | null; three_year_return?: number | null; beta3?: number | null; nav?: number | null;
    asset_classes?: Record<string, number> | null;
    sectors?: { sector: string; weight: number }[];
    holdings?: { symbol: string; name: string; weight: number }[];
    overview?: string | null;
    cn_intro?: { what?: string; tracks?: string; holdings?: string; fit?: string; risk?: string } | null;
  };
  error?: string;
};

const SECTOR_CN: Record<string, string> = {
  technology: "科技", financial_services: "金融", healthcare: "医疗", consumer_cyclical: "可选消费",
  consumer_defensive: "必选消费", communication_services: "通信", industrials: "工业", energy: "能源",
  utilities: "公用事业", realestate: "房地产", basic_materials: "原材料",
};

const ASSET = [["stockPosition", "股票"], ["bondPosition", "债券"], ["cashPosition", "现金"], ["otherPosition", "其他"]] as const;
const pct = (v?: number | null) => (v == null ? "—" : `${(v * 100).toFixed(1)}%`);

export default function UsEtfDetailPage() {
  const { ticker } = useParams<{ ticker: string }>();
  const [d, setD] = useState<Detail | null>(null);
  useEffect(() => {
    let on = true;
    fetch(`/api/us-etf/${ticker}`).then((r) => r.json()).then((j) => { if (on) setD(j); }).catch(() => { if (on) setD({ error: "加载失败" } as Detail); });
    return () => { on = false; };
  }, [ticker]);
  if (!d) return <p className="text-sm text-muted-foreground">加载中…</p>;
  if (d.error) return <p className="text-sm text-muted-foreground">没找到 {ticker} 这只 ETF。</p>;

  const p = d.profile ?? {};
  const valid = (d.quotes ?? []).filter((q) => q.close != null);
  const last = valid[valid.length - 1], prev = valid[valid.length - 2];
  const top = (p.holdings ?? []).slice(0, 10), sum = top.reduce((t, h) => t + h.weight, 0);
  const sectors = [...(p.sectors ?? [])].sort((a, b) => b.weight - a.weight).slice(0, 8);

  return (
    <div>
      <QuoteHead back="/us#etf" backLabel="美股 ETF" name={d.name || d.ticker} greenUp meta={[d.ticker, d.category, d.fund_family]}
        price={last?.close != null ? `$${last.close.toFixed(2)}` : "—"} chg={last?.close != null && prev?.close ? (last.close / prev.close - 1) * 100 : null} date={last?.trade_date} />
      <KpiStrip items={[
        { label: <>规模<InfoDot k="aum" /></>, value: big(p.aum), sub: "美元" },
        { label: <>一年费率<InfoDot k="expense_ratio" /></>, value: p.expense_ratio != null ? `${p.expense_ratio}%` : "—" },
        { label: "今年回报", value: p.ytd_return != null ? `${p.ytd_return > 0 ? "+" : ""}${p.ytd_return.toFixed(1)}%` : "—" },
        { label: "三年平均每年", value: pct(p.three_year_return) },
      ]} />
      <UsKline ticker={ticker} />
      <Split side={
        <>
          {sectors.length > 0 && <Panel title={`最偏${SECTOR_CN[sectors[0].sector] ?? sectors[0].sector}`} sub="各行业占多少"><HBars rows={sectors.map((s) => ({ key: s.sector, label: SECTOR_CN[s.sector] ?? s.sector, value: s.weight * 100 }))} fmt={(v) => `${v.toFixed(1)}%`} /></Panel>}
          <Panel title="其他"><Facts rows={[...ASSET.filter(([k]) => (p.asset_classes?.[k] ?? 0) > 0.0005).map(([k, l]) => [`${l}占比`, pct(p.asset_classes![k])] as [string, string]), [<>股息率<InfoDot k="div_yield" /></>, pct(p.yield)], [<>跟大盘的联动<InfoDot k="beta" /></>, p.beta3?.toFixed(2)]]} /></Panel>
        </>
      }>
        <Panel title={top.length ? `前 ${top.length} 只股票占 ${(sum * 100).toFixed(0)}%` : "持仓"}>
          {top.length ? <HBars rows={top.map((h) => ({ key: h.symbol, label: h.name || h.symbol, value: h.weight * 100, sub: h.symbol }))} fmt={(v) => `${v.toFixed(1)}%`} labelWidth="14em" /> : <p className="text-sm text-muted-foreground">没有持仓明细，债券和商品类的 ETF 常常不给。</p>}
        </Panel>
        {(p.cn_intro || p.overview) && <Panel title="这只 ETF 是什么"><Intro raw={p.overview} parts={[["是什么", p.cn_intro?.what], ["跟踪什么", p.cn_intro?.tracks], ["持仓特点", p.cn_intro?.holdings], ["适合谁", p.cn_intro?.fit], ["风险", p.cn_intro?.risk]]} /></Panel>}
      </Split>
    </div>
  );
}
