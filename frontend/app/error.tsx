"use client";

import { useEffect } from "react";

export default function ErrorPage({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  useEffect(() => { console.error("[ErrorBoundary]", error); }, [error]);
  return (
    <div className="max-w-[60ch] py-16">
      <h1 className="text-2xl font-semibold">这一页打不开</h1>
      <p className="mt-2 text-muted-foreground">先点重试。还不行，去数据健康页看看数据是不是停更了。</p>
      <div className="mt-5 flex flex-wrap items-center gap-5 text-sm">
        <button type="button" onClick={reset} className="rounded-full bg-primary px-5 py-2 font-medium text-primary-foreground">重试</button>
        {/* 整页重载,把出错的状态一起清掉 */}
        <button type="button" onClick={() => { window.location.href = "/"; }} className="text-primary hover:underline">回概览</button>
        <button type="button" onClick={() => { window.location.href = "/data"; }} className="text-primary hover:underline">数据健康</button>
      </div>
      {error.message && <details className="mt-6 text-sm text-muted-foreground"><summary className="cursor-pointer">出错信息</summary><p className="mt-2 break-words font-mono text-xs">{error.message}</p></details>}
    </div>
  );
}
