"use client";

import { useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";

interface CompanyInfo {
  com_name: string;
  chairman: string;
  manager: string;
  secretary: string;
  reg_capital: number | null;
  setup_date: string;
  province: string;
  city: string;
  website: string;
  employees: number | null;
  main_business: string;
  introduction: string;
}

interface Manager {
  name: string;
  lev: string;
  title: string;
  gender: string;
  edu: string;
  birthday: string;
  begin_date: string;
}

interface Props { stockId: number }

export function CompanyInfoCard({ stockId }: Props) {
  const [info, setInfo] = useState<CompanyInfo | null>(null);
  const [managers, setManagers] = useState<Manager[]>([]);
  const [loading, setLoading] = useState(true);
  const [showAllManagers, setShowAllManagers] = useState(false);

  useEffect(() => {
    if (!stockId) return;
    setLoading(true);
    fetch(`/api/stocks/${stockId}/company`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        setInfo(d?.info ?? null);
        setManagers(d?.managers ?? []);
      })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [stockId]);

  if (loading) return null;
  if (!info && managers.length === 0) return null;

  const shownManagers = showAllManagers ? managers : managers.slice(0, 6);

  const facts: [string, React.ReactNode][] = info ? ([
    ["董事长", info.chairman], ["总经理", info.manager], ["成立", info.setup_date?.replace(/^(\d{4})(\d{2})(\d{2})$/, "$1-$2-$3")], ["所在地", `${info.province ?? ""}${info.city ?? ""}`],
    ["员工", info.employees != null ? `${info.employees.toLocaleString()} 人` : null],
    ["注册资本", info.reg_capital != null ? `${(info.reg_capital / 1e4).toFixed(2)} 亿元` : null],
    ["官网", info.website],
  ] as [string, React.ReactNode][]).filter(([, v]) => v) : [];
  return (
    <Panel title="公司是做什么的">
      {info?.main_business && <p className="mb-3 max-w-[60ch] text-sm leading-relaxed">{info.main_business}</p>}
      <dl className="grid grid-cols-[5em_1fr] gap-y-1 text-[13px]">
        {facts.map(([k, v]) => <div key={k} className="contents"><dt className="text-muted-foreground">{k}</dt><dd className="min-w-0 truncate">{v}</dd></div>)}
      </dl>
      {managers.length > 0 && (
        <div className="mt-4 border-t border-border pt-3 text-[13px]">
          <h3 className="mb-1 font-medium">管理层 {managers.length} 人</h3>
          <ul className="grid gap-x-6 sm:grid-cols-2">
            {shownManagers.map((m, i) => (
              <li key={i} className="flex min-w-0 gap-2 py-0.5"><span className="shrink-0">{m.name}</span><span className="truncate text-muted-foreground" title={m.title}>{m.title}</span></li>
            ))}
          </ul>
          {managers.length > 6 && <button type="button" onClick={() => setShowAllManagers(!showAllManagers)} className="mt-1 text-primary hover:underline">{showAllManagers ? "收起" : "全部列出"}</button>}
        </div>
      )}
    </Panel>
  );
}
