"use client";

import { useState } from "react";
import { RefreshCw } from "lucide-react";
import { generateDailyReview, runFusionSync, syncMacro, syncThsHotspots, syncV5Data } from "@/lib/marketExtras";
import { useToast } from "@/lib/useToast";

type Op = "macro" | "v5" | "fusion" | "ths" | "review";

const OPS: { id: Op; label: string; note: string; run: () => Promise<unknown> }[] = [
  { id: "macro", label: "宏观数据", note: "利率、汇率、物价、信贷的最新值", run: syncMacro },
  { id: "v5", label: "评分要用的数据", note: "资金、板块和情绪，补完评分才会更新", run: syncV5Data },
  { id: "fusion", label: "合并多个来源", note: "同一只股票几个来源的数字对一遍", run: runFusionSync },
  { id: "ths", label: "同花顺热点", note: "热点股和炒作理由", run: syncThsHotspots },
  { id: "review", label: "每日综述", note: "把当天行情写成一段话", run: generateDailyReview },
];

export function MarketOpsButtons({
  ops = ["macro", "fusion", "ths", "review"],
  onThsSynced,
  onMacroSynced,
  onV5Synced,
}: {
  ops?: Op[];
  /** 同花顺热点同步成功后回调（用于刷新热点卡片） */
  onThsSynced?: () => void;
  /** 宏观同步成功后回调（用于刷新宏观指标面板） */
  onMacroSynced?: () => void;
  /** V5 数据源同步成功后回调 */
  onV5Synced?: () => void;
}) {
  const toast = useToast();
  const [busy, setBusy] = useState<Op | null>(null);

  const run = async (op: Op) => {
    const cfg = OPS.find((o) => o.id === op);
    if (!cfg) return;
    setBusy(op);
    try {
      const res = await cfg.run();
      const r = res as {
        message?: string;
        status?: string;
        ok?: boolean;
        count?: number;
        nonzero_pct?: number;
        source?: string;
        indicators?: Record<string, number>;
      };
      let msg = r.message || r.status || "已提交";
      if (op === "ths" && r.count != null) {
        msg = `写入 ${r.count} 条，有效涨幅 ${r.nonzero_pct ?? "?"} 条`;
      }
      if (op === "macro" && r.source) {
        const n = r.indicators ? Object.keys(r.indicators).length : 0;
        msg = `来源 ${r.source}${n ? `，${n} 项指标` : ""}`;
      }
      if (op === "v5") {
        const steps = (res as { steps?: Record<string, unknown> }).steps || {};
        const names = Object.keys(steps);
        msg = names.length ? `完成 ${names.length} 步` : (r.ok ? "全部跑完" : "有几步没成");
      }
      toast.success(`${cfg.label}：${msg}`);
      if (op === "ths") onThsSynced?.();
      if (op === "macro") onMacroSynced?.();
      if (op === "v5") {
        onMacroSynced?.();
        onV5Synced?.();
      }
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  return (
    <ul className="max-w-[640px]">
      {OPS.filter((o) => ops.includes(o.id)).map((o) => (
        <li key={o.id} className="flex items-center gap-4 border-b border-border py-2.5 text-sm">
          <span className="min-w-0 flex-1"><span className="block">{o.label}</span><span className="block text-xs text-muted-foreground">{o.note}</span></span>
          <button type="button" disabled={busy !== null} onClick={() => run(o.id)}
            className="inline-flex items-center gap-1.5 rounded-full border border-border px-3 py-1 hover:border-primary hover:text-primary disabled:opacity-50">
            <RefreshCw className={`h-3.5 w-3.5 ${busy === o.id ? "animate-spin" : ""}`} />{busy === o.id ? "在跑" : o.id === "review" ? "生成" : "更新"}
          </button>
        </li>
      ))}
    </ul>
  );
}
