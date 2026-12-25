"use client";

// 策略体检:8 个只靠行情的策略,扣费后和整个股票池平均买比,再和同样只数的随便挑比。点一行看细节
import { useEffect, useState } from "react";
import { Panel, Split } from "@/components/PageShell";
import { signed, span } from "./ExperimentLog";

type Seg = { ann_pct: number; pool_ann_pct: number; net_excess_ann_pct: number; net_excess_t: number; max_dd_pct: number; gross_excess_ann_pct: number; p_random: number; random_band_pct: number[] };
type S = { id: string; name: string; rule: string; pass: boolean; beats_random: boolean; turnover: number; train: Seg; valid: Seg; nav: number[] };
type Data = { periods: Record<"train" | "valid", string[]>; months: string[]; pool: number[]; strategies: S[] };

const SEGS = [{ id: "train", label: "前一段" }, { id: "valid", label: "后一段" }] as const;
const FLOOR = 1, H = 300;
const money = (v: number) => (v < FLOOR ? "不到 1" : v.toFixed(0));

/** 对数坐标:每往下一大格就是只剩十分之一 */
function NavChart({ d, cur, pick }: { d: Data; cur: S; pick: (id: string) => void }) {
  const [at, setAt] = useState<number | null>(null);
  const n = d.months.length, hi = Math.max(...d.pool, ...d.strategies.flatMap((s) => s.nav)) * 1.15;
  const X = (i: number) => (i / (n - 1)) * 1000;
  const Y = (v: number) => (1 - Math.log(Math.max(v, FLOOR) / FLOOR) / Math.log(hi / FLOOR)) * H;
  const line = (xs: number[]) => {
    const end = xs.findIndex((v) => v < FLOOR), k = end < 0 ? xs.length : end + 1;
    return xs.slice(0, k).map((v, i) => `${i ? "L" : "M"}${X(i).toFixed(1)},${Y(v).toFixed(1)}`).join("");
  };
  const i = at ?? n - 1;
  const years = d.months.map((m, k) => ({ m, k })).filter(({ m }) => m.endsWith("-01") && Number(m.slice(0, 4)) % 2 === 0);
  return (
    <div>
      <div className="mb-2 flex flex-wrap gap-x-5 gap-y-1 text-[13px]">
        <span className="num text-muted-foreground">{d.months[i]}</span>
        <span className="inline-flex items-center gap-1.5"><i className="w-4 border-t-2 border-primary" />{cur.name} <b className="num font-semibold">{money(cur.nav[i])}</b> 块</span>
        <span className="inline-flex items-center gap-1.5"><i className="w-4 border-t-2 border-dashed border-foreground/70" />股票池平均 <b className="num font-semibold">{money(d.pool[i])}</b> 块</span>
        <span className="inline-flex items-center gap-1.5 text-muted-foreground"><i className="w-4 border-t-[1.5px] border-foreground/25" />其他策略</span>
      </div>
      <div className="relative ml-9" style={{ height: H }}
        onPointerMove={(e) => { const r = e.currentTarget.getBoundingClientRect(); setAt(Math.max(0, Math.min(n - 1, Math.round(((e.clientX - r.left) / r.width) * (n - 1))))); }}
        onPointerLeave={() => setAt(null)}>
        {[100, 10, 1].map((v) => (
          <div key={v} className="absolute inset-x-0 border-t border-border" style={{ top: Y(v) }}>
            <span className="num absolute -left-9 w-7 -translate-y-1/2 text-right text-xs text-muted-foreground">{v}</span>
          </div>
        ))}
        <svg viewBox={`0 0 1000 ${H}`} preserveAspectRatio="none" className="absolute inset-0 h-full w-full overflow-visible" role="img" aria-label={`当初 100 块，现在${cur.name}剩 ${money(cur.nav[n - 1])} 块，股票池平均 ${money(d.pool[n - 1])} 块`}>
          {d.strategies.filter((s) => s.id !== cur.id).map((s) => (
            <path key={s.id} d={line(s.nav)} fill="none" stroke="currentColor" className="cursor-pointer text-foreground/25 hover:text-foreground/60" strokeWidth={1.5} vectorEffect="non-scaling-stroke" onClick={() => pick(s.id)}><title>{s.name}</title></path>
          ))}
          <path d={line(d.pool)} fill="none" stroke="currentColor" className="text-foreground/70" strokeWidth={1.75} strokeDasharray="5 4" vectorEffect="non-scaling-stroke" />
          <path d={line(cur.nav)} fill="none" stroke="var(--primary)" strokeWidth={2.25} vectorEffect="non-scaling-stroke" />
        </svg>
        {at != null && <i className="pointer-events-none absolute inset-y-0 border-l border-foreground/30" style={{ left: `${X(at) / 10}%` }} />}
      </div>
      <div className="relative ml-9 mt-1 h-4 text-xs text-muted-foreground">
        {years.map(({ m, k }) => <span key={m} className="num absolute -translate-x-1/2" style={{ left: `${X(k) / 10}%` }}>{m.slice(0, 4)}</span>)}
      </div>
    </div>
  );
}

/** 灰带 = 随便挑里中间九成的结果,点 = 这个策略;超出范围就贴边画箭头 */
function Luck({ s }: { s: S }) {
  const lim = 24, X = (v: number) => ((Math.max(-lim, Math.min(lim, v)) + lim) / (2 * lim)) * 100;
  return (
    <div className="space-y-3 text-[13px]">
      {SEGS.map(({ id, label }) => {
        const g = s[id], v = g.gross_excess_ann_pct, [a, , b] = g.random_band_pct, better = Math.round((1 - g.p_random) * 100);
        return (
          <div key={id}>
            <div className="flex justify-between gap-2"><span>{label}</span><span className="text-muted-foreground">{better >= 99.5 ? "比几乎所有随便挑的都好" : better <= 0 ? "比几乎所有随便挑的都差" : `比 ${better}% 的随便挑好`}</span></div>
            <div className="relative mt-1 h-4" title={`每年 ${signed(v)}%，随便挑的九成在 ${signed(a)}% 到 ${signed(b)}% 之间`}>
              <i className="absolute inset-y-[5px] inset-x-0 rounded-full bg-[var(--hair)]" />
              <i className="absolute inset-y-[3px] rounded-full bg-foreground/25" style={{ left: `${X(a)}%`, width: `${X(b) - X(a)}%` }} />
              <i className="absolute inset-y-0 border-l border-foreground/40" style={{ left: "50%" }} />
              {Math.abs(v) > lim
                ? <span className="absolute top-1/2 -translate-y-1/2 bg-[var(--background)] px-0.5 text-xs font-semibold leading-none text-primary" style={v < 0 ? { left: 0 } : { right: 0 }}>{v < 0 ? "◀" : "▶"}</span>
                : <i className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full bg-primary" style={{ left: `${X(v)}%` }} />}
            </div>
            <div className="num text-xs text-muted-foreground">{Math.abs(v) > lim ? `每年比平均${v < 0 ? "差" : "好"}得多，已超出图的范围` : `每年比平均 ${signed(v)}%，没扣费用`}</div>
          </div>
        );
      })}
    </div>
  );
}

export function StrategyCheck() {
  const [d, setD] = useState<Data | null>(null);
  const [err, setErr] = useState(false);
  const [id, setId] = useState<string | null>(null);
  useEffect(() => { fetch("/api/research/strategies").then((r) => (r.ok ? r.json() : Promise.reject())).then(setD).catch(() => setErr(true)); }, []);
  if (err) return <p className="text-sm text-muted-foreground">策略体检的结果取不到，稍后再来看。</p>;
  if (!d) return <div className="h-96 animate-pulse rounded-xl bg-[var(--hair)]" />;
  const cur = d.strategies.find((s) => s.id === id) ?? d.strategies[0];
  const ok = d.strategies.filter((s) => s.pass).length, last = d.months.length - 1;
  const cols = "grid grid-cols-[minmax(0,1fr)_3.5rem_4rem_4rem] items-baseline gap-x-3 sm:grid-cols-[6rem_minmax(0,1fr)_4rem_4.5rem_4.5rem]";
  return (
    <Split side={
      <div className="lg:sticky lg:top-6">
        <Panel title={cur.name} sub={cur.rule}>
          <p className="mb-2 text-xs text-muted-foreground">和同样只数、随便挑的比。灰带是随便挑的九成结果</p>
          <Luck s={cur} />
          <dl className="mt-5 grid grid-cols-[5.5em_minmax(0,1fr)] gap-x-3 gap-y-2 text-sm">
            <dt className="text-muted-foreground">每年买卖</dt><dd className="num">把全部的钱换 {cur.turnover.toFixed(0)} 遍</dd>
            <dt className="text-muted-foreground">最多亏过</dt><dd className="num">{SEGS.map((g) => `${Math.abs(cur[g.id].max_dd_pct).toFixed(0)}%`).join(" / ")}</dd>
            <dt className="text-muted-foreground">检验值</dt><dd className="num">{SEGS.map((g) => signed(cur[g.id].net_excess_t)).join(" / ")}</dd>
          </dl>
        </Panel>
      </div>
    }>
      <Panel title={ok ? `${d.strategies.length} 个策略里 ${ok} 个过关` : `${d.strategies.length} 个策略都没过关，追涨的亏得最多`}
        sub={`${d.months[0].replace("-", " 年 ").replace(/ 0/, " ")} 月投 100 块，扣掉费用后剩多少。纵轴每往下一格只剩十分之一`}>
        <NavChart d={d} cur={cur} pick={setId} />
        <div className="mt-6 text-[13px]">
          <div className={`${cols} px-2 pb-1.5 text-xs text-muted-foreground`}><span>策略</span><span className="max-sm:hidden">怎么选</span><span className="text-right">剩多少</span><span className="text-right">前一段</span><span className="text-right">后一段</span></div>
          <div className={`${cols} border-t border-border px-2 py-2 text-muted-foreground`}>
            <span>股票池平均</span><span className="truncate text-xs max-sm:hidden">每只都买一样多，没扣费用</span><span className="num text-right">{money(d.pool[last])}</span>
            {SEGS.map((g) => <span key={g.id} className="num text-right">{signed(cur[g.id].pool_ann_pct)}%</span>)}
          </div>
          {d.strategies.map((s) => (
            <button key={s.id} type="button" aria-pressed={s.id === cur.id} onClick={() => setId(s.id)}
              className={`${cols} w-full border-t border-border px-2 py-2 text-left transition-colors hover:bg-[var(--glass-sel)] aria-pressed:bg-[var(--glass-sel)] aria-pressed:font-medium`}>
              <span>{s.name}</span><span className="truncate text-xs font-normal text-muted-foreground max-sm:hidden">{s.rule}</span>
              <span className="num text-right">{money(s.nav[last])}</span>
              {SEGS.map((g) => <span key={g.id} className={`num text-right ${s[g.id].ann_pct > 0 ? "text-up" : "text-down"}`}>{signed(s[g.id].ann_pct)}%</span>)}
            </button>
          ))}
        </div>
        <p className="mt-3 px-2 text-xs leading-relaxed text-muted-foreground">
          前一段（{span(d.periods.train)}）、后一段（{span(d.periods.valid)}）是扣费后每年赚多少。两段都要比股票池平均多，还要明显比随便挑的强，才算过关。高股息是红利防御的简化版，反转也少了质量分的条件，因为历史上没有这些分。V5 评分的策略 2026 年 6 月才有历史，没测。
        </p>
      </Panel>
    </Split>
  );
}
