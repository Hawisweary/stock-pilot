"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Panel } from "@/components/PageShell";
import { signed, tone } from "@/components/backtest/fmt";

type VarCell = { var: number; es: number | null; nu?: number };
type RiskResp = {
  error?: string;
  portfolio?: { equity: number; stock_weight_pct: number; positions: number };
  window?: { start: string; end: string; days: number };
  vol_ann_pct?: number;
  var_es?: Record<string, Record<string, VarCell> & { error?: string }>;
  component_var?: {
    var_pct: number;
    positions: { code: string; name: string; industry: string; weight_pct: number; risk_pct: number | null }[];
    industries: { industry: string; weight_pct: number; risk_pct: number; n: number }[];
  };
  active?: { error?: string; benchmark?: string; tracking_error_pct?: number; excess_ann_pct?: number; information_ratio?: number | null;
    excess_nw_t?: number | null; beta?: number; note?: string };
  stress?: { scenario: string; portfolio_return_pct: number; proxied: string[]; missing: string[] }[];
  var_backtest?: { error?: string; n?: number; exceed?: number; expected?: number; p_value?: number; ok?: boolean; method?: string };
  crowding?: { factor: string; score: number; level: string; as_of: string } | null;
  notes?: string[];
};

const METHODS: [string, string][] = [
  ["historical", "历史"], ["normal", "正态"], ["student_t", "t 分布"], ["cornish_fisher", "CF 修正"], ["monte_carlo", "蒙特卡洛"],
];
const KEYS: [string, string][] = [["1d_95", "1 日 95%"], ["1d_99", "1 日 99%"], ["10d_95", "10 日 95%"], ["10d_99", "10 日 99%"]];

/** D29.5 组合事前风险(只读):打开这个分页就算,约几秒。先给大白话结论和图,五种算法的明细收在下面。 */
export function PortfolioRiskPanel({ pid }: { pid: number }) {
  const [data, setData] = useState<RiskResp | null>(null);
  const run = useCallback((signal?: AbortSignal) => {
    setData(null);
    fetch(`/api/portfolio/portfolios/${pid}/risk`, { signal })
      .then(async (r) => setData(r.ok ? await r.json() : { error: `请求失败 ${r.status}` }))
      .catch((e) => { if (e?.name !== "AbortError") setData({ error: String(e) }); });
  }, [pid]);
  useEffect(() => {
    const c = new AbortController();
    run(c.signal);
    return () => c.abort();
  }, [run]);

  if (!data) return <Panel title="风险"><p className="text-sm text-muted-foreground">正在用最近约 250 个交易日的行情算，要几秒…</p></Panel>;
  if (data.error) {
    return <Panel title="风险"><p className="text-sm text-muted-foreground">没算出来：{data.error} <button onClick={() => run()} className="text-primary hover:underline">再试一次</button></p></Panel>;
  }
  const bad = data.var_es?.["1d_95"]?.historical;
  const act = data.active && !data.active.error ? data.active : null;
  const bt = data.var_backtest;
  const worst = (data.stress ?? []).reduce((m, s) => Math.max(m, Math.abs(s.portfolio_return_pct)), 0);
  return (
    <>
      <Panel
        title={bad ? `20 天里大约有 1 天会亏超过 ${bad.var.toFixed(1)}%` : "风险"}
        source={data.window && `按现在的持仓，用 ${data.window.start} 到 ${data.window.end} 的行情算`}
      >
        <p className="text-sm text-muted-foreground">
          {bad?.es != null && <>真碰上那种日子，平均亏 {bad.es.toFixed(1)}%。</>}
          一年的波动大约 {data.vol_ann_pct}%，股票占总资产 {data.portfolio?.stock_weight_pct}%。
          {act?.beta != null && <>大盘涨跌 1%，这个组合平均跟着动 {act.beta}%。</>}
        </p>
        {data.crowding && (
          <p className="mt-1 text-sm text-muted-foreground">
            选股靠的{data.crowding.factor}因子，拥挤度 <span className={data.crowding.level === "拥挤" ? "font-medium text-amber-700 dark:text-amber-500" : "text-foreground"}>{data.crowding.score} 分，{data.crowding.level}</span>。
            <Link href="/factors?tab=crowding" className="ml-1 text-primary hover:underline">看怎么算的</Link>
          </p>
        )}
        {data.component_var && (
          <div className="mt-4 grid gap-x-10 gap-y-5 md:grid-cols-2">
            <Share title="风险来自哪些行业" rows={data.component_var.industries.slice(0, 8).map((g) => ({ key: g.industry, name: g.industry, w: g.weight_pct, r: g.risk_pct }))} />
            <Share title="风险来自哪几只" rows={data.component_var.positions.slice(0, 8).map((p) => ({ key: p.code, name: p.name, w: p.weight_pct, r: p.risk_pct ?? 0 }))} />
          </div>
        )}
      </Panel>

      {data.stress && data.stress.length > 0 && (
        <Panel title="如果再来一次历史大跌" source="把现在的持仓放回当时，整段会赚亏多少">
          <ul>
            {data.stress.map((s) => (
              <li key={s.scenario} className="flex items-center gap-3 py-1 text-[13px]">
                <span className="w-40 shrink-0 sm:w-56">{s.scenario}</span>
                <span className="relative hidden h-3 flex-1 sm:block">
                  <i className={`absolute inset-y-0 left-0 rounded-r-full ${s.portfolio_return_pct < 0 ? "bg-down" : "bg-up"}`} style={{ width: `${worst ? (Math.abs(s.portfolio_return_pct) / worst) * 100 : 0}%` }} />
                </span>
                <span className={`num ml-auto w-16 text-right ${tone(s.portfolio_return_pct)}`}>{signed(s.portfolio_return_pct)}</span>
                <span className="hidden w-40 text-right text-xs text-muted-foreground md:block">
                  {[s.proxied.length > 0 && `${s.proxied.length} 只用行业代替`, s.missing.length > 0 && `${s.missing.length} 只没数据`].filter(Boolean).join("，")}
                </span>
              </li>
            ))}
          </ul>
        </Panel>
      )}

      <details className="mb-9 border-t border-border pt-3 text-[13px]">
        <summary className="cursor-pointer select-none text-sm">计算明细：五种算法、和基准的偏离、算得准不准</summary>
        {data.var_es && (
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[560px]">
              <thead><tr className="border-b border-border text-right text-xs text-muted-foreground [&>th]:py-1.5 [&>th]:font-normal">
                <th className="text-left">最多亏 / 超过后平均亏（%）</th>{METHODS.map(([, l]) => <th key={l}>{l}</th>)}
              </tr></thead>
              <tbody>
                {KEYS.map(([k, label]) => (
                  <tr key={k} className="border-b border-[var(--hair)] text-right last:border-0 [&>td]:py-1.5">
                    <td className="text-left">{label}</td>
                    {METHODS.map(([m]) => {
                      const c = data.var_es?.[k]?.[m] as VarCell | undefined;
                      return <td key={m} className="num">{c ? <>{c.var.toFixed(2)}<span className="text-muted-foreground"> / {c.es?.toFixed(2) ?? "—"}</span></> : "—"}</td>;
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="mt-2 space-y-1 text-muted-foreground">
          <p>五种算法差得越多，说明极端行情越难估。10 日的历史法只有约 240 个互相重叠的样本，参考为主。</p>
          {act && <p>和{act.benchmark}比：跟踪误差 {act.tracking_error_pct}%，年化超额 {act.excess_ann_pct}%（t 值 {act.excess_nw_t ?? "—"}），信息比率 {act.information_ratio ?? "—"}。</p>}
          {bt && <p>回头检验：{bt.error ?? `${bt.n} 天里实际超过 ${bt.exceed} 次，按理该有 ${bt.expected} 次，p = ${bt.p_value}，${bt.ok ? "算得准" : "算得不准，上面的数字要打折看"}`}。</p>}
          {data.notes?.map((x) => <p key={x}>{x}</p>)}
        </div>
      </details>
    </>
  );
}

/** 占资金 vs 占风险:灰条是资金,蓝条是风险,风险明显更大的标橙 */
function Share({ title, rows }: { title: string; rows: { key: string; name: string; w: number; r: number }[] }) {
  const max = Math.max(1, ...rows.flatMap((x) => [x.w, x.r]));
  return (
    <div>
      <div className="mb-1 flex items-baseline justify-between text-[13px]">
        <h3 className="font-medium">{title}</h3>
        <span className="text-xs text-muted-foreground"><i className="mr-1 inline-block h-2 w-2 rounded-sm bg-muted-foreground/30" />占资金<i className="ml-3 mr-1 inline-block h-2 w-2 rounded-sm bg-primary" />占风险</span>
      </div>
      {rows.map((x) => (
        <div key={x.key} className="flex items-center gap-2 py-1 text-[13px]">
          <span className="w-20 shrink-0 truncate" title={x.name}>{x.name}</span>
          <span className="flex-1 space-y-0.5">
            <i className="block h-1.5 rounded-r-full bg-muted-foreground/30" style={{ width: `${(x.w / max) * 100}%` }} />
            <i className="block h-1.5 rounded-r-full bg-primary" style={{ width: `${(Math.max(0, x.r) / max) * 100}%` }} />
          </span>
          <span className="num w-24 text-right text-xs text-muted-foreground">{x.w.toFixed(0)}% → <span className={x.r > x.w * 1.3 ? "font-medium text-amber-700 dark:text-amber-500" : "text-foreground"}>{x.r.toFixed(0)}%</span></span>
        </div>
      ))}
    </div>
  );
}
