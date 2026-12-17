"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { api } from "@/lib/api";
import type { BetaHealth } from "@/types/beta";
import { PageHeader } from "@/components/PageShell";

/** 因子 / 模型页的外壳:页头 + 一行数据够不够用。有问题才展开说 */
export function BetaShell({ children }: { children: React.ReactNode }) {
  const [h, setH] = useState<BetaHealth | null>(null);
  useEffect(() => {
    api.getBetaHealth().then(setH).catch(() => {});
  }, []);
  const issues = h?.issues.filter((i) => i.level !== "info") ?? [];
  return (
    <div>
      <PageHeader asof={h?.latest_score_date ?? undefined} asofLabel="评分到" />
      {h && (
        <p className="-mt-3 mb-6 text-sm text-muted-foreground">
          {h.universe_size.toLocaleString("zh-CN")} 只股票，{h.trade_days} 天行情，{h.score_history_days} 天评分，{h.factor_history_days} 天因子值。
          {h.ic_ready && h.backtest_ready && h.factor_history_days >= 10 ? "够用。" : <span className="text-amber-700 dark:text-amber-400">天数还不够，结果先别当真。</span>}
          研究用，不直接影响评分和模拟组合。
        </p>
      )}
      {issues.length > 0 && (
        <details className="-mt-4 mb-6 text-sm text-muted-foreground">
          <summary className="cursor-pointer hover:text-foreground">数据上有 {issues.length} 条提醒</summary>
          <ul className="mt-1.5 list-disc space-y-1 pl-5">{issues.slice(0, 6).map((i, n) => <li key={n}>{i.msg} <Link href="/data" className="text-primary hover:underline">去处理</Link></li>)}</ul>
        </details>
      )}
      {children}
    </div>
  );
}
