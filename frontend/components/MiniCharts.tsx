"use client";

// 界面 v3 固定图形:直方图、横条。纯 SVG / HTML,不依赖图表库,深浅色都读 CSS 变量。

/** 直方图:把一串数分到等宽的桶里,标出中位数 */
export function Histogram({ values, min = 0, max = 100, bins = 20, height = 160, unit = "", markers = [] }: {
  values: number[];
  min?: number;
  max?: number;
  bins?: number;
  height?: number;
  unit?: string;
  /** 竖线标记,如 { at: 70, label: "70 分" } */
  markers?: { at: number; label: string }[];
}) {
  const w = (max - min) / bins;
  const counts = Array.from({ length: bins }, () => 0);
  values.forEach((v) => {
    if (!Number.isFinite(v)) return;
    const i = Math.min(bins - 1, Math.max(0, Math.floor((v - min) / w)));
    counts[i] += 1;
  });
  const top = Math.max(1, ...counts);
  const sorted = [...values].filter(Number.isFinite).sort((a, b) => a - b);
  const med = sorted.length ? sorted[Math.floor(sorted.length / 2)] : null;
  const X = (v: number) => ((v - min) / (max - min)) * 100;
  const all = [...markers, ...(med != null ? [{ at: med, label: `中位数 ${med.toFixed(1)}${unit}` }] : [])];
  return (
    <div>
      <div className="relative" style={{ height }}>
        <div className="absolute inset-0 flex items-end gap-[2px]">
          {counts.map((c, i) => (
            <div key={i} className="group relative flex-1 rounded-t-[3px] bg-primary/70 transition-colors hover:bg-primary"
              style={{ height: `${(c / top) * 100}%`, minHeight: c ? 2 : 0 }}>
              <span className="pointer-events-none absolute -top-5 left-1/2 hidden -translate-x-1/2 whitespace-nowrap rounded bg-popover px-1.5 text-[10px] shadow group-hover:block">
                {(min + i * w).toFixed(0)}–{(min + (i + 1) * w).toFixed(0)}{unit}:{c}
              </span>
            </div>
          ))}
        </div>
        {all.map((m, i) => (
          <div key={i} className="pointer-events-none absolute inset-y-0 border-l border-dashed border-foreground/50" style={{ left: `${X(m.at)}%` }}>
            <span className="absolute left-1 whitespace-nowrap text-[10px] text-muted-foreground" style={{ top: i * 13 }}>{m.label}</span>
          </div>
        ))}
      </div>
      <div className="mt-1 flex justify-between font-mono text-[10px] text-muted-foreground">
        <span>{min}{unit}</span><span>{(min + max) / 2}{unit}</span><span>{max}{unit}</span>
      </div>
    </div>
  );
}

/** 横条:标签 + 条 + 数值;条长按最大值;可点 */
export function HBars({ rows, max, fmt = (v) => v.toFixed(1), tone, onPick, picked }: {
  rows: { key: string; label: string; value: number; sub?: string }[];
  max?: number;
  fmt?: (v: number) => string;
  /** 每行颜色,默认主色 */
  tone?: (v: number) => string;
  onPick?: (key: string) => void;
  picked?: string | null;
}) {
  const top = max ?? Math.max(1e-9, ...rows.map((r) => Math.abs(r.value)));
  return (
    <div className="space-y-1">
      {rows.map((r) => {
        const Tag = onPick ? "button" : "div";
        return (
          <Tag key={r.key} {...(onPick ? { onClick: () => onPick(r.key), type: "button" as const } : {})}
            className={`grid w-full grid-cols-[minmax(0,7.5em)_1fr_auto] items-center gap-2 rounded-lg px-1.5 py-0.5 text-left text-xs ${onPick ? "hover:bg-[var(--glass-strong)]" : ""} ${picked === r.key ? "bg-[var(--glass-strong)] font-medium" : ""}`}>
            <span className="truncate" title={r.label}>{r.label}</span>
            <span className="h-2.5 rounded-full bg-[var(--hair)]">
              <span className="block h-full rounded-full" style={{ width: `${Math.min(100, (Math.abs(r.value) / top) * 100)}%`, background: tone?.(r.value) ?? "var(--primary)" }} />
            </span>
            <span className="font-mono tabular-nums">{fmt(r.value)}{r.sub ? <span className="ml-1 text-muted-foreground">{r.sub}</span> : null}</span>
          </Tag>
        );
      })}
    </div>
  );
}
