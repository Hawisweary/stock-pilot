import { useMemo } from "react";

/** 两条线之间的填色:a 领先用红,落后用绿,在两线交叉的位置换色。返回横向渐变的色标;有一天缺 b 就返回 null */
export function useLeadStops(rows: { a: number; b?: number }[]) {
  return useMemo(() => {
    if (rows.length < 2 || rows.some((r) => r.b == null)) return null;
    const d = rows.map((r) => r.a - r.b!);
    const color = (v: number) => (v >= 0 ? "var(--up)" : "var(--down)");
    const out: { at: number; c: string }[] = [];
    let cur = d.find((v) => v !== 0) ?? 1;
    out.push({ at: 0, c: color(cur) });
    for (let i = 1; i < d.length; i++) {
      if (d[i] === 0 || d[i] > 0 === cur > 0) continue;
      const t = d[i - 1] === d[i] ? 0 : d[i - 1] / (d[i - 1] - d[i]);
      const at = (i - 1 + Math.max(0, Math.min(1, t))) / (d.length - 1);
      out.push({ at, c: color(cur) }, { at, c: color(d[i]) });
      cur = d[i];
    }
    out.push({ at: 1, c: color(cur) });
    return out;
  }, [rows]);
}
