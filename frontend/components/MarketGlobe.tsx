"use client";

// 可转动的点阵地球(界面 v3 · 全球与跨资产)。
// 陆地点阵:public/geo/land-dots.json(Natural Earth 1:110m,公共领域,预先算好,不连外网)。
// 市场涨跌:/api/global/overview 里的指数;开收盘状态按各地时钟估算,不含节假日。
import { useEffect, useMemo, useRef, useState } from "react";

export type GlobalItem = { ticker: string; name: string; last: number | null; chg_1d: number | null; chg_1w: number | null; chg_1m: number | null; chg_ytd: number | null };

type Mk = { id: string; region: string; ticker: string; lon: number; lat: number; tz: string; open: [number, number]; close: [number, number]; lunch?: [number, number, number, number]; left?: boolean };

const MK: Mk[] = [
  { id: "us", region: "美国", ticker: "^GSPC", lon: -74, lat: 40.7, tz: "America/New_York", open: [9, 30], close: [16, 0] },
  { id: "uk", region: "英国", ticker: "^FTSE", lon: -0.1, lat: 51.5, tz: "Europe/London", open: [8, 0], close: [16, 30], left: true },
  { id: "de", region: "德国", ticker: "^GDAXI", lon: 8.7, lat: 50.1, tz: "Europe/Berlin", open: [9, 0], close: [17, 30] },
  { id: "fr", region: "法国", ticker: "^FCHI", lon: 2.35, lat: 46.5, tz: "Europe/Paris", open: [9, 0], close: [17, 30], left: true },
  { id: "in", region: "印度", ticker: "^BSESN", lon: 72.9, lat: 19.1, tz: "Asia/Kolkata", open: [9, 15], close: [15, 30] },
  { id: "cn", region: "中国 A 股", ticker: "000001.SS", lon: 121.5, lat: 31.2, tz: "Asia/Shanghai", open: [9, 30], close: [15, 0], lunch: [11, 30, 13, 0] },
  { id: "hk", region: "中国香港", ticker: "^HSI", lon: 114.2, lat: 22.3, tz: "Asia/Hong_Kong", open: [9, 30], close: [16, 0], lunch: [12, 0, 13, 0], left: true },
  { id: "kr", region: "韩国", ticker: "^KS11", lon: 127, lat: 37.5, tz: "Asia/Seoul", open: [9, 0], close: [15, 30] },
  { id: "jp", region: "日本", ticker: "^N225", lon: 139.7, lat: 35.7, tz: "Asia/Tokyo", open: [9, 0], close: [15, 30], lunch: [11, 30, 12, 30] },
];

function status(m: Mk, now = new Date()): { label: string; open: boolean; local: string } {
  const parts = new Intl.DateTimeFormat("en-US", { timeZone: m.tz, hour: "2-digit", minute: "2-digit", weekday: "short", hour12: false }).formatToParts(now);
  const g = (t: string) => parts.find((p) => p.type === t)?.value ?? "";
  const h = +g("hour") % 24, mi = +g("minute"), wd = g("weekday");
  const t = h * 60 + mi, o = m.open[0] * 60 + m.open[1], c = m.close[0] * 60 + m.close[1];
  const local = `${String(h).padStart(2, "0")}:${String(mi).padStart(2, "0")}`;
  if (wd === "Sat" || wd === "Sun") return { label: "周末休市", open: false, local };
  if (m.lunch) {
    const a = m.lunch[0] * 60 + m.lunch[1], b = m.lunch[2] * 60 + m.lunch[3];
    if (t >= a && t < b) return { label: "午休", open: false, local };
  }
  if (t >= o && t < c) return { label: "交易中", open: true, local };
  return { label: t < o ? "未开盘" : "已收盘", open: false, local };
}

const rad = Math.PI / 180;
const pct = (v: number | null | undefined) => (v == null ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`);
const tone = (v: number | null | undefined) => (v == null ? "text-muted-foreground" : v >= 0 ? "text-up" : "text-down");

export function MarketGlobe({ items, asOf }: { items: GlobalItem[]; asOf?: string | null }) {
  const cvs = useRef<HTMLCanvasElement>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const [sel, setSel] = useState("cn");
  const [, tick] = useState(0);
  const view = useRef({ lon: 95, lat: 20, vLon: 0, drag: false, lastX: 0, lastY: 0, moved: 0, target: null as null | { lon: number; lat: number }, idleAt: 0 });
  const dots = useRef<Int16Array | null>(null);
  const byTicker = useMemo(() => Object.fromEntries(items.map((i) => [i.ticker, i])), [items]);
  const selRef = useRef(sel);
  selRef.current = sel;
  const dataRef = useRef(byTicker);
  dataRef.current = byTicker;

  // 每分钟刷新一次开收盘状态
  useEffect(() => { const t = setInterval(() => tick((x) => x + 1), 60_000); return () => clearInterval(t); }, []);

  useEffect(() => {
    let alive = true;
    fetch("/geo/land-dots.json").then((r) => r.json()).then((d) => { if (alive) dots.current = Int16Array.from(d.dots); }).catch(() => {});
    return () => { alive = false; };
  }, []);

  useEffect(() => {
    const c = cvs.current!, ctx = c.getContext("2d")!;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let raf = 0, W = 0, H = 0, dpr = 1;
    const resize = () => {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      W = c.clientWidth; H = c.clientHeight;
      c.width = W * dpr; c.height = H * dpr;
    };
    resize();
    const ro = new ResizeObserver(resize);
    ro.observe(c);

    const css = () => {
      const s = getComputedStyle(document.documentElement);
      return { fg: s.getPropertyValue("--foreground").trim() || "#222", mute: s.getPropertyValue("--muted-foreground").trim() || "#888", up: s.getPropertyValue("--up").trim() || "#e5484d", down: s.getPropertyValue("--down").trim() || "#30a46c", pri: s.getPropertyValue("--primary").trim() || "#3b82f6" };
    };
    let col = css();
    const mo = new MutationObserver(() => { col = css(); });
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });

    const v = view.current;
    const project = (lon: number, lat: number, R: number, cx: number, cy: number) => {
      const l = (lon - v.lon) * rad, p = lat * rad, p0 = v.lat * rad;
      const cosc = Math.sin(p0) * Math.sin(p) + Math.cos(p0) * Math.cos(p) * Math.cos(l);
      return { x: cx + R * Math.cos(p) * Math.sin(l), y: cy - R * (Math.cos(p0) * Math.sin(p) - Math.sin(p0) * Math.cos(p) * Math.cos(l)), z: cosc };
    };

    const frame = () => {
      // 运动:拖动 > 飞向目标 > 惯性 > 空闲自转
      if (!v.drag) {
        if (v.target) {
          let d = ((v.target.lon - v.lon + 540) % 360) - 180;
          v.lon += d * 0.12; v.lat += (v.target.lat - v.lat) * 0.12;
          if (Math.abs(d) < 0.2 && Math.abs(v.target.lat - v.lat) < 0.2) v.target = null;
          d = 0;
        } else if (Math.abs(v.vLon) > 0.01) {
          v.lon += reduce ? 0 : v.vLon; v.vLon *= 0.94;
        }
      }
      const R = Math.min(W, H) * 0.44, cx = W / 2, cy = H / 2;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);

      // 球体底色 + 边缘
      const g = ctx.createRadialGradient(cx - R * 0.3, cy - R * 0.35, R * 0.1, cx, cy, R);
      g.addColorStop(0, "rgba(255,255,255,0.22)"); g.addColorStop(1, "rgba(120,140,180,0.10)");
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(cx, cy, R, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = col.mute; ctx.globalAlpha = 0.25; ctx.lineWidth = 1; ctx.stroke();

      // 经纬线(稀)
      ctx.globalAlpha = 0.08; ctx.beginPath();
      for (let lo = -180; lo < 180; lo += 30) {
        let pen = false;
        for (let la = -80; la <= 80; la += 4) { const q = project(lo, la, R, cx, cy); if (q.z > 0) { if (pen) ctx.lineTo(q.x, q.y); else ctx.moveTo(q.x, q.y); pen = true; } else pen = false; }
      }
      for (let la = -60; la <= 60; la += 30) {
        let pen = false;
        for (let lo = -180; lo <= 180; lo += 4) { const q = project(lo, la, R, cx, cy); if (q.z > 0) { if (pen) ctx.lineTo(q.x, q.y); else ctx.moveTo(q.x, q.y); pen = true; } else pen = false; }
      }
      ctx.stroke();

      // 陆地点
      const d = dots.current;
      if (d) {
        ctx.fillStyle = col.fg;
        const s = Math.max(1.1, R / 210);
        for (let i = 0; i < d.length; i += 2) {
          const q = project(d[i] / 10, d[i + 1] / 10, R, cx, cy);
          if (q.z <= 0.02) continue;
          ctx.globalAlpha = 0.16 + 0.5 * q.z;
          ctx.fillRect(q.x - s / 2, q.y - s / 2, s, s);
        }
      }

      // 市场点:先画点,再按"选中的先、越靠前越先"摆标签,撞上已放的就换位置
      const now = new Date();
      ctx.font = "600 12px ui-sans-serif, system-ui, sans-serif";
      const vis = MK.map((m) => ({ m, q: project(m.lon, m.lat, R, cx, cy) })).filter((o) => o.q.z > 0.05)
        .sort((a, b) => (selRef.current === b.m.id ? 1 : 0) - (selRef.current === a.m.id ? 1 : 0) || b.q.z - a.q.z);
      const boxes: [number, number, number, number][] = [];
      vis.forEach(({ q }) => boxes.push([q.x - 6, q.y - 6, q.x + 6, q.y + 6]));  // 标签也要躲开别的市场点
      for (const { m, q } of vis) {
        const it = dataRef.current[m.ticker], chg = it?.chg_1d;
        const c2 = chg == null ? col.mute : chg >= 0 ? col.up : col.down;
        const on = selRef.current === m.id, st = status(m, now);
        ctx.globalAlpha = Math.min(1, 0.3 + q.z);
        if (st.open) { ctx.fillStyle = c2; ctx.globalAlpha *= 0.25; ctx.beginPath(); ctx.arc(q.x, q.y, on ? 13 : 10, 0, Math.PI * 2); ctx.fill(); ctx.globalAlpha = Math.min(1, 0.3 + q.z); }
        ctx.fillStyle = c2; ctx.beginPath(); ctx.arc(q.x, q.y, on ? 6 : 4.5, 0, Math.PI * 2); ctx.fill();
        if (on) { ctx.strokeStyle = col.pri; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(q.x, q.y, 9, 0, Math.PI * 2); ctx.stroke(); }
        const txt = `${m.region} ${pct(chg)}`;
        const tw = ctx.measureText(txt).width, th = 14;
        const cands: [number, number][] = m.left
          ? [[q.x - 10 - tw, q.y + 4], [q.x + 10, q.y + 4], [q.x - tw / 2, q.y - 10], [q.x - tw / 2, q.y + 20]]
          : [[q.x + 10, q.y + 4], [q.x - 10 - tw, q.y + 4], [q.x - tw / 2, q.y - 10], [q.x - tw / 2, q.y + 20]];
        for (const cd of cands) cd[0] = Math.max(2, Math.min(W - tw - 2, cd[0]));  // 别出画布
        const hit = (x: number, y: number) => boxes.some(([a, b, c, d]) => x < c && x + tw > a && y - th + 3 < d && y + 3 > b);
        const spot = cands.find(([x, y]) => !hit(x, y));
        if (spot || on) {
          const [tx, ty] = spot ?? cands[0];
          boxes.push([tx - 2, ty - th + 1, tx + tw + 2, ty + 5]);
          ctx.fillStyle = col.fg; ctx.fillText(txt, tx, ty);
        }
      }
      ctx.globalAlpha = 1;
      raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);

    // 拖动 / 点选
    const pick = (ex: number, ey: number) => {
      const r = c.getBoundingClientRect(), x = ex - r.left, y = ey - r.top;
      const R = Math.min(W, H) * 0.44;
      let best: Mk | null = null, bd = 18;
      for (const m of MK) {
        const q = project(m.lon, m.lat, R, W / 2, H / 2);
        if (q.z <= 0.05) continue;
        const dd = Math.hypot(q.x - x, q.y - y);
        if (dd < bd) { bd = dd; best = m; }
      }
      return best;
    };
    const down = (e: PointerEvent) => { v.drag = true; v.lastX = e.clientX; v.lastY = e.clientY; v.moved = 0; v.target = null; v.vLon = 0; c.setPointerCapture(e.pointerId); };
    const move = (e: PointerEvent) => {
      if (!v.drag) { c.style.cursor = pick(e.clientX, e.clientY) ? "pointer" : "grab"; return; }
      const dx = e.clientX - v.lastX, dy = e.clientY - v.lastY;
      v.lastX = e.clientX; v.lastY = e.clientY; v.moved += Math.abs(dx) + Math.abs(dy);
      const k = 180 / (Math.min(W, H) * 0.44 * Math.PI);
      v.lon -= dx * k; v.vLon = -dx * k;
      v.lat = Math.max(-60, Math.min(70, v.lat + dy * k));
    };
    const up = (e: PointerEvent) => {
      v.drag = false; v.idleAt = performance.now();
      if (v.moved < 5) { const m = pick(e.clientX, e.clientY); if (m) select(m.id); }
    };
    c.addEventListener("pointerdown", down);
    c.addEventListener("pointermove", move);
    c.addEventListener("pointerup", up);
    return () => {
      cancelAnimationFrame(raf); ro.disconnect(); mo.disconnect();
      c.removeEventListener("pointerdown", down); c.removeEventListener("pointermove", move); c.removeEventListener("pointerup", up);
    };
    // 只挂一次;数据和选中状态从 ref 读
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const select = (id: string) => {
    const m = MK.find((x) => x.id === id)!;
    setSel(id);
    view.current.target = { lon: m.lon, lat: Math.max(-40, Math.min(50, m.lat)) };
    view.current.vLon = 0; view.current.idleAt = performance.now() + 6000;
  };

  // 进来先转到 A 股
  useEffect(() => { select("cn"); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);

  const m = MK.find((x) => x.id === sel)!;
  const it = byTicker[m.ticker];
  const st = status(m);
  const openCount = MK.filter((x) => status(x).open).length;

  return (
    <div ref={wrap} className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1fr)_300px]">
      <div className="relative">
        <canvas
          ref={cvs}
          className="h-[380px] w-full touch-none select-none sm:h-[440px]"
          style={{ cursor: "grab" }}
          role="img"
          aria-label="可拖动的地球,标出主要股市当天涨跌"
        />
        <div className="pointer-events-none absolute bottom-1 left-1 text-[11px] text-muted-foreground">
          拖动旋转 · 点市场看详情 · 外圈光晕 / 蓝点 = 正在交易({openCount} 个)
        </div>
      </div>

      <div className="flex flex-col gap-3">
        <div className="afr-glass rounded-2xl p-4">
          <div className="flex items-baseline justify-between">
            <div className="text-base font-semibold">{m.region}</div>
            <span className={`rounded-full px-2 py-0.5 text-[11px] ${st.open ? "bg-primary/15 text-primary" : "bg-muted text-muted-foreground"}`}>
              {st.label} · 当地 {st.local}
            </span>
          </div>
          <div className="mt-1 text-xs text-muted-foreground">{it?.name ?? m.ticker}</div>
          <div className="mt-1 font-mono text-2xl font-semibold tabular-nums">
            {it?.last != null ? it.last.toLocaleString("zh-CN", { maximumFractionDigits: 2 }) : "—"}
          </div>
          <div className="mt-3 grid grid-cols-4 gap-2 text-center">
            {([["1 日", it?.chg_1d], ["1 周", it?.chg_1w], ["1 月", it?.chg_1m], ["今年", it?.chg_ytd]] as const).map(([k, val]) => (
              <div key={k}>
                <div className="text-[11px] text-muted-foreground">{k}</div>
                <div className={`font-mono text-xs font-semibold tabular-nums ${tone(val)}`}>{pct(val)}</div>
              </div>
            ))}
          </div>
        </div>

        <div className="afr-glass flex-1 rounded-2xl p-2">
          {MK.map((x) => {
            const d = byTicker[x.ticker], s = status(x);
            return (
              <button
                key={x.id}
                onClick={() => select(x.id)}
                className={`flex w-full items-center gap-2 rounded-xl px-2.5 py-1.5 text-left text-sm transition-colors hover:bg-[var(--glass-strong)] ${x.id === sel ? "bg-[var(--glass-strong)] font-medium" : ""}`}
              >
                <i className={`inline-block h-1.5 w-1.5 shrink-0 rounded-full ${s.open ? "bg-primary" : "bg-muted-foreground/40"}`} aria-hidden="true" />
                <span className="flex-1 truncate">{x.region}</span>
                <span className={`font-mono text-xs tabular-nums ${tone(d?.chg_1d)}`}>{pct(d?.chg_1d)}</span>
              </button>
            );
          })}
          <div className="px-2.5 pt-1 text-[10px] text-muted-foreground">
            涨跌截至 {asOf ?? "—"} · 开收盘按当地时钟估算,不含节假日
          </div>
        </div>
      </div>
    </div>
  );
}
