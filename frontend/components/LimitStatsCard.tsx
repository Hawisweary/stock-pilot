"use client";

// 涨跌停:一条按家数分段的长条,点一段看是哪些股票
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Panel } from "@/components/PageShell";
import { fetchLimitStats, type LimitStatsCategory, type LimitStatsResponse, type LimitStatStock } from "@/lib/market";

const CATS: { key: LimitStatsCategory; label: string; up: boolean; strong: boolean }[] = [
  { key: "limit_down", label: "跌停", up: false, strong: true },
  { key: "down_over_5pct", label: "跌超 5% 未跌停", up: false, strong: false },
  { key: "up_over_5pct", label: "涨超 5% 未涨停", up: true, strong: false },
  { key: "limit_up", label: "涨停", up: true, strong: true },
];
const SHOW = 30;

export function LimitStatsCard({ refreshKey = 0 }: { refreshKey?: number }) {
  const [data, setData] = useState<LimitStatsResponse | null>(null);
  const [err, setErr] = useState(false);
  const [pick, setPick] = useState<LimitStatsCategory>("limit_up");
  const [all, setAll] = useState(false);

  const load = useCallback(async (force: boolean) => {
    try {
      const d = await fetchLimitStats({ force });
      // 接口里“涨超 5%”含涨停的;长条要互不重叠,这里去掉
      for (const [all5, lim] of [["up_over_5pct", "limit_up"], ["down_over_5pct", "limit_down"]] as const) {
        const ids = new Set((d[`${lim}_stocks`] ?? []).map((x) => x.stock_id));
        const rest = (d[`${all5}_stocks`] ?? []).filter((x) => !ids.has(x.stock_id));
        d[`${all5}_stocks`] = rest;
        d[all5] = rest.length;
      }
      setErr(false);
      setData(d);
      setPick((p) => (d[p] > 0 ? p : CATS.find((c) => d[c.key] > 0)?.key ?? p));
    } catch {
      setErr(true);
    }
  }, []);
  useEffect(() => {
    load(refreshKey > 0);
    const t = setInterval(() => load(false), 60_000);
    return () => clearInterval(t);
  }, [load, refreshKey]);

  if (!data) return <Panel title="涨跌停">{err ? <p className="text-sm text-muted-foreground">现在取不到，过一分钟会自动再试。</p> : <div className="h-24 animate-pulse rounded-xl bg-[var(--hair)]" />}</Panel>;

  const list = (data[`${pick}_stocks`] as LimitStatStock[] | undefined) ?? [];
  const cur = CATS.find((c) => c.key === pick)!;
  return (
    <Panel
      title={data.limit_up >= data.limit_down ? `${data.limit_up} 只涨停，是跌停的 ${data.limit_down ? `${(data.limit_up / data.limit_down).toFixed(0)} 倍` : "全部"}` : `${data.limit_down} 只跌停，比涨停多 ${data.limit_down - data.limit_up} 只`}
      sub={`${data.total.toLocaleString("zh-CN")} 只股票里数的，涨跌停按交易所给每只股票的涨跌停价算。点一段看是哪些股票`}
    >
      <div className="flex h-14 gap-[2px] overflow-hidden rounded-xl">
        {CATS.map((c) => (
          <button key={c.key} type="button" aria-pressed={pick === c.key} onClick={() => { setPick(c.key); setAll(false); }}
            className="flex min-w-[76px] flex-col justify-center px-2.5 sm:px-3 text-left text-xs transition-[filter] hover:brightness-95 aria-pressed:shadow-[inset_0_0_0_2px_var(--primary)] dark:hover:brightness-125"
            style={{ flexGrow: Math.max(1, data[c.key]), flexBasis: 0, background: `color-mix(in oklab, var(--${c.up ? "up" : "down"}) ${c.strong ? 48 : 18}%, transparent)` }}>
            <span className="whitespace-nowrap">{c.label.split(" 未")[0]}</span>
            <b className="num text-base font-semibold leading-tight">{data[c.key]}</b>
          </button>
        ))}
      </div>
      {list.length ? (
        <ul className="mt-4 grid grid-cols-1 gap-x-9 sm:grid-cols-2 xl:grid-cols-3">
          {list.slice(0, all ? undefined : SHOW).map((s) => (
            <li key={s.stock_id} className="border-b border-border">
              <Link href={`/stocks/${s.stock_id}`} className="flex items-baseline gap-2 py-1.5 text-sm hover:text-primary">
                <span className="truncate">{s.name}</span>
                <span className="num text-xs text-muted-foreground">{s.code}</span>
                <span className="num ml-auto text-muted-foreground">{s.price.toFixed(2)}</span>
                <span className={`num w-[4.4em] text-right ${cur.up ? "text-up" : "text-down"}`}>{s.change_pct > 0 ? "+" : ""}{s.change_pct.toFixed(2)}%</span>
              </Link>
            </li>
          ))}
        </ul>
      ) : <p className="mt-3 text-sm text-muted-foreground">今天没有{cur.label}的股票。</p>}
      {!all && list.length > SHOW && <button type="button" onClick={() => setAll(true)} className="mt-3 text-sm text-primary hover:underline">看全部 {list.length} 只</button>}
    </Panel>
  );
}
