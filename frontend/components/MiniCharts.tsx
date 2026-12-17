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
/** 等宽字体里一段字占几格,汉字算两格 */
const cells = (t: string) => [...t].reduce((n, c) => n + (c > "\u2e80" ? 2 : 1), 0);

export function HBars({ rows, max, fmt = (v) => v.toFixed(1), tone, onPick, picked, labelWidth = "7.5em" }: {
  rows: { key: string; label: string; value: number; sub?: string; color?: string }[];
  max?: number;
  fmt?: (v: number) => string;
  /** 每行颜色,默认主色 */
  tone?: (v: number) => string;
  onPick?: (key: string) => void;
  picked?: string | null;
  /** 名字那一列最宽多少,英文名可以放宽 */
  labelWidth?: string;
}) {
  const top = max ?? Math.max(1e-9, ...rows.map((r) => Math.abs(r.value)));
  // 数字列给同样的宽度,条才对得齐
  const wv = Math.max(0, ...rows.map((r) => cells(fmt(r.value)))), ws = Math.max(0, ...rows.map((r) => cells(r.sub ?? "")));
  return (
    <div className="space-y-1">
      {rows.map((r) => {
        const Tag = onPick ? "button" : "div";
        return (
          <Tag key={r.key} {...(onPick ? { onClick: () => onPick(r.key), type: "button" as const } : {})}
            style={{ gridTemplateColumns: `minmax(0,${labelWidth}) 1fr auto` }}
            className={`grid w-full items-center gap-2 rounded-lg px-1.5 py-0.5 text-left text-xs ${onPick ? "hover:bg-[var(--glass-strong)]" : ""} ${picked === r.key ? "bg-[var(--glass-strong)] font-medium" : ""}`}>
            <span className="truncate" title={r.label}>{r.label}</span>
            <span className="h-2.5 rounded-full bg-[var(--hair)]">
              <span className="block h-full rounded-full" style={{ width: `${Math.min(100, (Math.abs(r.value) / top) * 100)}%`, background: r.color ?? tone?.(r.value) ?? "var(--primary)" }} />
            </span>
            <span className="whitespace-nowrap font-mono tabular-nums"><span className="inline-block text-right" style={{ minWidth: `${wv}ch` }}>{fmt(r.value)}</span>{ws > 0 && <span className="ml-2 inline-block text-right font-normal text-muted-foreground" style={{ minWidth: `${ws}ch` }}>{r.sub}</span>}</span>
          </Tag>
        );
      })}
    </div>
  );
}

export type ForestPoint = { kind: "disc" | "val" | "full"; v: number };

/** 森林图:每行一条结论,空心 = 发现段 t,实心 = 验证段 t,方块 = 全样本 t;虚线 = ±门槛 */
export function ForestPlot({ rows, limit = 5, threshold = 1.645 }: {
  rows: { key: string; label: string; points: ForestPoint[]; tone: string; onClick?: () => void }[];
  limit?: number;
  threshold?: number;
}) {
  const X = (v: number) => ((Math.max(-limit, Math.min(limit, v)) + limit) / (2 * limit)) * 100;
  const ticks = [-limit, -threshold, 0, threshold, limit];
  return (
    <div className="text-xs">
      {rows.map((r) => (
        <div key={r.key} className="grid grid-cols-[minmax(0,15em)_1fr] items-center gap-3">
          <button type="button" onClick={r.onClick} className="truncate py-1 text-left hover:text-primary" title={r.label}>{r.label}</button>
          <div className="relative h-7">
            <i className="absolute inset-y-0 border-l border-foreground/15" style={{ left: `${X(0)}%` }} />
            <i className="absolute inset-y-0 border-l border-dashed border-foreground/35" style={{ left: `${X(-threshold)}%` }} />
            <i className="absolute inset-y-0 border-l border-dashed border-foreground/35" style={{ left: `${X(threshold)}%` }} />
            {r.points.length === 0 && <span className="absolute left-1 top-1.5 text-[10px] text-muted-foreground">没有 t 值，见下面说明</span>}
            {r.points.length > 1 && (
              <i className="absolute top-1/2 h-px -translate-y-1/2 bg-foreground/25"
                style={{ left: `${Math.min(...r.points.map((p) => X(p.v)))}%`, width: `${Math.max(...r.points.map((p) => X(p.v))) - Math.min(...r.points.map((p) => X(p.v)))}%` }} />
            )}
            {r.points.map((p, i) => (
              <span key={i} title={`${p.kind === "disc" ? "发现段" : p.kind === "val" ? "验证段" : "全样本"} t ${p.v}`}
                className={`absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 border-2 ${p.kind === "full" ? "rounded-[2px]" : "rounded-full"}`}
                style={{ left: `${X(p.v)}%`, borderColor: r.tone, background: p.kind === "disc" ? "var(--card)" : r.tone }} />
            ))}
          </div>
        </div>
      ))}
      <div className="grid grid-cols-[minmax(0,15em)_1fr] gap-3">
        <span />
        <div className="relative mt-1 h-4 font-mono text-[10px] text-muted-foreground">
          {ticks.map((t) => (
            <span key={t} className="absolute -translate-x-1/2" style={{ left: `${X(t)}%` }}>{t === 0 || Math.abs(t) === limit ? String(t) : t.toFixed(3)}</span>
          ))}
        </div>
      </div>
    </div>
  );
}

/** 盈亏条:从 0 往两边画,红赚绿亏;按数值从高到低排好再传进来 */
export function PnlBars({ rows, onPick, picked, fmt }: {
  rows: { key: string; label: string; value: number; title?: string }[];
  onPick?: (key: string) => void;
  picked?: string | null;
  /** 默认“+1.2%” */
  fmt?: (v: number) => string;
}) {
  const lo = Math.min(0, ...rows.map((r) => r.value));
  const hi = Math.max(0, ...rows.map((r) => r.value));
  const span = hi - lo || 1;
  const zero = (-lo / span) * 100;
  return (
    <div>
      {rows.map((r) => (
        <button key={r.key} type="button" onClick={() => onPick?.(r.key)} title={r.title} aria-pressed={picked === undefined ? undefined : picked === r.key}
          className="grid aria-pressed:bg-[var(--glass-sel)] aria-pressed:font-medium h-[27px] w-full grid-cols-[minmax(0,7.5rem)_1fr_3.75rem] items-center gap-2 rounded-md px-1 text-left text-[13px] transition-colors hover:bg-[var(--glass-sel)]">
          <span className="truncate" title={r.title ?? r.label}>{r.label}</span>
          <span className="relative h-2.5">
            <i className="absolute inset-y-[-8px] w-px bg-foreground/15" style={{ left: `${zero}%` }} />
            <i className={`absolute inset-y-0 min-w-[2px] ${r.value >= 0 ? "rounded-r-full bg-up" : "rounded-l-full bg-down"}`}
              style={r.value >= 0 ? { left: `${zero}%`, width: `${(r.value / span) * 100}%` } : { right: `${100 - zero}%`, width: `${(-r.value / span) * 100}%` }} />
          </span>
          <span className={`num text-right ${r.value > 0 ? "text-up" : r.value < 0 ? "text-down" : ""}`}>{fmt ? fmt(r.value) : `${r.value > 0 ? "+" : ""}${r.value.toFixed(1)}%`}</span>
        </button>
      ))}
    </div>
  );
}
