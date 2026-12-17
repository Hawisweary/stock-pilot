"use client";

// 界面 v3 的“形状”:一种信息一种样子,不用卡片装。颜色都读 CSS 变量。
import Link from "next/link";
import { signed } from "@/components/backtest/fmt";

export const cnDate = (d: string) => `${Number(d.slice(5, 7))} 月 ${Number(d.slice(8, 10))} 日`;

/** 顶部一行行情:名字 点位 涨跌幅 */
export function Ticker({ items }: { items: { key: string; name: string; last: number; chg: number | null }[] }) {
  return (
    <div className="mb-6 flex flex-wrap gap-x-7 gap-y-1 border-b border-border pb-3 text-[13px] text-muted-foreground">
      {items.map((i) => (
        <span key={i.key} className="whitespace-nowrap">
          {i.name} <b className="num mx-0.5 font-medium text-foreground">{i.last.toLocaleString("zh-CN", { maximumFractionDigits: 0 })}</b>{" "}
          <span className={`num ${i.chg == null || i.chg === 0 ? "" : i.chg > 0 ? "text-up" : "text-down"}`}>{signed(i.chg, 2)}</span>
        </span>
      ))}
    </div>
  );
}

/** 色块图:一整块,格子挨着;红赚绿亏,越深越多。先按大小排好再传进来 */
export function HeatGrid({ rows, full = 30, picked, digits = 1, dense, onPick }: {
  rows: { key: string; label: string; value: number; href?: string; title?: string }[];
  /** 到多少 % 颜色最深 */
  full?: number;
  picked?: string;
  digits?: number;
  /** 格子多(二十个以上)时排密一点 */
  dense?: boolean;
  /** 不跳转,点了做别的 */
  onPick?: (key: string) => void;
}) {
  // 5 列(手机 2 列)排不满时,第一格加宽把空补上
  const pad = (cols: number) => ((cols - (rows.length % cols)) % cols) + 1;
  return (
    <div className={`afr-heat grid grid-cols-2 gap-[2px] overflow-hidden rounded-xl ${dense ? "md:grid-cols-8" : "md:grid-cols-5"}`} style={{ "--w2": pad(2), "--w5": pad(dense ? 8 : 5) } as React.CSSProperties}>
      {rows.map((r) => {
        const pct = 8 + 52 * Math.min(1, Math.abs(r.value) / full);
        return (
          <Cell key={r.key} href={r.href} onClick={onPick && (() => onPick(r.key))} title={r.title ?? r.label} current={picked === r.key}
            className={`flex ${dense ? "h-[64px]" : "h-[74px]"} min-w-0 flex-col justify-between px-3 py-2.5 text-[13px] transition-[filter] hover:brightness-95 aria-[current]:shadow-[inset_0_0_0_2px_var(--primary)] dark:hover:brightness-125`}
            style={{ background: `color-mix(in oklab, var(--${r.value >= 0 ? "up" : "down"}) ${pct.toFixed(0)}%, transparent)` }}>
            <span className="truncate">{r.label}</span>
            <b className="num text-[17px] font-semibold leading-none">{signed(r.value, digits)}</b>
          </Cell>
        );
      })}
    </div>
  );
}

function Cell({ href, onClick, current, ...p }: { href?: string; onClick?: () => void; current: boolean; title: string; className: string; style: React.CSSProperties; children: React.ReactNode }) {
  const aria = { "aria-current": current ? ("true" as const) : undefined };
  return href ? <Link href={href} {...aria} {...p} /> : <button type="button" onClick={onClick} {...aria} {...p} className={`${p.className} text-left`} />;
}

/** 时间线:今天实心,以后空心 */
export function Timeline({ items }: { items: { when: string; text: React.ReactNode; href?: string; now?: boolean }[] }) {
  return (
    <ol>
      {items.map((t, i) => (
        <li key={i} className="relative grid grid-cols-[4.8em_1fr] gap-x-2 pb-3.5 pl-5 text-sm last:pb-0">
          <i className={`absolute left-0 top-[7px] h-2 w-2 rounded-full ${t.now ? "bg-primary" : "border-2 border-muted-foreground/70"}`} />
          {i < items.length - 1 && <i className="absolute bottom-[-5px] left-[3.5px] top-[19px] w-px bg-border" />}
          <span className="text-muted-foreground">{t.when}</span>
          {t.href ? <Link href={t.href} className="hover:text-primary hover:underline">{t.text}</Link> : <span>{t.text}</span>}
        </li>
      ))}
    </ol>
  );
}

/** 尺子:一个值在两头之间的位置(0–100) */
export function Scale({ at, from, to, label }: { at: number; from: string; to: string; label: string }) {
  const x = Math.max(2, Math.min(98, at));
  return (
    <div role="img" aria-label={label}>
      <div className="relative mt-3 h-2 rounded-full bg-[linear-gradient(90deg,color-mix(in_oklab,var(--muted-foreground)_45%,transparent),color-mix(in_oklab,var(--muted-foreground)_14%,transparent)_50%,color-mix(in_oklab,var(--primary)_55%,transparent))]">
        <i className="absolute top-1/2 h-[18px] w-[18px] -translate-x-1/2 -translate-y-1/2 rounded-full border-[5px] border-primary bg-white" style={{ left: `${x}%` }} />
      </div>
      <div className="mt-2.5 flex justify-between text-xs text-muted-foreground"><span>{from}</span><span>{to}</span></div>
    </div>
  );
}

/** 五档圆点:-2 到 +2,亮的那颗是它的位置 */
export function Dots({ value }: { value: number | null | undefined }) {
  if (value == null) return <span className="text-xs text-muted-foreground">缺数据</span>;
  const v = Math.max(-2, Math.min(2, Math.round(value)));
  return (
    <span role="img" aria-label={`${v > 0 ? "+" : ""}${v}（-2 到 +2）`} className="flex w-full items-center justify-between">
      {[-2, -1, 0, 1, 2].map((p) => (
        <i key={p} className={`rounded-full ${p === v ? "h-3 w-3" : "mx-[3px] h-1.5 w-1.5 bg-foreground/15"}`}
          style={p === v ? { background: v > 0 ? "var(--up)" : v < 0 ? "var(--down)" : "var(--muted-foreground)" } : undefined} />
      ))}
    </span>
  );
}

/** 分布里的位置:灰柱是全部,蓝柱是它 */
export function PositionHist({ counts, at, from, to, label }: { counts: number[]; at: number; from: string; to: string; label: string }) {
  const top = Math.max(1, ...counts);
  const left = ((at + 0.5) / counts.length) * 100;
  return (
    <div role="img" aria-label={label}>
      <div className="relative flex h-[72px] items-end gap-[1.5px] pt-5">
        {counts.map((c, i) => (
          <i key={i} className={`min-h-[2px] flex-1 rounded-t-[2px] ${i === at ? "bg-primary" : "bg-muted-foreground/35"}`} style={{ height: `${Math.max(c ? 4 : 0, (c / top) * 100)}%` }} />
        ))}
        <i className="absolute bottom-0 top-[18px] border-l border-dashed border-primary" style={{ left: `${left}%` }} />
        <span className="absolute top-0 -translate-x-1/2 whitespace-nowrap text-xs font-semibold text-primary" style={{ left: `${Math.max(12, Math.min(88, left))}%` }}>它在这里</span>
      </div>
      <div className="mt-1 flex justify-between text-xs text-muted-foreground"><span>{from}</span><span>{to}</span></div>
    </div>
  );
}

/** 持仓条:一整条是全部的钱,每段一只股票,红赚绿亏;窄的不写名字(悬停看),最后一段是现金 */
export function HoldingsBar({ rows, cashPct, onPick }: {
  rows: { key: string; label: string; weight: number; pnl: number }[];
  cashPct: number;
  onPick?: (key: string) => void;
}) {
  const sorted = [...rows].sort((a, b) => b.weight - a.weight);
  const total = sorted.reduce((s, r) => s + r.weight, 0) + Math.max(0, cashPct) || 1;
  const w = (v: number) => `${(v / total) * 100}%`;
  return (
    <div className="flex h-12 gap-[2px] overflow-hidden rounded-xl text-xs">
      {sorted.map((r) => (
        <button key={r.key} type="button" onClick={() => onPick?.(r.key)} title={`${r.label}：占 ${r.weight.toFixed(1)}%，${signed(r.pnl)}`}
          className="flex min-w-0 flex-col justify-center overflow-hidden px-2 text-left transition-[filter] hover:brightness-95 dark:hover:brightness-125"
          style={{ width: w(r.weight), background: `color-mix(in oklab, var(--${r.pnl >= 0 ? "up" : "down"}) ${(10 + 50 * Math.min(1, Math.abs(r.pnl) / 20)).toFixed(0)}%, transparent)` }}>
          {r.weight / total >= 0.055 && <><span className="truncate">{r.label}</span><span className="num truncate font-semibold">{signed(r.pnl)}</span></>}
        </button>
      ))}
      {cashPct > 0.5 && (
        <span className="flex min-w-0 flex-col justify-center overflow-hidden bg-[var(--hair)] px-2 text-muted-foreground" style={{ width: w(cashPct) }} title={`现金占 ${cashPct.toFixed(1)}%`}>
          {cashPct / total >= 0.055 && <><span className="truncate">现金</span><span className="num truncate">{cashPct.toFixed(0)}%</span></>}
        </span>
      )}
    </div>
  );
}
