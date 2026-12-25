"use client";

// Alpha158 + LightGBM 基线:分十组看它会认什么,再看换个开始的日子结果差多少
import { Panel, Split } from "@/components/PageShell";
import { signed, span, type Log, type Pick } from "./ExperimentLog";

const SEGS = [{ id: "train", label: "前一段" }, { id: "valid", label: "后一段" }] as const;

/** 十组柱子:每组两根,浅的是前一段,深的是后一段;红赚绿亏 */
function Deciles({ d }: { d: Log["baseline"]["deciles"] }) {
  const all = [...d.train.excess_ann_pct, ...d.valid.excess_ann_pct];
  const lo = Math.min(0, ...all), hi = Math.max(0, ...all), H = 240;
  const y = (v: number) => ((hi - v) / (hi - lo)) * H;
  return (
    <div className="grid grid-cols-[repeat(10,minmax(0,1fr))] text-center sm:grid-cols-[4em_repeat(10,minmax(0,1fr))]">
      <span className="max-sm:hidden" />
      {d.train.excess_ann_pct.map((_, i) => (
        <div key={i} className="relative" style={{ height: H }}>
          <i className="absolute inset-x-0 border-t border-foreground/30" style={{ top: y(0) }} />
          {SEGS.map((s, k) => {
            const v = d[s.id].excess_ann_pct[i];
            return <i key={s.id} title={`第 ${i + 1} 组 ${s.label} ${signed(v)}%，检验值 ${signed(d[s.id].t[i])}`}
              className={`absolute w-[34%] ${v >= 0 ? "rounded-t-[3px] bg-up" : "rounded-b-[3px] bg-down"} ${k ? "" : "opacity-40"}`}
              style={{ left: k ? "51%" : "15%", top: Math.min(y(0), y(v)), height: Math.max(1, Math.abs(y(v) - y(0))) }} />;
          })}
        </div>
      ))}
      <span className="max-sm:hidden" />
      {d.train.excess_ann_pct.map((_, i) => <span key={i} className="pt-2 text-xs text-muted-foreground">{i === 0 ? "最差" : i === 9 ? "最好" : i + 1}</span>)}
      {SEGS.map((s) => (
        <div key={s.id} className="contents">
          <span className="border-t border-border pt-1.5 text-left text-xs text-muted-foreground max-sm:hidden">{s.label}</span>
          {d[s.id].excess_ann_pct.map((v, i) => <span key={i} className={`num mt-1 border-t border-border py-1.5 text-[10px] sm:mt-0 sm:text-xs ${s.id === "train" ? "opacity-70" : ""}`}>{signed(v)}</span>)}
        </div>
      ))}
    </div>
  );
}

/** 一行一个区间:最差的开始日到最好的开始日,圆点是平均 */
function StartRange({ rows }: { rows: Pick[] }) {
  const lo = Math.min(0, ...rows.map((r) => r.by_start_min)), hi = Math.max(0, ...rows.map((r) => r.by_start_max));
  const X = (v: number) => ((v - lo) / (hi - lo)) * 100;
  return (
    <div className="space-y-3 text-[13px]">
      {rows.map((r) => (
        <div key={r.name + r.segment}>
          <div className="flex justify-between gap-2"><span>{r.name}，{SEGS.find((s) => s.id === r.segment)?.label}</span><span className="num">{signed(r.net_excess_ann_pct)}%</span></div>
          <div className="relative mt-1 h-3">
            <i className="absolute inset-y-[-2px] border-l border-foreground/30" style={{ left: `${X(0)}%` }} />
            <i className="absolute inset-y-[3px] rounded-full bg-primary/30" style={{ left: `${X(r.by_start_min)}%`, width: `${X(r.by_start_max) - X(r.by_start_min)}%` }} />
            <i className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-primary" style={{ left: `${X(r.net_excess_ann_pct)}%` }} />
          </div>
          <div className="num mt-0.5 text-xs text-muted-foreground">{signed(r.by_start_min)}% 到 {signed(r.by_start_max)}%</div>
        </div>
      ))}
    </div>
  );
}

export function Baseline({ d, onOpen }: { d: Log; onOpen: () => void }) {
  const { deciles, picks } = d.baseline;
  const w = SEGS.map((s) => deciles[s.id].excess_ann_pct[0]);
  return (
    <Split side={
      <Panel title="换个开始的日子，结果差很多" sub="买预测最好的股票，每 20 个交易日换一次，扣掉手续费后每年比主池平均多赚多少。线的两头是 20 种开始日里最差和最好的">
        <StartRange rows={picks} />
        <p className="mt-4 text-xs leading-relaxed text-muted-foreground">
          每期换掉约 {Math.round(picks[0].turnover * 100)}% 的股票，手续费不少。检验值最高只有 {signed(Math.max(...picks.map((p) => p.net_excess_t)))}，要到 2 才算过。
        </p>
      </Panel>
    }>
      <Panel
        title="它能认出最差的股票，挑不出最好的"
        sub={`按模型的预测把股票从最差到最好分成十组，看之后每年比主池平均多赚多少（%，没扣手续费）。最差那组每年落后 ${Math.abs(w[0]).toFixed(0)} 到 ${Math.abs(w[1]).toFixed(0)} 个百分点`}
        source={<span className="flex items-center gap-3"><span className="inline-flex items-center gap-1"><i className="h-2.5 w-2.5 rounded-[2px] bg-foreground/30" />前一段</span><span className="inline-flex items-center gap-1"><i className="h-2.5 w-2.5 rounded-[2px] bg-foreground/70" />后一段</span></span>}
      >
        <Deciles d={deciles} />
        <dl className="mt-6 grid grid-cols-[4.5em_minmax(0,1fr)] gap-x-3 gap-y-2 text-sm leading-relaxed">
          <dt className="text-muted-foreground">是什么</dt><dd>用 qlib 自带的 158 个量价指标训练的 LightGBM 模型。每年重新训练一次，只预测它没见过的年份。</dd>
          <dt className="text-muted-foreground">做什么用</dt><dd>当尺子：以后的新模型要先赢过它。它不进选股，和“模型排序”那一页的模型也不是同一个。</dd>
          <dt className="text-muted-foreground">时间</dt><dd className="text-muted-foreground">前一段 {span([deciles.train.start, deciles.train.end])}，后一段 {span([deciles.valid.start, deciles.valid.end])}</dd>
        </dl>
        <button type="button" onClick={onOpen} className="mt-4 text-sm text-primary hover:underline">看这个实验的记录</button>
      </Panel>
    </Split>
  );
}
