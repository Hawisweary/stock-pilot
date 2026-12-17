"use client";

import { zh } from "@/lib/zh";
import { useEffect, useState } from "react";
import Link from "next/link";
import { PageHeader, KpiStrip, Panel, SegTabs } from "@/components/PageShell";
import { ForestPlot, type ForestPoint } from "@/components/MiniCharts";
import { useHashTab } from "@/lib/useHashTab";

type Finding = {
  id: string; area: string; title: string; question: string;
  verdict: "通过" | "未通过" | "待定"; use: string; host: boolean;
  t: ForestPoint[]; numbers: string; note: string; date: string; source: string; page: string | null;
};
type Resp = { findings: Finding[]; counts: Record<string, number>; live: number; pending: number; total: number; threshold_t: number };

const AREAS = ["all", "跨资产", "因子", "择时", "策略"] as const;
type Area = (typeof AREAS)[number];

const TONE: Record<Finding["verdict"], string> = { 通过: "var(--primary)", 未通过: "var(--muted-foreground)", 待定: "#d97706" };
export default function ResearchPage() {
  const [d, setD] = useState<Resp | null>(null);
  const [err, setErr] = useState(false);
  const [area, setArea] = useHashTab<Area>(AREAS, "all");

  useEffect(() => {
    fetch("/api/research/findings").then((r) => (r.ok ? r.json() : Promise.reject())).then(setD).catch(() => setErr(true));
  }, []);

  const rows = (d?.findings ?? []).filter((f) => area === "all" || f.area === area);
  const go = (id: string) => document.getElementById(`f-${id}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
  const byArea = (a: string) => (d?.findings ?? []).filter((f) => f.area === a).length;

  return (
    <div>
      <PageHeader />
      {err && <p className="text-sm text-muted-foreground">研究结论暂时取不到。后端要先升级到新版本。</p>}
      {d && (
        <>
          <KpiStrip
            items={[
              { label: "登记的结论", value: d.total, sub: `跨资产 ${byArea("跨资产")}，因子 ${byArea("因子")}，择时 ${byArea("择时")}，策略 ${byArea("策略")}` },
              { label: "通过", value: <span className="text-primary">{d.counts["通过"] ?? 0}</span>, sub: `其中 ${d.findings.filter((f) => f.verdict === "通过" && f.use === "已上线展示").length} 条已在页面上展示` },
              { label: "没通过", value: d.counts["未通过"] ?? 0, sub: "没过门槛，或样本外消失" },
              { label: "等你定", value: <span className="text-amber-600 dark:text-amber-400">{d.pending}</span>, sub: d.findings.filter((f) => f.use.startsWith("候选")).map((f) => f.title).join("、") || "没有" },
            ]}
          />

          <SegTabs tabs={AREAS.map((a) => ({ id: a, label: a === "all" ? "全部" : a }))} value={area} onChange={setArea} />

          <Panel
            title={`${rows.length} 条里 ${rows.filter((f) => f.verdict === "通过").length} 条站得住`}
            sub={`横轴是 t 值，离 0 越远越不像运气。发现段和验证段都在虚线外、而且同一侧才算通过`}
            source={<span className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span className="inline-flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-full border-2 border-foreground/60" />发现段</span>
              <span className="inline-flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-full bg-foreground/60" />验证段</span>
              <span className="inline-flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px] bg-foreground/60" />全样本</span>
              <span>虚线 = ±{d.threshold_t}</span>
            </span>}
          >
            <ForestPlot
              threshold={d.threshold_t}
              rows={rows.map((f) => ({ key: f.id, label: zh(f.title), points: f.t, tone: TONE[f.verdict], onClick: () => go(f.id) }))}
            />
            <p className="mt-3 text-xs text-muted-foreground">蓝是通过，灰是没通过，橙是待定。发现段很强、验证段回到 0 附近的，说明过去只是碰巧。点一行看详细。</p>
          </Panel>

          {(["通过", "待定", "未通过"] as const).map((v) => {
            const list = rows.filter((f) => f.verdict === v);
            if (!list.length) return null;
            return (
              <section key={v} className="mb-9">
                <h2 className="flex items-baseline gap-2 text-base font-semibold"><i className="h-2.5 w-2.5 rounded-full" style={{ background: TONE[v] }} />{v} <span className="num text-sm font-normal text-muted-foreground">{list.length} 条</span></h2>
                {list.map((f) => (
                  <article key={f.id} id={`f-${f.id}`} className="scroll-mt-24 grid grid-cols-[minmax(0,1fr)] gap-x-10 gap-y-2 border-b border-border py-4 text-sm lg:grid-cols-[minmax(0,1fr)_minmax(0,1.25fr)]">
                    <div>
                      <h3 className="text-[15px] font-semibold">{zh(f.title)}</h3>
                      <p className="mt-0.5 text-muted-foreground">{zh(f.question)}</p>
                      <p className="mt-2 text-xs text-muted-foreground">
                        {f.area}，<span className="num">{f.date}</span>，{f.host ? "主机正式数据复核过" : "只在开发机算过"}
                      </p>
                    </div>
                    <div>
                      <p className="leading-relaxed">{zh(f.note)}</p>
                      <p className="num mt-1.5 leading-relaxed text-muted-foreground">{zh(f.numbers)}</p>
                      <p className="mt-2 flex flex-wrap items-baseline gap-x-4 gap-y-1 text-xs text-muted-foreground">
                        <span className={f.use === "已上线展示" ? "text-primary" : f.use.startsWith("候选") ? "text-amber-700 dark:text-amber-400" : ""}>{zh(f.use)}</span>
                        <span className="min-w-0 break-all">出处 {f.source}</span>
                        {f.page && <Link href={f.page} className="ml-auto text-sm text-primary hover:underline">去看</Link>}
                      </p>
                    </div>
                  </article>
                ))}
              </section>
            );
          })}
        </>
      )}
    </div>
  );
}
