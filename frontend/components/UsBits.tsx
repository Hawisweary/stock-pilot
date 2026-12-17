"use client";

// 美股个股页和美股 ETF 页共用:页头、K 线、一列列事实。美股习惯涨绿跌红
import { useEffect, useState } from "react";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { Panel, Switch } from "@/components/PageShell";
import { KLineChart } from "@/components/KLineChart";
import { Chg } from "@/components/QuoteTable";

/** 详情页页头:返回、名称、代码,右边是价格 */
export function QuoteHead({ back, backLabel, name, meta, price, chg, greenUp, date }: {
  back: string; backLabel: string; name: string; meta: (string | null | undefined)[]; price: string; chg: number | null; greenUp?: boolean; date?: string;
}) {
  return (
    <header className="mb-7">
      <Link href={back} className="mb-3 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"><ArrowLeft className="h-4 w-4" />{backLabel}</Link>
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-2">
        <div>
          <h1 className="text-[28px] font-bold leading-tight tracking-tight">{name}</h1>
          <p className="mt-1 text-sm text-muted-foreground">{meta.filter(Boolean).join("，")}</p>
        </div>
        <div className="sm:text-right">
          <div className="num text-[28px] font-semibold leading-tight">{price}</div>
          <p className="num text-sm"><Chg v={chg} greenUp={greenUp} />{date && <span className="ml-2 text-muted-foreground">{date}</span>}</p>
        </div>
      </div>
    </header>
  );
}

/** 一列“名称:数值”,没有值的不列 */
export function Facts({ rows, className = "" }: { rows: [React.ReactNode, React.ReactNode][]; className?: string }) {
  return (
    <dl className={`text-sm ${className}`}>
      {rows.filter(([, v]) => v != null && v !== "" && v !== "—").map(([k, v], i) => (
        <div key={i} className="flex items-baseline justify-between gap-4 border-b border-[var(--hair)] py-2"><dt className="shrink-0 text-muted-foreground">{k}</dt><dd className="min-w-0 text-right">{v}</dd></div>
      ))}
    </dl>
  );
}

/** 中文介绍:几段小标题 + 正文,英文原文折叠 */
export function Intro({ parts, raw }: { parts: [string, string | undefined][]; raw?: string | null }) {
  const have = parts.filter(([, v]) => v);
  if (!have.length) return raw ? <p className="max-w-[70ch] text-sm leading-relaxed">{raw}</p> : <p className="text-sm text-muted-foreground">还没有介绍。</p>;
  return (
    <div className="text-sm">
      {have.map(([k, v]) => (
        <div key={k} className="grid gap-x-6 gap-y-0.5 border-b border-[var(--hair)] py-2.5 sm:grid-cols-[6em_minmax(0,70ch)]"><b className="font-medium">{k}</b><span className="leading-relaxed">{v}</span></div>
      ))}
      {raw && <details className="mt-3"><summary className="cursor-pointer text-muted-foreground hover:text-foreground">英文原文</summary><p className="mt-2 max-w-[70ch] leading-relaxed text-muted-foreground">{raw}</p></details>}
      <p className="mt-3 text-xs text-muted-foreground">中文介绍是 AI 写的，可能有错，不是投资建议。</p>
    </div>
  );
}

type Bar = { trade_date: string; open: number; high: number; low: number; close: number; volume: number | null };
type Freq = "D" | "W" | "M" | "Y";
// 一开始看最近多少根:日线约半年,周线约两年半,月线约八年,年线全部
const FIRST: Record<Freq, number | undefined> = { D: 130, W: 130, M: 96, Y: undefined };

export function UsKline({ ticker }: { ticker: string }) {
  const [freq, setFreq] = useState<Freq>("D");
  const [adjust, setAdjust] = useState(true);
  const [bars, setBars] = useState<Bar[] | null>(null);
  useEffect(() => {
    let on = true;
    fetch(`/api/us/${ticker}/klines?freq=${freq}&adjust=${adjust}`).then((r) => r.json()).then((j) => { if (on) setBars(j.bars ?? []); }).catch(() => { if (on) setBars([]); });
    return () => { on = false; };
  }, [ticker, freq, adjust]);
  return (
    <Panel glass title="走势图" sub="涨绿跌红。可以拖动和缩放"
      actions={
        <span className="ml-auto flex flex-wrap gap-2">
          <Switch label="价格要不要复权" value={adjust ? 1 : 0} onChange={(v) => setAdjust(v === 1)} options={[{ id: 1, label: "复权" }, { id: 0, label: "原价" }]} />
          <Switch<Freq> label="K 线周期" value={freq} onChange={setFreq} options={[{ id: "D", label: "日线" }, { id: "W", label: "周线" }, { id: "M", label: "月线" }, { id: "Y", label: "年线" }]} />
        </span>
      }>
      {bars && bars.length > 1
        ? <KLineChart data={bars.map((b) => ({ date: b.trade_date, open: b.open, high: b.high, low: b.low, close: b.close, volume: b.volume ?? undefined }))} height={420} initialVisibleBars={FIRST[freq]} greenUp />
        : <p className="grid h-[420px] place-items-center text-sm text-muted-foreground">{bars ? "还没有行情。" : "加载中…"}</p>}
    </Panel>
  );
}
