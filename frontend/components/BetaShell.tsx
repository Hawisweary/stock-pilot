"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { AlertTriangle, CheckCircle2, ExternalLink } from "lucide-react";
import { api } from "@/lib/api";
import type { BetaHealth } from "@/types/beta";
import { PageHeader, SourceTag } from "@/components/PageShell";

type Props = {
  /** 标题和说明现在取导航配置(lib/nav.ts);这两个参数留着兼容,不再显示 */
  title?: string;
  subtitle?: string;
  children: React.ReactNode;
};

export function BetaShell({ children }: Props) {
  const [health, setHealth] = useState<BetaHealth | null>(null);

  useEffect(() => {
    api.getBetaHealth().then(setHealth).catch(() => {});
  }, []);

  return (
    <div className="space-y-4">
      <PageHeader
        className="!mb-1"
        actions={
          <>
            <SourceTag>实验模块 · 基于自选股池 · 仅供参考</SourceTag>
            <Link href="/data" className="flex items-center gap-1 text-xs text-primary hover:underline">
              数据管理 <ExternalLink className="h-3 w-3" />
            </Link>
          </>
        }
      />

      {health && <BetaHealthPanel health={health} />}

      {children}
    </div>
  );
}

function BetaHealthPanel({ health }: { health: BetaHealth }) {
  const rust = health.rust_backtest;
  const items = [
    { ok: health.backtest_ready, label: `回测 ${health.trade_days}交易日` },
    { ok: health.ic_ready, label: `评分 ${health.score_history_days}天` },
    { ok: health.factor_history_days >= 10, label: `因子 ${health.factor_history_days}天` },
    { ok: health.portfolio_ready, label: `股票池 ${health.universe_size}只` },
    {
      ok: rust?.available ?? false,
      label: rust?.available ? "Rust 回测" : "Rust 回测已禁用",
    },
  ];

  return (
    <div className="afr-glass space-y-1.5 rounded-2xl px-3 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-muted-foreground">数据前置检查</span>
        {items.map((it) => (
          <span
            key={it.label}
            className={`inline-flex items-center gap-1 text-[10px] px-2 py-1 rounded-md ${
              it.ok ? "bg-primary/10 text-primary" : "bg-amber-500/15 text-amber-700 dark:text-amber-500"
            }`}
          >
            {it.ok ? <CheckCircle2 className="h-3 w-3" /> : <AlertTriangle className="h-3 w-3" />}
            {it.label}
          </span>
        ))}
        {health.latest_score_date && (
          <span className="text-[10px] text-muted-foreground self-center">评分日 {health.latest_score_date}</span>
        )}
      </div>
      {rust && !rust.available && (
        <p className="text-[10px] text-muted-foreground">{rust.message}</p>
      )}
      {health.issues.filter((i) => i.level !== "info").length > 0 && (
        <details className="text-[10px] text-amber-700 dark:text-amber-300">
          <summary className="cursor-pointer select-none">{health.issues.filter((i) => i.level !== "info").length} 条提示</summary>
          <ul className="mt-1 space-y-0.5">
            {health.issues.filter((i) => i.level !== "info").slice(0, 6).map((i, idx) => (
              <li key={idx}>· [{i.module}] {i.msg}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
