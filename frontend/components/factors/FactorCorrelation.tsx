"use client";

// 哪些因子其实是一回事:相关矩阵,颜色越深越像
import { useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";
import { api } from "@/lib/api";
import { factorLabel, icBg, type Factor } from "./common";

export function FactorCorrelation({ factors }: { factors: Factor[] }) {
  const [d, setD] = useState<{ matrix: Record<string, Record<string, number>>; factors: string[]; date?: string } | null>(null);
  const [err, setErr] = useState(false);
  useEffect(() => { api.factorCorrelation().then(setD).catch(() => setErr(true)); }, []);
  if (err) return <p className="text-sm text-muted-foreground">现在取不到，稍后再来看。</p>;
  if (!d) return <div className="h-96 animate-pulse rounded-xl bg-[var(--hair)]" />;
  const name = (id: string) => { const f = factors.find((x) => x.factor_id === id); return f ? factorLabel(f) : id; };
  const pairs = d.factors.flatMap((a, i) => d.factors.slice(i + 1).map((b) => ({ a, b, v: d.matrix[a]?.[b] }))).filter((p) => p.v != null).sort((x, y) => Math.abs(y.v) - Math.abs(x.v));
  const same = pairs.filter((p) => Math.abs(p.v) >= 0.6);
  return (
    <Panel title={same.length ? `${same.length} 对因子很像，放在一起等于算了两遍` : "这些因子彼此不重复"} sub="1 是完全一样，0 是没关系，负数是相反。0.6 以上就算很像">
      {same.length > 0 && (
        <ul className="mb-5 flex flex-wrap gap-x-8 gap-y-1 text-sm">
          {same.slice(0, 6).map((p) => <li key={p.a + p.b}>“{name(p.a)}”和“{name(p.b)}” <b className="num font-semibold">{p.v.toFixed(2)}</b></li>)}
        </ul>
      )}
      <div className="overflow-x-auto">
        <table className="border-separate border-spacing-[2px] text-xs">
          <thead><tr><th />{d.factors.map((f) => <th key={f} className="num pb-1 font-normal text-muted-foreground" title={name(f)}>{f}</th>)}</tr></thead>
          <tbody>
            {d.factors.map((a, i) => (
              <tr key={a}>
                <td className="whitespace-nowrap pr-3 text-right text-[13px]">{name(a)} <span className="num text-xs text-muted-foreground">{a}</span></td>
                {d.factors.map((b, j) => {
                  const v = d.matrix[a]?.[b];
                  return <td key={b} title={`${name(a)} 和 ${name(b)}`} className="num h-9 min-w-[50px] rounded-md text-center" style={v == null || i === j ? { background: "var(--hair)" } : { background: icBg(v, 1) }}>{i === j ? "" : v == null ? "—" : v.toFixed(2)}</td>;
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
