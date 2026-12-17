/** 个股页加载时的占位,形状和真页面一致:页头、四个数、走势图 */
export function StockDetailSkeleton() {
  const b = "rounded bg-foreground/[0.07]";
  return (
    <div className="animate-pulse" aria-label="加载中">
      <div className="flex items-end justify-between"><div><div className={`h-8 w-48 ${b}`} /><div className={`mt-2 h-4 w-32 ${b}`} /></div><div className={`h-9 w-28 ${b}`} /></div>
      <div className="my-8 grid grid-cols-2 gap-6 md:grid-cols-4">{[0, 1, 2, 3].map((i) => <div key={i}><div className={`h-3 w-16 ${b}`} /><div className={`mt-2 h-7 w-24 ${b}`} /></div>)}</div>
      <div className={`h-[420px] rounded-panel ${b}`} />
    </div>
  );
}
