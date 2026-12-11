"use client";
// 界面 v3 起并入 数据健康(/data)的“质量看板”分页
import { useEffect } from "react";
import { useRouter } from "next/navigation";

export default function Moved() {
  const router = useRouter();
  useEffect(() => { router.replace("/data#quality"); }, [router]);
  return <div className="p-8 text-sm text-muted-foreground">这一页已并入「数据健康 · 质量看板」,正在跳转…</div>;
}
