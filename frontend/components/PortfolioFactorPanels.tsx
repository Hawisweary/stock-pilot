"use client";

// 组合的赚亏和波动拆成几块:大盘 / 风格 / 行业 / 个股自己。WhereMoney 放“赚在哪”,WhereRisk 放“风险”
import { useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";
import { SimpleLines } from "@/components/SimpleLines";
import { tone } from "@/components/backtest/fmt";
import { api } from "@/lib/api";
import type { FactorAttribution } from "@/types/beta";

const pp = (v: number, d = 1) => `${v > 0 ? "+" : ""}${v.toFixed(d)}`;

function useAttribution(pid: number) {
  const [d, setD] = useState<FactorAttribution | "err" | null>(null);
  useEffect(() => {
    let on = true;
    setD(null);
    api.portfolioFactorAttribution(pid).then((r) => on && setD(r)).catch(() => on && setD("err"));
    return () => { on = false; };
  }, [pid]);
  return d;
}

const HINT: Record<string, string> = {
  market: "全市场一起涨跌带来的",
  style: "偏爱某类股票带来的，比如小市值、波动大",
  industry: "押中或押错行业",
  specific: "去掉上面三样，剩下的才是选股",
  trading: "买入卖出那天，成交价到收盘的涨跌和手续费",
};

export function WhereMoney({ pid }: { pid: number }) {
  const d = useAttribution(pid);
  if (!d) return <div className="mb-9 h-64 animate-pulse rounded-xl bg-[var(--hair)]" />;
  if (d === "err" || d.pending || !d.parts) return <p className="mb-9 text-sm text-muted-foreground">{d === "err" ? "赚亏拆分现在取不到，稍后再来看。" : `赚亏拆分还没有：${d.pending}。`}</p>;

  const total = d.total_pp!;
  const main = [...d.parts].sort((a, b) => (total >= 0 ? b.pp - a.pp : a.pp - b.pp))[0];
  const spec = d.parts.find((p) => p.id === "specific")!.pp;
  const sure = d.specific_t != null && Math.abs(d.specific_t) >= 2;
  // 瀑布:每一块从上一块的终点接着走
  let run = 0;
  const steps = d.parts.map((p) => { const from = run; run += p.pp; return { ...p, from, to: run }; });
  const lo = Math.min(0, ...steps.map((s) => s.to)), hi = Math.max(0, ...steps.map((s) => s.to)), span = hi - lo || 1;
  const x = (v: number) => ((v - lo) / span) * 100;
  const bar = (a: number, b: number) => ({ left: `${x(Math.min(a, b))}%`, width: `${Math.max(0.4, Math.abs(x(a) - x(b)))}%` });
  const maxStyle = Math.max(0.01, ...d.styles!.map((s) => Math.abs(s.pp)));
  const zOf = new Map(d.risk?.styles.map((s) => [s.id, s.z]));
  const t = d.trading!;

  return (
    <Panel
      title={`${total >= 0 ? "赚" : "亏"}的 ${Math.abs(total).toFixed(1)}% 里，${total >= 0 ? "出力" : "拖累"}最大的是${main.name}，${pp(main.pp)}`}
      sub={`选股本身${spec >= 0 ? "赚了" : "亏了"} ${Math.abs(spec).toFixed(1)} 个百分点，${sure ? "已经不像是运气" : `才 ${d.days} 个交易日，还分不清是本事还是运气`}`}
      source={`从 ${d.start} 算到 ${d.as_of}`}>
      <div className="@container max-w-[860px]">
        {steps.map((s) => (
          <div key={s.id} className="grid grid-cols-[6em_minmax(0,1fr)_4em] items-center gap-x-3 py-1.5 text-sm @2xl:grid-cols-[6em_minmax(0,1fr)_4em_19em]">
            <span title={HINT[s.id]}>{s.name}</span>
            <span className="relative h-4">
              <i className="absolute inset-y-[-6px] w-px bg-border" style={{ left: `${x(0)}%` }} />
              <i className={`absolute inset-y-0 rounded-sm ${s.pp >= 0 ? "bg-up" : "bg-down"}`} style={bar(s.from, s.to)} />
            </span>
            <span className={`num text-right ${tone(s.pp)}`}>{pp(s.pp)}</span>
            <span className="hidden text-xs text-muted-foreground @2xl:block">{HINT[s.id]}</span>
          </div>
        ))}
        <div className="grid grid-cols-[6em_minmax(0,1fr)_4em] items-center gap-x-3 border-t border-border py-2 text-sm font-medium @2xl:grid-cols-[6em_minmax(0,1fr)_4em_19em]">
          <span>合计</span>
          <span className="relative h-4"><i className="absolute inset-y-0 rounded-sm bg-foreground/60" style={bar(0, total)} /></span>
          <span className={`num text-right ${tone(total)}`}>{pp(total)}</span>
          <span className="hidden text-xs font-normal text-muted-foreground @2xl:block">单位都是百分点，占初始资金</span>
        </div>
      </div>

      <details className="@container mt-3 text-[13px]">
        <summary className="cursor-pointer select-none text-muted-foreground hover:text-foreground">细看：偏爱哪类股票、走势、手续费</summary>
        <div className="mt-4 grid gap-x-10 gap-y-6 @3xl:grid-cols-2">
          <div>
            <h3 className="mb-1 font-medium">偏爱这类股票，赚亏多少</h3>
            {d.styles!.map((s) => (
              <div key={s.id} className="grid grid-cols-[8.5em_minmax(0,1fr)_3.5em_5em] items-center gap-x-2 py-1">
                <span className="truncate">{s.name}</span>
                <span className="relative h-2.5">
                  <i className="absolute inset-y-[-5px] left-1/2 w-px bg-border" />
                  <i className={`absolute inset-y-0 ${s.pp >= 0 ? "left-1/2 rounded-r-full bg-up" : "right-1/2 rounded-l-full bg-down"}`} style={{ width: `${(Math.abs(s.pp) / maxStyle) * 50}%` }} />
                </span>
                <span className={`num text-right ${tone(s.pp)}`}>{pp(s.pp)}</span>
                <span className="text-right text-xs text-muted-foreground">{lean(zOf.get(s.id))}</span>
              </div>
            ))}
            <p className="mt-1 text-xs text-muted-foreground">最右一列是现在的持仓和大盘比，偏向哪一边</p>
          </div>
          <div>
            <h3 className="mb-1 font-medium">选股本身和总赚亏的走势</h3>
            <SimpleLines data={d.curve!} lines={[{ key: "total", name: "总的", color: "var(--muted-foreground)" }, { key: "specific", name: "选股", color: "var(--primary)" }]} fmt={(v) => v.toFixed(0)} height={190} right={72} refAt={0} />
          </div>
        </div>
        <p className="mt-3 text-muted-foreground">
          买卖当天里，成交价到收盘的涨跌 {pp(t.intraday)}，手续费 {pp(t.fees)}{Math.abs(t.wrong_price) >= 0.05 && <>，早期按前一天价格记账 {pp(t.wrong_price)}（12 月 5 日已修好，旧成交不改）</>}。
          {d.industries!.length > 0 && <>行业里影响最大的：{d.industries!.slice(0, 3).map((i) => `${i.name} ${pp(i.pp)}`).join("，")}。</>}
        </p>
      </details>
    </Panel>
  );
}

const lean = (z?: number) => (z == null ? "" : Math.abs(z) < 0.3 ? "差不多" : `${Math.abs(z) >= 1 ? "很" : "稍"}偏${z > 0 ? "高" : "低"}`);

/** 暴露为负时怎么说 */
const OPPOSITE: Record<string, string> = { size: "小市值", value: "估值贵", div: "低股息", mom: "一年跌得多", rise20: "近 20 日跌得多", vol: "波动小", turn: "换手低" };
const SHARE = [
  { id: "market", name: "大盘", color: "color-mix(in oklab, var(--muted-foreground) 45%, transparent)" },
  { id: "style", name: "风格", color: "#d9a441" },
  { id: "industry", name: "行业", color: "color-mix(in oklab, var(--primary) 45%, transparent)" },
  { id: "specific", name: "个股自己", color: "var(--primary)" },
] as const;

export function WhereRisk({ pid }: { pid: number }) {
  const d = useAttribution(pid);
  if (!d || d === "err" || !d.risk) return null;
  const r = d.risk;
  const top = [...SHARE].sort((a, b) => r.share_pct[b.id] - r.share_pct[a.id])[0];
  const sum = SHARE.reduce((n, s) => n + Math.max(0, r.share_pct[s.id]), 0) || 1;
  const strong = r.styles.filter((s) => Math.abs(s.z) >= 0.5).sort((a, b) => Math.abs(b.z) - Math.abs(a.z)).slice(0, 3);
  return (
    <Panel title={`上下波动主要来自${top.name}`} source={`风险模型估计，按 ${d.as_of} 的持仓`}>
      <div className="flex h-5 max-w-[860px] gap-[2px] overflow-hidden rounded-md">
        {SHARE.map((s) => r.share_pct[s.id] > 0 && <i key={s.id} title={`${s.name} ${r.share_pct[s.id]}%`} style={{ width: `${(r.share_pct[s.id] / sum) * 100}%`, background: s.color }} />)}
      </div>
      <div className="mt-2 flex flex-wrap gap-x-6 gap-y-1 text-[13px]">
        {SHARE.map((s) => <span key={s.id}><i className="mr-1.5 inline-block h-2.5 w-2.5 rounded-sm" style={{ background: s.color }} />{s.name} <span className="num">{r.share_pct[s.id].toFixed(0)}%</span></span>)}
      </div>
      <p className="mt-2 text-sm text-muted-foreground">
        {strong.length > 0 ? `和大盘比，持仓明显偏向${strong.map((s) => s.z > 0 ? s.name : OPPOSITE[s.id] ?? s.name).join("、")}。` : "持仓风格和大盘差不多。"}
      </p>
    </Panel>
  );
}
