"use client";

// 财报日历:左边一个月一张,颜色越深当天披露的公司越多;右边是选中那天的名单
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { PageHeader, Panel, Split, Switch } from "@/components/PageShell";
import { HBars } from "@/components/MiniCharts";
import { cnDate } from "@/components/Shapes";
import { exportCsv } from "@/lib/csvExport";

type Ev = { stock_id: number; code: string; name: string; industry: string | null; period_end_date: string; report_label: string; disclosure_date: string; source?: string; near_alert: boolean };
const KINDS = ["全部", "年报", "一季报", "半年报", "三季报"] as const;
type Kind = (typeof KINDS)[number];
const WEEK = ["一", "二", "三", "四", "五", "六", "日"];
const SHOW = 60;
const btn = "rounded-full border border-border px-3.5 py-1.5 text-sm hover:border-primary hover:text-primary disabled:opacity-50";
const addMonth = (m: string, n: number) => { const [y, k] = m.split("-").map(Number); const t = y * 12 + k - 1 + n; return `${Math.floor(t / 12)}-${String((t % 12) + 1).padStart(2, "0")}`; };
const cnMonth = (m: string) => `${m.slice(0, 4)} 年 ${Number(m.slice(5))} 月`;
/** 季报在库里有几种写法,按报告期末的月份统一 */
const kindOf = (e: Ev): Kind => (({ "03": "一季报", "06": "半年报", "09": "三季报", "12": "年报" }) as Record<string, Kind>)[e.period_end_date.slice(5, 7)] ?? "全部";
const guessed = (e: Ev) => !!e.source?.startsWith("projected");

export default function CalendarPage() {
  const [evs, setEvs] = useState<Ev[] | null>(null);
  const [today, setToday] = useState("");
  const [err, setErr] = useState(false);
  const [month, setMonth] = useState("");
  const [day, setDay] = useState<string | null>(null);
  const [kind, setKind] = useState<Kind>("全部");
  const [word, setWord] = useState("");
  const [all, setAll] = useState(false);

  useEffect(() => {
    fetch("/api/calendar/events?days_ahead=180&days_behind=180")
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d: { today: string; events: Ev[] }) => {
        setEvs(d.events); setToday(d.today);
        const next = d.events.find((e) => e.disclosure_date >= d.today);
        setMonth((next?.disclosure_date ?? d.today).slice(0, 7));
        setDay(next?.disclosure_date ?? null);
      })
      .catch(() => setErr(true));
  }, []);

  const list = useMemo(() => {
    const w = word.trim().toLowerCase();
    return (evs ?? []).filter((e) => (kind === "全部" || kindOf(e) === kind) && (!w || e.code.includes(w) || e.name.toLowerCase().includes(w) || (e.industry ?? "").includes(w)));
  }, [evs, kind, word]);
  const byDay = useMemo(() => {
    const m = new Map<string, Ev[]>();
    list.forEach((e) => m.set(e.disclosure_date, [...(m.get(e.disclosure_date) ?? []), e]));
    return m;
  }, [list]);

  if (err) return <div><PageHeader /><p className="text-sm text-muted-foreground">日历没取到，后端可能没开。</p></div>;
  if (!evs) return <div><PageHeader /><p className="text-sm text-muted-foreground">加载中…</p></div>;

  const first = today.slice(0, 7);
  const months = Array.from({ length: 13 }, (_, i) => addMonth(first, i - 6));
  const count = (m: string) => list.filter((e) => e.disclosure_date.startsWith(m)).length;
  const monthRows = months.map((m) => ({ key: m, label: cnMonth(m), value: count(m) })).filter((r) => r.value > 0);

  const [y, k] = month.split("-").map(Number);
  const blanks = (new Date(y, k - 1, 1).getDay() + 6) % 7;
  const days = Array.from({ length: new Date(y, k, 0).getDate() }, (_, i) => `${month}-${String(i + 1).padStart(2, "0")}`);
  const top = Math.max(1, ...days.map((d) => byDay.get(d)?.length ?? 0));
  const inMonth = count(month);
  const next = list.find((e) => e.disclosure_date >= today);
  const wait = next ? Math.round((Date.parse(next.disclosure_date) - Date.parse(today)) / 864e5) : null;

  const open = day ? byDay.get(day) ?? [] : [];
  const picked = day ? open : word ? list : [];
  const guess = picked.filter(guessed).length;
  const go = (m: string) => { setMonth(m); setDay(days.length ? list.find((e) => e.disclosure_date.startsWith(m))?.disclosure_date ?? null : null); setAll(false); };

  return (
    <div>
      <PageHeader />
      <p className="-mt-3 mb-6 text-sm">
        {next == null ? "接下来半年还没有排好的披露日。" : wait === 0 ? `今天有 ${byDay.get(today)?.length ?? 0} 份财报披露。` : `排上日期的下一批财报在 ${cnDate(next.disclosure_date)}，还有 ${wait} 天。${guessed(next) ? "这是按最晚期限估的，实际多半更早。" : ""}`}
      </p>
      <div className="mb-7 flex flex-wrap items-center gap-3">
        <Switch<Kind> label="哪种财报" value={kind} onChange={setKind} options={KINDS.map((id) => ({ id, label: id }))} />
        <input value={word} onChange={(e) => { setWord(e.target.value); setDay(null); setAll(false); }} placeholder="查一家公司或一个行业" aria-label="查一家公司或一个行业"
          className="w-56 rounded-full border border-border bg-[var(--glass)] px-3.5 py-1.5 text-sm" />
        <button type="button" disabled={!list.length} className={btn} onClick={() => exportCsv(`财报日历_${today}.csv`, ["代码", "名称", "行业", "财报", "报告期", "披露日", "日期是估计的"],
          list.map((e) => [e.code, e.name, e.industry ?? "", kindOf(e), e.period_end_date, e.disclosure_date, guessed(e) ? "是" : ""]))}>导出这 {list.length.toLocaleString("zh-CN")} 条</button>
      </div>

      <Split side={
        <Panel title={day ? `${cnDate(day)}，${open.length.toLocaleString("zh-CN")} 份` : word ? `查到 ${list.length.toLocaleString("zh-CN")} 条` : "点一天看名单"}
          sub={guess ? (guess === picked.length ? "日期是按法定截止日估的，公司公布后会更新" : `其中 ${guess} 份的日期是估计的`) : undefined}>
          <ul className="max-h-[560px] overflow-auto text-sm">
            {picked.slice(0, all ? undefined : SHOW).map((e, i) => (
              <li key={i} className="flex items-baseline gap-2 border-b border-[var(--hair)] py-2">
                <Link href={`/stocks/${e.code}`} className="hover:text-primary hover:underline">{e.name}</Link>
                <span className="num text-xs text-muted-foreground">{e.code}</span>
                {e.near_alert && <span className="text-xs text-amber-700 dark:text-amber-500">前后评分变过</span>}
                <span className="ml-auto whitespace-nowrap text-xs text-muted-foreground">{day ? e.industry ?? "" : cnDate(e.disclosure_date)}，{kindOf(e)}</span>
              </li>
            ))}
          </ul>
          {!all && picked.length > SHOW && <button type="button" onClick={() => setAll(true)} className="mt-2 text-sm text-primary hover:underline">看全部 {picked.length.toLocaleString("zh-CN")} 份</button>}
        </Panel>
      }>
        <Panel title={inMonth ? `${cnMonth(month)}有 ${inMonth.toLocaleString("zh-CN")} 份财报` : `${cnMonth(month)}没有财报`} sub="格子里是当天披露几份，蓝色越深越多"
          actions={
            <span className="ml-auto flex items-center gap-1">
              <button type="button" aria-label="上个月" disabled={month <= months[0]} onClick={() => go(addMonth(month, -1))} className="rounded-full p-1.5 hover:bg-[var(--hair)] disabled:opacity-30"><ChevronLeft className="h-4 w-4" /></button>
              <button type="button" onClick={() => go(first)} className="rounded-full px-2 py-0.5 text-sm hover:text-primary">回到本月</button>
              <button type="button" aria-label="下个月" disabled={month >= months[12]} onClick={() => go(addMonth(month, 1))} className="rounded-full p-1.5 hover:bg-[var(--hair)] disabled:opacity-30"><ChevronRight className="h-4 w-4" /></button>
            </span>
          }>
          <div className="grid grid-cols-7 gap-1 text-sm sm:gap-1.5">
            {WEEK.map((w) => <span key={w} className="pb-1 text-center text-xs text-muted-foreground">{w}</span>)}
            {Array.from({ length: blanks }, (_, i) => <span key={`b${i}`} />)}
            {days.map((d) => {
              const n = byDay.get(d)?.length ?? 0;
              return (
                <button key={d} type="button" disabled={!n} aria-pressed={d === day} aria-label={`${cnDate(d)}，${n} 份`} onClick={() => { setDay(d); setAll(false); }}
                  className={`flex h-14 flex-col items-start justify-between rounded-lg px-1.5 py-1 text-left sm:h-16 sm:px-2 ${d === day ? "outline-2 outline-foreground" : n ? "hover:outline-1 hover:outline-primary" : ""}`}
                  style={{ background: n ? `color-mix(in oklab, var(--primary) ${(12 + 48 * Math.sqrt(n / top)).toFixed(0)}%, transparent)` : "var(--hair)" }}>
                  <span className={`text-xs ${d === today ? "font-semibold text-primary" : n ? "" : "text-muted-foreground"}`}>{d === today ? "今天" : Number(d.slice(8))}</span>
                  {n > 0 && <b className="num text-[13px] font-semibold sm:text-base">{n}</b>}
                </button>
              );
            })}
          </div>
        </Panel>
        {monthRows.length > 0 && (
          <Panel title="前后半年，财报集中在哪几个月" sub="点一个月，上面换成那个月">
            <HBars rows={monthRows} picked={month} onPick={go} fmt={(v) => `${v.toLocaleString("zh-CN")} 份`} />
          </Panel>
        )}
      </Split>
    </div>
  );
}
