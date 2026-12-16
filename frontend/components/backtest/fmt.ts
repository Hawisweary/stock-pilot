export const signed = (v?: number | null, d = 1) => (v == null || !Number.isFinite(v) ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(d)}%`);
export const tone = (v?: number | null) => (v == null || v === 0 ? "" : v > 0 ? "text-up" : "text-down");
export const yuan = (v: number) => (Math.abs(v) >= 1e4 ? `${(v / 1e4).toFixed(1)} 万` : v.toFixed(0));
