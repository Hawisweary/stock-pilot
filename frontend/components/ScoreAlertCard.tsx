"use client";

// 近 7 天评分变化大的股票:从旧分到新分,一行一只
import { useEffect, useState } from "react";
import Link from "next/link";
import { Panel } from "@/components/PageShell";
import { cnDate } from "@/components/Shapes";

type Row = { id: number; code: string; name: string; calc_date: string; old_score: number | null; new_score: number; delta: number; new_veto: string | null; veto_changed: boolean };

export function ScoreAlertCard() {
  const [rows, setRows] = useState<Row[]>([]);
  useEffect(() => {
    fetch("/api/alerts/score-changes?days=7&min_delta=5&limit=12").then((r) => r.json()).then((d) => setRows(d.alerts ?? [])).catch(() => {});
  }, []);
  if (!rows.length) return null;
  return (
    <Panel title="近 7 天评分变化大的股票" sub="变化 5 分以上的才列出来">
      <ul className="grid grid-cols-1 gap-x-10 md:grid-cols-2">
        {rows.map((a) => (
          <li key={a.id} className="border-b border-border">
            <Link href={`/stocks/${a.code}`} className="flex items-baseline gap-2.5 py-2 text-sm hover:text-primary">
              <span className="truncate">{a.name}</span>
              <span className="num text-xs text-muted-foreground">{cnDate(a.calc_date)}</span>
              {a.veto_changed && <span className="text-xs text-amber-700 dark:text-amber-400">{a.new_veto === "exclude" ? "改成回避" : a.new_veto === "reduce" ? "改成减仓" : "恢复正常"}</span>}
              <span className="num ml-auto text-muted-foreground">{a.old_score == null ? "" : `${a.old_score.toFixed(1)} → `}<b className="font-semibold text-foreground">{a.new_score.toFixed(1)}</b></span>
              <span className={`num w-[3.6em] text-right ${a.delta > 0 ? "text-up" : "text-down"}`}>{a.delta > 0 ? "+" : ""}{a.delta.toFixed(1)}</span>
            </Link>
          </li>
        ))}
      </ul>
    </Panel>
  );
}
