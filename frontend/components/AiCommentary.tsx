"use client";

import { AiAnalysis } from "@/lib/api";

interface StructuredSummary {
  overall: string;
  highlights?: string[];
  risks?: string[];
  catalysts?: string[];
  valuation?: string;
}

function detectAnalysisFormat(summary: string): StructuredSummary | null {
  if (!summary.trim().startsWith("{")) return null;
  try {
    const parsed = JSON.parse(summary);
    if (typeof parsed?.overall === "string") return parsed as StructuredSummary;
  } catch {
    // not json
  }
  return null;
}

interface Props { analysis: AiAnalysis | null; loading?: boolean; }

export function AiCommentary({ analysis, loading }: Props) {
  if (loading) return (
    <div className="animate-pulse space-y-3 p-4">
      <div className="h-4 bg-muted rounded w-3/4" />
      <div className="h-4 bg-muted rounded w-1/2" />
      <div className="h-4 bg-muted rounded w-2/3" />
    </div>
  );
  if (!analysis) return null;

  // U3-5: 检测结构化 JSON 摘要
  const structured = analysis.summary ? detectAnalysisFormat(analysis.summary) : null;

  // 分块数据 (v4 chunked analysis)
  const mda = (analysis as any).mda || {};
  const risk = (analysis as any).risk || {};
  const financials = (analysis as any).financials || {};

  const blocks: [string, [string, string | undefined][]][] = [
    ["管理层", [["战略", mda.strategy], ["语气", mda.tone], ["资本配置", mda.capital_allocation]]],
    ["风险", [["最大风险", risk.top_risk], ["竞争", risk.competition], ["财务", risk.financial]]],
    ["财务", [["利润率", financials.margin_trend], ["现金流", financials.cashflow_quality], ["资产负债", financials.balance_sheet_health]]],
  ];
  const good = structured?.highlights?.length ? structured.highlights : analysis.strengths;
  const bad = structured?.risks?.length ? structured.risks : analysis.weaknesses;
  const list = (title: string, items: string[]) => items.length > 0 && (
    <div>
      <h3 className="mb-1 text-[13px] font-medium">{title}</h3>
      <ul className="list-disc space-y-1 pl-4 text-[13px] text-muted-foreground marker:text-border">{items.map((x, i) => <li key={i}>{x}</li>)}</ul>
    </div>
  );
  return (
    <div className="space-y-4">
      <p className="text-xs text-muted-foreground">
        总评 <b className="text-sm font-semibold text-foreground">{analysis.overall_rating}</b>，{analysis.source === "llm" ? "AI" : "按规则"}写于 {analysis.generated_at?.slice(0, 10)}
      </p>
      {(structured?.overall ?? analysis.summary) && <p className="max-w-[68ch] text-sm leading-relaxed">{structured?.overall ?? analysis.summary}</p>}
      <div className="grid gap-5 sm:grid-cols-2">{list("好的地方", good)}{list("要小心的地方", bad)}</div>
      {blocks.map(([name, rows]) => {
        const have = rows.filter(([, v]) => v);
        return have.length > 0 && (
          <dl key={name} className="border-t border-[var(--hair)] pt-3 text-[13px]">
            <div className="mb-1 font-medium">{name}</div>
            {have.map(([k, v]) => <div key={k} className="grid grid-cols-[5em_1fr] py-0.5"><dt className="text-muted-foreground">{k}</dt><dd>{v}</dd></div>)}
          </dl>
        );
      })}
      {(structured?.valuation ?? analysis.valuation_view) && <p className="text-[13px] text-muted-foreground">估值：{structured?.valuation ?? analysis.valuation_view}</p>}
    </div>
  );
}
