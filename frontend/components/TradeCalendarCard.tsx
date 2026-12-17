"use client";

import { useEffect, useState, useCallback } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { Panel } from "@/components/PageShell";
import { cnDate } from "@/components/Shapes";

interface Day {
  date: string;
  is_open: boolean;
}

interface CalendarResp {
  year: number;
  month: number;
  days: Day[];
  today: string;
  today_is_open: boolean;
  next_open_date: string;
}

const WEEK_LABELS = ["一", "二", "三", "四", "五", "六", "日"];

export function TradeCalendarCard() {
  const now = new Date();
  const [year, setYear] = useState(now.getFullYear());
  const [month, setMonth] = useState(now.getMonth() + 1);
  const [data, setData] = useState<CalendarResp | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback((y: number, m: number) => {
    setLoading(true);
    fetch(`/api/market/trade-calendar?year=${y}&month=${m}`)
      .then((r) => (r.ok ? r.json() : null))
      .then(setData)
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    load(year, month);
  }, [year, month, load]);

  const shift = (delta: number) => {
    let m = month + delta;
    let y = year;
    if (m < 1) { m = 12; y -= 1; }
    if (m > 12) { m = 1; y += 1; }
    setMonth(m);
    setYear(y);
  };

  const leadingBlanks = data?.days.length
    ? (new Date(`${data.days[0].date}T00:00:00`).getDay() + 6) % 7
    : 0;

  return (
    <Panel
      title={data ? (data.today_is_open ? "今天开市" : `今天休市，下次开市是 ${cnDate(data.next_open_date)}`) : "交易日历"}
      className="max-w-[420px]"
      actions={
        <span className="ml-auto flex items-center gap-1 text-sm">
          <button type="button" onClick={() => shift(-1)} aria-label="上个月" className="rounded-full p-1.5 hover:bg-[var(--hair)]"><ChevronLeft className="h-4 w-4" /></button>
          <span className="num w-[7.5em] whitespace-nowrap text-center">{year} 年 {month} 月</span>
          <button type="button" onClick={() => shift(1)} aria-label="下个月" className="rounded-full p-1.5 hover:bg-[var(--hair)]"><ChevronRight className="h-4 w-4" /></button>
        </span>
      }
    >
      <div className={`grid grid-cols-7 gap-1 text-center text-sm ${loading ? "opacity-50" : ""}`}>
        {WEEK_LABELS.map((w) => <span key={w} className="pb-1 text-xs text-muted-foreground">{w}</span>)}
        {Array.from({ length: leadingBlanks }).map((_, i) => <span key={`b${i}`} />)}
        {data?.days.map((d) => (
          <span key={d.date} title={`${d.date} ${d.is_open ? "开市" : "休市"}`}
            className={`num rounded-lg py-1.5 ${d.date === data.today ? "bg-primary font-semibold text-primary-foreground" : d.is_open ? "bg-[var(--hair)]" : "text-muted-foreground/60"}`}>
            {Number(d.date.slice(-2))}
          </span>
        ))}
      </div>
      <p className="mt-2 text-xs text-muted-foreground">有底色的是开市日。</p>
    </Panel>
  );
}
