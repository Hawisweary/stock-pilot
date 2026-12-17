"use client";

// 波动率温度:期权价格里隐含的未来波动,和最近实际波动比
import { useEffect, useState } from "react";
import { Panel, Switch } from "@/components/PageShell";
import { SimpleLines } from "@/components/SimpleLines";
import { cnDate } from "@/components/Shapes";

type Point = { trade_date: string; iv30: number | null; iv30_pctl: number | null; rv20: number | null; vrp: number | null; term_slope: number | null };
type Item = { opt_code: string; name: string; latest: Point & { temperature: string | null }; history: Point[] };
const pct = (v: number | null | undefined) => (v == null ? "—" : `${(v * 100).toFixed(1)}%`);

export function VolTemperatureCard() {
  const [items, setItems] = useState<Item[]>([]);
  const [code, setCode] = useState<string | null>(null);
  useEffect(() => {
    fetch("/api/market/vol-temperature?days=260").then((r) => (r.ok ? r.json() : null)).then((d) => setItems(d?.items ?? [])).catch(() => {});
  }, []);
  const it = items.find((x) => x.opt_code === code) ?? items[0];
  if (!it) return null;
  const l = it.latest;
  return (
    <Panel
      title={`${it.name}的波动预期${l.temperature === "偏热" ? "偏高" : l.temperature === "偏冷" ? "偏低" : "正常"}`}
      sub={`${cnDate(l.trade_date)}，期权按未来 30 天波动 ${pct(l.iv30)} 定价${l.iv30_pctl == null ? "" : `，比近一年 ${l.iv30_pctl.toFixed(0)}% 的日子高`}；最近 20 天实际波动 ${pct(l.rv20)}`}
      actions={items.length > 1 && <span className="ml-auto"><Switch label="看哪个指数" value={it.opt_code} onChange={setCode} options={items.map((x) => ({ id: x.opt_code, label: x.name }))} /></span>}
    >
      <SimpleLines data={it.history.map((p) => ({ date: p.trade_date, iv: p.iv30 == null ? null : p.iv30 * 100, rv: p.rv20 == null ? null : p.rv20 * 100 }))}
        lines={[{ key: "iv", name: "预期", color: "var(--primary)" }, { key: "rv", name: "实际", color: "var(--muted-foreground)" }]} fmt={(v) => `${v.toFixed(0)}%`} />
      <p className="mt-2 text-xs text-muted-foreground">预期高于实际，说明期权偏贵。能帮忙判断风险大小，不能判断涨跌。</p>
    </Panel>
  );
}
