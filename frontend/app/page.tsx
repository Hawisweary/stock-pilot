"use client";

// 今日 › 概览:一行行情 → 一句话结论 → 要处理的事 → 组合和大盘比 → 各组合 / 接下来 / 贵不贵。都不装框。
import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { PageHeader, Panel, Split, Switch, TodoBar } from "@/components/PageShell";
import { ErrorState, Skeleton } from "@/components/ui/data-ui";
import { LineCompare } from "@/components/LineCompare";
import { cnDate as cn, HeatGrid, Scale, Ticker, Timeline } from "@/components/Shapes";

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

type Agenda = { events: { date: string; kind: string; level: number; title: string; held: boolean; time_utc: string | null }[] };

const RANGES = [{ id: 60, label: "近 3 月" }, { id: 0, label: "全部" }];
const EARN_WITHIN = 30;
const EVENT_WITHIN = 14;
const plusDays = (d: string, n: number) => new Date(Date.parse(d) + n * 864e5).toISOString().slice(0, 10);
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
  const [home, setHome] = useState<Home | null>(null);
  const [pfs, setPfs] = useState<Pf[] | null>(null);
  const [mkt, setMkt] = useState<Indices | null>(null);
  const [erp, setErp] = useState<Erp | null>(null);
  const [earn, setEarn] = useState<Earn[]>([]);
  const [events, setEvents] = useState<Agenda["events"]>([]);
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
    get<{ cn?: Erp }>("/market/erp").then((d) => typeof d.cn?.pct_10y === "number" && setErp(d.cn)).catch(() => {});
    get<{ events?: Earn[] }>("/calendar/upcoming?limit=8").then((d) => setEarn(d.events ?? [])).catch(() => {});
    get<{ kline?: { date: string; close: number }[] }>("/market/indices/kline?code=sh000300&period=daily&days=250").then((d) => setHs300(d.kline ?? [])).catch(() => {});
  }, []);
  useEffect(load, [load]);

  // 两周内的大事:重要的宏观数据、央行会议、长假,还有持仓公司的事
  const today = home?.today;
  useEffect(() => {
    if (!today) return;
    get<Agenda>(`/calendar/agenda?start=${today}&end=${plusDays(today, EVENT_WITHIN)}`)
      .then((d) => setEvents(d.events.filter((e) => e.date >= today && (e.level >= 3 || (e.held && e.level >= 2))))).catch(() => {});
  }, [today]);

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
    const v = new Map<string, string[]>();
    for (const x of events) if (!(x.kind === "company" && x.title.includes("披露"))) v.set(x.date, [...(v.get(x.date) ?? []), x.title]);
    for (const [date, names] of v) rows.push({ date, text: `${names.slice(0, 2).join("、")}${names.length > 2 ? `等 ${names.length} 件` : ""}`, href: "/calendar" });
    return rows.sort((a, b) => a.date.localeCompare(b.date)).slice(0, 6);
  }, [home, earn, events]);

  const gap = chart?.a.length && chart.b.length ? chart.a[chart.a.length - 1].value - chart.b[chart.b.length - 1].value : null;
  const ahead = chart?.a.length && gap != null && gap >= 0;
  const bothDown = !!chart?.b.length && chart.a[chart.a.length - 1].value < 0 && chart.b[chart.b.length - 1].value < 0;
  const chartTitle = gap == null ? "组合和大盘比"
    : `组合比大盘${bothDown ? (ahead ? "少亏" : "多亏") : ahead ? "多赚" : "少赚"} ${Math.abs(gap).toFixed(1)} 个百分点`;
  const cheap = erp ? Math.round(erp.pct_10y * 100) : 0;

  return (
    <div className="max-w-[1320px]">
      {mkt && <Ticker items={mkt.indices.slice(0, 5).map((i) => ({ key: i.code, name: i.name, last: i.last, chg: i.change_pct_today }))} />}
      {title ? (
        <PageHeader
          title={title}
          question={[
            home && cn(home.today),
            total != null && `${pfs!.length} 个组合合计${total >= 0 ? "赚" : "亏"} ${(Math.abs(total) / 1e4).toFixed(1)} 万元`,
          ].filter(Boolean).join(" · ")}
        />
      ) : (
        <div className="mb-4 space-y-2"><Skeleton className="h-9 w-2/3" /><Skeleton className="h-4 w-1/3" /></div>
      )}

      {failed && <div className="mb-4"><ErrorState message="组合数据没加载出来" onRetry={load} /></div>}
      <TodoBar items={todos} />

      <Panel
        title={chartTitle}
        sub={chart?.from ? `所有组合等权平均，从 ${cn(chart.from)}算起。红色是跑赢大盘的时候，绿色是跑输` : "所有组合等权平均的累计收益"}
        actions={<Switch className="ml-auto" label="时间范围" options={RANGES} value={range} onChange={setRange} />}
      >
        {!chart ? <Skeleton className="h-[320px] w-full" />
          : chart.a.length ? <LineCompare a={chart.a} b={chart.b} aName="我的组合" bName="沪深 300" height={320} />
          : <p className="py-24 text-center text-sm text-muted-foreground">还没有组合净值记录</p>}
      </Panel>

      <Split className="border-t border-border pt-6" side={<>
        <Panel title="接下来" actions={<Link href="/calendar" className="ml-auto text-[13px] text-primary hover:underline">看日历</Link>}>
          {!home ? <Skeleton className="h-16 w-full" /> : upcoming.length
            ? <Timeline items={upcoming.map((u) => ({ when: u.date === home.today ? "今天" : cn(u.date), text: u.text, href: u.href, now: u.date === home.today }))} />
            : <p className="text-sm text-muted-foreground">最近没有调仓、大事和自选股财报</p>}
        </Panel>
        {erp && (
          <Panel title="现在股票贵不贵" sub={`沪深 300 和过去十年比，比 ${cheap >= 50 ? cheap : 100 - cheap}% 的时候${cheap >= 50 ? "便宜" : "贵"}`}
            actions={<Link href="/market" className="ml-auto text-[13px] text-primary hover:underline">看市场</Link>}>
            <Scale at={cheap} from="最贵" to="最便宜" label={`贵贱位置 ${cheap}，0 是十年最贵，100 是十年最便宜`} />
          </Panel>
        )}
      </>}>
        <Panel title="哪个组合赚、哪个亏" sub="颜色越深，赚或亏得越多；点一块看持仓">
          {!pfs ? <Skeleton className="h-[226px] w-full" />
            : <HeatGrid rows={pfs.map((p) => ({ key: String(p.id), label: p.name, value: p.account_pnl_pct, href: `/portfolio?id=${p.id}` }))} />}
        </Panel>
      </Split>
    </div>
  );
}
