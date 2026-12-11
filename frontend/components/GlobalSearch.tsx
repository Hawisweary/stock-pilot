"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Search } from "lucide-react";
import { searchPages, type FeatureFlag } from "@/lib/nav";

interface StockItem {
  id: number;
  code: string;
  name: string;
}

type Result =
  | { kind: "page"; key: string; title: string; sub: string; href: string }
  | { kind: "stock"; key: string; title: string; sub: string; href: string };

let cachedStocks: StockItem[] = [];

const OPEN_EVENT = "afr:open-search";
/** 侧栏 / 顶栏的搜索按钮用它打开 ⌘K */
export function openGlobalSearch() {
  window.dispatchEvent(new Event(OPEN_EVENT));
}

function fuzzyMatch(item: StockItem, q: string): boolean {
  const lq = q.toLowerCase();
  return item.code.toLowerCase().includes(lq) || item.name.includes(q);
}

export function GlobalSearch({ flags }: { flags?: Partial<Record<FeatureFlag, boolean>> } = {}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [stocks, setStocks] = useState<StockItem[]>([]);
  const [selected, setSelected] = useState(0);
  const router = useRouter();
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  // ⌘K / Ctrl+K,以及侧栏按钮发来的事件
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "k") {
        e.preventDefault();
        setOpen((v) => !v);
      }
    };
    const onOpen = () => setOpen(true);
    window.addEventListener("keydown", onKey);
    window.addEventListener(OPEN_EVENT, onOpen);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener(OPEN_EVENT, onOpen);
    };
  }, []);

  // 懒加载股票列表
  useEffect(() => {
    if (!open) return;
    if (cachedStocks.length > 0) { setStocks(cachedStocks); return; }
    fetch("/api/stocks")
      .then((r) => r.json())
      .then((data: StockItem[]) => {
        if (!Array.isArray(data)) return;
        cachedStocks = data;
        setStocks(data);
      })
      .catch(() => {});
  }, [open]);

  useEffect(() => {
    if (open) {
      setQuery("");
      setSelected(0);
      setTimeout(() => inputRef.current?.focus(), 50);
    }
  }, [open]);

  const q = query.trim();
  const pages: Result[] = searchPages(q, flags).map(({ section, page }) => ({
    kind: "page", key: page.href, title: page.label, sub: `${section.label} › ${page.label}`, href: page.href,
  }));
  const stockHits: Result[] = q
    ? stocks.filter((s) => fuzzyMatch(s, q)).slice(0, 8).map((s) => ({
        kind: "stock", key: `s${s.id}`, title: s.name, sub: s.code, href: `/stocks/${s.code}`,
      }))
    : [];
  // 没输入时只列页面(相当于一份目录);输入后页面在前、股票在后
  const results: Result[] = q ? [...pages.slice(0, 6), ...stockHits] : pages;

  const confirm = (r: Result) => {
    setOpen(false);
    router.push(r.href);
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setSelected((v) => Math.min(v + 1, results.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setSelected((v) => Math.max(v - 1, 0));
    } else if (e.key === "Enter" && results[selected]) {
      confirm(results[selected]);
    }
  };

  useEffect(() => {
    const el = listRef.current?.querySelector(`[data-idx="${selected}"]`);
    el?.scrollIntoView({ block: "nearest" });
  }, [selected]);

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent showCloseButton={false} className="afr-glass-strong gap-0 overflow-hidden rounded-[20px] border-0 p-0 sm:max-w-lg">
        <div className="flex items-center gap-2 border-b border-[var(--hair)] px-4 py-3">
          <Search className="h-4 w-4 shrink-0 text-muted-foreground" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => { setQuery(e.target.value); setSelected(0); }}
            onKeyDown={onKeyDown}
            placeholder="股票、页面或概念:600519、VaR、龙虎榜、ERP…"
            className="flex-1 bg-transparent text-base outline-none placeholder:text-muted-foreground"
          />
          <kbd className="hidden h-5 items-center rounded border border-[var(--hair)] px-1.5 font-mono text-[10px] text-muted-foreground sm:inline-flex">
            ESC
          </kbd>
        </div>
        <div ref={listRef} className="max-h-80 overflow-y-auto p-1.5">
          {results.length === 0 ? (
            <p className="py-6 text-center text-sm text-muted-foreground">没有匹配,试试代码、股票名或“回测”“VaR”</p>
          ) : (
            results.map((r, i) => (
              <div
                key={r.key}
                data-idx={i}
                onClick={() => confirm(r)}
                onMouseMove={() => i !== selected && setSelected(i)}
                className={`flex cursor-pointer items-center gap-3 rounded-xl px-3 py-2 text-sm transition-colors ${
                  i === selected ? "bg-primary/12 text-foreground" : ""
                }`}
              >
                <span className="truncate font-medium">{r.title}</span>
                <span className={`truncate text-xs text-muted-foreground ${r.kind === "stock" ? "font-mono" : ""}`}>{r.sub}</span>
                <span className="ml-auto shrink-0 text-[11px] text-muted-foreground">{r.kind === "page" ? "页面" : "股票"}</span>
              </div>
            ))
          )}
        </div>
        <div className="flex items-center gap-4 border-t border-[var(--hair)] px-4 py-2 text-[11px] text-muted-foreground">
          <span>↑↓ 选择</span><span>↵ 进入</span><span>ESC 关闭</span>
        </div>
      </DialogContent>
    </Dialog>
  );
}
