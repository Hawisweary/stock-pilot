"use client";
import Link from "next/link";
import { PageHeader } from "@/components/PageShell";
import { useHashTab } from "@/lib/useHashTab";
import { zh } from "@/lib/zh";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { LEARN, type Block } from "@/lib/learnContent";

// **加粗** 内联解析
function Inline({ text }: { text: string }) {
  const parts = zh(text).split("**");
  return <>{parts.map((s, i) => (i % 2 ? <strong key={i} className="font-semibold text-foreground">{s}</strong> : s))}</>;
}

function KlineFig() {
  const RED = "var(--up)", GREEN = "var(--down)", TX = "var(--muted-foreground)";
  return (
    <svg viewBox="0 0 380 220" className="w-full max-w-md mx-auto my-3" style={{ maxHeight: 240 }}>
      {/* 阳线，涨 */}
      <line x1="110" y1="30" x2="110" y2="185" stroke={RED} strokeWidth="1.5" />
      <rect x="95" y="70" width="30" height="80" fill={RED} rx="1.5" />
      <line x1="150" y1="60" x2="130" y2="60" stroke={TX} strokeWidth="0.8" strokeDasharray="2 2" /><text x="154" y="63" fontSize="11" fill={TX}>收盘</text>
      <line x1="150" y1="150" x2="130" y2="150" stroke={TX} strokeWidth="0.8" strokeDasharray="2 2" /><text x="154" y="153" fontSize="11" fill={TX}>开盘</text>
      <line x1="90" y1="30" x2="70" y2="30" stroke={TX} strokeWidth="0.8" strokeDasharray="2 2" /><text x="26" y="33" fontSize="11" fill={TX}>最高</text>
      <line x1="90" y1="185" x2="70" y2="185" stroke={TX} strokeWidth="0.8" strokeDasharray="2 2" /><text x="26" y="188" fontSize="11" fill={TX}>最低</text>
      <text x="88" y="208" fontSize="12" fill={RED} fontWeight="600" textAnchor="middle">阳线，涨</text>
      {/* 阴线，跌 */}
      <line x1="290" y1="45" x2="290" y2="195" stroke={GREEN} strokeWidth="1.5" />
      <rect x="275" y="80" width="30" height="70" fill={GREEN} rx="1.5" />
      <text x="322" y="83" fontSize="11" fill={TX}>开盘</text>
      <text x="322" y="153" fontSize="11" fill={TX}>收盘</text>
      <text x="290" y="212" fontSize="12" fill={GREEN} fontWeight="600" textAnchor="middle">阴线，跌</text>
      <text x="200" y="120" fontSize="10" fill={TX} textAnchor="middle">粗的是实体</text>
      <text x="200" y="135" fontSize="10" fill={TX} textAnchor="middle">细的是影线</text>
    </svg>
  );
}

function AdjustFig() {
  return (
    <div className="my-5 grid max-w-xl grid-cols-2 gap-8 text-sm">
      <figure>
        <svg viewBox="0 0 160 90" className="w-full" aria-hidden><polyline points="10,70 40,55 70,40 71,75 100,62 130,50 150,44" fill="none" stroke="#d97706" strokeWidth="2" /></svg>
        <figcaption className="text-muted-foreground">不复权：拆股那天像是突然大跌</figcaption>
      </figure>
      <figure>
        <svg viewBox="0 0 160 90" className="w-full" aria-hidden><polyline points="10,72 40,62 70,50 95,44 120,36 150,26" fill="none" stroke="var(--primary)" strokeWidth="2" /></svg>
        <figcaption className="text-muted-foreground">复权：连得上，看得出真实涨跌</figcaption>
      </figure>
    </div>
  );
}

function BlockView({ b }: { b: Block }) {
  switch (b.t) {
    case "fig":
      return b.kind === "kline" ? <KlineFig /> : <AdjustFig />;
    case "h":
      return <h3 className="mb-1.5 mt-6 text-base font-semibold">{zh(b.text)}</h3>;
    case "p":
      return <p className="my-3 leading-7"><Inline text={b.text} /></p>;
    case "ul":
      return <ul className="my-3 list-disc space-y-1.5 pl-5 leading-7 marker:text-primary">{b.items.map((it, i) => <li key={i}><Inline text={it} /></li>)}</ul>;
    case "tip":
      return <p className="my-5 border-l-2 border-primary pl-4 leading-7"><Inline text={b.text} /></p>;
    case "go":
      return <p className="my-5 flex flex-wrap gap-x-5 gap-y-2">{b.links.map((l) => <Link key={l.href} href={l.href} className="text-primary hover:underline">打开{l.label}</Link>)}</p>;
    case "table":
      return (
        <div className="my-5 overflow-x-auto">
          <table className="w-full text-sm">
            <thead><tr className="text-xs text-muted-foreground">{b.head.map((h, i) => <th key={i} className="border-b border-border pb-2 pr-5 text-left font-normal">{zh(h)}</th>)}</tr></thead>
            <tbody>{b.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className={`border-b border-[var(--hair)] py-2.5 pr-5 ${j ? "" : "font-medium"}`}><Inline text={c} /></td>)}</tr>)}</tbody>
          </table>
        </div>
      );
  }
}

const FLAT = LEARN.flatMap((ch) => ch.sections.map((s) => ({ ch, s })));

export default function LearnPage() {
  const [id, setId] = useHashTab<string>(FLAT.map((f) => f.s.id), FLAT[0].s.id);
  const idx = Math.max(0, FLAT.findIndex((f) => f.s.id === id));
  const { ch, s } = FLAT[idx];
  const go = (i: number) => { setId(FLAT[i].s.id); window.scrollTo({ top: 0 }); };
  const step = "inline-flex items-center gap-1 text-left text-sm text-primary hover:underline";

  return (
    <div>
      <PageHeader />
      {/* 手机上目录收成一个下拉框 */}
      <select aria-label="选一节" value={s.id} onChange={(e) => setId(e.target.value)} className="afr-glass mb-5 h-10 w-full rounded-xl px-3 text-sm lg:hidden">
        {LEARN.map((c) => <optgroup key={c.id} label={c.title}>{c.sections.map((x) => <option key={x.id} value={x.id}>{zh(x.title)}</option>)}</optgroup>)}
      </select>
      <div className="grid gap-10 lg:grid-cols-[230px_minmax(0,1fr)]">
        <nav aria-label="目录" className="hidden space-y-5 text-sm lg:block">
          {LEARN.map((c) => (
            <div key={c.id}>
              <b className="mb-1 block font-semibold">{c.title}</b>
              {c.sections.map((x) => (
                <button key={x.id} type="button" onClick={() => setId(x.id)} aria-current={x.id === s.id ? "page" : undefined}
                  className={`block w-full border-l-2 py-1 pl-3 text-left ${x.id === s.id ? "border-primary font-medium text-primary" : "border-[var(--hair)] text-muted-foreground hover:text-foreground"}`}>{zh(x.title)}</button>
              ))}
            </div>
          ))}
        </nav>
        <article className="min-w-0 max-w-[72ch] text-[15px]">
          <p className="text-sm text-muted-foreground">{ch.title}</p>
          <h2 className="mb-4 text-xl font-semibold">{zh(s.title)}</h2>
          {s.blocks.map((b, i) => <BlockView key={i} b={b} />)}
          <div className="mt-8 flex items-start justify-between gap-6 border-t border-[var(--hair)] pt-4">
            {idx > 0 ? <button type="button" onClick={() => go(idx - 1)} className={step}><ChevronLeft className="h-4 w-4 shrink-0" />{zh(FLAT[idx - 1].s.title)}</button> : <span />}
            {idx < FLAT.length - 1 && <button type="button" onClick={() => go(idx + 1)} className={`${step} text-right`}>{zh(FLAT[idx + 1].s.title)}<ChevronRight className="h-4 w-4 shrink-0" /></button>}
          </div>
        </article>
      </div>
    </div>
  );
}
