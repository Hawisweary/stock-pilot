"use client";

// 实验记录:左边挑一个实验,右边看它每种做法两段的结果、规则和现在怎么用。数据是实验账本的快照
import { useState } from "react";
import Link from "next/link";
import { KpiStrip, Panel, Switch } from "@/components/PageShell";
import { zh } from "@/lib/zh";

type View = { key: string; label: string; unit: string; threshold: number | null };
type Variant = { name: string; passed: boolean; values: Record<string, (number | null)[]> };
export type Experiment = {
  id: string; version: number; date: string; title: string; group: string; outcome: "通过" | "部分通过" | "没通过" | "只测量"; tried: number;
  rule: string; result: string; next: string; periods: { train: string[]; valid: string[] }; views: View[]; variants: Variant[];
};
export type Pick = { name: string; segment: "train" | "valid"; net_excess_ann_pct: number; net_excess_t: number; by_start_min: number; by_start_max: number; turnover: number; ic: number };
export type Log = {
  asof: string; experiments: Experiment[]; final_uses: number; final_from: string;
  totals: { experiments: number; variants: number; passed: number };
  baseline: { id: string; deciles: Record<"train" | "valid", { start: string; end: string; excess_ann_pct: number[]; t: number[] }>; picks: Pick[] };
};

const GROUPS = ["选股", "因子", "仓位和风控", "美股"];
const color = (ok: boolean) => (ok ? "var(--primary)" : "var(--muted-foreground)");
export const signed = (v: number | null | undefined, digits = 1) => {
  if (v == null) return "—";
  const t = Math.abs(v).toFixed(digits);
  return `${Number(t) === 0 ? "" : v > 0 ? "+" : "−"}${t}`;
};
export const span = (p: string[]) => `${p[0].slice(0, 7)} 到 ${p[1].slice(0, 7)}`;

/** 空心 = 前一段,实心 = 后一段 */
export function SegLegend() {
  return (
    <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
      <span className="inline-flex items-center gap-1"><i className="h-2.5 w-2.5 rounded-full border-2 border-foreground/60" />前一段</span>
      <span className="inline-flex items-center gap-1"><i className="h-2.5 w-2.5 rounded-full bg-foreground/60" />后一段</span>
    </span>
  );
}

/** 每种做法一行,两段各一个点,连成线;虚线 = 门槛 */
function SegDots({ e, view }: { e: Experiment; view: View }) {
  const all = e.variants.flatMap((v) => v.values[view.key]).filter((x): x is number => x != null);
  const lo0 = Math.min(0, ...all), hi0 = Math.max(0, view.threshold ?? 0, ...all), pad = (hi0 - lo0 || 1) * 0.06;
  const X = (v: number) => ((v - lo0 + pad) / (hi0 - lo0 + 2 * pad)) * 100;
  const digits = view.key === "sharpe" || view.key === "spread" ? 2 : 1;
  const cols = "grid grid-cols-[minmax(0,1fr)_3.5rem_3.5rem] items-center gap-x-3 sm:grid-cols-[minmax(0,14.5rem)_minmax(0,1fr)_3.5rem_3.5rem]";
  return (
    <div className="text-[13px]">
      <div className={`${cols} pb-1 text-xs text-muted-foreground`}>
        <span className="max-sm:hidden" />
        <span className="relative h-4">
          <span className="absolute -translate-x-1/2" style={{ left: `${X(0)}%` }}>0</span>
          {view.threshold != null && <span className="absolute -translate-x-1/2 whitespace-nowrap" style={{ left: `${X(view.threshold)}%` }}>门槛 {view.threshold}</span>}
        </span>
        <span className="text-right">前一段</span><span className="text-right">后一段</span>
      </div>
      {e.variants.map((v) => {
        const [a, b] = v.values[view.key];
        const xs = [a, b].filter((x): x is number => x != null).map(X);
        return (
          <div key={v.name} className={`${cols} border-t border-border py-1`}>
            <span className={`max-sm:col-span-3 sm:truncate ${v.passed ? "font-medium text-primary" : ""}`} title={zh(v.name)}>{zh(v.name)}</span>
            <span className="relative h-6">
              <i className="absolute inset-y-0 border-l border-foreground/20" style={{ left: `${X(0)}%` }} />
              {view.threshold != null && <i className="absolute inset-y-0 border-l border-dashed border-foreground/40" style={{ left: `${X(view.threshold)}%` }} />}
              {xs.length === 2 && <i className="absolute top-1/2 h-px bg-foreground/25" style={{ left: `${Math.min(...xs)}%`, width: `${Math.abs(xs[0] - xs[1])}%` }} />}
              {[a, b].map((x, i) => x != null && (
                <i key={i} title={`${i ? "后" : "前"}一段 ${signed(x, digits)}${view.unit}`} className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2"
                  style={{ left: `${X(x)}%`, borderColor: color(v.passed), background: i ? color(v.passed) : "var(--background)" }} />
              ))}
            </span>
            <span className="num text-right text-muted-foreground">{signed(a, digits)}</span>
            <span className="num text-right">{signed(b, digits)}</span>
          </div>
        );
      })}
    </div>
  );
}

function Detail({ e }: { e: Experiment }) {
  const [key, setKey] = useState(e.views[0].key);
  const view = e.views.find((v) => v.key === key) ?? e.views[0];
  const n = e.variants.filter((v) => v.passed).length;
  return (
    <Panel title={`${zh(e.title)}：${e.tried} 种${e.outcome === "只测量" ? "策略" : `做法，${n ? `${n} 种过了门槛` : "都没过门槛"}`}`} sub={`${zh(e.rule)}。`}>
      <div className="mb-3 flex flex-wrap items-center gap-x-5 gap-y-2">
        {e.views.length > 1
          ? <Switch label="看哪个数" options={e.views.map((v) => ({ id: v.key, label: zh(v.label) + (v.unit ? `（${v.unit}）` : "") }))} value={view.key} onChange={setKey} />
          : <span className="text-[13px]">{zh(view.label)}（{view.unit}）</span>}
        <SegLegend />
      </div>
      <SegDots e={e} view={view} />
      {e.tried > e.variants.length && <p className="mt-2 text-xs text-muted-foreground">只列前一段最强的 {e.variants.length} 种，共试了 {e.tried} 种。</p>}
      <dl className="mt-5 grid grid-cols-[5.5em_minmax(0,1fr)] gap-x-3 gap-y-2 text-sm leading-relaxed">
        <dt className="text-muted-foreground">结果</dt><dd>{zh(e.result)}</dd>
        <dt className="text-muted-foreground">现在怎么办</dt><dd>{zh(e.next)}</dd>
        <dt className="text-muted-foreground">时间</dt>
        <dd className="text-muted-foreground">前一段 {span(e.periods.train)}，后一段 {span(e.periods.valid)}。{e.date} 登记{e.version > 1 ? `，第 ${e.version} 版` : ""}</dd>
      </dl>
    </Panel>
  );
}

export function ExperimentLog({ d, picked, onPick }: { d: Log; picked: string | null; onPick: (id: string) => void }) {
  const cur = d.experiments.find((e) => e.id === picked) ?? d.experiments[0];
  const good = d.experiments.filter((e) => e.outcome.endsWith("通过") && e.outcome !== "没通过");
  const pick = (id: string) => {
    onPick(id);
    if (window.innerWidth < 1024) document.getElementById("exp-detail")?.scrollIntoView({ behavior: "smooth" });
  };
  return (
    <>
      <KpiStrip items={[
        { label: "做过的实验", value: d.totals.experiments, sub: `记到 ${d.asof}` },
        { label: "试过的做法", value: d.totals.variants, sub: "没成的也都留着" },
        { label: "过了门槛的做法", value: <span className="text-primary">{d.totals.passed}</span>, sub: `来自 ${good.length} 个实验` },
        { label: "最终检验段用过", value: `${d.final_uses} 次`, sub: `${d.final_from.slice(0, 7)} 以后的数据锁着，只能用来做最后确认` },
      ]} />
      <div className="grid grid-cols-[minmax(0,1fr)] gap-x-10 lg:grid-cols-[290px_minmax(0,1fr)]">
        <nav aria-label="实验" className="mb-8 min-w-0">
          {GROUPS.map((g) => {
            const list = d.experiments.filter((e) => e.group === g);
            return list.length > 0 && (
              <div key={g} className="mb-5">
                <h2 className="mb-1 px-2 text-[13px] text-muted-foreground">{g}</h2>
                {list.map((e) => (
                  <button key={e.id} type="button" aria-pressed={e.id === cur.id} onClick={() => pick(e.id)}
                    className="block w-full rounded-lg px-2 py-2 text-left text-sm transition-colors hover:bg-[var(--glass-sel)] aria-pressed:bg-[var(--glass-sel)] aria-pressed:font-medium">
                    {zh(e.title)}
                    <span className="mt-1 flex items-center gap-[3px]" aria-label={`${e.tried} 种做法，${e.variants.filter((v) => v.passed).length} 种过了门槛`}>
                      {e.variants.map((v) => <i key={v.name} className="h-1.5 w-3 min-w-0 shrink rounded-full" style={{ background: v.passed ? "var(--primary)" : "color-mix(in srgb, var(--muted-foreground) 35%, transparent)" }} />)}
                      <span className="ml-1.5 shrink-0 whitespace-nowrap text-xs font-normal text-muted-foreground">{e.outcome}</span>
                    </span>
                  </button>
                ))}
              </div>
            );
          })}
          <p className="px-2 text-xs text-muted-foreground">一小格是一种做法，蓝色过了门槛。跨资产、择时的结论在<Link href="/research" className="text-primary hover:underline">研究结论</Link>。</p>
        </nav>
        <div id="exp-detail" className="min-w-0 scroll-mt-20"><Detail key={cur.id} e={cur} /></div>
      </div>
    </>
  );
}
