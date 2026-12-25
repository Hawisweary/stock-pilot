"use client";

// 哪些因子值得留:从最强的开始收,重复的、没增量的、不够稳的不收。点一行看它的细节
import { useEffect, useState } from "react";
import { Panel, Split } from "@/components/PageShell";
import { SegLegend, signed, span } from "./ExperimentLog";

type F = {
  id: string; name: string; verdict: string; direction: number; ic: number[]; t: number[]; resid_t: number[] | null;
  nearest: string | null; nearest_name: string | null; nearest_corr: number | null;
  tiers: number[] | null; turnover: number | null; net: number | null; horizons: number[] | null;
};
type Data = { periods: Record<"train" | "valid", [string, string, number]>; effective: number; factors: F[]; rule: { same: number; t_valid: number; t_resid: number }; skipped: { id: string; name: string }[]; skipped_why: string };

const GROUPS = [
  { v: "收下", label: "值得留", why: "两段都站得住，去掉已有的因子以后还有剩" },
  { v: "重复", label: "和别的重复", why: "跟已经留下的某个因子几乎一样" },
  { v: "没增量", label: "没有新东西", why: "单独看有用，但留下的那些已经包含了它" },
  { v: "没用", label: "不够稳", why: "前一段或后一段站不住" },
  { v: "可疑", label: "要查代码", why: "好得不正常，多半是偷看了未来" },
];

function reason(f: F): string {
  if (f.verdict === "重复") return `和“${f.nearest_name}”像到 ${Math.abs(f.nearest_corr ?? 0).toFixed(2)}`;
  if (f.verdict === "没增量") return `去掉已留下的，检验值只剩 ${f.resid_t?.map((x) => signed(x)).join(" / ")}`;
  if (f.verdict === "没用") return `检验值 ${f.t.map((x) => signed(x)).join(" / ")}`;
  return f.nearest_corr != null ? `最像“${f.nearest_name}”，${Math.abs(f.nearest_corr).toFixed(2)}` : "第一个收下的";
}

function Row({ f, max, on, pick }: { f: F; max: number; on: boolean; pick: () => void }) {
  const keep = f.verdict === "收下", tone = keep ? "var(--primary)" : "var(--muted-foreground)";
  const lo = Math.min(0, ...[f.ic[0], f.ic[1]]), X = (v: number) => ((v - Math.min(lo, 0)) / (max - Math.min(lo, 0))) * 96 + 2;
  return (
    <button type="button" aria-pressed={on} onClick={pick}
      className="grid w-full grid-cols-[minmax(0,1fr)_minmax(0,1fr)] items-center gap-x-3 border-t border-border px-2 py-1.5 text-left text-[13px] transition-colors hover:bg-[var(--glass-sel)] aria-pressed:bg-[var(--glass-sel)] sm:grid-cols-[minmax(0,11rem)_minmax(0,1fr)_minmax(0,15rem)]">
      <span className={`truncate ${on ? "font-medium" : ""}`}>{f.name} <span className="num text-xs font-normal text-muted-foreground">{f.id}</span></span>
      <span className="relative h-5" title={`预测力 ${f.ic.map((x) => x.toFixed(3)).join(" / ")}`}>
        <i className="absolute top-1/2 h-px bg-foreground/25" style={{ left: `${X(Math.min(...f.ic))}%`, width: `${Math.abs(X(f.ic[0]) - X(f.ic[1]))}%` }} />
        {f.ic.map((v, i) => <i key={i} className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2" style={{ left: `${X(v)}%`, borderColor: tone, background: i ? tone : "var(--background)" }} />)}
      </span>
      <span className="text-xs text-muted-foreground max-sm:col-span-2">{reason(f)}</span>
    </button>
  );
}

/** 按因子值分五档,每档之后每年比平均多赚多少 */
function Tiers({ f }: { f: F }) {
  const t = f.tiers ?? [], lo = Math.min(0, ...t), hi = Math.max(0, ...t), H = 130, y = (v: number) => ((hi - v) / (hi - lo || 1)) * H;
  return (
    <div className="grid grid-cols-5 text-center">
      {t.map((v, i) => (
        <div key={i} className="relative" style={{ height: H }}>
          <i className="absolute inset-x-0 border-t border-foreground/30" style={{ top: y(0) }} />
          <i className={`absolute inset-x-[18%] ${v >= 0 ? "rounded-t-[3px] bg-up" : "rounded-b-[3px] bg-down"}`} style={{ top: Math.min(y(0), y(v)), height: Math.max(1, Math.abs(y(v) - y(0))) }} />
        </div>
      ))}
      {t.map((v, i) => <span key={i} className="num pt-1.5 text-xs">{signed(v)}</span>)}
      {t.map((_, i) => <span key={i} className="text-xs text-muted-foreground">{i === 0 ? "最差" : i === 4 ? "最好" : i + 1}</span>)}
    </div>
  );
}

function Detail({ f }: { f: F }) {
  const g = GROUPS.find((x) => x.v === f.verdict);
  return (
    <Panel title={`${f.name}：${g?.label ?? f.verdict}`} sub={`${g?.why}。这个因子${f.direction > 0 ? "越高越好" : "越低越好"}`}>
      {f.tiers && <><p className="mb-2 text-xs text-muted-foreground">按它把股票从差到好分五档，之后每年比平均多赚多少（%）</p><Tiers f={f} /></>}
      <dl className="mt-5 grid grid-cols-[6.5em_minmax(0,1fr)] gap-x-3 gap-y-2 text-sm">
        <dt className="text-muted-foreground">最好一档扣费后</dt><dd className="num">{signed(f.net)}%{f.turnover != null && <span className="text-muted-foreground">，20 天换掉 {Math.round(f.turnover * 100)}%</span>}</dd>
        {f.horizons && <><dt className="text-muted-foreground">管多久</dt><dd className="num">{f.horizons.map((v, i) => <span key={i} className="mr-3 inline-block whitespace-nowrap"><span className="text-muted-foreground">{[5, 20, 60][i]} 天</span> {v.toFixed(3)}</span>)}</dd></>}
        <dt className="text-muted-foreground">单独的检验值</dt><dd className="num">{f.t.map((x) => signed(x)).join(" / ")}</dd>
        {f.resid_t && <><dt className="text-muted-foreground">去掉已有的后</dt><dd className="num">{f.resid_t.map((x) => signed(x)).join(" / ")}</dd></>}
      </dl>
    </Panel>
  );
}

export function FactorAdmission() {
  const [d, setD] = useState<Data | null>(null);
  const [err, setErr] = useState(false);
  const [id, setId] = useState<string | null>(null);
  useEffect(() => { fetch("/api/factors/admission").then((r) => (r.ok ? r.json() : Promise.reject())).then(setD).catch(() => setErr(true)); }, []);
  if (err) return <p className="mb-9 text-sm text-muted-foreground">因子去留的结果取不到，稍后再来看。</p>;
  if (!d) return <div className="mb-9 h-96 animate-pulse rounded-xl bg-[var(--hair)]" />;
  const cur = d.factors.find((f) => f.id === id) ?? d.factors[0];
  const max = Math.max(...d.factors.flatMap((f) => f.ic));
  const n = d.factors.filter((f) => f.verdict === "收下").length;
  return (
    <Split side={<div className="lg:sticky lg:top-6"><Detail f={cur} /></div>}>
      <Panel title={`${d.factors.length} 个因子里 ${n} 个值得留，其余是重复或站不住`}
        sub={`从最强的开始收，后面的要多出新东西才留。按两两相关算，${d.factors.length} 个只相当于 ${d.effective.toFixed(0)} 个互不相干的。图上是预测力，越靠右越强`}
        source={<SegLegend />}>
        {GROUPS.map((g) => {
          const list = d.factors.filter((f) => f.verdict === g.v);
          return list.length > 0 && (
            <div key={g.v} className="mb-5">
              <h3 className="mb-1.5 flex flex-wrap items-baseline gap-x-2 px-2 text-sm"><b className={`font-semibold ${g.v === "收下" ? "text-primary" : ""}`}>{g.label} {list.length}</b><span className="text-xs text-muted-foreground">{g.why}</span></h3>
              {list.map((f) => <Row key={f.id} f={f} max={max} on={f.id === cur.id} pick={() => setId(f.id)} />)}
            </div>
          );
        })}
        <p className="px-2 text-xs leading-relaxed text-muted-foreground">
          前一段 {span([d.periods.train[0], d.periods.train[1]])}，后一段 {span([d.periods.valid[0], d.periods.valid[1]])}，看之后 20 个交易日。换个收的顺序，名单会有些变化。{d.skipped.map((s) => s.name).join("、")}{d.skipped_why}，没评。这里只是研究结论，不改评分和选股。
        </p>
      </Panel>
    </Split>
  );
}
