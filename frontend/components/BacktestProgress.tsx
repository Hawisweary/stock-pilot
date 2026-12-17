"use client";

import { useEffect, useState } from "react";

/** 回测在后端一次算完、没有进度可报,所以只显示已用时间和大概要多久,不画假的百分比 */
export function BacktestProgress({ active, hint }: { active: boolean; hint: string }) {
  const [sec, setSec] = useState(0);
  useEffect(() => {
    if (!active) return;
    const t0 = Date.now();
    setSec(0);
    const id = setInterval(() => setSec(Math.round((Date.now() - t0) / 1000)), 1000);
    return () => clearInterval(id);
  }, [active]);
  if (!active) return null;
  return (
    <div role="status" className="mb-7 flex items-center gap-3 border-l-2 border-primary py-1 pl-4 text-sm">
      <span className="h-4 w-4 animate-spin rounded-full border-2 border-primary border-t-transparent" />
      <span>运行中，已用 <span className="font-mono tabular-nums">{sec}</span> 秒</span>
      <span className="text-xs text-muted-foreground">{hint}</span>
    </div>
  );
}
