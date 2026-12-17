"use client";

import { useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";
import { Button } from "@/components/ui/button";
import { AiCommentary } from "@/components/AiCommentary";
import { api, type AiAnalysis } from "@/lib/api";
import { useToast } from "@/lib/useToast";
import { ChevronLeft, ChevronRight } from "lucide-react";

function ratingDiff(cur: string, prev: string) {
  const order: Record<string, number> = { 优秀: 4, 良好: 3, 推荐: 3, 中性: 2, 一般: 2, 谨慎: 1, 需关注: 1 };
  const c = order[cur] ?? 2;
  const p = order[prev] ?? 2;
  return c > p ? `评级从“${prev}”升到“${cur}”` : c < p ? `评级从“${prev}”降到“${cur}”` : `评级没变，还是“${cur}”`;
}

export function StockAiCommentarySection({ stockId }: { stockId: number }) {
  const toast = useToast();
  const [history, setHistory] = useState<AiAnalysis[]>([]);
  const [idx, setIdx] = useState(0);          // 当前查看的历史索引（0=最新）
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);

  const loadHistory = () => {
    setLoading(true);
    api
      .analysisHistory(stockId)
      .then((rows) => { setHistory(rows ?? []); setIdx(0); })
      .catch(() => setHistory([]))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    if (!stockId) return;
    loadHistory();
  }, [stockId]);

  const runAnalyze = () => {
    setRunning(true);
    api
      .analyzeStock(stockId)
      .then((r) => {
        setHistory(h => [r, ...h]);
        setIdx(0);
        toast.success("AI 分析已生成");
      })
      .catch((e: unknown) => toast.error(e instanceof Error ? e.message : "分析生成失败"))
      .finally(() => setRunning(false));
  };

  const analysis = history[idx] ?? null;
  const prev = history[idx + 1] ?? null;

  return (
    <Panel
      title="AI 看法"
      actions={
        <Button size="sm" variant="outline" className="ml-auto" onClick={runAnalyze} disabled={running}>
          {running ? "分析中…" : analysis ? "重新分析" : "生成分析"}
        </Button>
      }
    >
      {history.length > 1 && analysis && (
        <div className="mb-3 flex items-center gap-2 text-[13px] text-muted-foreground">
          <button type="button" aria-label="更早一版" disabled={idx >= history.length - 1} onClick={() => setIdx((i) => i + 1)} className="rounded p-1 hover:text-foreground disabled:opacity-30"><ChevronLeft className="h-4 w-4" /></button>
          <span>第 {history.length - idx} 版，共 {history.length} 版{prev && `。和上一版比，${ratingDiff(analysis.overall_rating, prev.overall_rating)}`}</span>
          <button type="button" aria-label="更新一版" disabled={idx <= 0} onClick={() => setIdx((i) => i - 1)} className="rounded p-1 hover:text-foreground disabled:opacity-30"><ChevronRight className="h-4 w-4" /></button>
        </div>
      )}
      <AiCommentary analysis={analysis} loading={loading || running} />
      {!loading && !running && !analysis && <p className="text-sm text-muted-foreground">还没有分析过。点“生成分析”，大概要几十秒。</p>}
    </Panel>
  );
}
