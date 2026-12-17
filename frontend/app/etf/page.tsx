"use client";

// A 股 ETF:先看哪类涨、钱在哪类,再往下查具体一只
import { useEffect, useMemo, useState } from "react";
import { PageHeader, KpiStrip, Panel, Switch } from "@/components/PageShell";
import { HBars, PnlBars } from "@/components/MiniCharts";
import { Chg, QuoteTable, big } from "@/components/QuoteTable";

type Row = {
  code: string; name: string; management?: string; category?: string | null; is_repr?: number | null;
  composite_score?: number | null; rank_in_category?: number | null; close?: number | null; pct_chg?: number | null; amount?: number | null;
};
type Sort = "amount" | "pct_chg" | "close" | "score";
const CATS = ["宽基", "行业", "主题", "风格策略", "QDII", "债券", "货币", "商品", "其他"];
const yuan = (v?: number | null) => big(v == null ? null : v * 1000);  // 库里单位是千元
const firm = (s?: string) => (s || "").replace(/基金管理.*$/, "").replace(/股份有限公司|有限公司/, "") || "—";

export default function EtfPage() {
  const [all, setAll] = useState<Row[]>([]);
  const [rows, setRows] = useState<Row[] | null>(null);
  const [asOf, setAsOf] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<Sort>("amount");
  const [cat, setCat] = useState("");
  const [reps, setReps] = useState(false);

  // 上面的图用全部 ETF,不受下面的筛选影响
  useEffect(() => { fetch("/api/etf/list?sort=amount&limit=2000").then((r) => r.json()).then((d) => setAll(d.etfs ?? [])).catch(() => {}); }, []);
  useEffect(() => {
    let on = true;
    const t = setTimeout(() => {
      const p = new URLSearchParams({ sort, limit: "2000" });
      if (q.trim()) p.set("q", q.trim());
      if (cat) p.set("category", cat);
      if (reps) p.set("repr_only", "true");
      fetch(`/api/etf/list?${p}`).then((r) => r.json()).then((d) => { if (on) { setRows(d.etfs ?? []); setAsOf(d.as_of ?? null); } }).catch(() => { if (on) setRows([]); });
    }, 250);
    return () => { on = false; clearTimeout(t); };
  }, [q, sort, cat, reps]);

  const by = useMemo(() => {
    const m = new Map<string, Row[]>();
    all.forEach((r) => { const c = r.category || "没分类"; m.set(c, [...(m.get(c) ?? []), r]); });
    return [...m].map(([c, rs]) => {
      const cs = rs.filter((r) => r.pct_chg != null);
      return { c, n: rs.length, chg: cs.length ? cs.reduce((t, r) => t + r.pct_chg!, 0) / cs.length : 0, amt: rs.reduce((t, r) => t + (r.amount ?? 0), 0) };
    });
  }, [all]);
  const priced = all.filter((r) => r.pct_chg != null);
  const ups = priced.filter((r) => r.pct_chg! > 0).length;
  const nReps = all.filter((r) => r.is_repr).length;
  const total = by.reduce((t, r) => t + r.amt, 0);
  const rich = [...by].sort((a, b) => b.amt - a.amt), hot = [...by].sort((a, b) => b.chg - a.chg);
  const pick = (k: string) => { if (CATS.includes(k)) setCat(k === cat ? "" : k); };

  return (
    <div>
      <PageHeader asof={asOf ?? undefined} />
      {all.length > 0 && (
        <>
          <KpiStrip items={[
            { label: "全部 ETF", value: all.length.toLocaleString("zh-CN"), sub: `分 ${by.filter((r) => CATS.includes(r.c)).length} 类` },
            { label: "去掉重复的", value: nReps.toLocaleString("zh-CN"), sub: "走势几乎一样的只留一只" },
            { label: "当天上涨", value: priced.length ? `${((ups / priced.length) * 100).toFixed(0)}%` : "—", sub: `${priced.length.toLocaleString("zh-CN")} 只里 ${ups} 只` },
            { label: "成交额", value: <>{(total * 1000 / 1e8).toFixed(0)}<span className="ml-1 font-sans text-base font-normal">亿元</span></>, sub: "当天合计" },
          ]} />
          <div className="grid grid-cols-[minmax(0,1fr)] gap-x-12 lg:grid-cols-2">
            <Panel title={`当天${hot[0].chg > 0 ? `${hot[0].c}类涨得最多` : "每一类都没涨"}，${hot[hot.length - 1].c}类最弱`} sub="每类的平均涨跌，点一类看下面的名单">
              <PnlBars rows={hot.map((r) => ({ key: r.c, label: r.c, value: r.chg }))} fmt={(v) => `${v > 0 ? "+" : ""}${v.toFixed(2)}%`} onPick={pick} picked={cat || null} />
            </Panel>
            <Panel title={`${((rich[0].amt / total) * 100).toFixed(0)}% 的成交在${rich[0].c}类`} sub="每类当天的成交额">
              <HBars rows={rich.map((r) => ({ key: r.c, label: r.c, value: r.amt, sub: `${r.n} 只` }))} fmt={yuan} onPick={pick} picked={cat || null} />
            </Panel>
          </div>
        </>
      )}
      <QuoteTable<Row, Sort> title={rows ? `${cat || "全部"}，${rows.length.toLocaleString("zh-CN")} 只` : "ETF 名单"} sub="综合分只能和同类比。走势几乎一样的 ETF 共用一个分，用浅色写"
        rows={rows} rowKey={(r) => r.code} href={(r) => `/etf/${r.code}`} name={(r) => r.name} code={(r) => r.code}
        sort={sort} onSort={setSort} q={q} onQ={setQ} hint="查代码或名称" empty="还没有 ETF 数据。"
        filters={<>
          <Switch label="哪一类" value={cat} onChange={setCat} options={[{ id: "", label: "全部" }, ...CATS.filter((c) => by.some((r) => r.c === c)).map((c) => ({ id: c, label: c }))]} />
          <label className="flex cursor-pointer items-center gap-2 text-sm"><input type="checkbox" checked={reps} onChange={(e) => setReps(e.target.checked)} className="accent-[var(--primary)]" />重复的只看一只</label>
        </>}
        cols={[
          { label: "类别", left: true, cell: (r) => r.category || "—", className: "text-muted-foreground", wide: true },
          { label: "综合分", sort: "score", cell: (r) => (r.composite_score == null ? "—" : <span className={r.is_repr ? "font-semibold" : "text-muted-foreground"}>{r.composite_score.toFixed(2)}</span>) },
          { label: "同类第几", cell: (r) => (r.is_repr && r.rank_in_category != null ? r.rank_in_category : "—"), className: "text-muted-foreground", wide: true },
          { label: "最新价", sort: "close", cell: (r) => r.close?.toFixed(3) ?? "—" },
          { label: "涨跌幅", sort: "pct_chg", cell: (r) => <Chg v={r.pct_chg} /> },
          { label: "成交额", sort: "amount", cell: (r) => yuan(r.amount), className: "text-muted-foreground", wide: true },
          { label: "管理人", left: true, cell: (r) => firm(r.management), className: "text-muted-foreground", wide: true },
        ]} />
    </div>
  );
}
