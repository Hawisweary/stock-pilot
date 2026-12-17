"use client";

import { useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";
import { signed, tone } from "@/components/backtest/fmt";

interface Board {
  bk_code: string;
  name: string;
  type: string;
  chg_pct: number | null;
}

interface Props { code: string }

export function ConceptBoardsCard({ code }: Props) {
  const [boards, setBoards] = useState<Board[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!code) return;
    setLoading(true);
    fetch(`/api/concept-boards/${code}`)
      .then(r => r.ok ? r.json() : null)
      .then(d => setBoards(d?.boards ?? []))
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [code]);

  if (loading) return null;
  if (!boards.length) return null;

  const types = [...new Set(boards.map((b) => b.type))];
  return (
    <Panel title="属于哪些板块">
      {types.map((t) => (
        <div key={t} className="flex gap-3 py-1 text-[13px]">
          <span className="w-8 shrink-0 pt-0.5 text-muted-foreground">{t}</span>
          <div className="flex flex-wrap gap-1.5">
            {boards.filter((b) => b.type === t).map((b) => (
              <span key={b.bk_code || b.name} className="rounded-full bg-[var(--hair)] px-2 py-0.5 text-xs">
                {b.name.replace(/_$/, "")}
                {b.chg_pct != null && <span className={`num ml-1 ${tone(b.chg_pct)}`}>{signed(b.chg_pct, 2)}</span>}
              </span>
            ))}
          </div>
        </div>
      ))}
    </Panel>
  );
}
