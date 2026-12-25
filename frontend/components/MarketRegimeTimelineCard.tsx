"use client";

// 市场状态:一条色带看三年里怎么变,右边是现在的读数;历史段落、第二种判断方法和可靠性收在下面
import { useEffect, useState } from "react";
import Link from "next/link";
import { Panel, Split, Switch } from "@/components/PageShell";
import { cnDate } from "@/components/Shapes";
import { signed, tone } from "@/components/backtest/fmt";
import { api } from "@/lib/api";

type Seg = { bucket: string; bucket_label: string; start_date: string; end_date: string; days: number };
type History = {
  error?: string; start_date?: string; end_date?: string; sample_days?: number; bucket_order?: string[];
  bucket_labels?: Record<string, string>; distribution_pct?: Record<string, number>; segments?: Seg[];
};
type Now = {
  error?: string; trade_date?: string; primary_regime_label?: string; primary_regime_bucket_label?: string; regime_label_agreement?: boolean;
  regime_csi300_label?: string; weight_note?: string; amount_ratio_20?: number | null; avg_corr_20?: number | null;
  indices?: { index_code: string; index_name: string; regime_label: string; rsi_14?: number; volatility_20?: number; return_20d?: number; price_vs_ma60?: number }[];
};
type Layers = { layers?: { jump?: { bucket_label?: string } }; all_aligned?: boolean };
type Check = {
  layer1_internal_consistency?: { bucket_stats?: { bucket: string; label: string; days: number; mean_daily_return_pct: number | null; daily_vol_pct: number | null }[] };
  layer2_forward_returns?: { forward_returns?: { h5?: { significant_05?: boolean; bucket_stats?: { bucket: string; mean_forward_return_pct: number | null }[] } } };
};

export const REGIME_COLOR: Record<string, string> = {
  trend_up: "var(--up)",
  high_vol: "#d9a441",
  oscillation: "color-mix(in oklab, var(--muted-foreground) 32%, transparent)",
  trend_down: "var(--down)",
};
const SPANS = [{ id: 252, label: "1 年" }, { id: 730, label: "3 年" }] as const;
const th = "pb-1.5 text-right font-normal first:text-left";
const td = "num py-1.5 text-right first:text-left";

export function MarketRegimeTimelineCard() {
  const [days, setDays] = useState<252 | 730>(730);
  const [h, setH] = useState<History | null>(null);
  const [now, setNow] = useState<Now | null>(null);
  const [layers, setLayers] = useState<Layers | null>(null);
  const [check, setCheck] = useState<Check | null>(null);
  const [hover, setHover] = useState<Seg | null>(null);

  useEffect(() => {
    let dead = false;
    api.getMarketRegimeHistory({ days, primary: "csi800" }).then((d) => { if (!dead) setH(d as unknown as History); }).catch(() => { if (!dead) setH({ error: "x" }); });
    return () => { dead = true; };
  }, [days]);
  useEffect(() => {
    api.getMarketRegime().then((d) => setNow(d as unknown as Now)).catch(() => {});
    api.getMarketRegimeLayers().then((d) => setLayers(d as unknown as Layers)).catch(() => {});
    api.getMarketRegimeValidation({ days: 252, includeStrategy: false }).then((d) => setCheck(d as unknown as Check)).catch(() => {});
  }, []);

  if (!h) return <Panel title="市场状态"><div className="h-28 animate-pulse rounded-xl bg-[var(--hair)]" /></Panel>;
  const segs = h.segments ?? [];
  if (h.error || !segs.length) return <Panel title="市场状态"><p className="text-sm text-muted-foreground">还没有市场状态的历史数据。</p></Panel>;
  const last = segs[segs.length - 1];
  const see = hover ?? last;
  const main = now?.indices?.find((x) => x.index_code === "sh000906") ?? now?.indices?.[0];
  const h5 = check?.layer2_forward_returns?.forward_returns?.h5;
  const stats = (check?.layer1_internal_consistency?.bucket_stats ?? []).filter((b) => b.days > 0);
  const pctOf = (v?: number | null, d = 1) => (v == null ? "—" : `${(v * 100).toFixed(d)}%`);
  const trends = segs.filter((s) => s.bucket === "trend_up" || s.bucket === "trend_down").reverse();

  return (
    <Panel
      title={`大盘处在${last.bucket_label}，已经 ${last.days} 个交易日`}
      sub={`看中证 800 的涨跌方向和波动大小，分成四种状态。数据到 ${cnDate(last.end_date)}`}
      actions={<span className="ml-auto"><Switch label="看多长时间" value={days} onChange={setDays} options={SPANS} /></span>}
    >
      <Split side={main && (
        <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm">
          {[
            ["近 20 天涨跌", <span key="r" className={tone(main.return_20d)}>{signed(main.return_20d == null ? null : main.return_20d * 100)}</span>],
            ["比 60 日均线", <span key="m" className={tone(main.price_vs_ma60)}>{signed(main.price_vs_ma60 == null ? null : main.price_vs_ma60 * 100)}</span>],
            ["年化波动", pctOf(main.volatility_20)],
            ["相对强弱 RSI", main.rsi_14?.toFixed(0) ?? "—"],
            ["成交额比 20 天平均", now?.amount_ratio_20 == null ? "—" : `${now.amount_ratio_20.toFixed(2)} 倍`],
            ["个股同涨同跌程度", now?.avg_corr_20?.toFixed(2) ?? "—"],
          ].map(([k, v], i) => <div key={i}><dt className="text-xs text-muted-foreground">{k}</dt><dd className="num text-base font-semibold">{v}</dd></div>)}
        </dl>
      )}>
        <div className="flex h-11 w-full overflow-hidden rounded-lg" onMouseLeave={() => setHover(null)}>
          {segs.map((s) => (
            <i key={`${s.start_date}-${s.bucket}`} onMouseEnter={() => setHover(s)} title={`${s.bucket_label}，${s.start_date} 到 ${s.end_date}`}
              className="h-full transition-opacity" style={{ flexGrow: s.days, flexBasis: 0, background: REGIME_COLOR[s.bucket] ?? REGIME_COLOR.oscillation, opacity: hover && hover !== s ? 0.45 : 0.8 }} />
          ))}
        </div>
        <div className="num mt-1 flex justify-between text-xs text-muted-foreground"><span>{h.start_date}</span><span>{h.end_date}</span></div>
        <p className="mt-2 text-sm"><b className="font-semibold">{see.bucket_label}</b> <span className="text-muted-foreground">{see.start_date} 到 {see.end_date}，{see.days} 个交易日{hover ? "" : "，就是现在这一段"}</span></p>
        <ul className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-[13px] text-muted-foreground">
          {(h.bucket_order ?? []).map((b) => (
            <li key={b} className="flex items-center gap-1.5"><i className="h-2.5 w-2.5 rounded-[3px]" style={{ background: REGIME_COLOR[b], opacity: 0.8 }} />{h.bucket_labels?.[b]} <span className="num">{h.distribution_pct?.[b] ?? 0}%</span></li>
          ))}
        </ul>
        <p className="mt-4 max-w-[62ch] text-sm leading-relaxed">
          这里只说明现在是什么行情。按它调仓位、换策略都测过，没有用。<Link className="whitespace-nowrap text-primary hover:underline" href="/qlib#log">看实验记录</Link>
        </p>
        <details className="mb-5 mt-3 text-sm">
          <summary className="cursor-pointer text-muted-foreground hover:text-foreground">这套分法可不可靠，以前每段趋势多长</summary>
          <div className="mt-3 grid grid-cols-[minmax(0,1fr)] gap-x-9 gap-y-5 md:grid-cols-2">
            <div>
              <p>{h5?.significant_05 === false ? "能说清楚现在是什么行情，但猜不出接下来 5 天的涨跌，四种状态之后的涨跌没有明显差别。" : h5 ? "四种状态之后 5 天的涨跌有明显差别。" : "可靠性数据暂时取不到。"}
                {now?.regime_label_agreement === false && main && `沪深 300 判断为${now.regime_csi300_label}，中证 800 判断为${main.regime_label}，大小盘走势不太一样。`}
                {layers?.layers?.jump?.bucket_label && `换一种算法判断，结果是${layers.layers.jump.bucket_label}${layers.all_aligned ? "，两种一致" : "，和这里不一致"}。`}
                {now?.weight_note && `V5 评分因此${now.weight_note}。`}
              </p>
              {stats.length > 0 && (
                <table className="mt-3 w-full">
                  <thead><tr className="border-b border-border text-xs text-muted-foreground"><th className={th}>近一年</th><th className={th}>天数</th><th className={th}>当天平均</th><th className={th}>日波动</th><th className={th}>之后 5 天</th></tr></thead>
                  <tbody>{stats.map((b) => {
                    const f = h5?.bucket_stats?.find((x) => x.bucket === b.bucket)?.mean_forward_return_pct;
                    return <tr key={b.bucket} className="border-b border-border"><td className={td}>{b.label}</td><td className={td}>{b.days}</td><td className={`${td} ${tone(b.mean_daily_return_pct)}`}>{signed(b.mean_daily_return_pct, 2)}</td><td className={td}>{b.daily_vol_pct == null ? "—" : `${b.daily_vol_pct.toFixed(2)}%`}</td><td className={`${td} ${tone(f)}`}>{signed(f, 2)}</td></tr>;
                  })}</tbody>
                </table>
              )}
            </div>
            <div className="max-h-[300px] overflow-y-auto">
              <table className="w-full">
                <thead><tr className="border-b border-border text-xs text-muted-foreground"><th className={th}>趋势</th><th className={th}>开始</th><th className={th}>结束</th><th className={th}>天数</th></tr></thead>
                <tbody>{trends.map((s) => <tr key={s.start_date + s.bucket} className="border-b border-border"><td className={`${td} ${s.bucket === "trend_up" ? "text-up" : "text-down"}`}>{s.bucket_label}</td><td className={td}>{s.start_date}</td><td className={td}>{s.end_date}</td><td className={td}>{s.days}</td></tr>)}</tbody>
              </table>
            </div>
          </div>
        </details>
      </Split>
    </Panel>
  );
}
