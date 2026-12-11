"use client";

import { PageHeader, SegTabs } from "@/components/PageShell";
import { useHashTab } from "@/lib/useHashTab";
import { DataManage } from "@/components/DataManage";
import { DataQualityDashboard } from "@/components/DataQualityDashboard";

const TABS = [
  { id: "manage", label: "数据更新" },
  { id: "quality", label: "质量看板" },
] as const;
type TabId = (typeof TABS)[number]["id"];

export default function DataPage() {
  const [tab, setTab] = useHashTab<TabId>(TABS.map((t) => t.id), "manage");
  return (
    <div>
      <PageHeader />
      <SegTabs tabs={[...TABS]} value={tab} onChange={setTab} />
      {tab === "manage" ? <DataManage /> : <DataQualityDashboard />}
    </div>
  );
}
