"use client";

// 界面 v3 页面骨架:问题一句话 → 关键数字条(≤4)→ 主图 → 分页细节。
// 第 1 期只提供组件;第 2–5 期逐页换上。
import { usePathname } from "next/navigation";
import { findNav } from "@/lib/nav";

/** 页头:分类 › 页面、标题、这页回答什么、数据日期。标题和问题默认取导航配置。 */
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
      <div className="min-w-0 flex-1">
        <div className="text-xs text-muted-foreground">
          {nav ? `${nav.section.label} › ${nav.page.label}` : ""}
          {asof ? ` · ${asofLabel} ${asof}` : ""}
        </div>
        <h1 className="mt-1 text-[28px] font-bold leading-tight tracking-tight text-balance">{title ?? nav?.page.label}</h1>
        {(question ?? nav?.page.question) && (
          <p className="mt-1 max-w-[64ch] text-sm text-muted-foreground">{question ?? nav?.page.question}</p>
        )}
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </header>
  );
}

export type Kpi = { label: string; value: React.ReactNode; sub?: React.ReactNode };

/** 关键数字条:最多 4 格,一条玻璃,不做成 4 张卡片 */
export function KpiStrip({ items }: { items: Kpi[] }) {
  return (
    <div className="afr-glass mb-4 grid grid-cols-2 overflow-hidden rounded-[18px] md:grid-cols-4">
      {items.slice(0, 4).map((k, i) => (
        <div key={i} className="px-4 py-3 shadow-[-1px_0_0_var(--hair)]">
          <div className="text-xs text-muted-foreground">{k.label}</div>
          <div className="mt-0.5 font-mono text-2xl font-semibold leading-tight tracking-tight tabular-nums">{k.value}</div>
          {k.sub && <div className="mt-0.5 text-xs text-muted-foreground">{k.sub}</div>}
        </div>
      ))}
    </div>
  );
}

/** “示意”“快照”这类数据口径标签 */
export function SourceTag({ children }: { children: React.ReactNode }) {
  return <span className="whitespace-nowrap rounded-full bg-[var(--hair)] px-2 py-px text-[11px] text-muted-foreground">{children}</span>;
}

/** 面板:标题 + 来源 / 日期 + 内容。主图和分页内容都放这里 */
export function Panel({ title, source, actions, children, className = "" }: {
  title?: React.ReactNode;
  source?: React.ReactNode;
  actions?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <section className={`afr-glass mb-4 rounded-[20px] px-4 py-4 md:px-5 ${className}`}>
      {(title || source || actions) && (
        <div className="mb-3 flex flex-wrap items-baseline gap-x-3 gap-y-1">
          {title && <h3 className="text-sm font-semibold">{title}</h3>}
          {source && <span className="ml-auto text-xs text-muted-foreground">{source}</span>}
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}

/** 分段切换(页内分页):胶囊按钮组 */
export function SegTabs<T extends string>({ tabs, value, onChange, className = "" }: {
  tabs: { id: T; label: string }[];
  value: T;
  onChange: (id: T) => void;
  className?: string;
}) {
  return (
    <div role="tablist" className={`afr-glass mb-3 inline-flex flex-wrap gap-0.5 rounded-[22px] p-1 ${className}`}>
      {tabs.map((t) => (
        <button
          key={t.id}
          role="tab"
          aria-selected={t.id === value}
          onClick={() => onChange(t.id)}
          className={`min-h-[32px] rounded-full px-4 text-[13px] transition-colors ${
            t.id === value ? "bg-[var(--glass-strong)] text-foreground shadow-[0_1px_6px_rgba(40,50,90,.14)]" : "text-muted-foreground hover:text-foreground"
          }`}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}
