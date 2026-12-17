"use client";

// 行情列表(美股、美股 ETF、A 股 ETF 共用):上面一句话和搜索,点表头排序,100 只一页
import { useState } from "react";
import Link from "next/link";
import { Panel } from "@/components/PageShell";

export type Col<T, S extends string> = {
  label: string;
  cell: (r: T) => React.ReactNode;
  /** 能排序的列给出后端的排序名 */
  sort?: S;
  left?: boolean;
  className?: string;
  /** 手机上不显示 */
  wide?: boolean;
};
const PAGE = 100;

export function QuoteTable<T, S extends string>({ title, sub, rows, cols, rowKey, href, name, code, sort, onSort, q, onQ, hint, filters, empty }: {
  title: string;
  sub?: React.ReactNode;
  rows: T[] | null;
  cols: Col<T, S>[];
  rowKey: (r: T) => string;
  href: (r: T) => string;
  name: (r: T) => string;
  code: (r: T) => string;
  sort: S;
  onSort: (s: S) => void;
  q: string;
  onQ: (q: string) => void;
  hint: string;
  filters?: React.ReactNode;
  empty: string;
}) {
  const [at, setAt] = useState<{ of: T[] | null; page: number }>({ of: null, page: 0 });
  const page = at.of === rows ? at.page : 0;  // 换了一批数据就回到第一页
  const total = rows?.length ?? 0, last = Math.max(0, Math.ceil(total / PAGE) - 1);
  const turn = (p: number) => setAt({ of: rows, page: p });
  const nav = "rounded-lg border border-border px-3 py-1 hover:bg-[var(--glass-sel)] disabled:opacity-40";
  return (
    <Panel title={title} sub={sub}
      actions={<input value={q} onChange={(e) => onQ(e.target.value)} placeholder={hint} aria-label={hint} className="ml-auto w-52 rounded-full border border-border bg-[var(--glass)] px-3.5 py-1.5 text-sm" />}>
      {filters && <div className="mb-4 flex flex-wrap items-center gap-x-4 gap-y-2">{filters}</div>}
      {rows == null ? <p className="text-sm text-muted-foreground">加载中…</p> : !total ? <p className="text-sm text-muted-foreground">{q ? "没有查到。" : empty}</p> : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-xs text-muted-foreground [&>th]:whitespace-nowrap [&>th]:border-b [&>th]:border-border [&>th]:pb-2 [&>th]:font-normal">
                <th className="text-left">名称</th>
                {cols.map((c) => (
                  <th key={c.label} className={`whitespace-nowrap pl-3 md:pl-4 ${c.left ? "text-left" : "text-right"} ${c.wide ? "max-md:hidden" : ""}`} aria-sort={c.sort === sort && c.sort ? "other" : undefined}>
                    {c.sort ? <button type="button" onClick={() => onSort(c.sort!)} className={c.sort === sort ? "font-medium text-foreground" : "hover:text-foreground"}>{c.label}{c.sort === sort ? " ↓" : ""}</button> : c.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.slice(page * PAGE, (page + 1) * PAGE).map((r) => (
                <tr key={rowKey(r)} className="[&>td]:border-b [&>td]:border-[var(--hair)] [&>td]:py-2 hover:bg-[var(--glass)]">
                  <td className="max-w-[30vw] md:max-w-[340px]"><Link href={href(r)} className="flex flex-col md:flex-row md:items-baseline md:gap-2 hover:text-primary"><span className="truncate" title={name(r)}>{name(r)}</span><span className="num shrink-0 text-xs text-muted-foreground">{code(r)}</span></Link></td>
                  {cols.map((c) => <td key={c.label} className={`whitespace-nowrap pl-3 md:pl-4 ${c.left ? "text-left" : "num text-right"} ${c.wide ? "max-md:hidden" : ""} ${c.className ?? ""}`}>{c.cell(r)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {total > PAGE && (
        <div className="mt-3 flex items-center justify-between text-[13px] text-muted-foreground">
          <span>第 {page * PAGE + 1} 到 {Math.min((page + 1) * PAGE, total)} 只，共 {total.toLocaleString("zh-CN")} 只</span>
          <span className="flex gap-2"><button type="button" className={nav} disabled={page === 0} onClick={() => turn(page - 1)}>上一页</button><button type="button" className={nav} disabled={page >= last} onClick={() => turn(page + 1)}>下一页</button></span>
        </div>
      )}
    </Panel>
  );
}

/** 涨跌幅。greenUp = 美股习惯,涨绿跌红 */
export function Chg({ v, greenUp }: { v?: number | null; greenUp?: boolean }) {
  if (v == null) return <span className="text-muted-foreground">—</span>;
  return <span className={v === 0 ? "text-muted-foreground" : v > 0 === !greenUp ? "text-up" : "text-down"}>{v > 0 ? "+" : ""}{v.toFixed(2)}%</span>;
}

/** 大数写成“万 / 亿 / 万亿” */
export function big(v?: number | null): string {
  if (v == null) return "—";
  if (v >= 1e12) return `${(v / 1e12).toFixed(2)} 万亿`;
  if (v >= 1e8) return `${(v / 1e8).toFixed(1)} 亿`;
  if (v >= 1e4) return `${(v / 1e4).toFixed(0)} 万`;
  return v.toFixed(0);
}
