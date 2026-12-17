"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { X } from "lucide-react";
import { Panel } from "@/components/PageShell";
import { useToast } from "@/lib/useToast";

interface Group {
  id: number; name: string; description: string;
  stocks: { id: number; code: string; name: string; score?: number | null; composite_v5?: number | null; veto_status?: string }[];
  stock_count: number;
}

export function GroupManager({ onSelectGroup }: { onSelectGroup?: (g: Group) => void }) {
  const toast = useToast();
  const [groups, setGroups] = useState<Group[]>([]);
  const [newName, setNewName] = useState("");
  const [editing, setEditing] = useState<Group | null>(null);
  const [loading, setLoading] = useState(true);
  const [addingToGroup, setAddingToGroup] = useState<number | null>(null);
  const [allStocks, setAllStocks] = useState<any[]>([]);
  const [search, setSearch] = useState("");

  const load = async () => {
    try {
      const res = await fetch("/api/groups");
      setGroups(await res.json());
    } catch (e) { console.error(e); }
    setLoading(false);
  };

  useEffect(() => { load(); loadAllStocks(); }, []);

  const loadAllStocks = async () => {
    try {
      const res = await fetch("/api/stocks");
      setAllStocks(await res.json());
    } catch (e) { console.error(e); }
  };

  const create = async () => {
    if (!newName.trim()) return;
    try {
      await fetch("/api/groups", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: newName.trim() }) });
      setNewName("");
      await load();
      toast.success(`分组「${newName.trim()}」已创建`);
    } catch { toast.error("创建分组失败"); }
  };

  const del = async (id: number) => {
    if (!confirm("删除分组？股票不会删除")) return;
    try {
      await fetch(`/api/groups/${id}`, { method: "DELETE" });
      await load();
      toast.success("分组已删除");
    } catch { toast.error("删除分组失败"); }
  };

  const saveEdit = async () => {
    if (!editing) return;
    try {
      await fetch(`/api/groups/${editing.id}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: editing.name, description: editing.description }) });
      setEditing(null);
      await load();
      toast.success("分组已保存");
    } catch { toast.error("保存失败"); }
  };

  const removeStock = async (gid: number, sid: number) => {
    try {
      await fetch(`/api/groups/${gid}/remove`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ stock_id: sid }) });
      await load();
    } catch { toast.error("移除失败"); }
  };

  const addStock = async (gid: number, sid: number, sname?: string) => {
    try {
      await fetch(`/api/groups/${gid}/add`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ stock_id: sid }) });
      await load();
      if (sname) toast.success(`${sname} 已加入分组`);
    } catch { toast.error("加入分组失败"); }
  };

  const scoreOf = (x: Group["stocks"][number]) => x.score ?? x.composite_v5 ?? null;
  const btn = "rounded-lg px-2 py-1 text-[13px] text-muted-foreground hover:bg-[var(--glass-sel)] hover:text-foreground";

  return (
    <div>
      <form onSubmit={(e) => { e.preventDefault(); create(); }} className="mb-3 flex gap-2">
        <input value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="新分组的名字" aria-label="新分组的名字" className="afr-glass h-10 w-full rounded-full px-4 text-sm outline-none sm:w-72" />
        <button type="submit" disabled={!newName.trim()} className="h-10 shrink-0 rounded-lg border border-border px-4 text-sm hover:bg-[var(--glass-sel)] disabled:opacity-40">新建分组</button>
      </form>

      {loading ? <div className="h-40 animate-pulse rounded-xl bg-[var(--hair)]" aria-label="加载中" /> : groups.length === 0 ? (
        <Panel><p className="py-6 text-center text-sm text-muted-foreground">还没有分组。在上面起个名字新建一个，把想一起看的股票放进去。</p></Panel>
      ) : groups.map((g) => {
        const scores = g.stocks.map(scoreOf).filter((v): v is number => v != null);
        const members = [...g.stocks].sort((x, y) => (scoreOf(y) ?? -1) - (scoreOf(x) ?? -1));
        return (
          <Panel
            key={g.id}
            title={`${g.name}，${g.stock_count} 只`}
            source={[g.description, scores.length > 0 && `平均 ${(scores.reduce((m, v) => m + v, 0) / scores.length).toFixed(1)} 分`].filter(Boolean).join(" · ")}
            actions={
              <span className="flex gap-0.5">
                {g.stocks.length > 1 && <button onClick={() => onSelectGroup?.(g)} className={btn}>放一起比</button>}
                <button onClick={() => { setAddingToGroup(addingToGroup === g.id ? null : g.id); setSearch(""); }} className={btn}>加股票</button>
                <button onClick={() => setEditing({ ...g })} className={btn}>改名</button>
                <button onClick={() => del(g.id)} className={`${btn} hover:!text-destructive`}>删除</button>
              </span>
            }
          >
            {editing?.id === g.id && (
              <div className="mb-3 flex flex-wrap gap-2 text-sm">
                <input value={editing.name} onChange={(e) => setEditing({ ...editing, name: e.target.value })} aria-label="分组名" className="w-40 rounded-lg border border-border bg-transparent px-3 py-1" />
                <input value={editing.description || ""} onChange={(e) => setEditing({ ...editing, description: e.target.value })} placeholder="备注" className="w-56 rounded-lg border border-border bg-transparent px-3 py-1" />
                <button onClick={saveEdit} className="rounded-lg bg-primary px-3 py-1 text-primary-foreground">保存</button>
                <button onClick={() => setEditing(null)} className={btn}>取消</button>
              </div>
            )}
            {addingToGroup === g.id && (
              <div className="mb-3 max-w-md">
                <input autoFocus value={search} onChange={(e) => setSearch(e.target.value)} placeholder="输代码或名称" className="w-full rounded-lg border border-border bg-transparent px-3 py-1.5 text-sm" />
                {search.trim() && (
                  <ul className="mt-1 max-h-48 overflow-y-auto">
                    {allStocks.filter((s) => !g.stocks.some((x) => x.id === s.id) && (s.code.includes(search.trim()) || s.name.includes(search.trim()))).slice(0, 20).map((s) => (
                      <li key={s.id}><button onClick={() => addStock(g.id, s.id, s.name)} className="flex w-full justify-between rounded-lg px-3 py-1 text-[13px] hover:bg-[var(--glass-sel)]"><span>{s.name} <span className="num text-xs text-muted-foreground">{s.code}</span></span><span className="text-primary">加入</span></button></li>
                    ))}
                  </ul>
                )}
              </div>
            )}
            {members.length > 0 && (
              <ul className="grid gap-x-8 sm:grid-cols-2 xl:grid-cols-3">
                {members.map((s) => {
                  const v = scoreOf(s);
                  return (
                    <li key={s.id} className="group flex items-center gap-2 border-b border-[var(--hair)] py-1.5 text-[13px]">
                      <span className="min-w-0 flex-1 truncate"><Link href={`/stocks/${s.code}`} className="hover:text-primary hover:underline">{s.name}</Link> <span className="num text-xs text-muted-foreground">{s.code}</span></span>
                      <span className="h-1.5 w-12 overflow-hidden rounded-full bg-[var(--hair)]"><i className="block h-full rounded-full bg-primary" style={{ width: `${v ?? 0}%` }} /></span>
                      <span className="num w-9 text-right">{v != null ? v.toFixed(1) : "—"}</span>
                      <button onClick={() => removeStock(g.id, s.id)} aria-label={`把 ${s.name} 移出分组`} className="rounded-lg p-1 text-muted-foreground hover:bg-[var(--hair)] hover:text-destructive"><X className="h-3.5 w-3.5" /></button>
                    </li>
                  );
                })}
              </ul>
            )}
          </Panel>
        );
      })}
    </div>
  );
}
