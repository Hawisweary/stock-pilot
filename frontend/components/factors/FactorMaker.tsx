"use client";

// 做新因子:自己写公式 / 把几个合成一个 / 让程序自动找。都只供研究,不进评分
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Panel, Switch } from "@/components/PageShell";
import { api } from "@/lib/api";
import { useToast } from "@/lib/useToast";
import { btn, btnMain, input, num, td, th } from "./common";

type Way = "formula" | "merge" | "search";
type Obj = Record<string, unknown>;

export function FactorMaker({ start, reload }: { start: Way; reload: () => void }) {
  const [way, setWay] = useState<Way>(start);
  return (
    <>
      <div className="mb-6"><Switch label="用什么办法做" value={way} onChange={setWay} options={[{ id: "formula", label: "写公式" }, { id: "merge", label: "合成几个因子" }, { id: "search", label: "自动找" }]} /></div>
      {way === "formula" ? <Formula reload={reload} /> : way === "merge" ? <Merge reload={reload} /> : <Search reload={reload} />}
    </>
  );
}

function Formula({ reload }: { reload: () => void }) {
  const toast = useToast();
  const [name, setName] = useState("");
  const [formula, setFormula] = useState("0.5*F002 + 0.3*F008 + 0.2*F009");
  const [check, setCheck] = useState<{ valid?: boolean; error?: string; warnings?: string[] } | null>(null);
  const [list, setList] = useState<{ factor_id: string; name: string; formula: string }[]>([]);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => api.customFactorsList().then((d) => setList(d.factors || [])).catch(() => {}), []);
  useEffect(() => { load(); }, [load]);

  const create = async () => {
    setBusy(true);
    try {
      const isTs = formula.includes("$") || /Mean|Std|Ref|Delta|Rank/.test(formula);
      const r = isTs ? await api.computeFactorExpression(name || "expr", formula) : await api.createCustomFactor(name, formula);
      if (r.error) throw new Error(r.error);
      toast.success(`做好了，编号 ${r.factor_id}`);
      load(); reload();
    } catch (e) { toast.error(e instanceof Error ? e.message : "没做成功"); }
    setBusy(false);
  };
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-x-10 lg:grid-cols-2">
      <Panel title="写一条公式">
        <div className="max-w-[560px] space-y-3">
          <label className="block text-sm">名字<input value={name} onChange={(e) => setName(e.target.value)} className={`${input} mt-1`} /></label>
          <label className="block text-sm">公式<input value={formula} onChange={(e) => { setFormula(e.target.value); setCheck(null); }} className={`num ${input} mt-1`} /></label>
          <div className="flex gap-2">
            <button type="button" onClick={create} disabled={busy} className={btnMain}>{busy ? "在算" : "生成"}</button>
            <button type="button" onClick={() => api.validateFactorExpression(formula).then(setCheck).catch((e) => setCheck({ valid: false, error: (e as Error)?.message || "检查不了，稍后再试" }))} className={btn}>先检查公式</button>
          </div>
          {check && <p className={`text-sm ${check.valid ? "text-primary" : "text-destructive"}`}>{check.valid ? (check.warnings?.length ? "能算，但要注意：" : "公式没问题") : check.error}</p>}
          {check?.valid && check.warnings?.map((w) => <p key={w} className="text-sm text-muted-foreground">{w}</p>)}
        </div>
      </Panel>
      <Panel title="两种写法">
        <dl className="space-y-3 text-sm">
          <div><dt>把现有因子按比例加起来</dt><dd className="num text-muted-foreground">F001*0.5 + F002*0.5</dd></div>
          <div><dt>用价格和成交量从头算</dt><dd className="num text-muted-foreground">$adj_close / Mean($adj_close, 20) - 1<br />Rank(Delta($adj_close, 5) / Ref($adj_close, 5))</dd></div>
        </dl>
        {list.length > 0 && (
          <ul className="mt-5 text-sm">
            {list.map((c) => <li key={c.factor_id} className="flex items-baseline gap-3 border-b border-border py-1.5"><span>{c.name}</span><span className="num text-xs text-muted-foreground">{c.factor_id}</span><span className="num ml-auto truncate text-muted-foreground">{c.formula}</span></li>)}
          </ul>
        )}
      </Panel>
    </div>
  );
}

const METHOD: Record<string, string> = { equal: "平均", ic_ir: "按稳定程度", rolling_optimal: "每天重新定比例" };

function Merge({ reload }: { reload: () => void }) {
  const toast = useToast();
  const [rev, setRev] = useState<Obj | null>(null);
  const [combos, setCombos] = useState<Obj[]>([]);
  const [name, setName] = useState("my_combo");
  const [ids, setIds] = useState("F010,F011,F012,F013");
  const [method, setMethod] = useState("equal");
  const [busy, setBusy] = useState<"" | "save" | "preset">("");
  const [result, setResult] = useState<Obj | null>(null);
  const loadCombos = useCallback(() => api.factorCombinationsList().then((d) => setCombos(d.combinations || [])).catch(() => {}), []);
  useEffect(() => {
    let dead = false, timer: ReturnType<typeof setTimeout> | undefined, tries = 0;
    // 在后台算,没好就隔几秒再取
    const load = () => api.icReview().then((d) => { if (dead) return; setRev(d); if ((d as { pending?: boolean }).pending && tries++ < 60) timer = setTimeout(load, 5000); }).catch(() => {});
    load(); loadCombos();
    return () => { dead = true; clearTimeout(timer); };
  }, [loadCombos]);

  const save = async () => {
    setBusy("save");
    try {
      const r = await api.createFactorCombination({ name, factor_ids: ids.split(",").map((s) => s.trim()).filter(Boolean), weight_method: method, materialize: true });
      if (r.error) throw new Error(String(r.error));
      const m = (r.materialize || {}) as { output_factor_id?: string; history_ic?: { mean_ic: number | null; nw_t: number | null; n_eff: number } | null };
      toast.success(`做好了，编号 ${r.output_factor_id || m.output_factor_id}${m.history_ic ? `。历史 IC ${m.history_ic.mean_ic}，t 值 ${m.history_ic.nw_t ?? "—"}` : ""}`);
      loadCombos(); reload();
    } catch (e) { toast.error(e instanceof Error ? e.message : "没做成功"); }
    setBusy("");
  };
  const preset = async () => {
    setBusy("preset");
    try {
      const r = await api.factorMergePreset();
      if (r.error) throw new Error(String(r.error));
      setResult(r); loadCombos(); reload();
      toast.success(`三种比例都算完了，成功 ${r.success_count} 个`);
    } catch (e) { toast.error(e instanceof Error ? e.message : "没算成功"); }
    setBusy("");
  };
  const fs = (rev?.factors as { factor_id: string; mean_ic: number | null; nw_t: number | null; n_eff: number | null; status: string }[] | undefined) ?? [];
  const res = (result?.results as { preset: string; factor_id?: string; error?: string; oos?: { test_start?: string; test?: { ic_ir: { mean_ic: number | null; nw_t: number | null }; equal: { mean_ic: number | null; nw_t: number | null } } | null } }[] | undefined) ?? [];
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-x-10 lg:grid-cols-2">
      <div>
        <Panel title="合成一个新因子" sub="会把过去每天的值也补上，补完就能回测">
          <div className="max-w-[560px] space-y-3">
            <label className="block text-sm">名字<input value={name} onChange={(e) => setName(e.target.value)} className={`${input} mt-1`} /></label>
            <label className="block text-sm">用哪些因子，逗号隔开<input value={ids} onChange={(e) => setIds(e.target.value)} className={`num ${input} mt-1`} /></label>
            <div className="text-sm">比例怎么定<div className="mt-1"><Switch label="比例怎么定" value={method} onChange={setMethod} options={Object.entries(METHOD).map(([id, label]) => ({ id, label }))} /></div></div>
            <button type="button" onClick={save} disabled={!!busy} className={btnMain}>{busy === "save" ? "在算" : "合成"}</button>
          </div>
        </Panel>
        {combos.length > 0 && (
          <Panel title="合成过的">
            <ul className="text-sm">{combos.map((c) => (
              <li key={String(c.id)} className="flex items-baseline gap-3 border-b border-border py-1.5"><span>{String(c.name)}</span><span className="text-muted-foreground">{METHOD[String(c.weight_method)] ?? String(c.weight_method)}</span><span className="num text-xs text-muted-foreground">{String(c.output_factor_id || "")}</span>
                <Link href={`/backtest?strategy=factor_combination&combination_id=${c.id}`} className="ml-auto text-primary hover:underline">回测</Link></li>
            ))}</ul>
          </Panel>
        )}
      </div>
      <Panel title={!fs.length ? "四个技术因子稳不稳" : rev?.ic_stable_ready ? "四个技术因子够稳，可以合成" : "四个技术因子还不够稳，合成了也先别用"} sub="F010 到 F013。只是提醒，不拦着你合成">
        {fs.length ? (
          <table className="w-full text-sm">
            <thead><tr className="border-b border-border text-xs text-muted-foreground"><th className={th}>因子</th><th className={th}>IC</th><th className={th}>t 值</th><th className={th}>独立样本</th><th className={th}>结论</th></tr></thead>
            <tbody>{fs.map((f) => <tr key={f.factor_id} className="border-b border-border"><td className={td}>{f.factor_id}</td><td className={td}>{num(f.mean_ic)}</td><td className={td}>{num(f.nw_t, 1)}</td><td className={td}>{num(f.n_eff, 0)}</td><td className={`${td} ${f.status === "stable" ? "text-primary" : "text-muted-foreground"}`}>{f.status === "stable" ? "稳" : f.status === "insufficient_sample" ? "样本不够" : "不明显"}</td></tr>)}</tbody>
          </table>
        ) : <p className="text-sm text-muted-foreground">后台在算，大约几分钟，好了会自动出来。</p>}
        <div className="mt-5 flex items-center gap-3 text-sm">
          <button type="button" onClick={preset} disabled={!!busy} className={btn}>{busy === "preset" ? "在算" : "三种比例各算一遍"}</button>
          <span className="text-muted-foreground">用这四个因子，比较哪种比例好</span>
        </div>
        {res.length > 0 && (
          <ul className="mt-3 text-sm">{res.map((r) => (
            <li key={r.preset} className="border-b border-border py-2">{r.preset}{r.error ? `：${r.error}` : `，编号 ${r.factor_id}`}
              {r.oos?.test && <span className="block text-muted-foreground">{r.oos.test_start} 之后没参与定比例的数据上：按稳定程度 IC {num(r.oos.test.ic_ir.mean_ic)}（t {num(r.oos.test.ic_ir.nw_t, 1)}），平均 IC {num(r.oos.test.equal.mean_ic)}（t {num(r.oos.test.equal.nw_t, 1)}）</span>}
            </li>
          ))}</ul>
        )}
      </Panel>
    </div>
  );
}

function Search({ reload }: { reload: () => void }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [win, setWin] = useState<Obj[]>([]);
  const [rep, setRep] = useState<Obj | null>(null);
  useEffect(() => {
    api.factorGpRuns(10).then((r) => { const last = r.runs?.[0]; setWin((last?.candidates as Obj[]) ?? []); setRep((last?.report as Obj) ?? null); }).catch(() => {});
  }, []);
  const run = async () => {
    setBusy(true);
    try {
      const r = (await api.factorGpRun({ population: 8, generations: 4 })) as { error?: string; winners?: Obj[]; report?: Obj };
      if (r.error) throw new Error(r.error);
      setWin(r.winners ?? []); setRep(r.report ?? null); reload();
      toast.success(`找完了，留下 ${r.winners?.length ?? 0} 个`);
    } catch (e) { toast.error(e instanceof Error ? e.message : "没跑成功"); }
    setBusy(false);
  };
  const tested = win.filter((w) => w.test_nw_t !== undefined);
  const good = tested.filter((w) => w.test_significant_bonferroni).length;
  const bias = rep?.selection_bias as { n_trials: number; expected_max_t_null: number } | undefined;
  const test = rep?.test as { start: string; end: string } | undefined;
  return (
    <Panel
      title={!win.length ? "让程序随机组合公式，挑出有预测力的" : good ? `${good} 个公式在没见过的数据上也有用` : "找到的公式，在没见过的数据上都没站住"}
      sub="前 70% 的时间用来挑，后 30% 用来检验。只有检验那一段的结果算数"
      actions={<button type="button" onClick={run} disabled={busy} className={`${btn} ml-auto`}>{busy ? "在找" : "再找一轮"}</button>}>
      {bias && <p className="mb-3 max-w-[78ch] text-sm text-muted-foreground">试了 {bias.n_trials} 个公式。就算全都没用，最好的那个碰巧也会有 t 值 {num(bias.expected_max_t_null, 1)} 左右，所以门槛要更高{rep?.bonferroni_t != null && `，到 ${num(rep.bonferroni_t, 1)}`}。{test && `检验段是 ${test.start} 到 ${test.end}。`}</p>}
      {win.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] text-sm">
            <thead><tr className="border-b border-border text-xs text-muted-foreground"><th className={th}>公式</th><th className={th}>挑选时的 t 值</th><th className={th}>检验时的 t 值</th><th className={th}>检验时的 IC</th><th className={th}>独立样本</th><th className={th}>结论</th></tr></thead>
            <tbody>{win.map((w, i) => (
              <tr key={String(w.factor_id ?? i)} className="border-b border-border">
                <td className={td}>{String(w.formula_used ?? w.formula)} <span className="text-xs text-muted-foreground">{String(w.factor_id ?? "")}</span></td>
                {w.test_nw_t === undefined ? <td colSpan={5} className="py-1.5 text-right text-muted-foreground">旧办法算的，没有单独检验，不可信</td> : (
                  <><td className={td}>{num(w.sel_nw_t, 1)}</td><td className={td}>{num(w.test_nw_t, 1)}</td><td className={td}>{num(w.test_mean_ic)}</td><td className={td}>{num(w.test_n_eff, 0)}</td>
                    <td className={`${td} ${w.test_significant_bonferroni ? "text-primary" : "text-muted-foreground"}`}>{w.test_significant_bonferroni ? "有用" : w.test_significant ? "可能是碰巧" : "没用"}</td></>
                )}
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
