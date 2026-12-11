"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { PageHeader, KpiStrip, Panel, SegTabs, SourceTag } from "@/components/PageShell";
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
const PILL: Record<Finding["verdict"], string> = {
  通过: "bg-primary/12 text-primary",
  未通过: "bg-muted text-muted-foreground",
  待定: "bg-amber-500/15 text-amber-700 dark:text-amber-400",
};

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
      {err && <div className="afr-glass mb-4 rounded-2xl p-4 text-sm text-muted-foreground">研究结论接口还没上线(后端要升级到包含 /api/research/findings 的版本)。</div>}
      {d && (
        <>
          <KpiStrip
            items={[
              { label: "登记的结论", value: d.total, sub: `跨资产 ${byArea("跨资产")} · 因子 ${byArea("因子")} · 择时 ${byArea("择时")} · 策略 ${byArea("策略")}` },
              { label: "通过", value: <span className="text-primary">{d.counts["通过"] ?? 0}</span>, sub: `其中 ${d.findings.filter((f) => f.verdict === "通过" && f.use === "已上线展示").length} 条已在页面上展示` },
              { label: "没通过", value: d.counts["未通过"] ?? 0, sub: "没过门槛,或样本外消失" },
              { label: "等你定", value: <span className="text-amber-600 dark:text-amber-400">{d.pending}</span>, sub: d.findings.filter((f) => f.use.startsWith("候选")).map((f) => f.title).join("、") || "—" },
            ]}
          />

          <SegTabs tabs={AREAS.map((a) => ({ id: a, label: a === "all" ? "全部" : a }))} value={area} onChange={setArea} />

          <Panel
            title="每条结论的 t 值"
            source={<span className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span className="inline-flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-full border-2 border-foreground/60" />发现段</span>
              <span className="inline-flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-full bg-foreground/60" />验证段</span>
              <span className="inline-flex items-center gap-1"><i className="inline-block h-2 w-2 rounded-[2px] bg-foreground/60" />全样本</span>
              <span>虚线 = ±{d.threshold_t}</span>
            </span>}
          >
            <ForestPlot
              threshold={d.threshold_t}
              rows={rows.map((f) => ({ key: f.id, label: f.title, points: f.t, tone: TONE[f.verdict], onClick: () => go(f.id) }))}
            />
            <p className="mt-3 text-[11px] text-muted-foreground">
              看法:发现段和验证段都在虚线外、而且同一侧,才算通过。发现段很强、验证段回到 0 附近的(比如加密反转),说明是过去的偶然。颜色:蓝 = 通过,灰 = 没通过,橙 = 待定。
            </p>
          </Panel>

          <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
            {rows.map((f) => (
              <article key={f.id} id={`f-${f.id}`} className="afr-glass scroll-mt-24 rounded-[18px] p-4">
                <div className="flex flex-wrap items-center gap-2">
                  <span className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${PILL[f.verdict]}`}>{f.verdict}</span>
                  <SourceTag>{f.area}</SourceTag>
                  <span className="ml-auto text-[11px] text-muted-foreground">{f.date}</span>
                </div>
                <h3 className="mt-2 text-sm font-semibold">{f.title}</h3>
                <p className="mt-0.5 text-xs text-muted-foreground">{f.question}</p>
                <p className="mt-2 font-mono text-xs leading-relaxed">{f.numbers}</p>
                <p className="mt-1.5 text-xs">{f.note}</p>
                <div className="mt-3 flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
                  <span className={f.use === "已上线展示" ? "text-primary" : f.use.startsWith("候选") ? "text-amber-700 dark:text-amber-400" : ""}>{f.use}</span>
                  <span>·</span>
                  <span>{f.host ? "主机正式库复核过" : "只在开发机算过"}</span>
                  <span>·</span>
                  <span className="truncate">出处:{f.source}</span>
                  {f.page && <Link href={f.page} className="ml-auto text-primary hover:underline">去看 →</Link>}
                </div>
              </article>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
