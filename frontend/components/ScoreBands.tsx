"use client";

import type { Band } from "@/components/StockList";

const BINS = 50;
const REGIONS: { id: Band; label: string; from: number; to: number }[] = [
  { id: "low", label: "40 分以下", from: 0, to: 40 },
  { id: "mid", label: "40–60 分", from: 40, to: 60 },
  { id: "high", label: "60 分以上", from: 60, to: 100 },
];

/** 分数分布,兼筛选:点一段只看那一段的股票,再点一次看全部 */
export function ScoreBands({ scores, counts, band, onBand }: { scores: number[]; counts: Record<Band, number>; band: Band; onBand: (b: Band) => void }) {
  const bins = Array.from({ length: BINS }, () => 0);
  for (const v of scores) if (v > 0) bins[Math.max(0, Math.min(BINS - 1, Math.floor((v / 100) * BINS)))] += 1; // 0 分是被剔除的,单独在“要回避”里
  const top = Math.max(1, ...bins);
  const quick = (id: Band, label: string) => (
    <button type="button" aria-pressed={band === id} onClick={() => onBand(id)}
      className={`block text-left text-[13px] hover:text-foreground ${band === id ? "text-foreground" : "text-muted-foreground"}`}>
      <span className={band === id ? "border-b-2 border-primary font-medium" : ""}>{label}</span>
      <span className="num mt-0.5 block text-lg font-semibold leading-tight">{counts[id].toLocaleString()}</span>
    </button>
  );
  return (
    <div className="mb-6 flex items-end gap-6 sm:gap-9">
      <div className="flex shrink-0 flex-col gap-3 pb-0.5">{quick("all", "全部")}{quick("veto", "要回避")}</div>
      <div className="min-w-0 flex-1">
        <div className="flex h-[92px] items-end gap-px sm:gap-[2px]" aria-hidden>
          {bins.map((c, i) => {
            const mid = ((i + 0.5) / BINS) * 100;
            const on = band === "all" || REGIONS.some((r) => r.id === band && mid >= r.from && mid < r.to);
            return <i key={i} className={`flex-1 rounded-t-[2px] transition-colors ${on ? "bg-primary/60" : "bg-muted-foreground/25"}`} style={{ height: `${(c / top) * 100}%`, minHeight: c ? 2 : 0 }} />;
          })}
        </div>
        <div className="flex">
          {REGIONS.map((r) => (
            <button key={r.id} type="button" aria-pressed={band === r.id} onClick={() => onBand(band === r.id ? "all" : r.id)} style={{ width: `${r.to - r.from}%` }}
              className={`min-w-0 border-t-2 px-1 pt-1.5 text-[13px] transition-colors hover:text-foreground ${r.from ? "ml-[2px]" : ""} ${band === r.id ? "border-primary font-medium text-foreground" : "border-border text-muted-foreground"}`}>
              <span className="block truncate sm:inline">{r.label}</span> <span className="num">{counts[r.id].toLocaleString()}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
