"use client";

// 界面 v3 页面骨架:结论标题 → 关键数字(≤4)→ 主图 → 分页细节。少用框,见 DESIGN.md 第 0 节。
import Link from "next/link";
import { usePathname } from "next/navigation";
import { findNav } from "@/lib/nav";

/** 页头:标题、这页回答什么、数据日期。在哪个分类由侧栏高亮表示,这里不重复。标题和问题默认取导航配置。 */
export function PageHeader({ title, question, asof, asofLabel = "数据截至", actions, className = "" }: {
  title?: string;
  question?: string;
  asof?: string;
  /** 日期前面的说法,默认“数据截至” */
  asofLabel?: string;
  actions?: React.ReactNode;
  className?: string;
}) {
  const nav = findNav(usePathname());
  return (
    <header className={`mb-5 flex flex-wrap items-end gap-x-6 gap-y-2 ${className}`}>
      <div className="w-full min-w-0 sm:w-auto sm:flex-1">
        <h1 className="text-[26px] font-semibold leading-snug tracking-[-0.015em] text-balance md:text-[29px]">{title ?? nav?.page.label}</h1>
        <p className="mt-0.5 max-w-[72ch] text-sm text-muted-foreground">
          {question ?? nav?.page.question}
          {asof && <span className="whitespace-nowrap"> {asofLabel} {asof}</span>}
        </p>
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2 sm:shrink-0">{actions}</div>}
    </header>
  );
}

export type Kpi = { label: React.ReactNode; value: React.ReactNode; sub?: React.ReactNode };

/** 关键数字:最多 4 个,直接排在底上,用竖线隔开,不装框 */
export function KpiStrip({ items }: { items: Kpi[] }) {
  return (
    <dl className="mb-7 grid grid-cols-2 gap-x-8 gap-y-4 md:grid-cols-4">
      {items.slice(0, 4).map((k, i) => (
        <div key={i} className="min-w-0 md:border-l md:border-border md:pl-5 md:first:border-0 md:first:pl-0">
          <dt className="text-[13px] text-muted-foreground">{k.label}</dt>
          <dd className="num mt-0.5 text-[26px] font-semibold leading-tight tracking-tight">{k.value}</dd>
          {k.sub && <dd className="mt-0.5 text-xs text-muted-foreground">{k.sub}</dd>}
        </div>
      ))}
    </dl>
  );
}

/** “示意”“快照”这类数据口径标签 */
export function SourceTag({ children }: { children: React.ReactNode }) {
  return <span className="whitespace-nowrap rounded-full bg-[var(--hair)] px-2 py-px text-[11px] text-muted-foreground">{children}</span>;
}

/**
 * 一段内容:标题 + 说明 + 内容。默认不带框,直接放在底上,靠留白分开;
 * glass = 玻璃面板,一页最多用一次,只给要动手操作的主图(如个股走势图)。
 */
export function Panel({ title, sub, source, actions, children, className = "", glass = false }: {
  title?: React.ReactNode;
  /** 标题下面的一句说明 */
  sub?: React.ReactNode;
  source?: React.ReactNode;
  actions?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
  glass?: boolean;
}) {
  return (
    <section className={`min-w-0 ${glass ? "afr-glass mb-7 rounded-panel px-4 py-4 md:px-5" : "mb-9"} ${className}`}>
      {(title || sub || source || actions) && (
        <div className="mb-3">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            {title && <h2 className="text-base font-semibold">{title}</h2>}
            {source && <span className="ml-auto text-xs text-muted-foreground">{source}</span>}
            {actions}
          </div>
          {sub && <p className="mt-0.5 text-[13px] text-muted-foreground">{sub}</p>}
        </div>
      )}
      {children}
    </section>
  );
}

/** 主内容 + 右侧窄栏,中间一条竖线;手机上上下排 */
export function Split({ children, side, className = "" }: { children: React.ReactNode; side: React.ReactNode; className?: string }) {
  return (
    <div className={`grid grid-cols-[minmax(0,1fr)] gap-x-8 lg:grid-cols-[minmax(0,1fr)_320px] ${className}`}>
      <div className="min-w-0">{children}</div>
      <div className="min-w-0 lg:border-l lg:border-border lg:pl-8">{side}</div>
    </div>
  );
}

/** 页内分页:带下划线的文字标签。手机上横向滑动 */
export function SegTabs<T extends string>({ tabs, value, onChange, className = "" }: {
  tabs: { id: T; label: string }[];
  value: T;
  onChange: (id: T) => void;
  className?: string;
}) {
  return (
    <div role="tablist" className={`mb-5 flex gap-7 overflow-x-auto overflow-y-hidden border-b border-border [scrollbar-width:none] ${className}`}>
      {tabs.map((t) => (
        <button
          key={t.id}
          type="button"
          role="tab"
          aria-selected={t.id === value}
          onClick={() => onChange(t.id)}
          className={`min-h-[40px] shrink-0 border-b-2 pb-1 text-[15px] transition-colors ${
            t.id === value ? "border-primary font-semibold text-foreground" : "border-transparent text-muted-foreground hover:text-foreground"
          }`}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}

/** 小开关:同一张图换时间范围 / 换口径。玻璃胶囊 */
export function Switch<T extends string | number>({ options, value, onChange, label, className = "" }: {
  options: readonly { id: T; label: string }[];
  value: T;
  onChange: (id: T) => void;
  label: string;
  className?: string;
}) {
  return (
    <div role="group" aria-label={label} className={`inline-flex flex-wrap gap-0.5 rounded-full bg-[var(--glass)] p-0.5 shadow-[inset_0_0_0_1px_var(--glass-edge-dim)] ${className}`}>
      {options.map((o) => (
        <button key={String(o.id)} type="button" aria-pressed={o.id === value} onClick={() => onChange(o.id)}
          className={`min-h-[28px] rounded-full px-3 text-[13px] transition-colors ${o.id === value ? "bg-[var(--switch-on)] font-medium text-foreground shadow-[0_1px_4px_rgba(40,50,90,.14)]" : "text-muted-foreground hover:text-foreground"}`}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** 要处理的事:全站唯一带底色的横条(淡黄)。没有事就不显示 */
export function TodoBar({ items }: { items: { text: React.ReactNode; href: string; act: string }[] }) {
  if (!items.length) return null;
  return (
    <section aria-label="要处理的事" className="mb-7 flex flex-wrap gap-x-7 gap-y-1.5 rounded-xl bg-amber-500/[0.16] px-4 py-2.5 text-sm">
      <b className="font-semibold">要处理</b>
      {items.map((t, i) => (
        <span key={i}>{t.text} <Link href={t.href} className="ml-1 whitespace-nowrap font-semibold text-amber-800 underline decoration-amber-800/50 underline-offset-4 hover:decoration-2 dark:text-amber-400 dark:decoration-amber-400/50">{t.act}</Link></span>
      ))}
    </section>
  );
}
