"use client";

// 宏观指标:按三类排,每项一行最新值;每天都变的画小走势
import { useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";
import { cnDate } from "@/components/Shapes";
import { fetchMacroIndicators, type MacroIndicatorRow } from "@/lib/marketExtras";

type F = { key: keyof MacroIndicatorRow; label: string; unit?: string; d?: number; note: string };
const GROUPS: { title: string; items: F[] }[] = [
  { title: "利率和汇率", items: [
    { key: "bond_yield_10y", label: "十年国债利率", unit: "%", d: 2, note: "低，借钱便宜，也利于股票估值" },
    { key: "shibor_overnight", label: "银行隔夜利率", unit: "%", d: 2, note: "低，市场上钱多" },
    { key: "lpr_1y", label: "一年期贷款基准", unit: "%", d: 2, note: "企业贷款的参考利率" },
    { key: "lpr_5y", label: "五年期贷款基准", unit: "%", d: 2, note: "房贷的参考利率" },
    { key: "usd_cnh", label: "1 美元换人民币", d: 3, note: "变大是人民币贬值" },
  ] },
  { title: "增长和物价", items: [
    { key: "gdp_yoy", label: "经济增速", unit: "%", d: 1, note: "今年累计，和去年同期比" },
    { key: "pmi_manufacturing", label: "制造业 PMI", d: 1, note: "高于 50 表示在扩张" },
    { key: "pmi_services", label: "服务业 PMI", d: 1, note: "高于 50 表示在扩张" },
    { key: "cpi_yoy", label: "消费价格", unit: "%", d: 1, note: "和去年同月比" },
  ] },
  { title: "货币和信贷", items: [
    { key: "m2_yoy", label: "货币供应 M2", unit: "%", d: 1, note: "和去年同月比" },
    { key: "social_financing", label: "新增信贷", unit: " 亿", d: 0, note: "当月新增" },
    { key: "social_financing_yoy", label: "新增信贷增速", unit: "%", d: 1, note: "和去年同月比" },
  ] },
];

function MiniLine({ v }: { v: number[] }) {
  const mn = Math.min(...v), mx = Math.max(...v);
  if (v.length < 3 || mn === mx) return <span className="w-[88px]" />;
  return (
    <svg viewBox="0 0 100 24" preserveAspectRatio="none" className="h-6 w-[88px]" aria-hidden="true">
      <path d={v.map((x, i) => `${i ? "L" : "M"}${(i / (v.length - 1)) * 100} ${2 + 20 * (1 - (x - mn) / (mx - mn))}`).join("")} fill="none" stroke="var(--primary)" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

export function MacroIndicatorsPanel({ refreshKey = 0 }: { refreshKey?: number }) {
  const [rows, setRows] = useState<MacroIndicatorRow[] | null>(null);
  useEffect(() => {
    fetchMacroIndicators(refreshKey > 0).then(setRows).catch(() => setRows([]));
  }, [refreshKey]);
  if (!rows) return <div className="h-48 animate-pulse rounded-xl bg-[var(--hair)]" />;
  if (!rows.length) return <p className="text-sm text-muted-foreground">还没有宏观数据，到“数据操作”里同步一次。</p>;

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-x-10 lg:grid-cols-3">
      {GROUPS.map((g) => (
        <Panel key={g.title} title={g.title}>
          <ul>
            {g.items.map((f) => {
              const seen = rows.filter((r) => r[f.key] != null);  // 新的在前
              if (!seen.length) return null;
              const v = Number(seen[0][f.key]);
              return (
                <li key={f.key} className="flex items-center gap-3 border-b border-border py-2.5">
                  <span className="min-w-0 flex-1"><span className="block text-sm">{f.label}</span><span className="block text-xs text-muted-foreground">{f.note}</span></span>
                  <MiniLine v={seen.map((r) => Number(r[f.key])).reverse()} />
                  <b className="num w-[5.6em] text-right text-[17px] font-semibold" title={`${cnDate(seen[0].date)}记录`}>{v.toLocaleString("zh-CN", { minimumFractionDigits: f.d, maximumFractionDigits: f.d })}<span className="text-xs font-normal text-muted-foreground">{f.unit}</span></b>
                </li>
              );
            })}
          </ul>
        </Panel>
      ))}
      <p className="text-xs text-muted-foreground lg:col-span-3">最近一次记录 {cnDate(rows[0].date)}。月度和季度数据公布得慢，数字会几周不变；小走势只画每天都变的几项，最近 {rows.length} 次记录。还没取到的不列。</p>
    </div>
  );
}
