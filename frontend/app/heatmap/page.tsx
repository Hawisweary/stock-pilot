"use client";
import { useEffect, useState, useMemo } from "react";
import { useRouter } from "next/navigation";
import { X } from "lucide-react";
import { ScoreAlertCard } from "@/components/ScoreAlertCard";
import { PageHeader, KpiStrip, Panel, SourceTag } from "@/components/PageShell";
import { Histogram, HBars } from "@/components/MiniCharts";

function heatColor(score: number) {
  if (score >= 80) return "#16a34a";
  if (score >= 65) return "#22c55e";
  if (score >= 50) return "#84cc16";
  if (score >= 35) return "#eab308";
  if (score >= 20) return "#f97316";
  return "#ef4444";
}

const DIM_CN: Record<string, string> = {
  fundamental: "基本面", val: "估值面", technical: "技术面",
  capital: "资金面", sentiment: "新闻面", policy: "政策面",
  mood: "情绪面", quality: "质量", industry: "行业", market_env: "环境",
  composite_v5: "综合",
};

type HeatRow = Record<string, string | number | null | undefined> & {
  stock_id: number; code: string; name: string; industry?: string;
};

export default function HeatmapPage() {
  const [data, setData] = useState<{ dims: string[]; matrix: HeatRow[] } | null>(null);
  // 后端返回中文维度 key(基本面/…/V5综合)+ industry 字段;默认选综合分
  const [activeDim, setActiveDim] = useState("V5综合");
  const [selected, setSelected] = useState<HeatRow | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const router = useRouter();

  useEffect(() => {
    fetch("/api/v5/heatmap")
      .then((r) => r.json())
      .then(setData)
      .catch(() => setData({ dims: [], matrix: [] }));
  }, []);

  // Group by industry
  const grouped = useMemo(() => {
    if (!data?.matrix.length) return [];
    const map = new Map<string, HeatRow[]>();
    for (const row of data.matrix) {
      const ind = (row.industry as string) || "其他";
      const arr = map.get(ind) ?? [];
      arr.push(row);
      map.set(ind, arr);
    }
    // sort each group by activeDim desc
    const sorted: { industry: string; rows: HeatRow[] }[] = [];
    map.forEach((rows, industry) => {
      sorted.push({
        industry,
        rows: [...rows].sort((a, b) => {
          const va = Number(a[activeDim] ?? 0);
          const vb = Number(b[activeDim] ?? 0);
          return vb - va;
        }),
      });
    });
    // sort groups by avg score desc
    return sorted.sort((a, b) => {
      const avgA = a.rows.reduce((s, r) => s + Number(r[activeDim] ?? 0), 0) / a.rows.length;
      const avgB = b.rows.reduce((s, r) => s + Number(r[activeDim] ?? 0), 0) / b.rows.length;
      return avgB - avgA;
    });
  }, [data, activeDim]);

  const indAvg = grouped.map(({ industry, rows }) => ({
    key: industry,
    label: industry,
    value: rows.reduce((s, r) => s + Number(r[activeDim] ?? 0), 0) / rows.length,
    sub: `${rows.length} 只`,
  }));
  const curInd = picked && grouped.some((g) => g.industry === picked) ? picked : grouped[0]?.industry ?? null;
  const curRows = grouped.find((g) => g.industry === curInd)?.rows ?? [];

  if (!data) return <div className="animate-pulse h-96 bg-muted rounded" />;

  const dims = data.dims.length ? data.dims : ["V5综合"];
  const vals = data.matrix.map((r) => Number(r[activeDim])).filter((v) => Number.isFinite(v));
  const sorted = [...vals].sort((a, b) => a - b);
  const med = sorted.length ? sorted[Math.floor(sorted.length / 2)] : null;
  const hi = vals.filter((v) => v >= 70).length;
  const dimName = DIM_CN[activeDim] ?? activeDim;

  return (
    <div>
      <PageHeader />

      <div className="afr-glass mb-4 flex flex-wrap items-center gap-1 rounded-2xl p-1.5" role="tablist" aria-label="评分维度">
        {dims.map((d) => (
          <button
            key={d}
            role="tab"
            aria-selected={activeDim === d}
            onClick={() => setActiveDim(d)}
            className={`rounded-full px-3 py-1 text-xs transition-colors ${
              activeDim === d ? "bg-[var(--glass-strong)] font-medium text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground"
            }`}
          >
            {DIM_CN[d] ?? d}
          </button>
        ))}
      </div>

      <KpiStrip
        items={[
          { label: "覆盖股票", value: vals.length.toLocaleString("zh-CN"), sub: `${grouped.length} 个行业` },
          { label: `${dimName} · 中位数`, value: med != null ? med.toFixed(1) : "—", sub: "满分 100" },
          { label: "70 分以上", value: hi.toLocaleString("zh-CN"), sub: vals.length ? `占 ${((hi / vals.length) * 100).toFixed(1)}%` : "" },
          { label: "平均分最高的行业", value: indAvg[0]?.label ?? "—", sub: indAvg[0] ? `平均 ${indAvg[0].value.toFixed(1)} · ${indAvg[0].sub}` : "" },
        ]}
      />

      {data.matrix.length === 0 ? (
        <p className="text-sm text-muted-foreground">暂无 V5 数据，请先在数据页同步 V5 或重算评分。</p>
      ) : (
        <>
          <div className="grid grid-cols-1 gap-x-12 lg:grid-cols-2">
            <Panel title={`${dimName} · 分数分布`} source={<SourceTag>{vals.length} 只</SourceTag>} className="!mb-0">
              <Histogram values={vals} markers={[{ at: 70, label: "70 分" }]} height={220} />
            </Panel>
            <Panel title="各行业平均分" source="点一个行业，看下面每只股票" className="!mb-0">
              <div className="max-h-[252px] overflow-y-auto pr-1">
                <HBars rows={indAvg} max={100} onPick={setPicked} picked={curInd}
                  tone={(v) => heatColor(v)} />
              </div>
            </Panel>
          </div>

          <Panel title={`${curInd ?? ""} · 每只股票的${dimName}`} source={<SourceTag>{curRows.length} 只 · 色块越绿分越高</SourceTag>} className="mt-4">
            <div className="flex gap-4">
              <div className="flex flex-1 flex-wrap content-start gap-1.5">
                {curRows.map((row) => {
                  const v = row[activeDim];
                  const num = v == null ? null : Number(v);
                  const bg = num == null ? "#e5e7eb" : heatColor(num);
                  return (
                    <button
                      key={row.code}
                      onClick={() => setSelected(row)}
                      className={`rounded-lg p-1.5 text-left transition-transform hover:scale-105 ${selected?.code === row.code ? "ring-2 ring-primary" : ""}`}
                      style={{ backgroundColor: bg, color: num != null && num >= 50 ? "#fff" : "#1a1a1a", minWidth: "62px" }}
                    >
                      <div className="font-mono text-[9px] opacity-80">{row.code}</div>
                      <div className="max-w-[56px] truncate text-[10px] font-semibold">{String(row.name).slice(0, 4)}</div>
                      <div className="text-xs font-bold">{num != null ? num.toFixed(0) : "—"}</div>
                    </button>
                  );
                })}
              </div>

              {selected && (
                <div className="afr-glass-strong sticky top-4 h-fit w-56 shrink-0 space-y-3 rounded-2xl p-4">
                  <div className="flex items-start justify-between">
                    <div>
                      <div className="text-sm font-bold">{selected.name}</div>
                      <div className="font-mono text-xs text-muted-foreground">{selected.code}</div>
                    </div>
                    <button onClick={() => setSelected(null)} className="text-muted-foreground hover:text-foreground" aria-label="关闭">
                      <X className="h-4 w-4" />
                    </button>
                  </div>
                  <HBars
                    rows={dims.map((d) => ({ key: d, label: DIM_CN[d] ?? d, value: selected[d] == null ? 0 : Number(selected[d]) }))}
                    max={100}
                    fmt={(v) => v.toFixed(0)}
                    tone={(v) => heatColor(v)}
                  />
                  <button
                    onClick={() => router.push(`/stocks/${selected.stock_id}`)}
                    className="w-full rounded-full bg-primary px-3 py-1.5 text-xs text-primary-foreground hover:opacity-90"
                  >
                    查看详情 →
                  </button>
                </div>
              )}
            </div>
          </Panel>

          <ScoreAlertCard />
        </>
      )}
    </div>
  );
}
