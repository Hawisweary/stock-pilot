"use client";
import { useEffect, useState, useMemo } from "react";
import Link from "next/link";
import { ScoreAlertCard } from "@/components/ScoreAlertCard";
import { PageHeader, KpiStrip, Panel, Split, Switch } from "@/components/PageShell";
import { Histogram, HBars } from "@/components/MiniCharts";

/** 分数越高蓝色越深。涨跌才用红绿,分数不用 */
const heatColor = (score: number) => `color-mix(in oklab, var(--primary) ${(6 + Math.max(0, Math.min(1, (score - 20) / 60)) * 84).toFixed(0)}%, transparent)`;

const DIM_CN: Record<string, string> = {
  fundamental: "基本面", val: "估值面", technical: "技术面",
  capital: "资金面", sentiment: "新闻面", policy: "政策面",
  mood: "情绪面", quality: "质量", industry: "行业", market_env: "环境",
  composite_v5: "综合", "V5综合": "综合",
};

type HeatRow = Record<string, string | number | null | undefined> & {
  stock_id: number; code: string; name: string; industry?: string;
};

const SHOW = 80;

export default function HeatmapPage() {
  const [data, setData] = useState<{ dims: string[]; matrix: HeatRow[] } | null>(null);
  // 后端返回中文维度 key(基本面/…/V5综合)+ industry 字段;默认选综合分
  const [activeDim, setActiveDim] = useState("V5综合");
  const [selected, setSelected] = useState<HeatRow | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const [all, setAll] = useState(false);
  useEffect(() => setAll(false), [picked, activeDim]);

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
  const sel = selected ?? curRows[0] ?? null;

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

      <div className="mb-6"><Switch label="看哪个维度" value={activeDim} onChange={setActiveDim} options={dims.map((d) => ({ id: d, label: DIM_CN[d] ?? d }))} /></div>

      <KpiStrip
        items={[
          { label: "覆盖股票", value: vals.length.toLocaleString("zh-CN"), sub: `${grouped.length} 个行业` },
          { label: `${dimName}分的中位数`, value: med != null ? med.toFixed(1) : "—", sub: "满分 100" },
          { label: "70 分以上", value: hi.toLocaleString("zh-CN"), sub: vals.length ? `占 ${((hi / vals.length) * 100).toFixed(1)}%` : "" },
          { label: "平均分最高的行业", value: indAvg[0]?.label ?? "—", sub: indAvg[0] ? `平均 ${indAvg[0].value.toFixed(1)}，${indAvg[0].sub}` : "" },
        ]}
      />

      {data.matrix.length === 0 ? (
        <p className="text-sm text-muted-foreground">还没有评分。到“数据”页更新一次就有了。</p>
      ) : (
        <>
          <div className="grid grid-cols-[minmax(0,1fr)] gap-x-10 lg:grid-cols-2 lg:[&>*+*]:border-l lg:[&>*+*]:border-border lg:[&>*+*]:pl-10">
            <Panel title={`一半的股票${dimName}分在 ${med?.toFixed(0) ?? "—"} 以下`} sub={`${vals.length.toLocaleString("zh-CN")} 只股票的分布，70 分以上的少`}>
              <Histogram values={vals} markers={[{ at: 70, label: "70 分" }]} height={230} />
            </Panel>
            <Panel title="各行业平均分" sub="点一个行业，下面换成这个行业的股票">
              <div className="max-h-[262px] overflow-y-auto pr-1">
                <HBars rows={indAvg} max={100} onPick={(k) => { setPicked(k); setSelected(null); }} picked={curInd} />
              </div>
            </Panel>
          </div>

          <Panel title={`${curInd ?? ""}：${curRows.length} 只股票的${dimName}分`} sub="蓝色越深分越高。点一只看它的各个维度">
            <Split side={sel && (
              <div className="max-lg:mt-6">
                <h3 className="text-sm font-semibold">{sel.name} <span className="num text-xs font-normal text-muted-foreground">{sel.code}</span></h3>
                <div className="mt-2.5">
                  <HBars rows={dims.filter((d) => sel[d] != null).map((d) => ({ key: d, label: DIM_CN[d] ?? d, value: Number(sel[d]) }))} max={100} fmt={(v) => v.toFixed(0)} />
                </div>
                <Link href={`/stocks/${sel.stock_id}`} className="mt-3 inline-block text-sm text-primary hover:underline">看这只股票</Link>
              </div>
            )}>
              <div className="grid grid-cols-[repeat(auto-fill,minmax(84px,1fr))] gap-[2px]">
                {curRows.slice(0, all ? undefined : SHOW).map((row) => {
                  const v = row[activeDim];
                  const num = v == null ? null : Number(v);
                  return (
                    <button key={row.code} type="button" onClick={() => setSelected(row)} aria-pressed={sel?.code === row.code} title={`${row.name} ${row.code}`}
                      className="flex min-h-[50px] flex-col justify-between rounded-lg px-2 py-1.5 text-left transition-[filter] hover:brightness-95 aria-pressed:shadow-[inset_0_0_0_2px_var(--foreground)] dark:hover:brightness-125"
                      style={{ background: num == null ? "var(--hair)" : heatColor(num), color: num != null && num >= 78 ? "#fff" : undefined }}>
                      <span className="truncate text-xs">{row.name}</span>
                      <b className="num text-[15px] font-semibold leading-none">{num != null ? num.toFixed(0) : "—"}</b>
                    </button>
                  );
                })}
              </div>
              {!all && curRows.length > SHOW && <button type="button" onClick={() => setAll(true)} className="mt-3 text-sm text-primary hover:underline">看全部 {curRows.length} 只</button>}
            </Split>
          </Panel>

          <ScoreAlertCard />
        </>
      )}
    </div>
  );
}
