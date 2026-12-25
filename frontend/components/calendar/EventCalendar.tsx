"use client";

// 日历 › 大事:左边月历,右边是接下来两周或选中那天的事,下面是刚公布的数据
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { Panel, Split, Switch } from "@/components/PageShell";
import { cnDate } from "@/components/Shapes";

type Values = { actual: string | null; previous: string | null; forecast: string | null; vs: number | null };
type Ev = {
  date: string; end: string | null; time_utc: string | null; tz: string; kind: "macro" | "bank" | "market" | "expiry" | "company"; title: string; level: number;
  note: string | null; values: Values | null; by_rule: boolean; source: string | null; url: string | null; code: string | null; held: boolean;
};
type Data = { today: string; events: Ev[]; macro_until: string | null; official_checked: string };
type Placed = Ev & { day: string; time: string | null };
type Group = "macro" | "bank" | "company" | "market";

const GROUPS: { id: Group; label: string; color: string }[] = [
  { id: "macro", label: "宏观数据", color: "var(--primary)" },
  { id: "bank", label: "央行", color: "var(--chart-4)" },
  { id: "company", label: "我的公司", color: "var(--chart-2)" },
  { id: "market", label: "休市和交割", color: "var(--muted-foreground)" },
];
const groupOf = (e: Ev): Group => (e.kind === "expiry" ? "market" : e.kind);
const colorOf = (e: Ev) => GROUPS.find((g) => g.id === groupOf(e))!.color;
const PLACE: Record<string, string> = { "Asia/Shanghai": "北京", "America/New_York": "纽约", "Europe/Berlin": "法兰克福", "Asia/Tokyo": "东京" };
const WEEK = ["一", "二", "三", "四", "五", "六", "日"];
const BACK = 60, AHEAD = 300, SOON = 14, IN_CELL = 2;
const plus = (d: string, n: number) => new Date(Date.parse(d) + n * 864e5).toISOString().slice(0, 10);
const addMonth = (m: string, n: number) => { const [y, k] = m.split("-").map(Number); const t = y * 12 + k - 1 + n; return `${Math.floor(t / 12)}-${String((t % 12) + 1).padStart(2, "0")}`; };
const weekday = (d: string) => `周${WEEK[(new Date(`${d}T00:00:00Z`).getUTCDay() + 6) % 7]}`;

/** UTC 时刻换成某个时区的日期和时间;只有日期的事件原样返回,不换算 */
function place(e: Ev, zone: string | undefined): Placed {
  if (!e.time_utc) return { ...e, day: e.date, time: null };
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-CA", { timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })
    .formatToParts(new Date(e.time_utc)).map((x) => [x.type, x.value]));
  return { ...e, day: `${p.year}-${p.month}-${p.day}`, time: `${p.hour}:${p.minute}` };
}

function EventRow({ e, local }: { e: Placed; local: boolean }) {
  const v = e.values;
  const nums = v ? [v.actual && `公布 ${v.actual}`, v.forecast && `预期 ${v.forecast}`, v.previous && `前值 ${v.previous}`].filter(Boolean).join("，") : "";
  const soft = [nums, e.note, e.by_rule && !e.note?.includes("推算") && !e.note?.includes("期限") ? "按规则推算" : ""].filter(Boolean).join("；");
  return (
    <li className="grid grid-cols-[3.4em_1fr] gap-x-2 py-1.5 text-sm">
      <span className="num pt-px text-xs leading-5 text-muted-foreground">{e.time ?? "全天"}</span>
      <div className="min-w-0">
        <span className="flex items-baseline gap-1.5">
          <i className="h-2 w-2 shrink-0 self-center rounded-full" style={{ background: colorOf(e) }} />
          {e.code ? <Link href={`/stocks/${e.code}`} className="hover:text-primary hover:underline">{e.title}</Link> : <span className={e.level >= 3 ? "font-medium" : ""}>{e.title}</span>}
          {e.held && <span className="whitespace-nowrap text-xs text-muted-foreground">持仓</span>}
          {local && e.time && <span className="whitespace-nowrap text-xs text-muted-foreground">{PLACE[e.tz]}</span>}
        </span>
        {soft && <span className="block pl-3.5 text-xs text-muted-foreground">{soft}</span>}
        {e.url && <a href={e.url} target="_blank" rel="noreferrer" className="block pl-3.5 text-xs text-muted-foreground hover:text-primary hover:underline">{e.source}</a>}
      </div>
    </li>
  );
}

export default function EventCalendar() {
  const [data, setData] = useState<Data | null>(null);
  const [err, setErr] = useState(false);
  const [group, setGroup] = useState<Group | "all">("all");
  const [zone, setZone] = useState<"mine" | "local">("mine");
  const [minor, setMinor] = useState(false);
  const [month, setMonth] = useState("");
  const [day, setDay] = useState<string | null>(null);

  useEffect(() => {
    const now = new Date().toISOString().slice(0, 10);
    fetch(`/api/calendar/agenda?start=${plus(now, -BACK)}&end=${plus(now, AHEAD)}`)
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d: Data) => setData(d))
      .catch(() => setErr(true));
  }, []);

  const mine = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const all = useMemo(() => (data?.events ?? []).map((e) => place(e, zone === "local" ? e.tz : undefined))
    .sort((a, b) => a.day.localeCompare(b.day) || (a.time ?? "").localeCompare(b.time ?? "") || b.level - a.level), [data, zone]);
  const list = useMemo(() => all.filter((e) => (group === "all" || groupOf(e) === group) && (minor || e.level >= 2)), [all, group, minor]);
  const byDay = useMemo(() => {
    const m = new Map<string, Placed[]>();
    for (const e of list) for (let d = e.day; d <= (e.end ?? e.day); d = plus(d, 1)) m.set(d, [...(m.get(d) ?? []), e]);
    return m;
  }, [list]);
  const shut = useMemo(() => new Set(all.filter((e) => e.kind === "market" && e.title.startsWith("A 股")).flatMap((e) => {
    const out: string[] = []; for (let d = e.day; d <= (e.end ?? e.day); d = plus(d, 1)) out.push(d); return out;
  })), [all]);

  if (err) return <p className="text-sm text-muted-foreground">日历没取到，后端可能没开。</p>;
  if (!data) return <p className="text-sm text-muted-foreground">加载中…</p>;

  const n = new Date();
  const today = `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, "0")}-${String(n.getDate()).padStart(2, "0")}`;
  const shown = month || today.slice(0, 7);
  const lo = plus(today, -BACK).slice(0, 7), hi = plus(today, AHEAD).slice(0, 7);
  const big = all.find((e) => e.level >= 3 && (e.time_utc ? Date.parse(e.time_utc) > n.getTime() : e.day >= today));
  const wait = big ? Math.round((Date.parse(big.day) - Date.parse(today)) / 864e5) : 0;

  const [y, k] = shown.split("-").map(Number);
  const blanks = (new Date(y, k - 1, 1).getDay() + 6) % 7;
  const days = Array.from({ length: new Date(y, k, 0).getDate() }, (_, i) => `${shown}-${String(i + 1).padStart(2, "0")}`);
  const soon = [...byDay].filter(([d]) => d >= today && d <= plus(today, SOON)).sort(([a], [b]) => a.localeCompare(b))
    .map(([d, es]) => [d, es.filter((e) => e.day === d || d === today)] as const).filter(([, es]) => es.length);
  const picked = day ? ([[day, byDay.get(day) ?? []]] as const) : soon;
  const done = all.filter((e) => e.values?.actual && e.day <= today).reverse().slice(0, 10);
  const go = (m: string) => { setMonth(m); setDay(null); };

  return (
    <div>
      <p className="mb-5 text-sm">
        {big ? <>下一件大事：<b className="font-semibold">{big.title}</b>，{wait === 0 ? "今天" : `${cnDate(big.day)}`}{big.time ? ` ${big.time}` : ""}{wait > 0 ? `，还有 ${wait} 天` : ""}。</> : "接下来没有排好的大事。"}
        <span className="text-muted-foreground">{zone === "mine" ? `时间按你电脑的时区（${mine}）。` : "时间按事件所在地。"}</span>
      </p>
      <div className="mb-7 flex flex-wrap items-center gap-3">
        <Switch<Group | "all"> label="看哪一类" value={group} onChange={(g) => { setGroup(g); setDay(null); }} options={[{ id: "all", label: "全部" }, ...GROUPS]} />
        <Switch label="时间按哪里" value={zone} onChange={(z) => { setZone(z); setDay(null); }} options={[{ id: "mine", label: "我的时间" }, { id: "local", label: "当地时间" }] as const} />
        <label className="flex cursor-pointer items-center gap-1.5 text-sm text-muted-foreground"><input type="checkbox" checked={minor} onChange={(e) => setMinor(e.target.checked)} className="accent-[var(--primary)]" />也看次要的</label>
      </div>

      <Split side={
        <Panel title={day ? `${cnDate(day)}，${weekday(day)}` : "接下来两周"} actions={day && <button type="button" onClick={() => setDay(null)} className="ml-auto text-[13px] text-primary hover:underline">看接下来两周</button>}>
          {picked.every(([, es]) => !es.length) && <p className="text-sm text-muted-foreground">没有这一类的事。</p>}
          {picked.map(([d, es]) => (
            <div key={d} className="mb-3">
              {!day && <h3 className={`border-b border-[var(--hair)] pb-1 text-[13px] ${d === today ? "font-semibold text-primary" : "text-muted-foreground"}`}>{d === today ? "今天" : `${cnDate(d)}，${weekday(d)}`}</h3>}
              <ul>{es.map((e, i) => <EventRow key={i} e={e} local={zone === "local"} />)}</ul>
            </div>
          ))}
        </Panel>
      }>
        <Panel title={`${y} 年 ${k} 月`}
          sub={<span className="flex flex-wrap gap-x-4 gap-y-1">{GROUPS.map((g) => <span key={g.id} className="flex items-center gap-1.5"><i className="h-2 w-2 rounded-full" style={{ background: g.color }} />{g.label}</span>)}<span className="flex items-center gap-1.5"><i className="h-3 w-3 rounded-sm" style={{ background: SHUT }} />A 股休市</span></span>}
          actions={
            <span className="ml-auto flex items-center gap-1">
              <button type="button" aria-label="上个月" disabled={shown <= lo} onClick={() => go(addMonth(shown, -1))} className="rounded-full p-1.5 hover:bg-[var(--hair)] disabled:opacity-30"><ChevronLeft className="h-4 w-4" /></button>
              <button type="button" onClick={() => go(today.slice(0, 7))} className="rounded-full px-2 py-0.5 text-sm hover:text-primary">回到本月</button>
              <button type="button" aria-label="下个月" disabled={shown >= hi} onClick={() => go(addMonth(shown, 1))} className="rounded-full p-1.5 hover:bg-[var(--hair)] disabled:opacity-30"><ChevronRight className="h-4 w-4" /></button>
            </span>
          }>
          <div className="grid grid-cols-7 gap-1 text-sm sm:gap-1.5">
            {WEEK.map((w) => <span key={w} className="pb-1 text-center text-xs text-muted-foreground">{w}</span>)}
            {Array.from({ length: blanks }, (_, i) => <span key={`b${i}`} />)}
            {days.map((d) => {
              const es = byDay.get(d) ?? [];
              const top = [...es].sort((a, b) => b.level - a.level);
              return (
                <button key={d} type="button" disabled={!es.length} aria-pressed={d === day} aria-label={`${cnDate(d)}，${es.length} 件事`} onClick={() => setDay(d === day ? null : d)}
                  className={`flex min-h-14 min-w-0 flex-col gap-0.5 rounded-lg px-1.5 py-1 text-left sm:min-h-[76px] sm:px-2 ${d === day ? "outline-2 outline-foreground" : es.length ? "hover:outline-1 hover:outline-primary" : ""}`}
                  style={{ background: shut.has(d) ? SHUT : "var(--hair)" }}>
                  <span className={`text-xs ${d === today ? "font-semibold text-primary" : es.length ? "" : "text-muted-foreground"}`}>{d === today ? "今天" : Number(d.slice(8))}</span>
                  {top.slice(0, IN_CELL).map((e, i) => (
                    <span key={i} className="hidden min-w-0 items-center gap-1 text-[11px] leading-4 sm:flex"><i className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: colorOf(e) }} /><span className="truncate">{e.title}</span></span>
                  ))}
                  {es.length > IN_CELL && <span className="hidden text-[11px] leading-4 text-muted-foreground sm:block">还有 {es.length - IN_CELL} 件</span>}
                  <span className="mt-auto flex flex-wrap gap-0.5 sm:hidden">{top.slice(0, 4).map((e, i) => <i key={i} className="h-1.5 w-1.5 rounded-full" style={{ background: colorOf(e) }} />)}</span>
                </button>
              );
            })}
          </div>
        </Panel>

        {done.length > 0 && (
          <Panel title="刚公布的数据" sub="和预期比只说高低，不说好坏">
            <div className="overflow-x-auto">
              <table className="w-full min-w-[460px] text-sm">
                <thead><tr className="border-b border-border text-xs text-muted-foreground">{["数据", "公布", "公布值", "预期", "前值", "和预期比"].map((h, i) => <th key={h} className={`whitespace-nowrap py-1.5 font-normal ${i > 1 ? "text-right" : "text-left"}`}>{h}</th>)}</tr></thead>
                <tbody>
                  {done.map((e, i) => (
                    <tr key={i} className="border-b border-[var(--hair)]">
                      <td className="py-2 pr-3">{e.title}</td>
                      <td className="whitespace-nowrap pr-3 text-muted-foreground">{cnDate(e.day)}</td>
                      <td className="num whitespace-nowrap text-right font-medium">{e.values!.actual}</td>
                      <td className="num whitespace-nowrap text-right text-muted-foreground">{e.values!.forecast ?? "没有"}</td>
                      <td className="num whitespace-nowrap text-right text-muted-foreground">{e.values!.previous ?? "没有"}</td>
                      <td className="whitespace-nowrap text-right">{e.values!.vs == null ? "" : e.values!.vs > 0 ? "▲ 偏高" : e.values!.vs < 0 ? "▼ 偏低" : "一样"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
        )}
        <p className="mb-9 text-xs text-muted-foreground">
          {data.macro_until ? `宏观数据排到 ${cnDate(data.macro_until)}，每天往后更新约三周。` : "宏观数据还没同步，现在只有官方日程和按规则算的日子。"}
          央行会议、美国 GDP 和美股休市抄自官网（{cnDate(data.official_checked)}核对），临近可能改期。
        </p>
      </Split>
    </div>
  );
}

const SHUT = "color-mix(in oklab, var(--muted-foreground) 24%, transparent)";
