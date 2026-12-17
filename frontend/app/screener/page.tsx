"use client";

// 筛选器:左边定条件,改了马上生效;右边看结果。现成的几套条件放在最上面
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { X } from "lucide-react";
import { PageHeader, Panel, Switch } from "@/components/PageShell";
import { exportCsv } from "@/lib/csvExport";

type Range = { min?: number; max?: number };
const DIMS = [
  ["score", "综合分"], ["fundamental_score", "基本面"], ["quality_score", "质量"], ["val_score", "估值"], ["technical_score", "技术面"], ["capital_score", "资金面"],
  ["industry_score", "行业景气"], ["policy_score", "政策面"], ["sentiment_score", "新闻面"], ["mood_score", "情绪面"], ["market_env_score", "大盘环境"],
] as const;
type Dim = (typeof DIMS)[number][0];
const MAIN = 6;  // 前几个直接摆出来,其余收着

type Query = Partial<Record<Dim, Range>> & { industries?: string[]; veto_status?: string[]; exclude_veto?: boolean; sort_by?: string; sort_dir?: "asc" | "desc"; limit: number; offset: number };
type Row = { stock_id: number; code: string; name: string; industry_sw: string | null; industry: string | null; veto_status: string | null } & Record<Dim, number | null>;
type Preset = { id: string; label: string; desc: string; query: Partial<Query> };
type Veto = "all" | "ok" | "bad";

const START: Query = { sort_by: "score", sort_dir: "desc", limit: 100, offset: 0 };
const clean = (s: string) => s.replace(/[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{FE0F}\u{200D}]/gu, "").trim();
const heat = (v: number) => `color-mix(in oklab, var(--primary) ${(Math.max(0, Math.min(1, (v - 30) / 60)) * 46).toFixed(0)}%, transparent)`;
const btn = "rounded-full border border-border px-3.5 py-1.5 text-sm hover:border-primary hover:text-primary disabled:opacity-50";
const say = (r: Range) => (r.min != null && r.max != null && r.max < 100 ? `${r.min} 到 ${r.max}` : r.max != null && r.max < 100 ? `不超过 ${r.max}` : `${r.min} 以上`);

function DualRange({ label, value, onChange }: { label: string; value?: Range; onChange: (v?: Range) => void }) {
  const lo = value?.min ?? 0, hi = value?.max ?? 100;
  const set = (a: number, b: number) => onChange(a <= 0 && b >= 100 ? undefined : { min: a, max: b });
  return (
    <div className="text-sm">
      <div className="flex justify-between"><span className={value ? "font-medium text-primary" : ""}>{label}</span><span className="num text-xs text-muted-foreground">{value ? `${lo}–${hi}` : "不限"}</span></div>
      <div className="relative mt-0.5 h-5">
        <i className="absolute inset-x-0 top-1/2 h-1 -translate-y-1/2 rounded-full bg-foreground/10" />
        {value && <i className="absolute top-1/2 h-1 -translate-y-1/2 rounded-full bg-primary" style={{ left: `${lo}%`, right: `${100 - hi}%` }} />}
        <input type="range" className="afr-range" min={0} max={100} step={5} value={lo} aria-label={`${label}最低分`} onChange={(e) => set(Math.min(Number(e.target.value), hi - 5), hi)} />
        <input type="range" className="afr-range" min={0} max={100} step={5} value={hi} aria-label={`${label}最高分`} onChange={(e) => set(lo, Math.max(Number(e.target.value), lo + 5))} />
      </div>
    </div>
  );
}

export default function ScreenerPage() {
  const [q, setQ] = useState<Query>(START);
  const [preset, setPreset] = useState<string | null>(null);
  const [rows, setRows] = useState<Row[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [state, setState] = useState<"load" | "ok" | "err">("load");
  const [inds, setInds] = useState<string[]>([]);
  const [presets, setPresets] = useState<Preset[]>([]);
  const seq = useRef(0);

  useEffect(() => {
    fetch("/api/screener/industries").then((r) => r.json()).then((d) => setInds(d.industries ?? [])).catch(() => {});
    fetch("/api/screener/presets").then((r) => r.json()).then((d) => setPresets(d.presets ?? [])).catch(() => {});
  }, []);
  // 条件一变就重查;拖滑块时等停下来再查
  useEffect(() => {
    const n = ++seq.current;
    const t = setTimeout(() => {
      setState("load");
      fetch("/api/screener/query", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(q) })
        .then((r) => (r.ok ? r.json() : Promise.reject()))
        .then((d) => { if (n === seq.current) { setRows(d.results ?? []); setTotal(d.total ?? 0); setState("ok"); } })
        .catch(() => { if (n === seq.current) setState("err"); });
    }, 300);
    return () => clearTimeout(t);
  }, [q]);

  const edit = (p: Partial<Query>) => { setPreset(null); setQ((s) => ({ ...s, ...p, offset: 0 })); };
  const usePreset = (p: Preset) => {
    if (preset === p.id) { setPreset(null); setQ(START); return; }
    setPreset(p.id); setQ({ ...START, ...p.query });
  };
  const sortBy = (k: Dim) => setQ((s) => ({ ...s, offset: 0, sort_by: k, sort_dir: s.sort_by === k && s.sort_dir === "desc" ? "asc" : "desc" }));
  const veto: Veto = q.exclude_veto ? "ok" : q.veto_status?.length ? "bad" : "all";
  const said = [
    ...DIMS.filter(([k]) => q[k]).map(([k, l]) => `${l} ${say(q[k]!)}`),
    ...(q.industries?.length ? [q.industries.join("、")] : []),
    ...(veto === "ok" ? ["去掉要回避和减仓的"] : veto === "bad" ? ["只看要回避和减仓的"] : []),
  ];
  const extra = DIMS.slice(MAIN).some(([k]) => q[k]);

  const download = () => exportCsv(`screener_${new Date().toISOString().slice(0, 10)}.csv`, ["代码", "名称", "行业", ...DIMS.map(([, l]) => l), "状态"],
    rows.map((r) => [r.code, r.name, r.industry_sw ?? r.industry ?? "", ...DIMS.map(([k]) => r[k]?.toFixed(1) ?? ""), r.veto_status === "exclude" ? "回避" : r.veto_status === "reduce" ? "减仓" : "正常"]));

  return (
    <div>
      <PageHeader />
      {presets.length > 0 && (
        <div className="mb-7">
          <div className="flex flex-wrap items-center gap-2">
            <span className="mr-1 text-sm text-muted-foreground">现成的条件</span>
            {presets.map((p) => (
              <button key={p.id} type="button" aria-pressed={preset === p.id} onClick={() => usePreset(p)} title={p.desc}
                className="rounded-full border border-border px-3.5 py-1.5 text-sm hover:border-primary hover:text-primary aria-pressed:border-primary aria-pressed:bg-primary/10 aria-pressed:font-medium aria-pressed:text-primary">{clean(p.label)}</button>
            ))}
          </div>
        </div>
      )}

      <div className="grid grid-cols-[minmax(0,1fr)] gap-x-9 lg:grid-cols-[230px_minmax(0,1fr)]">
        <aside className="mb-8 space-y-4 lg:border-r lg:border-border lg:pr-7">
          <div className="grid grid-cols-2 gap-x-7 gap-y-3 sm:grid-cols-3 lg:grid-cols-1">
            {DIMS.slice(0, MAIN).map(([k, l]) => <DualRange key={k} label={l} value={q[k]} onChange={(v) => edit({ [k]: v })} />)}
          </div>
          <details open={extra || undefined} className="text-sm">
            <summary className="cursor-pointer text-muted-foreground hover:text-foreground">另外 {DIMS.length - MAIN} 个维度</summary>
            <div className="mt-3 grid grid-cols-2 gap-x-7 gap-y-3 sm:grid-cols-3 lg:grid-cols-1">
              {DIMS.slice(MAIN).map(([k, l]) => <DualRange key={k} label={l} value={q[k]} onChange={(v) => edit({ [k]: v })} />)}
            </div>
          </details>
          <div className="text-sm">
            <select value="" onChange={(e) => e.target.value && edit({ industries: [...new Set([...(q.industries ?? []), e.target.value])] })} aria-label="加一个行业" className="w-full rounded-lg border border-border bg-[var(--glass)] px-2.5 py-1.5">
              <option value="">{q.industries?.length ? "再加一个行业" : "行业不限"}</option>
              {inds.filter((i) => !q.industries?.includes(i)).map((i) => <option key={i} value={i}>{i}</option>)}
            </select>
            {!!q.industries?.length && (
              <ul className="mt-2 flex flex-wrap gap-1.5">{q.industries.map((i) => (
                <li key={i}><button type="button" aria-label={`去掉${i}`} onClick={() => { const n = q.industries!.filter((x) => x !== i); edit({ industries: n.length ? n : undefined }); }} className="inline-flex items-center gap-1 rounded-full bg-primary/10 px-2.5 py-1 text-[13px] text-primary">{i}<X className="h-3 w-3" /></button></li>
              ))}</ul>
            )}
          </div>
          <div className="text-sm">
            <div className="mb-1.5">要回避和减仓的股票</div>
            <Switch<Veto> label="要回避和减仓的股票" value={veto} onChange={(v) => edit({ exclude_veto: v === "ok", veto_status: v === "bad" ? ["reduce", "exclude"] : undefined })}
              options={[{ id: "all", label: "不管" }, { id: "ok", label: "去掉" }, { id: "bad", label: "只看" }]} />
          </div>
          {said.length > 0 && <button type="button" onClick={() => { setPreset(null); setQ(START); }} className="text-sm text-primary hover:underline">清掉全部条件</button>}
        </aside>

        <Panel
          title={state === "err" ? "这次没查成" : total == null ? "在查" : said.length ? `${total.toLocaleString("zh-CN")} 只股票符合` : `全部 ${total.toLocaleString("zh-CN")} 只股票`}
          sub={state === "err" ? "后端没回应，动一下条件会再试" : said.length ? said.join("，") : "在左边定条件，或者用一套现成的"}
          actions={
            <span className="ml-auto flex flex-wrap gap-2">
              {q.score?.min != null && <Link href={`/backtest?strategy=composite&min_score=${q.score.min}&from_screener=1`} title="回测只带上综合分的最低分，其他条件带不过去" className={btn}>回测综合分 {q.score.min} 以上</Link>}
              <button type="button" onClick={download} disabled={!rows.length} className={btn}>导出这页</button>
            </span>
          }
        >
          <div className={`max-h-[78vh] overflow-auto transition-opacity ${state === "load" ? "opacity-50" : ""}`}>
            <table className="w-full min-w-[900px] border-separate border-spacing-0 text-[13px]">
              <thead className="sticky top-0 z-10 bg-background/70 backdrop-blur-md">
                <tr className="text-xs text-muted-foreground [&>th]:border-b [&>th]:border-border [&>th]:pb-2 [&>th]:pt-1 [&>th]:font-normal">
                  <th className="text-left max-lg:sticky max-lg:left-0 max-lg:bg-background">股票</th><th className="text-left">行业</th>
                  {DIMS.map(([k, l]) => (
                    <th key={k} className="text-center" aria-sort={q.sort_by === k ? (q.sort_dir === "desc" ? "descending" : "ascending") : undefined}>
                      <button type="button" onClick={() => sortBy(k)} className={`whitespace-nowrap ${q.sort_by === k ? "font-medium text-foreground" : "hover:text-foreground"}`}>{l}{q.sort_by === k ? (q.sort_dir === "desc" ? " ↓" : " ↑") : ""}</button>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.stock_id} className="[&>td]:border-b [&>td]:border-[var(--hair)]">
                    <td className="whitespace-nowrap py-2 pr-3 max-lg:sticky max-lg:left-0 max-lg:bg-background">
                      <Link href={`/stocks/${r.code}`} className="hover:text-primary hover:underline">{r.name}</Link> <span className="num text-xs text-muted-foreground">{r.code}</span>
                      {r.veto_status && r.veto_status !== "ok" && <span className="ml-1.5 text-xs text-amber-700 dark:text-amber-500">{r.veto_status === "exclude" ? "要回避" : "建议减仓"}</span>}
                    </td>
                    <td className="whitespace-nowrap pr-3 text-muted-foreground">{r.industry_sw ?? r.industry ?? "—"}</td>
                    {DIMS.map(([k]) => <td key={k} className={`num text-center ${k === "score" ? "font-semibold" : ""}`} style={r[k] == null ? undefined : { background: heat(r[k]!) }}>{r[k]?.toFixed(0) ?? "—"}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
            {state === "ok" && !rows.length && <p className="py-10 text-center text-sm text-muted-foreground">没有符合的股票，把条件放宽一点。</p>}
          </div>
          {total != null && total > q.limit && (
            <div className="mt-3 flex items-center justify-between text-[13px] text-muted-foreground">
              <span className="num">第 {q.offset + 1} 到 {Math.min(q.offset + q.limit, total)} 只</span>
              <span className="flex gap-2">
                <button type="button" disabled={q.offset === 0} onClick={() => setQ((s) => ({ ...s, offset: Math.max(0, s.offset - s.limit) }))} className="rounded-lg border border-border px-3 py-1 hover:bg-[var(--glass-sel)] disabled:opacity-40">上一页</button>
                <button type="button" disabled={q.offset + q.limit >= total} onClick={() => setQ((s) => ({ ...s, offset: s.offset + s.limit }))} className="rounded-lg border border-border px-3 py-1 hover:bg-[var(--glass-sel)] disabled:opacity-40">下一页</button>
              </span>
            </div>
          )}
        </Panel>
      </div>
    </div>
  );
}
