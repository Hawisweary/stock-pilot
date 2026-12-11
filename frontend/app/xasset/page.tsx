"use client";
// 界面 v3 起这一页并入 /global,旧链接自动跳过去
import { useEffect } from "react";
import { useRouter } from "next/navigation";

export default function Moved() {
  const router = useRouter();
  useEffect(() => { router.replace("/global#xasset"); }, [router]);
  return <div className="p-8 text-sm text-muted-foreground">这一页已并入新位置,正在跳转…</div>;
}
