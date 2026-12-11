"use client";

import { useState } from "react";
import { ShieldAlert } from "lucide-react";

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
  active?: { error?: string; tracking_error_pct?: number; excess_ann_pct?: number; information_ratio?: number | null;
    excess_nw_t?: number | null; beta?: number; note?: string };
  stress?: { scenario: string; portfolio_return_pct: number; proxied: string[]; missing: string[] }[];
  var_backtest?: { error?: string; n?: number; exceed?: number; expected?: number; p_value?: number; ok?: boolean; method?: string };
  notes?: string[];
};

const METHODS: [string, string][] = [
  ["historical", "历史"], ["normal", "正态"], ["student_t", "t 分布"], ["cornish_fisher", "CF 修正"], ["monte_carlo", "蒙特卡洛"],
];
const KEYS: [string, string][] = [["1d_95", "1 日 95%"], ["1d_99", "1 日 99%"], ["10d_95", "10 日 95%"], ["10d_99", "10 日 99%"]];

/** D29.5 组合事前风险:点按钮才算(读 250 天行情 + 历史情景,约几秒),只读。 */
export function PortfolioRiskPanel({ pid }: { pid: number }) {
  const [data, setData] = useState<RiskResp | null>(null);
  const [loading, setLoading] = useState(false);

  const run = async () => {
    setLoading(true);
    try {
      const r = await fetch(`/api/portfolio/portfolios/${pid}/risk`);
      setData(r.ok ? await r.json() : { error: `请求失败 ${r.status}` });
    } catch (e) {
      setData({ error: String(e) });
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="rounded-md border border-border bg-card p-3 space-y-3">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2 text-sm font-medium">
          <ShieldAlert className="h-4 w-4 text-muted-foreground" />事前风险
          {data?.window && <span className="text-[10px] text-muted-foreground font-normal">按当前持仓 × {data.window.start} ~ {data.window.end} 日收益</span>}
        </div>
        <button onClick={run} disabled={loading}
          className="text-xs px-2 py-1 rounded border border-border hover:bg-muted disabled:opacity-50">
          {loading ? "计算中…" : data ? "重新计算" : "计算"}
        </button>
      </div>
      {data?.error && <div className="text-xs text-red-500">{data.error}</div>}
      {data?.var_es && (
        <>
          <div className="text-xs text-muted-foreground">
            年化波动 <b className="text-foreground">{data.vol_ann_pct}%</b> · 股票仓位 {data.portfolio?.stock_weight_pct}% · {data.portfolio?.positions} 只
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-xs tabular-nums">
              <thead>
                <tr className="text-muted-foreground">
                  <th className="text-left font-normal py-1">VaR / ES(亏损 % 总资产)</th>
                  {METHODS.map(([, l]) => <th key={l} className="text-right font-normal">{l}</th>)}
                </tr>
              </thead>
              <tbody>
                {KEYS.map(([k, label]) => (
                  <tr key={k} className="border-t border-border">
                    <td className="py-1">{label}</td>
                    {METHODS.map(([m]) => {
                      const c = data.var_es?.[k]?.[m] as VarCell | undefined;
                      return <td key={m} className="text-right">{c ? <>{c.var.toFixed(2)}<span className="text-muted-foreground"> / {c.es?.toFixed(2) ?? "–"}</span></> : "–"}</td>;
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="text-[10px] text-muted-foreground">每格是 VaR / ES。五种算法差距大说明尾部厚;10 日的历史法只有约 240 个重叠样本,参考为主。</div>
        </>
      )}
      {data?.component_var && (
        <div className="grid md:grid-cols-2 gap-3">
          <div>
            <div className="text-xs font-medium mb-1">风险贡献 · 行业(占资金 → 占风险)</div>
            {data.component_var.industries.slice(0, 8).map((g) => (
              <Bar key={g.industry} label={`${g.industry}(${g.n})`} w={g.weight_pct} r={g.risk_pct} />
            ))}
          </div>
          <div>
            <div className="text-xs font-medium mb-1">风险贡献 · 持仓前 8</div>
            {data.component_var.positions.slice(0, 8).map((p) => (
              <Bar key={p.code} label={`${p.name} ${p.code}`} w={p.weight_pct} r={p.risk_pct ?? 0} />
            ))}
          </div>
        </div>
      )}
      {data?.stress && (
        <div>
          <div className="text-xs font-medium mb-1">历史情景压力测试(当前持仓放回当时)</div>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
            {data.stress.map((s) => (
              <div key={s.scenario} className="rounded border border-border px-2 py-1">
                <div className="text-[10px] text-muted-foreground">{s.scenario}</div>
                <div className={`text-sm font-semibold tabular-nums ${s.portfolio_return_pct < 0 ? "text-green-600" : "text-red-500"}`}>
                  {s.portfolio_return_pct > 0 ? "+" : ""}{s.portfolio_return_pct}%
                </div>
                {(s.proxied.length > 0 || s.missing.length > 0) && (
                  <div className="text-[10px] text-muted-foreground">
                    {s.proxied.length > 0 && `${s.proxied.length} 只用行业代替`}{s.missing.length > 0 && ` · ${s.missing.length} 只缺`}
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
      {data?.active && !data.active.error && (
        <div className="text-xs text-muted-foreground">
          相对沪深 300:跟踪误差 <b className="text-foreground">{data.active.tracking_error_pct}%</b> · 超额年化 {data.active.excess_ann_pct}%
          (NW t {data.active.excess_nw_t ?? "–"}) · 信息比率 {data.active.information_ratio ?? "–"} · β {data.active.beta}
        </div>
      )}
      {data?.var_backtest && (
        <div className="text-[10px] text-muted-foreground">
          VaR 回验:{data.var_backtest.error ?? `${data.var_backtest.n} 天超限 ${data.var_backtest.exceed} 次(期望 ${data.var_backtest.expected}),Kupiec p = ${data.var_backtest.p_value}${data.var_backtest.ok ? ",通过" : ",不通过"}`}
        </div>
      )}
      {data?.notes && <div className="text-[10px] text-muted-foreground">{data.notes.join(";")}</div>}
    </div>
  );
}

function Bar({ label, w, r }: { label: string; w: number; r: number }) {
  const max = 100;
  return (
    <div className="flex items-center gap-2 text-[11px] py-0.5">
      <div className="w-32 truncate" title={label}>{label}</div>
      <div className="flex-1 relative h-3 bg-muted rounded-sm overflow-hidden">
        <div className="absolute inset-y-0 left-0 bg-slate-300" style={{ width: `${Math.min(w, max)}%` }} />
        <div className="absolute left-0 h-1.5 bottom-0 bg-blue-500" style={{ width: `${Math.max(0, Math.min(r, max))}%` }} />
      </div>
      <div className="w-24 text-right tabular-nums text-muted-foreground">{w.toFixed(1)}% → <span className={r > w * 1.3 ? "text-amber-600 font-medium" : ""}>{r.toFixed(1)}%</span></div>
    </div>
  );
}
