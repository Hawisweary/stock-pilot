"use client";

// 功能地图:从 lib/nav.ts 直接生成,导航改了这里自动跟着变
import { useState } from "react";
import Link from "next/link";
import { Search } from "lucide-react";
import { NAV, searchPages } from "@/lib/nav";
import { PageHeader } from "@/components/PageShell";

export default function MapPage() {
  const [q, setQ] = useState("");
  const hits = q.trim() ? new Set(searchPages(q).map((h) => h.page.href)) : null;
  const total = NAV.reduce((n, s) => n + s.pages.length, 0);

  return (
    <div>
      <PageHeader />
      <label className="afr-glass mb-4 flex items-center gap-2 rounded-2xl px-4 py-2.5">
        <Search className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder={`想查什么？比如 VaR、龙虎榜、ERP、质量因子……（共 ${NAV.length} 类 ${total} 页）`}
          className="flex-1 bg-transparent text-sm outline-none placeholder:text-muted-foreground"
          aria-label="按概念找页面"
        />
        {hits && <span className="text-xs text-muted-foreground">{hits.size} 页</span>}
      </label>

      <div className="grid grid-cols-1 gap-x-12 gap-y-9 md:grid-cols-2 xl:grid-cols-3">
        {NAV.map((sec) => {
          const Icon = sec.icon;
          const pages = sec.pages.filter((p) => !hits || hits.has(p.href));
          if (hits && !pages.length) return null;
          return (
            <section key={sec.id} className="border-t border-border pt-3">
              <h2 className="mb-1 flex items-center gap-2 text-base font-semibold">
                <Icon className="h-4 w-4 text-primary" aria-hidden="true" /> {sec.label}
              </h2>
              <ul className="space-y-1">
                {pages.map((p) => (
                  <li key={p.href}>
                    <Link href={p.href} className="group block py-2">
                      <div className="text-sm font-medium group-hover:text-primary">{p.label}</div>
                      <div className="mt-0.5 text-xs text-muted-foreground">{p.question}</div>
                      {hits && <div className="mt-0.5 text-xs text-muted-foreground">{p.keywords.split(/\s+/).filter(Boolean).slice(0, 8).join("、")}</div>}
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          );
        })}
      </div>
      <p className="mt-4 text-xs text-muted-foreground">任何页面按 ⌘K 也能搜这些词。</p>
    </div>
  );
}
