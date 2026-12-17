"use client";

// 跨资产信号:验证过的几条摆在最上面,下面是所有序列的表,点一行看三年走势
import { Fragment, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { Panel, Switch } from "@/components/PageShell";
import { SimpleLines } from "@/components/SimpleLines";
import { cnDate } from "@/components/Shapes";
import { signed, tone } from "@/components/backtest/fmt";
import { zh } from "@/lib/zh";

type Series = {
  id: string; name: string; kind: string; source: string; error?: string;
  last_date?: string; last?: number; chg_1?: number | null; chg_5?: number | null; chg_20?: number | null;
  chg_unit?: string; pct_1y?: number | null; age_days?: number; stale?: boolean; spark?: number[];
  pairs?: { group: string; sign: string }[];
};
type Signal = { x: string; name?: string; target: string; direction: string; text: string; t: string;
  now?: { date: string; chg_pct: number; pct: number } | null; stale?: boolean };
type Overview = { as_of: string; generated_at: string; categories: { name: string; series: Series[] }[]; signals: Signal[]; note: string; errors: number };

const num = (v?: number) => v == null ? "—" : Math.abs(v) >= 1e8 ? `${(v / 1e8).toFixed(1)} 亿` : Math.abs(v) >= 1000 ? v.toLocaleString("zh-CN", { maximumFractionDigits: 0 }) : v.toFixed(v < 10 ? 3 : 2);
const chg = (v?: number | null, unit = "%") => v == null ? "—" : unit === "%" ? signed(v, 2) : `${v > 0 ? "+" : ""}${v.toFixed(2)}`;
const sign = (s: string) => (s === "+" ? "同涨同跌" : /^[-−–]/.test(s) ? "方向相反" : "没预设方向");

function Spark({ data }: { data?: number[] }) {
  if (!data || data.length < 2) return null;
  const lo = Math.min(...data), hi = Math.max(...data);
  const pts = data.map((v, i) => `${(i / (data.length - 1)) * 120},${22 - ((v - lo) / (hi - lo || 1)) * 20}`).join(" ");
  return <svg viewBox="0 0 120 24" className="h-6 w-full" preserveAspectRatio="none" aria-hidden="true"><polyline points={pts} fill="none" stroke="var(--primary)" strokeWidth={1.4} vectorEffect="non-scaling-stroke" /></svg>;
}

export function XassetBoard() {
  const [data, setData] = useState<Overview | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState(false);
  const [cat, setCat] = useState<string | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [detail, setDetail] = useState<{ id: string; name: string; history: [string, number][] } | null>(null);

  const load = (force = false) => {
    setLoading(true);
    fetch(`/api/market/xasset${force ? "?force=true" : ""}`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => { setData(d); setErr(false); }).catch(() => setErr(true)).finally(() => setLoading(false));
  };
  // eslint-disable-next-line react-hooks/set-state-in-effect
  useEffect(() => load(), []);
  useEffect(() => {
    if (!sel) return;
    let on = true;
    fetch(`/api/market/xasset/${sel}`).then((r) => r.json()).then((d) => { if (on) setDetail(d); }).catch(() => { if (on) setDetail(null); });
    return () => { on = false; };
  }, [sel]);

  if (!data) return <p className="text-sm text-muted-foreground">{err ? "没取到，后端可能没开。" : "第一次打开要现拉 36 个序列，大约 10 秒。"}</p>;
  const cur = data.categories.find((c) => c.name === cat) ?? data.categories[0];
  const broken = data.categories.flatMap((c) => c.series).filter((s) => s.error);

  return (
    <div>
      <Panel title={`${data.signals.length} 条关系通过了检验`} sub="左边的动了，右边的接下来怎么走。只给你看，不拿来择时"
        actions={<button type="button" onClick={() => load(true)} disabled={loading} className="ml-auto inline-flex items-center gap-1.5 rounded-full border border-border px-3 py-1 text-sm hover:border-primary hover:text-primary disabled:opacity-50"><RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />{loading ? "在拉" : "重新拉取"}</button>}>
        <ul>
          {data.signals.map((s) => (
            <li key={s.x} className="grid gap-x-8 gap-y-1 border-b border-border py-3 text-sm md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
              <div><b className="font-semibold">{s.name ?? s.x} → {s.target}</b><span className="ml-2 text-muted-foreground">{sign(s.direction)}</span><p className="mt-0.5 text-[13px] text-muted-foreground">{zh(s.text)}</p></div>
              <div>{s.now ? <>{cnDate(s.now.date)} <b className={`num ${tone(s.now.chg_pct)}`}>{chg(s.now.chg_pct)}</b>，比近 3 年 {(s.now.pct * 100).toFixed(0)}% 的日子动得大{s.stale && <span className="text-amber-700 dark:text-amber-500">，数据旧了</span>}</> : "还没有数据"}<p className="mt-0.5 text-xs text-muted-foreground">t 值 {zh(s.t)}</p></div>
            </li>
          ))}
        </ul>
      </Panel>

      <Panel title="全部序列" sub="点一行看近 3 年走势" actions={<Switch label="哪一类" value={cur.name} onChange={(v) => { setCat(v); setSel(null); }} options={data.categories.map((c) => ({ id: c.name, label: c.name }))} />}>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] text-sm">
            <thead><tr className="text-xs text-muted-foreground [&>th]:border-b [&>th]:border-border [&>th]:whitespace-nowrap [&>th]:pb-2 [&>th]:pl-3 [&>th]:text-right [&>th]:font-normal">
              <th className="!pl-0 !text-left">名称</th><th>最新</th><th>一天</th><th>20 天</th><th className="w-[150px] !text-center">走势</th><th className="w-[170px]">在近一年的位置</th><th>日期</th>
            </tr></thead>
            <tbody>
              {cur.series.filter((s) => !s.error).map((s) => (
                <Fragment key={s.id}>
                  <tr onClick={() => setSel(s.id === sel ? null : s.id)} className={`cursor-pointer [&>td]:border-b [&>td]:border-[var(--hair)] [&>td]:py-2 ${sel === s.id ? "bg-[var(--glass-sel)]" : "hover:bg-[var(--glass)]"}`}>
                    <td><button type="button" aria-expanded={sel === s.id} className="min-w-[6.5em] text-left hover:text-primary">{zh(s.name)}</button></td>
                    <td className="num whitespace-nowrap pl-3 text-right font-medium">{num(s.last)}</td>
                    <td className={`num whitespace-nowrap pl-3 text-right ${tone(s.chg_1 ?? 0)}`}>{chg(s.chg_1, s.chg_unit)}</td>
                    <td className={`num whitespace-nowrap pl-3 text-right ${tone(s.chg_20 ?? 0)}`}>{chg(s.chg_20, s.chg_unit)}</td>
                    <td className="px-5"><Spark data={s.spark} /></td>
                    <td>{s.pct_1y == null ? <span className="block text-right text-muted-foreground">—</span> : (
                      <span className="flex items-center justify-end gap-2"><span className="relative h-1 w-24 rounded-full bg-foreground/10"><i className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-primary" style={{ left: `${s.pct_1y * 100}%` }} /></span><span className="num w-6 text-right">{(s.pct_1y * 100).toFixed(0)}</span></span>
                    )}</td>
                    <td className={`whitespace-nowrap text-right text-xs ${s.stale ? "text-amber-700 dark:text-amber-500" : "text-muted-foreground"}`}>{s.last_date ? cnDate(s.last_date) : "—"}{s.stale ? "，旧了" : ""}</td>
                  </tr>
                  {sel === s.id && (
                    <tr><td colSpan={7} className="border-b border-border py-4">
                      {detail?.id === s.id
                        ? <SimpleLines data={detail.history.map(([date, v]) => ({ date, v }))} fmt={num} lines={[{ key: "v", name: "现在", color: "var(--primary)" }]} right={96} height={220} />
                        : <p className="py-16 text-center text-muted-foreground">加载中…</p>}
                      {!!s.pairs?.length && <p className="mt-2 text-xs text-muted-foreground">研究里拿它比过：{s.pairs.map((p) => `${p.group}，${sign(p.sign)}`).join("；")}</p>}
                    </td></tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
        {broken.length > 0 && <p className="mt-3 text-xs text-muted-foreground">没拉到的：{broken.map((s) => zh(s.name)).join("、")}。</p>}
        <p className="mt-2 max-w-[70em] text-xs text-muted-foreground">{zh(data.note)}</p>
      </Panel>
    </div>
  );
}
