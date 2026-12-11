"use client";
import { useEffect, useState } from "react";

/** 页内分页记在网址 #后面,刷新、分享链接都能回到同一个分页 */
export function useHashTab<T extends string>(ids: readonly T[], fallback: T): [T, (t: T) => void] {
  const [tab, setTabState] = useState<T>(fallback);
  useEffect(() => {
    const read = () => {
      let h = window.location.hash.slice(1) as T;
      try { h = decodeURIComponent(h) as T; } catch { /* 坏的编码就当没有 */ }
      if (ids.includes(h)) setTabState(h);
    };
    read();
    window.addEventListener("hashchange", read);
    return () => window.removeEventListener("hashchange", read);
    // ids 是页面常量
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const setTab = (t: T) => {
    setTabState(t);
    history.replaceState(null, "", `#${t}`);
  };
  return [tab, setTab];
}
