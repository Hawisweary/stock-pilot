"use client";

// 今日 › 概览:先一句话结论,再要处理的事,然后组合和大盘。一次看完,细节各自有页面。
import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { PageHeader, Panel } from "@/components/PageShell";
import { ErrorState, Skeleton } from "@/components/ui/data-ui";
import { LineCompare } from "@/components/LineCompare";
import { PnlBars } from "@/components/MiniCharts";
import { signed, tone } from "@/components/backtest/fmt";

type Home = {
  today: string;
  quotes: { latest: string | null; days_behind: number | null };
  curve: { date: string; ret_pct: number; n: number }[];
  rebalances: { id: number; name: string; date: string; days_left: number; skip: boolean }[];
  stuck_orders: number;
};
type Pf = { id: number; name: string; account_pnl: number; account_pnl_pct: number };
type Index = { code: string; name: string; last: number; change_pct_today: number | null };
type Indices = { calendar_date: string; as_of_trade_date: string; indices: Index[] };
type Erp = { erp_pct: number; pct_10y: number; date: string };
type Earn = { code: string; name: string; report_label: string; disclosure_date: string; days_until: number };

const RANGES = [{ id: 60, label: "近 3 月" }, { id: 0, label: "全部" }] as const;
const EARN_WITHIN = 30;
const cn = (d: string) => `${Number(d.slice(5, 7))} 月 ${Number(d.slice(8, 10))} 日`;
const get = <T,>(path: string): Promise<T> => fetch(`/api${path}`).then((r) => { if (!r.ok) throw new Error(`${path} ${r.status}`); return r.json(); });

function marketPhrase(v: number) {
  const a = Math.abs(v);
  if (a < 0.2) return "基本没动";
  return `${v > 0 ? "涨" : "跌"}了 ${a.toFixed(1)}%`;
}
function portfolioPhrase(pfs: Pf[]) {
  const win = pfs.filter((p) => p.account_pnl > 0).length;
  if (win === 0) return `${pfs.length} 个模拟组合都在亏`;
  if (win === pfs.length) return `${pfs.length} 个模拟组合都在赚`;
  return `${pfs.length} 个模拟组合里${win * 3 < pfs.length ? "只有" : "有"} ${win} 个赚钱`;
}

export default function HomePage() {
  const router = useRouter();
  const [home, setHome] = useState<Home | null>(null);
  const [pfs, setPfs] = useState<Pf[] | null>(null);
  const [mkt, setMkt] = useState<Indices | null>(null);
  const [erp, setErp] = useState<Erp | null>(null);
  const [earn, setEarn] = useState<Earn[]>([]);
  const [hs300, setHs300] = useState<{ date: string; close: number }[]>([]);
  const [failed, setFailed] = useState(false);
  const [range, setRange] = useState<number>(0);

  // 各要各的,谁先到先显示,不等最慢的那个
  const load = useCallback(() => {
    setFailed(false);
    const main = [
      get<Home>("/dashboard/home").then(setHome),
      get<{ portfolios: Pf[] }>("/portfolio/pnl-summary").then((d) => setPfs([...d.portfolios].sort((a, b) => b.account_pnl_pct - a.account_pnl_pct))),
    ];
    Promise.all(main).catch(() => setFailed(true));
    get<Indices>("/market/indices").then(setMkt).catch(() => {});
    get<{ cn?: Erp }>("/market/erp").then((d) => d.cn && setErp(d.cn)).catch(() => {});
    get<{ events?: Earn[] }>("/calendar/upcoming?limit=8").then((d) => setEarn(d.events ?? [])).catch(() => {});
    get<{ kline?: { date: string; close: number }[] }>("/market/indices/kline?code=sh000300&period=daily&days=250").then((d) => setHs300(d.kline ?? [])).catch(() => {});
  }, []);
  useEffect(load, [load]);

  const idx300 = mkt?.indices.find((i) => i.code === "sh000300");
  const title = useMemo(() => {
    const parts: string[] = [];
    if (mkt && idx300?.change_pct_today != null) {
      parts.push(`${mkt.as_of_trade_date === mkt.calendar_date ? "今天" : cn(mkt.as_of_trade_date)}大盘${marketPhrase(idx300.change_pct_today)}`);
    }
    if (pfs?.length) parts.push(portfolioPhrase(pfs));
    return parts.join("，");
  }, [mkt, idx300, pfs]);
  const total = pfs?.reduce((s, p) => s + p.account_pnl, 0);

  // 组合平均和沪深 300 放在同一个起点上比;只留大盘开市的日子(快照周末也会记)
  const chart = useMemo(() => {
    if (!home) return null;
    const close = new Map(hs300.map((k) => [k.date.slice(0, 10), k.close]));
    let pts = close.size ? home.curve.filter((p) => close.has(p.date)) : home.curve;
    if (range) pts = pts.slice(-range);
    if (pts.length < 2) return { a: [], b: [], from: "" };
    const a0 = 1 + pts[0].ret_pct / 100, b0 = close.get(pts[0].date);
    return {
      from: pts[0].date,
      a: pts.map((p) => ({ date: p.date, value: ((1 + p.ret_pct / 100) / a0 - 1) * 100 })),
      b: b0 ? pts.map((p) => ({ date: p.date, value: (close.get(p.date)! / b0 - 1) * 100 })) : [],
    };
  }, [home, hs300, range]);

  const todos: { text: React.ReactNode; href: string; act: string }[] = [];
  if (home?.quotes.latest && (home.quotes.days_behind ?? 0) > 0) {
    todos.push({ text: <>A 股行情停在 {cn(home.quotes.latest)}，落后 {home.quotes.days_behind} 个交易日</>, href: "/data", act: "去更新" });
  }
  if (home && home.stuck_orders > 0) {
    todos.push({ text: <>{home.stuck_orders} 笔模拟单过了日子还没成交</>, href: "/portfolio", act: "去看看" });
  }

  // 接下来:同一天的调仓并成一行;财报只列 30 天内的
  const upcoming = useMemo(() => {
    const m = new Map<string, string[]>();
    for (const r of home?.rebalances ?? []) m.set(r.date, [...(m.get(r.date) ?? []), r.skip ? `${r.name}(这次跳过)` : r.name]);
    const rows = [...m].map(([date, names]) => ({ date, text: names.length > 3 ? `${names.slice(0, 3).join("、")}等 ${names.length} 个组合调仓` : `${names.join("、")}调仓`, href: "/portfolio" }));
    const e = new Map<string, string[]>();
    for (const x of earn) if (x.days_until <= EARN_WITHIN) e.set(x.disclosure_date, [...(e.get(x.disclosure_date) ?? []), `${x.name}${x.report_label}`]);
    for (const [date, names] of e) rows.push({ date, text: `${names.slice(0, 3).join("、")}${names.length > 3 ? `等 ${names.length} 份` : ""}披露`, href: "/calendar" });
    return rows.sort((a, b) => a.date.localeCompare(b.date)).slice(0, 5);
  }, [home, earn]);

  const more = (href: string, label: string) => <Link href={href} className="ml-auto text-[13px] text-primary hover:underline">{label}</Link>;

  return (
    <div className="max-w-[1320px]">
      {title ? (
        <PageHeader
          title={title}
          question={[
            home && cn(home.today),
            idx300?.change_pct_today != null && `沪深 300 ${signed(idx300.change_pct_today, 2)}`,
            total != null && `${pfs!.length} 个组合合计${total >= 0 ? "赚" : "亏"} ${(Math.abs(total) / 1e4).toFixed(1)} 万元`,
          ].filter(Boolean).join(" · ")}
        />
      ) : (
        <div className="mb-4 space-y-2"><Skeleton className="h-8 w-2/3" /><Skeleton className="h-4 w-1/3" /></div>
      )}

      {failed && <div className="mb-4"><ErrorState message="组合数据没加载出来" onRetry={load} /></div>}

      {todos.length > 0 && (
        <section aria-label="要处理的事" className="afr-glass mb-4 rounded-panel px-5 py-1">
          {todos.map((t, i) => (
            <div key={i} className="flex min-h-11 items-center gap-3 border-t border-[var(--hair)] py-1.5 text-sm first:border-0">
              <i className="h-2 w-2 shrink-0 rounded-full bg-amber-500" />
              <span className="min-w-0 flex-1">{t.text}</span>
              <Link href={t.href} className="shrink-0 rounded-lg bg-primary px-3.5 py-1.5 text-[13px] font-medium text-primary-foreground hover:bg-primary/90">{t.act}</Link>
            </div>
          ))}
        </section>
      )}

      <div className="grid grid-cols-[minmax(0,1fr)] gap-4 xl:grid-cols-[1.62fr_1fr]">
        <Panel className="!mb-0 min-w-0" title="组合和大盘比" actions={
          <span className="ml-auto flex gap-1" role="group" aria-label="时间范围">
            {RANGES.map((r) => (
              <button key={r.id} type="button" aria-pressed={range === r.id} onClick={() => setRange(r.id)}
                className={`rounded-lg px-2.5 py-1 text-[13px] transition-colors ${range === r.id ? "bg-[var(--glass-strong)] font-medium text-primary" : "text-muted-foreground hover:text-foreground"}`}>{r.label}</button>
            ))}
          </span>
        }>
          <p className="-mt-2 mb-2 text-[13px] text-muted-foreground">
            所有组合等权平均的累计收益{chart?.from ? `，从 ${cn(chart.from)}算起` : ""}
          </p>
          {!chart ? <Skeleton className="h-[340px] w-full" />
            : chart.a.length ? <LineCompare a={chart.a} b={chart.b} aName="组合" bName="沪深 300" />
            : <p className="py-24 text-center text-sm text-muted-foreground">还没有组合净值记录</p>}
        </Panel>
        <Panel className="!mb-0 min-w-0" title="哪个组合赚、哪个亏" actions={more("/portfolio", "全部明细")}>
          <p className="-mt-2 mb-2 text-[13px] text-muted-foreground">各自从建立起的累计收益，点一个看持仓</p>
          {!pfs ? <Skeleton className="h-[340px] w-full" />
            : <PnlBars rows={pfs.map((p) => ({ key: String(p.id), label: p.name, value: p.account_pnl_pct }))} onPick={(id) => router.push(`/portfolio?id=${id}`)} />}
        </Panel>
        <Panel className="!mb-0 min-w-0" title="A 股大盘" actions={more("/market", "看市场")}>
          {erp && (
            <p className="-mt-2 mb-3 text-[13px] text-muted-foreground">
              沪深 300 股债性价比 {erp.erp_pct.toFixed(2)}%，比过去十年 {Math.round((erp.pct_10y >= 0.5 ? erp.pct_10y : 1 - erp.pct_10y) * 100)}% 的时候{erp.pct_10y >= 0.5 ? "便宜" : "贵"}
            </p>
          )}
          {!mkt ? <Skeleton className="h-16 w-full" /> : (
            <div className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-5">
              {mkt.indices.slice(0, 5).map((i) => (
                <div key={i.code} className="sm:border-l sm:border-[var(--hair)] sm:pl-4 sm:first:border-0 sm:first:pl-0">
                  <div className="text-[13px] text-muted-foreground">{i.name}</div>
                  <div className="num text-lg font-medium">{i.last.toLocaleString("zh-CN", { maximumFractionDigits: 0 })}</div>
                  <div className={`num text-[13px] ${tone(i.change_pct_today)}`}>{signed(i.change_pct_today, 2)}</div>
                </div>
              ))}
            </div>
          )}
        </Panel>
        <Panel className="!mb-0 min-w-0" title="接下来" actions={more("/calendar", "看日历")}>
          {!home ? <Skeleton className="h-16 w-full" /> : upcoming.length ? (
            <ul className="text-sm">
              {upcoming.map((u, i) => (
                <li key={i}>
                  <Link href={u.href} className="-mx-1 grid grid-cols-[5.5rem_1fr] rounded-md px-1 py-1 hover:bg-[var(--glass-sel)]">
                    <span className="text-muted-foreground">{u.date === home.today ? "今天" : cn(u.date)}</span><span>{u.text}</span>
                  </Link>
                </li>
              ))}
            </ul>
          ) : <p className="text-sm text-muted-foreground">最近 30 天没有调仓，也没有自选股披露财报</p>}
        </Panel>
      </div>
    </div>
  );
}
