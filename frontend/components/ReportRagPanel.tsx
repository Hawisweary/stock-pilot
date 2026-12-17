"use client";

import { useEffect, useState } from "react";
import { Panel } from "@/components/PageShell";
import { Button } from "@/components/ui/button";
import { api, RagDocument } from "@/lib/api";
import { useToast } from "@/lib/useToast";

export function ReportRagPanel({ stockId }: { stockId: number }) {
  const toast = useToast();
  const [docs, setDocs] = useState<RagDocument[]>([]);
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState("");
  const [loading, setLoading] = useState(false);

  const loadDocs = () => {
    api
      .listRagDocuments(stockId)
      .then((r) => setDocs(r.documents || []))
      .catch(() => setDocs([]));
  };

  useEffect(() => {
    if (stockId) loadDocs();
  }, [stockId]);

  const onUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setLoading(true);
    try {
      const res = await api.uploadRagPdf(stockId, file);
      toast.success(`已入库 ${res.chunks} 个文本块`);
      loadDocs();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "上传失败");
    } finally {
      setLoading(false);
      e.target.value = "";
    }
  };

  const onAsk = async () => {
    if (!question.trim()) return;
    setLoading(true);
    try {
      const res = await api.askRag(stockId, question.trim());
      setAnswer(res.answer);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "问答失败");
    } finally {
      setLoading(false);
    }
  };

  return (
    <Panel title="问财报" sub={docs.length ? `已有 ${docs.length} 份 PDF，问题只从这些文件里找答案` : "先传一份财报 PDF，再提问"}
      actions={
        <label className="ml-auto cursor-pointer rounded-lg border border-border px-3 py-1.5 text-[13px] hover:bg-[var(--glass-sel)]">
          上传 PDF<input type="file" accept=".pdf" className="sr-only" onChange={onUpload} disabled={loading} />
        </label>
      }>
      {docs.length > 0 && <ul className="mb-3 max-h-24 overflow-y-auto text-[13px] text-muted-foreground">{docs.map((d) => <li key={d.id}>{d.title}</li>)}</ul>}
      <textarea
        aria-label="问题"
        className="min-h-[84px] w-full rounded-lg border border-border bg-[var(--glass)] p-3 text-sm"
        placeholder="例如：主营业务有什么优势？以后打算投多少钱扩产？"
        value={question}
        onChange={(e) => setQuestion(e.target.value)}
      />
      <Button size="sm" className="mt-2" onClick={onAsk} disabled={loading || !question.trim()}>{loading ? "分析中…" : "提问"}</Button>
      {answer && <div className="mt-4 whitespace-pre-wrap border-l-2 border-primary pl-4 text-sm leading-relaxed">{answer}</div>}
    </Panel>
  );
}
