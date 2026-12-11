"use client";

import { usePathname } from "next/navigation";
import Link from "next/link";
import { BarChart3, ChevronRight, Menu, Moon, Search, Sun, X } from "lucide-react";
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

/** 流动壁纸:四团模糊色块,玻璃面板透出它(界面 v3) */
function Wallpaper() {
  return (
    <div className="afr-wall" aria-hidden="true">
      <i /><i /><i /><i />
    </div>
  );
}

export function Layout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { theme, toggle } = useTheme();
  const [flags, setFlags] = useState<FeatureFlags>(DEFAULT_FLAGS);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const current = findNav(pathname);
  // 当前分类常开;其他分类点标题展开 / 收起
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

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
        className="mx-2 mb-2 flex items-center gap-2 rounded-xl px-3 py-2 text-sm text-muted-foreground transition-colors hover:bg-[var(--glass-sel)]"
      >
        <Search className="h-3.5 w-3.5" />
        <span className="flex-1 text-left">搜股票、页面、概念</span>
        <kbd className="text-[11px]">⌘K</kbd>
      </button>

      <nav className="flex-1 overflow-y-auto px-2 pb-2" aria-label="主导航">
        {sections.map((s) => {
          const Icon = s.icon;
          const isCur = current?.section.id === s.id;
          const open = isCur || !!expanded[s.id];
          return (
            <div key={s.id} className="mb-0.5">
              <button
                onClick={() => setExpanded((e) => ({ ...e, [s.id]: !open }))}
                aria-expanded={open}
                className={`flex w-full items-center gap-2.5 rounded-xl px-3 py-2 text-sm font-medium transition-colors hover:bg-[var(--glass-sel)] ${isCur ? "text-foreground" : "text-muted-foreground"}`}
              >
                <Icon className="h-4 w-4 text-primary" />
                <span className="flex-1 text-left">{s.label}</span>
                <ChevronRight className={`h-3.5 w-3.5 text-muted-foreground transition-transform duration-300 ${open ? "rotate-90" : ""}`} />
              </button>
              <div className={`grid transition-[grid-template-rows] duration-300 ${open ? "grid-rows-[1fr]" : "grid-rows-[0fr]"}`}>
                <div className="overflow-hidden">
                  {s.pages.map((p) => {
                    const active = current?.page.href === p.href;
                    return (
                      <Link
                        key={p.href}
                        href={p.href}
                        tabIndex={open ? 0 : -1}
                        aria-current={active ? "page" : undefined}
                        className={`my-0.5 flex items-center rounded-xl py-1.5 pl-[38px] pr-3 text-[13px] transition-colors ${
                          active
                            ? "bg-[var(--glass-strong)] font-medium text-foreground shadow-[0_1px_4px_rgba(40,50,90,.10)]"
                            : "text-muted-foreground hover:bg-[var(--glass-sel)] hover:text-foreground"
                        }`}
                      >
                        {p.label}
                      </Link>
                    );
                  })}
                </div>
              </div>
            </div>
          );
        })}
      </nav>

      <div className="border-t border-[var(--hair)] px-2 py-2">
        <button
          onClick={toggle}
          className="flex w-full items-center gap-2 rounded-xl px-3 py-2 text-sm text-muted-foreground transition-colors hover:bg-[var(--glass-sel)]"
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
      <Wallpaper />

      {/* 桌面:浮在壁纸上的玻璃侧栏 */}
      <aside className="afr-glass fixed bottom-3 left-3 top-3 z-40 hidden w-56 rounded-[20px] md:block">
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
          <div className="fixed inset-0 z-40 bg-black/30 backdrop-blur-[2px] md:hidden" onClick={() => setDrawerOpen(false)} />
          <aside className="afr-glass-strong fixed bottom-2 left-2 top-2 z-50 w-64 rounded-[20px] md:hidden">
            {sidebarContent}
          </aside>
        </>
      )}

      <GlobalSearch flags={flags} />
      <main className="p-4 pt-[72px] md:ml-[248px] md:p-8 md:pl-6">{children}</main>
      <AssistantWidget />
    </div>
  );
}
