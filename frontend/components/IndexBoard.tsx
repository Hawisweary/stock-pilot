"use client";

// 指数条 + 主图(界面 v3):一排小卡片(点位、当天涨跌、60 日小走势),
// 点哪个大图画哪个;切到“对比”把全部指数换算成从 100 起步画在一起。
import { useEffect, useState } from "react";
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from "recharts";
import { Panel, Switch, SourceTag } from "@/components/PageShell";

export type IndexPoint = { date: string; close: number };
export type IndexDef = { code: string; name: string };

const PAL = ["var(--primary)", "#8b5cf6", "#f59e0b", "#14b8a6", "#ec4899", "#64748b"];

function Spark({ data, greenUp }: { data: IndexPoint[]; greenUp?: boolean }) {
  if (data.length < 2) return <div className="h-[26px]" />;
  const v = data.map((d) => d.close), mn = Math.min(...v), mx = Math.max(...v);
  const up = v[v.length - 1] >= v[0];
  const d = v.map((x, i) => `${i ? "L" : "M"}${(i / (v.length - 1)) * 100} ${2 + 22 * (1 - (x - mn) / (mx - mn || 1))}`).join("");
  return (
    <svg viewBox="0 0 100 26" preserveAspectRatio="none" className="mt-1 h-[26px] w-full" aria-hidden="true">
      <path d={d} fill="none" stroke={up === !greenUp ? "var(--up)" : "var(--down)"} strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

const fmt = (x: number, d = 2) => x.toLocaleString("zh-CN", { minimumFractionDigits: d, maximumFractionDigits: d });

export function IndexBoard({ items, load, defaultIndex = 0, source, regimeNote, greenUp }: {
  items: IndexDef[];
  load: (code: string) => Promise<IndexPoint[]>;
  defaultIndex?: number;
  /** 数据来源 / 日期说明 */
  source?: string;
  regimeNote?: React.ReactNode;
  /** 美股惯例:涨绿跌红 */
  greenUp?: boolean;
}) {
  const [series, setSeries] = useState<Record<string, IndexPoint[] | null>>({});
  const [sel, setSel] = useState(defaultIndex);
  const [mode, setMode] = useState<"one" | "cmp">("one");

  useEffect(() => {
    let alive = true;
    items.forEach((it) => {
      load(it.code)
        .then((s) => alive && setSeries((m) => ({ ...m, [it.code]: s })))
        .catch(() => alive && setSeries((m) => ({ ...m, [it.code]: null })));
    });
    return () => { alive = false; };
    // items 是页面里的常量
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const cur = items[sel];
  const curS = series[cur.code];

  // 对比:按日期对齐,各自除以第一天 ×100
  let cmpData: Record<string, number | string>[] = [];
  if (mode === "cmp") {
    const ready = items.filter((it) => series[it.code]?.length);
    const byDate = new Map<string, Record<string, number | string>>();
    ready.forEach((it) => {
      const s = series[it.code]!;
      const base = s[0].close;
      s.forEach((p) => {
        const row = byDate.get(p.date) ?? { date: p.date };
        row[it.code] = +((p.close / base) * 100).toFixed(2);
        byDate.set(p.date, row);
      });
    });
    cmpData = [...byDate.values()].sort((a, b) => String(a.date).localeCompare(String(b.date)));
  }

  return (
    <>
      <div className="mb-7 grid grid-cols-2 gap-x-5 gap-y-4 sm:grid-cols-3 xl:grid-cols-6">
        {items.map((it, i) => {
          const s = series[it.code];
          const last = s?.[s.length - 1], prev = s?.[s.length - 2];
          const chg = last && prev ? (last.close / prev.close - 1) * 100 : null;
          const on = mode === "one" && i === sel;
          return (
            <button
              key={it.code}
              onClick={() => { setSel(i); setMode("one"); }}
              aria-pressed={on}
              className={`border-t-2 pb-1 pt-2 text-left transition-colors ${on ? "border-primary" : "border-border hover:border-muted-foreground"}`}
            >
              <div className={`truncate text-xs ${on ? "font-medium text-primary" : "text-muted-foreground"}`}>{it.name}</div>
              <div className="font-mono text-[17px] font-semibold tabular-nums">{last ? fmt(last.close) : s === null ? "—" : "…"}</div>
              <div className={`font-mono text-xs tabular-nums ${chg == null ? "text-muted-foreground" : (chg >= 0) === !greenUp ? "text-up" : "text-down"}`}>
                {chg == null ? (s === null ? "取数失败" : " ") : `${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%`}
              </div>
              <Spark data={(s ?? []).slice(-60)} greenUp={greenUp} />
              {last && (Date.now() - new Date(last.date).getTime()) / 864e5 > 5 && (
                <div className="mt-0.5 text-[10px] text-amber-600 dark:text-amber-400">数据截至 {last.date}</div>
              )}
            </button>
          );
        })}
      </div>

      <Panel
        title={mode === "cmp" ? "几个指数一起比，都从 100 起步" : `${cur.name}${/[0-9]$/.test(cur.name) ? " " : ""}近一年${curS?.length ? `，到 ${curS[curS.length - 1].date}` : ""}`}
        source={<>{mode === "cmp" ? "看谁强谁弱" : regimeNote} {source && <SourceTag>{source}</SourceTag>}</>}
        actions={
          <Switch
            label="看一个还是对比"
            options={[{ id: "one", label: "单个" }, { id: "cmp", label: "对比" }]}
            value={mode}
            onChange={setMode}
          />
        }
      >
        <div className="h-[300px]">
          {mode === "one" && !curS?.length ? (
            <div className="grid h-full place-items-center text-sm text-muted-foreground">{curS === null ? "这个指数没取到数据" : "加载中…"}</div>
          ) : (
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={mode === "cmp" ? cmpData : curS!} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
                <CartesianGrid stroke="var(--hair)" vertical={false} />
                <XAxis dataKey="date" tick={{ fontSize: 11, fill: "var(--muted-foreground)" }} minTickGap={60} tickLine={false} axisLine={false} />
                <YAxis domain={["auto", "auto"]} tick={{ fontSize: 11, fill: "var(--muted-foreground)" }} width={56} tickLine={false} axisLine={false}
                  tickFormatter={(v: number) => (mode === "cmp" ? v.toFixed(0) : fmt(v, 0))} />
                <Tooltip
                  contentStyle={{ background: "var(--popover)", border: "none", borderRadius: 12, fontSize: 12 }}
                  formatter={(v, k) => [typeof v === "number" ? fmt(v) : String(v), mode === "cmp" ? items.find((x) => x.code === k)?.name ?? String(k) : cur.name]}
                />
                {mode === "cmp"
                  ? items.map((it, i) => (
                      <Line key={it.code} dataKey={it.code} name={it.name} stroke={PAL[i % PAL.length]} dot={false}
                        strokeWidth={i === sel ? 2.4 : 1.4} isAnimationActive={false} connectNulls />
                    ))
                  : <Line dataKey="close" stroke="var(--primary)" dot={false} strokeWidth={2} isAnimationActive={false} />}
              </LineChart>
            </ResponsiveContainer>
          )}
        </div>
        {mode === "cmp" && (
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">
            {items.map((it, i) => (
              <span key={it.code} className="flex items-center gap-1.5">
                <i className="inline-block h-2 w-3 rounded-full" style={{ background: PAL[i % PAL.length] }} />
                {it.name}
              </span>
            ))}
          </div>
        )}
      </Panel>
    </>
  );
}

/** A 股指数:/api/market/indices/kline */
export async function loadCnIndex(code: string): Promise<IndexPoint[]> {
  const r = await fetch(`/api/market/indices/kline?code=${encodeURIComponent(code)}&days=250`);
  const d = await r.json();
  return (d.kline ?? []).map((k: { date: string; close: number }) => ({ date: k.date, close: k.close }));
}

/** 美股 / 全球指数:先走 /api/global/series(一次批量、yfinance、2 小时缓存);
 *  后端还没升级(404)时退回 /api/us/{ticker}/klines(库内缓存,可能不新)。 */
export function makeGlobalLoader(codes: string[]) {
  let batch: Promise<Record<string, IndexPoint[]> | null> | null = null;
  const getBatch = () =>
    (batch ??= fetch(`/api/global/series?tickers=${encodeURIComponent(codes.join(","))}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => (d?.series && Object.values(d.series).some((v) => (v as unknown[]).length) ? d.series : null))
      .catch(() => null));
  return async (code: string): Promise<IndexPoint[]> => {
    const b = await getBatch();
    if (b?.[code]?.length) return b[code];
    const r = await fetch(`/api/us/${encodeURIComponent(code)}/klines`);
    const d = await r.json();
    return (d.bars ?? []).slice(-260).map((x: { trade_date: string; close: number }) => ({ date: x.trade_date, close: x.close }));
  };
}
