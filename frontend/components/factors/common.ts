import { factorDescription } from "@/lib/factorDescriptions";

export type Factor = { factor_id: string; name: string; category: string; formula?: string };
export type Health = Record<string, { status: string; mean_ic: number | null; ir: number | null }>;

const SHORT: Record<string, string> = {
  composite_score: "V5 综合分", fundamental_score: "基本面分", technical_score: "技术面分", sentiment_score: "情绪面分",
  capital_score: "资金面分", policy_score: "政策面分", mood_score: "新闻情绪分", val_score: "估值分", turnover_adj: "换手率", debate_final: "AI 辩论分",
};
/** 记下全部因子,“去行业”的版本要用原因子的名字 */
const byId = new Map<string, Factor>();
export const rememberFactors = (fs: Factor[]) => fs.forEach((f) => byId.set(f.factor_id, f));

/** 给人看的名字:说明文字冒号前那一截;取不出来就用原名 */
export function factorLabel(f: Factor): string {
  if (SHORT[f.name]) return SHORT[f.name];
  if (f.category === "中性化") {
    const base = byId.get(f.factor_id.replace(/_N$/, ""));
    return `${base && base !== f ? factorLabel(base) : f.name}，去行业`;
  }
  const head = factorDescription(f).split(/[:：。(（]/)[0].trim().replace(/(\d)([\u4e00-\u9fff])/g, "$1 $2");
  return head && head.length <= 12 && !/因子$/.test(head) && f.category !== "合成" ? head : f.name;
}

/** 相关系数的底色:蓝越深预测力越强,负的用琥珀 */
export const icBg = (v: number, full = 0.12) =>
  `color-mix(in oklab, ${v >= 0 ? "var(--primary)" : "#d9822b"} ${(5 + Math.min(1, Math.abs(v) / full) * 50).toFixed(0)}%, transparent)`;

export const btn = "rounded-full border border-border px-3.5 py-1.5 text-sm hover:border-primary hover:text-primary disabled:opacity-50";
export const btnMain = "rounded-full bg-primary px-4 py-1.5 text-sm font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50";
export const input = "w-full rounded-lg border border-border bg-[var(--glass)] px-3 py-1.5 text-sm";
export const th = "pb-1.5 text-right font-normal first:text-left";
export const td = "num py-1.5 text-right first:text-left";
export const num = (v: unknown, d = 3) => (v == null || !Number.isFinite(Number(v)) ? "—" : Number(v).toFixed(d));
