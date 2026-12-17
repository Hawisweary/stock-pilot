"use client";

// 因子库:左边按类挑一个,右边看它有没有用。结论写在标题上,证据是分组收益和逐日相关
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { Panel, Switch } from "@/components/PageShell";
import { HBars, PnlBars } from "@/components/MiniCharts";
import { SimpleLines } from "@/components/SimpleLines";
import { signed } from "@/components/backtest/fmt";
import { api } from "@/lib/api";
import { useToast } from "@/lib/useToast";
import { factorDescription } from "@/lib/factorDescriptions";
import { factorLabel, num, type Factor, type Health } from "./common";

type Analysis = {
  mean_ic?: number | null; ir?: number | null; ic_positive_ratio?: number | null; ic?: { date: string; ic: number }[];
  ic_significance?: { t_stat?: number | null; n_eff?: number | null } | null;
  monotonicity?: { group_returns?: (number | null)[] } | null;
  turnover?: { daily_avg_turnover?: number | null } | null;
  long_short?: { cumulative?: { date: string; ls_ret: number }[] } | null;
};
type Decay = { pending?: boolean; error?: string; lags?: { lag: number; mean_ic: number | null; n_periods: number }[] };
type Val = { stock_id: number; date: string; code: string; name: string; value: number };

const HEALTH: Record<string, { label: string; color: string }> = {
  strong: { label: "有效", color: "var(--primary)" },
  weak: { label: "变弱了", color: "#d9a441" },
  decayed: { label: "已经没用", color: "color-mix(in oklab, var(--muted-foreground) 70%, transparent)" },
};
const ORDER = ["V5 各维度的分", "单个指标", "去掉行业影响的", "公式算出来的", "几个因子合成的"];
const groupOf = (f: Factor) =>
  /^F00[1-8]$/.test(f.factor_id) ? ORDER[0] : f.category === "中性化" ? ORDER[2] : f.category === "表达式" ? ORDER[3] : f.category === "合成" ? ORDER[4] : ORDER[1];
const HZ = [5, 10, 20, 60].map((n) => ({ id: n, label: `${n} 天` }));

export function FactorLibrary({ factors, health, reload }: { factors: Factor[]; health: Health; reload: () => void }) {
  const [picked, setPicked] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const top = useMemo(() => factors.filter((f) => health[f.factor_id]?.mean_ic != null).sort((a, b) => Math.abs(health[b.factor_id].mean_ic!) - Math.abs(health[a.factor_id].mean_ic!)).slice(0, 10), [factors, health]);
  const id = picked ?? top[0]?.factor_id ?? factors[0]?.factor_id;
  const cur = factors.find((f) => f.factor_id === id);
  const k = q.trim().toLowerCase();
  const groups = ORDER.map((g) => ({ g, fs: factors.filter((f) => groupOf(f) === g && (!k || `${f.factor_id} ${f.name} ${factorLabel(f)}`.toLowerCase().includes(k))) })).filter((x) => x.fs.length);

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-x-9 gap-y-6 lg:grid-cols-[270px_minmax(0,1fr)]">
      <nav aria-label="选因子" className="lg:border-r lg:border-border lg:pr-6">
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="搜因子" aria-label="搜因子" className="mb-3 w-full rounded-full border border-border bg-[var(--glass)] px-3.5 py-1.5 text-sm" />
        <div className="max-h-[320px] overflow-y-auto lg:max-h-[820px]">
          {groups.map(({ g, fs }, i) => (
            <details key={g + (k ? "k" : "")} open={!!k || i < 2 || fs.some((f) => f.factor_id === picked)} className="mb-3">
              <summary className="cursor-pointer text-[13px] text-muted-foreground hover:text-foreground">{g} <span className="num">{fs.length}</span></summary>
              <ul className="mt-1">
                {fs.map((f) => {
                  const h = health[f.factor_id];
                  return (
                    <li key={f.factor_id}>
                      <button type="button" aria-pressed={f.factor_id === id} onClick={() => setPicked(f.factor_id)}
                        className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-[var(--glass-sel)] aria-pressed:bg-[var(--glass-sel)] aria-pressed:font-medium aria-pressed:text-primary">
                        <span className="min-w-0 flex-1 truncate">{factorLabel(f)}</span>
                        {h && HEALTH[h.status] && <i className="h-2 w-2 shrink-0 rounded-full" style={{ background: HEALTH[h.status].color }} title={HEALTH[h.status].label} />}
                        <span className="num shrink-0 text-xs text-muted-foreground">{h?.mean_ic != null ? h.mean_ic.toFixed(3) : f.factor_id}</span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            </details>
          ))}
          {!groups.length && <p className="text-sm text-muted-foreground">没有名字里带“{q}”的因子。</p>}
        </div>
      </nav>

      <div className="min-w-0">
        {top.length > 0 && (
          <Panel title={`预测力最强的：${factorLabel(top[0])}`} sub="因子值和之后涨跌的相关程度，离 0 越远越有用，负数表示反着用">
            <HBars rows={top.map((f) => ({ key: f.factor_id, label: factorLabel(f), value: health[f.factor_id].mean_ic!, sub: HEALTH[health[f.factor_id].status]?.label, color: HEALTH[health[f.factor_id].status]?.color }))} fmt={(v) => v.toFixed(3)} onPick={setPicked} picked={id} />
          </Panel>
        )}
        {cur && <Detail key={cur.factor_id} f={cur} reload={reload} />}
      </div>
    </div>
  );
}

function Detail({ f, reload }: { f: Factor; reload: () => void }) {
  const toast = useToast();
  const [days, setDays] = useState(20);
  const [a, setA] = useState<Analysis | null>(null);
  const [err, setErr] = useState(false);
  const [vals, setVals] = useState<Val[]>([]);
  const [decay, setDecay] = useState<Decay | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let dead = false, timer: ReturnType<typeof setTimeout> | undefined, tries = 0;
    setA(null); setErr(false); setDecay(null);
    api.factorAnalysis(f.factor_id, days).then((d) => { if (!dead) setA(d as Analysis); }).catch(() => { if (!dead) setErr(true); });
    // 衰减分析在后台算,没好就隔几秒再取
    const load = () => api.factorDecay(f.factor_id, days).then((d) => {
      if (dead) return;
      setDecay(d as Decay);
      if ((d as Decay).pending && tries++ < 10) timer = setTimeout(load, 4000);
    }).catch(() => {});
    load();
    return () => { dead = true; clearTimeout(timer); };
  }, [f.factor_id, days]);
  useEffect(() => {
    api.factorValues(f.factor_id).then((v) => setVals((v.values ?? []) as unknown as Val[])).catch(() => {});
  }, [f.factor_id]);

  const name = factorLabel(f);
  const t = a?.ic_significance?.t_stat ?? null, nEff = a?.ic_significance?.n_eff ?? null, ic = a?.mean_ic ?? null;
  const thin = nEff != null && nEff < 10;
  const verdict = err ? "分析取不到" : !a ? "正在算" : ic == null ? "还没有足够的数据" : thin ? "数据太少，先别当真" : t != null && Math.abs(t) >= 2 ? (ic > 0 ? "分高的之后涨得更多" : "分高的之后涨得更少") : "看不出和之后的涨跌有关系";
  const groups = a?.monotonicity?.group_returns ?? [];
  const ls = a?.long_short?.cumulative ?? [];
  const lsAvg = ls.length ? ls.reduce((s, x) => s + x.ls_ret, 0) / ls.length : null;
  const lags = (decay?.lags ?? []).filter((l) => l.mean_ic != null);
  const pending = <div className="h-44 animate-pulse rounded-xl bg-[var(--hair)]" />;

  const neutralize = async () => {
    setBusy(true);
    try {
      const d = await api.factorNeutralize(f.factor_id);
      if (d.error) throw new Error(d.error);
      toast.success(`生成了 ${d.output_factor_id}`);
      reload();
    } catch (e) { toast.error(e instanceof Error ? e.message : "没生成成功"); }
    setBusy(false);
  };

  return (
    <>
      <Panel title={`${name}：${verdict}`} className="!mb-6"
        actions={<span className="ml-auto"><Switch label="看之后多少天的涨跌" value={days} onChange={setDays} options={HZ} /></span>}>
        <p className="max-w-[78ch] text-sm text-muted-foreground"><span className="num">{f.factor_id}</span>，{factorDescription(f)}{f.category === "合成" && "只供研究，没有通过检验。"}</p>
        <dl className="mt-4 grid grid-cols-2 gap-x-8 gap-y-3 sm:grid-cols-4">
          {[
            ["平均相关 IC", num(ic), "离 0 越远越有用"],
            ["t 值", num(t, 1), "2 以上才不像运气"],
            ["独立样本", nEff == null ? "—" : nEff.toFixed(0), "少于 10 个不算数"],
            ["方向为正的天数", a?.ic_positive_ratio == null ? "—" : `${(a.ic_positive_ratio * 100).toFixed(0)}%`, a?.turnover?.daily_avg_turnover != null ? `每天换掉 ${(a.turnover.daily_avg_turnover * 100).toFixed(0)}% 的股票` : "50% 等于没用"],
          ].map(([l, v, s]) => <div key={l}><dt className="text-xs text-muted-foreground">{l}</dt><dd className="num text-xl font-semibold">{v}</dd><dd className="text-xs text-muted-foreground">{s}</dd></div>)}
        </dl>
      </Panel>

      {!err && (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-x-9 xl:grid-cols-2 xl:[&>*:nth-child(even)]:border-l xl:[&>*:nth-child(even)]:border-border xl:[&>*:nth-child(even)]:pl-9">
          <Panel title="按因子值分 5 组，之后各涨多少" sub={`${days} 天平均涨跌。从上到下一路变大或变小才好用${lsAvg == null ? "" : `。最高一组减最低一组平均 ${signed(lsAvg)}`}`}>
            {!a ? pending : groups.some((g) => g != null)
              ? <PnlBars rows={groups.flatMap((g, i) => (g == null ? [] : [{ key: String(i), label: i === 0 ? "最低 20%" : i === groups.length - 1 ? "最高 20%" : `第 ${i + 1} 组`, value: g }]))} fmt={(v) => signed(v, 2)} />
              : <p className="text-sm text-muted-foreground">样本不够，分不了组。</p>}
          </Panel>
          <Panel title="过多少天还有用" sub="隔几天再看的相关程度，越往下越接近 0 说明要勤换">
            {lags.length ? <PnlBars rows={lags.map((l) => ({ key: String(l.lag), label: `隔 ${l.lag} 天`, value: l.mean_ic!, title: `${l.n_periods} 天平均` }))} fmt={(v) => v.toFixed(3)} />
              : decay?.error ? <p className="text-sm text-muted-foreground">样本不够，算不出来。</p>
              : <p className="text-sm text-muted-foreground">后台在算，大约 20 秒，好了会自动出来。</p>}
          </Panel>
          <Panel title="每天的相关程度" sub="一直在 0 的一侧才稳">
            {!a ? pending : (a.ic?.length ?? 0) > 1
              ? <SimpleLines data={a.ic!.map((x) => ({ date: x.date, v: x.ic }))} lines={[{ key: "v", name: "", color: "var(--primary)" }]} fmt={(v) => v.toFixed(2)} refAt={0} right={48} height={210} />
              : <p className="text-sm text-muted-foreground">还没有逐日数据。</p>}
          </Panel>
          <Panel title="现在值最高的股票" sub={vals[0]?.date ? `${vals[0].date} 算的` : undefined}>
            {vals.length ? (
              <ol className="grid grid-cols-2 gap-x-6 text-sm">
                {vals.slice(0, 12).map((v) => (
                  <li key={v.code} className="flex items-baseline gap-2 border-b border-border py-1.5">
                    <Link href={`/stocks/${v.code}`} className="truncate hover:text-primary">{v.name}</Link>
                    <span className="num ml-auto text-muted-foreground">{Math.abs(v.value) >= 100 ? v.value.toFixed(0) : v.value.toFixed(2)}</span>
                  </li>
                ))}
              </ol>
            ) : <p className="text-sm text-muted-foreground">还没有因子值。</p>}
          </Panel>
        </div>
      )}
      {f.category !== "中性化" && f.category !== "合成" && (
        <p className="text-sm text-muted-foreground">想排除行业和市值大小的影响，可以
          <button type="button" onClick={neutralize} disabled={busy} className="mx-1 text-primary hover:underline disabled:opacity-50">{busy ? "正在生成" : "生成一个去掉它们的版本"}</button>，会存成新因子。
        </p>
      )}
    </>
  );
}
