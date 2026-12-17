"use client";

import Link from "next/link";
import { Panel } from "@/components/PageShell";

type Row = { code: string; name: string; pe_ttm: number | null; composite_v5: number | null; market_cap: number | null };
const LO = 5, HI = 200;
const X = (pe: number) => ((Math.log(Math.max(LO, Math.min(HI, pe))) - Math.log(LO)) / (Math.log(HI) - Math.log(LO))) * 100;

/** 同行散点:左右 = 市盈率(越左越便宜,对数刻度),上下 = V5 评分,圆越大市值越大。亏损股没有市盈率,不画 */
export function PeerScatter({ self, field, className = "" }: { self: Row; field: { industry: string; rows: Row[] }; className?: string }) {
  const ok = (r: Row) => r.pe_ttm != null && r.pe_ttm > 0 && r.composite_v5 != null;
  const peers = field.rows.filter(ok);
  if (peers.length < 5) return null;
  const meOk = ok(self);
  const top = Math.max(60, Math.ceil(Math.max(...peers.map((r) => r.composite_v5!), self.composite_v5 ?? 0) / 10) * 10 + 5);
  const Y = (v: number) => 100 - (v / top) * 100;
  const capTop = Math.max(...[...peers, self].map((r) => r.market_cap ?? 0), 1);
  const size = (r: Row) => 8 + 26 * Math.sqrt((r.market_cap ?? 0) / capTop);
  const share = (f: (r: Row) => boolean) => peers.filter(f).length / peers.length;
  const high = meOk ? share((r) => r.composite_v5! < self.composite_v5!) : 0;
  const cheap = meOk ? share((r) => r.pe_ttm! > self.pe_ttm!) : 0;
  const word = (p: number, hi: string, mid: string, lo: string) => (p >= 2 / 3 ? hi : p >= 1 / 3 ? mid : lo);
  const title = meOk
    ? `在 ${peers.length + 1} 只赚钱的${field.industry}股里，${word(high, "评分靠前", "评分居中", "评分靠后")}，${word(cheap, "价格偏便宜", "价格居中", "价格偏贵")}`
    : `${field.industry}里赚钱的 ${peers.length} 只（这只还在亏损，没有市盈率）`;
  const dot = (r: Row, on = false) => {
    const d = size(r);
    const style = { left: `${X(r.pe_ttm!)}%`, top: `${Y(r.composite_v5!)}%`, width: d, height: d };
    const tip = `${r.name}：市盈率 ${r.pe_ttm!.toFixed(1)}，V5 评分 ${r.composite_v5!.toFixed(1)}${r.market_cap ? `，市值 ${Math.round(r.market_cap).toLocaleString()} 亿` : ""}`;
    const cls = "absolute -translate-x-1/2 -translate-y-1/2 rounded-full";
    if (on) return <i key={r.code} title={tip} className={`${cls} z-10 bg-primary shadow-[0_0_0_2px_var(--switch-on)]`} style={style} />;
    return <Link key={r.code} href={`/stocks/${r.code}`} title={tip} aria-label={tip} className={`${cls} border border-[var(--glass-edge)] bg-muted-foreground/40 hover:z-20 hover:bg-foreground/70`} style={style} />;
  };
  return (
    <Panel className={className} title={title} sub="越靠左越便宜（市盈率），越靠上评分越高，圆越大市值越大">
      <div className="pb-6 pl-1 pr-7">
        <div className="relative h-[230px]">
          {[0, 20, 40, 60, 80].filter((v) => v < top).map((v) => (
            <i key={v} className="absolute inset-x-0 border-t border-[var(--hair)] not-italic" style={{ top: `${Y(v)}%` }}>
              <span className="num absolute -right-7 -translate-y-1/2 text-xs text-muted-foreground">{v}</span>
            </i>
          ))}
          {[...peers].sort((a, b) => (b.market_cap ?? 0) - (a.market_cap ?? 0)).map((r) => dot(r))}
          {meOk && dot(self, true)}
          {meOk && (
            <span className="absolute z-10 -translate-y-1/2 whitespace-nowrap text-[13px] font-semibold text-primary"
              style={{ top: `${Y(self.composite_v5!)}%`, ...(X(self.pe_ttm!) > 70 ? { right: `calc(${100 - X(self.pe_ttm!)}% + ${size(self) / 2 + 6}px)` } : { left: `calc(${X(self.pe_ttm!)}% + ${size(self) / 2 + 6}px)` }) }}>
              {self.name}
            </span>
          )}
          {[10, 20, 50, 100, 200].map((v) => <span key={v} className="num absolute -bottom-6 -translate-x-1/2 text-xs text-muted-foreground" style={{ left: `${X(v)}%` }}>{v === HI ? "200+" : v}</span>)}
        </div>
      </div>
    </Panel>
  );
}
