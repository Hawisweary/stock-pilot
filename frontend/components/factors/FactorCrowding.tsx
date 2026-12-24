"use client";

// 因子拥不拥挤:上面一排排刻度看谁挤,点一个在下面看它几年来的变化和三个原因
import { useEffect, useState } from "react";
import Link from "next/link";
import { Panel } from "@/components/PageShell";
import { SimpleLines } from "@/components/SimpleLines";
import { api } from "@/lib/api";
import type { FactorCrowding as Data } from "@/types/beta";

type Row = Data["factors"][number];
const WARN = "#d9822b";
const COLD = "color-mix(in oklab, var(--muted-foreground) 60%, transparent)";
const color = (l: Row["level"]) => (l === "拥挤" ? WARN : l === "冷清" ? COLD : "var(--primary)");

/** 三个原因,各写成一句能读懂的话 */
const PARTS: { key: keyof Row["parts"]; name: string; say: (v: number) => string }[] = [
  { key: "val", name: "贵不贵", say: (v) => `市净率是全市场的 ${v.toFixed(2)} 倍` },
  { key: "turn", name: "买卖多不多", say: (v) => `换手是全市场的 ${v.toFixed(2)} 倍` },
  { key: "comove", name: "是不是一起涨跌", say: (v) => `两两相关系数平均 ${v.toFixed(2)}` },
];

export function FactorCrowding() {
  const [d, setD] = useState<Data | null>(null);
  const [err, setErr] = useState(false);
  const [picked, setPicked] = useState<string | null>(null);
  useEffect(() => { api.factorsCrowding().then(setD).catch(() => setErr(true)); }, []);
  if (err) return <p className="text-sm text-muted-foreground">现在取不到，稍后再来看。</p>;
  if (!d) return <div className="h-72 animate-pulse rounded-xl bg-[var(--hair)]" />;
  const rows = d.factors.filter((f) => f.score != null);
  if (d.pending || !rows.length) return <p className="text-sm text-muted-foreground">还没算过，每周六更新一次。</p>;
  const high = d.high ?? 70, low = d.low ?? 30;
  const hot = rows.filter((f) => f.level === "拥挤");
  const cur = rows.find((f) => f.id === picked) ?? rows[0];

  return (
    <>
      <Panel
        title={hot.length ? `${hot.map((f) => f.name).join("、")}现在比较拥挤` : "现在没有哪个因子特别拥挤"}
        sub="每个因子最该买的那 20% 股票，和它自己过去 5 年比有多挤。越靠右越挤，空心圈是一个月前"
        source={`每周更新，数据到 ${d.as_of}`}>
        <div className="max-w-[860px]">
          <div className="grid grid-cols-[6em_minmax(0,1fr)_5.5em] gap-x-3 px-2 text-xs text-muted-foreground">
            <span />
            <span className="relative h-5">
              <span className="absolute left-0">冷清</span>
              <span className="absolute -translate-x-1/2 whitespace-nowrap" style={{ left: `${high}%` }}>{high} 以上算拥挤</span>
            </span>
            <span />
          </div>
          {rows.map((f) => (
            <button key={f.id} type="button" aria-pressed={f.id === cur.id} onClick={() => setPicked(f.id)}
              className="grid w-full grid-cols-[6em_minmax(0,1fr)_5.5em] items-center gap-x-3 rounded-lg px-2 py-2 text-left text-sm hover:bg-[var(--glass-sel)] aria-pressed:bg-[var(--glass-sel)] aria-pressed:font-medium">
              <span className="truncate">{f.name}</span>
              <span className="relative h-3" aria-hidden>
                <i className="absolute inset-x-0 top-1/2 h-px bg-border" />
                <i className="absolute inset-y-0 right-0 rounded-r-sm" style={{ left: `${high}%`, background: `color-mix(in oklab, ${WARN} 14%, transparent)` }} />
                {f.month_ago != null && <>
                  <i className="absolute top-1/2 h-0.5 -translate-y-1/2 opacity-40" style={{ left: `${Math.min(f.month_ago, f.score!)}%`, width: `${Math.abs(f.month_ago - f.score!)}%`, background: color(f.level) }} />
                  <i className="absolute top-1/2 h-2 w-2 -translate-x-1/2 -translate-y-1/2 rounded-full border border-muted-foreground bg-background" style={{ left: `${f.month_ago}%` }} />
                </>}
                <i className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full" style={{ left: `${f.score}%`, background: color(f.level) }} />
              </span>
              <span className="whitespace-nowrap text-right"><span className="num">{f.score}</span> <span className="text-xs text-muted-foreground">{f.level}</span></span>
            </button>
          ))}
        </div>
      </Panel>

      <Panel title={`${cur.name}：${cur.level === "拥挤" ? "偏挤" : cur.level === "冷清" ? "没什么人挤" : "不算挤"}，${cur.score} 分`} sub={`选的是${cur.desc}。虚线是 ${high} 分`}>
        <div className="grid gap-x-10 gap-y-5 lg:grid-cols-[minmax(0,1fr)_300px]">
          <SimpleLines data={cur.history} lines={[{ key: "score", name: "拥挤度", color: "var(--primary)" }]} fmt={(v) => v.toFixed(0)} refAt={high} right={84} zero />
          <ul className="space-y-4 self-center">
            {PARTS.map(({ key, name, say }) => {
              const p = cur.parts[key];
              return (
                <li key={key} className="text-[13px]">
                  <div className="flex items-baseline justify-between"><span className="font-medium">{name}</span><span className="text-xs text-muted-foreground">比过去 {p.pct ?? "—"}% 的时候高</span></div>
                  <div className="my-1.5 h-1.5 rounded-full bg-[var(--hair)]"><i className="block h-full rounded-full" style={{ width: `${p.pct ?? 0}%`, background: (p.pct ?? 0) >= high ? WARN : "var(--primary)" }} /></div>
                  {p.ratio != null && <p className="text-xs text-muted-foreground">{say(p.ratio)}</p>}
                </li>
              );
            })}
          </ul>
        </div>
      </Panel>

      <p className="max-w-[78ch] text-[13px] text-muted-foreground">
        拥挤不等于马上会跌。用历史数据检验：拥挤之后 20 天，大亏的机会更高。这在 2018 到 2023 年 6 月很明显，之后两年方向一样但证据不够，所以只当提醒，不会自动减仓。
        短期动量和反转每周换的股票多，分数跳得也快。 <Link href="/research" className="text-primary hover:underline">看研究结论</Link>
      </p>
    </>
  );
}
