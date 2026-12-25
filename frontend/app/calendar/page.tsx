"use client";

// 日历:大事(宏观、央行、休市交割、我的公司)和全市场财报两种看法
import { PageHeader, SegTabs } from "@/components/PageShell";
import EventCalendar from "@/components/calendar/EventCalendar";
import ReportCalendar from "@/components/calendar/ReportCalendar";
import { useHashTab } from "@/lib/useHashTab";

const TABS = [{ id: "events", label: "大事" }, { id: "reports", label: "全市场财报" }] as const;
type Tab = (typeof TABS)[number]["id"];

export default function CalendarPage() {
  const [tab, setTab] = useHashTab<Tab>(TABS.map((t) => t.id), "events");
  return (
    <div>
      <PageHeader />
      <SegTabs<Tab> tabs={[...TABS]} value={tab} onChange={setTab} />
      {tab === "events" ? <EventCalendar /> : <ReportCalendar />}
    </div>
  );
}
