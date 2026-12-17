"use client";

import { useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";

interface Forecast {
  year: string;
  eps: number;
}

interface Props { code: string }

export function ConsensusEpsCard({ code }: Props) {
  const [forecasts, setForecasts] = useState<Forecast[]>([]);
  const [meta, setMeta] = useState<{ source?: string; analyst_count?: number | null; rating_buy?: number | null; as_of_date?: string } | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!code) return;
    setLoading(true);
    fetch(`/api/consensus-eps/${code}`)
      .then(r => r.ok ? r.json() : null)
      .then(d => { setForecasts(d?.forecasts ?? []); setMeta(d ?? null); })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [code]);

  if (loading || !forecasts.length) return null;

  const maxEps = Math.max(...forecasts.map(f => Math.abs(f.eps)));

  const first = forecasts[0], last = forecasts[forecasts.length - 1];
  const cagr = forecasts.length > 1 && first.eps > 0 && last.eps > 0 ? (Math.pow(last.eps / first.eps, 1 / (forecasts.length - 1)) - 1) * 100 : null;
  return (
    <Panel
      title={cagr != null ? `分析师预计每股收益每年${cagr >= 0 ? "增长" : "下降"} ${Math.abs(cagr).toFixed(0)}%` : "分析师预计的每股收益"}
      sub={`${meta?.source ?? "东方财富"}${meta?.analyst_count ? `，${meta.analyst_count} 位分析师` : ""}。是预测，不是公司公布的数`}
    >
      <div className="flex h-[150px] items-end gap-5">
        {forecasts.map((f) => (
          <div key={f.year} className="flex h-full max-w-[110px] flex-1 flex-col justify-end text-center text-[13px]">
            <span className="num font-medium">{f.eps.toFixed(2)}</span>
            <i className={`mt-1 rounded-t-md border border-b-0 border-dashed ${f.eps >= 0 ? "border-primary/60 bg-primary/20" : "border-down bg-down/20"}`} style={{ height: `${maxEps > 0 ? (Math.abs(f.eps) / maxEps) * 100 : 0}px` }} />
            <span className="border-t border-border pt-1 text-xs text-muted-foreground">{f.year}</span>
          </div>
        ))}
      </div>
    </Panel>
  );
}
