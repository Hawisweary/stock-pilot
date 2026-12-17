"use client";

import { usePathname } from "next/navigation";
import Link from "next/link";
import { BarChart3, Menu, Moon, Search, Sun, X } from "lucide-react";
import { useTheme } from "@/components/ThemeProvider";
import { GlobalSearch, openGlobalSearch } from "@/components/GlobalSearch";
import { AssistantWidget } from "@/components/AssistantWidget";
import { useEffect, useState } from "react";
import { NAV, findNav, type FeatureFlag } from "@/lib/nav";

type FeatureFlags = Record<FeatureFlag, boolean>;

const DEFAULT_FLAGS: FeatureFlags = {
  backtest: process.env.NEXT_PUBLIC_AFR_ENABLE_BACKTEST !== "false",
  portfolio: process.env.NEXT_PUBLIC_AFR_ENABLE_PORTFOLIO !== "false",
  factor_lab: process.env.NEXT_PUBLIC_AFR_ENABLE_FACTOR_LAB !== "false",
  factor_ic: process.env.NEXT_PUBLIC_AFR_ENABLE_FACTOR_LAB !== "false",
};

export function Layout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { theme, toggle } = useTheme();
  const [flags, setFlags] = useState<FeatureFlags>(DEFAULT_FLAGS);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const current = findNav(pathname);

  useEffect(() => {
    fetch("/api/system/features")
      .then((r) => {
        if (!r.ok) throw new Error(`features ${r.status}`);
        return r.json();
      })
      .then((d) => {
        if (d && typeof d.backtest === "boolean") {
          setFlags({ backtest: d.backtest, portfolio: d.portfolio, factor_lab: d.factor_lab, factor_ic: d.factor_ic });
        }
      })
      .catch(() => {
        /* 后端未就绪时保留 DEFAULT_FLAGS,避免控制台报错 */
      });
  }, []);

  useEffect(() => { setDrawerOpen(false); }, [pathname]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      if (e.key === "d" && e.metaKey) { e.preventDefault(); toggle(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggle]);

  const sections = NAV
    .map((s) => ({ ...s, pages: s.pages.filter((p) => !p.flag || flags[p.flag]) }))
    .filter((s) => s.pages.length > 0);

  const sidebarContent = (
    <div className="flex h-full flex-col">
      <div className="flex h-12 items-center justify-between px-3">
        <Link href="/" className="flex items-center gap-2">
          <BarChart3 className="h-5 w-5 text-primary" />
          <span className="font-semibold tracking-tight">Stock Pilot</span>
        </Link>
        <button onClick={() => setDrawerOpen(false)} className="md:hidden rounded-lg p-1.5 hover:bg-[var(--glass-sel)]" aria-label="关闭菜单">
          <X className="h-4 w-4" />
        </button>
      </div>

      <button
        onClick={openGlobalSearch}
        className="mx-2 mb-1 flex items-center gap-2 rounded-lg border border-[var(--hair)] px-3 py-1.5 text-[13px] text-muted-foreground transition-colors hover:bg-[var(--glass-sel)]"
      >
        <Search className="h-3.5 w-3.5" />
        <span className="flex-1 text-left">搜股票、页面、概念</span>
        <kbd className="text-[11px]">⌘K</kbd>
      </button>

      <nav className="flex-1 overflow-y-auto px-2 pb-2" aria-label="主导航">
        {/* 全部展开:17 页一眼看全,不用点开分类去找 */}
        {sections.map((s) => (
          <div key={s.id} className="mb-1.5">
            <h2 className="px-3 pb-0.5 pt-1.5 text-xs text-muted-foreground">{s.label}</h2>
            {s.pages.map((p) => {
              const active = current?.page.href === p.href;
              return (
                <Link
                  key={p.href}
                  href={p.href}
                  aria-current={active ? "page" : undefined}
                  className={`block rounded-lg px-3 py-1 text-sm transition-colors ${
                    active ? "bg-[var(--glass-strong)] font-semibold text-primary" : "text-foreground/85 hover:bg-[var(--glass-sel)] hover:text-foreground"
                  }`}
                >
                  {p.label}
                </Link>
              );
            })}
          </div>
        ))}
      </nav>

      <div className="border-t border-[var(--hair)] px-2 py-2">
        <button
          onClick={toggle}
          className="flex w-full items-center gap-2 rounded-lg px-3 py-1.5 text-[13px] text-muted-foreground transition-colors hover:bg-[var(--glass-sel)]"
        >
          {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          <span className="flex-1 text-left">{theme === "dark" ? "浅色模式" : "深色模式"}</span>
          <kbd className="text-[11px]">⌘D</kbd>
        </button>
      </div>
    </div>
  );

  if (pathname === "/landing") {
    return (
      <div className="min-h-screen bg-background">
        <GlobalSearch />
        {children}
      </div>
    );
  }

  return (
    <div className="min-h-screen">
      {/* 桌面:浮在壁纸上的玻璃侧栏 */}
      <aside className="afr-glass fixed bottom-3 left-3 top-3 z-40 hidden w-52 rounded-panel md:block">
        {sidebarContent}
      </aside>

      {/* 手机:顶栏 + 抽屉 */}
      <header className="afr-glass fixed left-2 right-2 top-2 z-40 flex h-12 items-center gap-3 rounded-2xl px-3 md:hidden">
        <button onClick={() => setDrawerOpen(true)} className="rounded-lg p-1.5 hover:bg-[var(--glass-sel)]" aria-label="打开菜单">
          <Menu className="h-5 w-5" />
        </button>
        <span className="flex-1 truncate text-sm font-semibold">
          {current ? `${current.section.label} · ${current.page.label}` : "Stock Pilot"}
        </span>
        <button onClick={openGlobalSearch} className="rounded-lg p-1.5 hover:bg-[var(--glass-sel)]" aria-label="搜索">
          <Search className="h-4 w-4" />
        </button>
      </header>

      {drawerOpen && (
        <>
          <div className="fixed inset-0 z-40 bg-black/30 md:hidden" onClick={() => setDrawerOpen(false)} />
          <aside className="afr-glass-strong fixed bottom-2 left-2 top-2 z-50 w-64 rounded-panel md:hidden">
            {sidebarContent}
          </aside>
        </>
      )}

      <GlobalSearch flags={flags} />
      <main className="p-4 pt-[72px] md:ml-[232px] md:px-8 md:py-7 md:pl-5">{children}</main>
      <AssistantWidget />
    </div>
  );
}
