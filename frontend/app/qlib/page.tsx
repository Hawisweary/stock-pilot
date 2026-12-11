"use client";
// 研究 › 模型与策略:和因子页共用一个组件,只显示 ML / Qlib 内容
import { FactorsLab } from "@/components/FactorsLab";

export default function ModelsPage() {
  return <FactorsLab mode="ml" />;
}
