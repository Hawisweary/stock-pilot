"use client";

// 同花顺热点:哪些股票、因为什么被炒
import { useEffect, useState } from "react";
import Link from "next/link";
import { Panel } from "@/components/PageShell";
import { cnDate } from "@/components/Shapes";
import { fetchThsHotspots } from "@/lib/marketExtras";

type Hot = { date?: string; code: string; name: string; reason?: string; change_pct?: number };

export function ThsHotspotsCard({ refreshKey = 0 }: { refreshKey?: number }) {
  const [items, setItems] = useState<Hot[]>([]);
  useEffect(() => {
    fetchThsHotspots(refreshKey > 0).then(setItems).catch(() => setItems([]));
  }, [refreshKey]);
  if (!items.length) return null;
  return (
    <Panel title="热点股和炒作的理由" sub={`来自同花顺${items[0].date ? `，${cnDate(items[0].date)}` : ""}`}>
      <ul>
        {items.slice(0, 10).map((h, i) => (
          <li key={`${h.code}-${i}`} className="grid grid-cols-[minmax(0,9em)_1fr] gap-3 border-b border-border py-1.5 text-sm">
            <Link href={`/stocks/${h.code}`} className="truncate hover:text-primary">{h.name} <span className="num text-xs text-muted-foreground">{h.code}</span></Link>
            <span className="text-muted-foreground">{h.reason?.split("+").join("、") || "—"}</span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}
