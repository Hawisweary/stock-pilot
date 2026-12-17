'use client';
import { useEffect, useMemo, useState } from 'react';
import { useParams } from 'next/navigation';
import { StockDetailSkeleton } from '@/components/StockDetailSkeleton';
import { ScoreTrendChart } from '@/components/ScoreTrendChart';
import { KpiStrip, Panel, SegTabs } from '@/components/PageShell';
import { signed, tone } from '@/components/backtest/fmt';
import { useHashTab } from '@/lib/useHashTab';
import { KLineChart } from '@/components/KLineChart';
import { IntradayChart, type IntradayBar } from '@/components/IntradayChart';
import { ErrorBoundary } from '@/components/ErrorBoundary';
import { StockAiCommentarySection } from '@/components/StockAiCommentarySection';
import { MarketFundamentalsCard } from '@/components/MarketFundamentalsCard';
import { StockMarketSignalsPanel } from '@/components/StockMarketSignalsPanel';
import { PeerDeepPanel } from '@/components/PeerDeepPanel';
import { V5ScorePanel } from '@/components/V5ScorePanel';
import { ReportRagPanel } from '@/components/ReportRagPanel';
import { ConceptBoardsCard } from '@/components/ConceptBoardsCard';
import { CompanyInfoCard } from '@/components/CompanyInfoCard';
import { EarningsAlertsCard } from '@/components/EarningsAlertsCard';
import { MoneyFlowDetailCard } from '@/components/MoneyFlowDetailCard';
import { LhbPeriodStatsCard } from '@/components/LhbPeriodStatsCard';
import { AlphaFactorsCard } from '@/components/AlphaFactorsCard';
import { ConsensusEpsCard } from '@/components/ConsensusEpsCard';
import { Download } from 'lucide-react';
import { api } from '@/lib/api';
import { BarChart, Bar, LineChart, Line, ReferenceLine, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer } from 'recharts';

const KLINE_DAYS = 250;
const QUARTER: Record<string, string> = { '03': '一季度', '06': '二季度', '09': '三季度', '12': '四季度' };
type Tab = 'report' | 'peers' | 'flow' | 'news' | 'profile' | 'ai';
const TABS: { id: Tab; label: string }[] = [
  { id: 'report', label: '财报' }, { id: 'peers', label: '同行和评分' }, { id: 'flow', label: '资金和信号' },
  { id: 'news', label: '新闻公告' }, { id: 'profile', label: '公司和指标' }, { id: 'ai', label: 'AI 和研报' },
];

const LIMIT_STATUS_LABELS: Record<number, string> = {
  0: '平盘', 1: '上涨', 2: '涨停', 3: '一字涨停',
  4: '下跌', 5: '跌停', 6: '一字跌停',
};

export default function StockDetailPage() {
  const params = useParams<{ code: string }>();
  const code = params.code;
  const [stockId, setStockId] = useState<number>(0);
  const [tab, setTab] = useHashTab<Tab>(TABS.map((t) => t.id), 'report');
  const [stock, setStock] = useState<any>(null);
  const [state, setState] = useState<string>('loading');
  const [klinePeriod, setKlinePeriod] = useState<string>('intraday');
  const [klineData, setKlineData] = useState<any[]>([]);
  const [intradayBars, setIntradayBars] = useState<IntradayBar[]>([]);
  const [intradayPrevClose, setIntradayPrevClose] = useState<number | null>(null);
  const [intradayTradeDate, setIntradayTradeDate] = useState<string | null>(null);

  useEffect(() => {
    if (!code) return;
    // 6位纯数字是股票代码（如 000001/920020），不能当内部 id 用
    const isNum = /^\d+$/.test(code) && code.length !== 6;
    if (isNum) {
      const id = parseInt(code); setStockId(id);
      fetch(`/api/stocks/${id}`).then(r => {
        if (!r.ok) throw new Error(String(r.status));
        return r.json();
      }).then(d => {
        if (d?.code) { setStock(d); fetchKline(id); fetchIntraday(id); }
        else setState('error');
      }).catch(() => setState('error'));
    } else {
      fetch(`/api/stocks/by-code/${code}`)
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
        .then((s) => {
          setStockId(s.id);
          fetchIntraday(s.id);
          return fetch(`/api/stocks/${s.id}`).then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status))))).then((d) => { setStock(d); fetchKline(s.id); });
        })
        .catch(() => setState('error'));
    }
  }, [code]);

  const fetchIntraday = (id: number) => {
    fetch(`/api/realtime/intraday/${id}`)
      .then((r) => r.json())
      .then((d) => {
        setIntradayBars(d.bars || []);
        setIntradayPrevClose(d.prev_close ?? null);
        setIntradayTradeDate(d.trade_date ?? null);
      })
      .catch(() => {
        setIntradayBars([]);
        setIntradayPrevClose(null);
        setIntradayTradeDate(null);
      });
  };

  const mapKlineRows = (rows: any[]) =>
    (rows || [])
      .map((b: any) => ({
        date: b.date || b.time || '',
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
        volume: b.volume,
      }))
      .sort((a: any, b: any) => String(a.date).localeCompare(String(b.date)));

  const fetchKline = (id: number) => {
    fetch(`/api/stocks/${id}/kline?period=daily&days=${KLINE_DAYS}`)
      .then(r => r.json())
      .then((klineRes) => {
        const arr = mapKlineRows(klineRes?.kline || klineRes?.data || (Array.isArray(klineRes) ? klineRes : []));
        setStock((prev: any) => ({ ...prev, kline: arr }));
        setState('loaded');
      })
      .catch(() => setState('error'));
  };

  // 周期切换时重新加载（分时 / 5分 / 日周月）
  useEffect(() => {
    if (!stockId || state !== 'loaded') return;
    if (klinePeriod === 'intraday') {
      fetchIntraday(stockId);
      return;
    }
    // 避免 5分→日K 切换时用旧分钟数据渲染日K（会被压成同一天导致重复 time）
    setKlineData([]);
    if (klinePeriod === '5min') {
      fetch(`/api/realtime/kline/${stockId}?period=5min`)
        .then((r) => r.json())
        .then((d) => {
          setKlineData(mapKlineRows(d.kline || []));
        })
        .catch(() => {
          setKlineData([]);
        });
      return;
    }
    fetch(`/api/stocks/${stockId}/kline?period=${klinePeriod}&days=${KLINE_DAYS}`)
      .then(r => r.json())
      .then((klineRes) => {
        setKlineData(mapKlineRows(klineRes?.kline || klineRes?.data || (Array.isArray(klineRes) ? klineRes : [])));
      })
      .catch(() => {});
  }, [klinePeriod, stockId, state]);

  /* normalize nested API response to flat stock object */
  const stockData = useMemo(() => {
    if (!stock) return null;
    const ind = stock.latest_indicators || {};
    return {
      ...stock,
      pe_ttm: stock.pe_ttm ?? ind.pe_ttm,
      pe: ind.pe,
      ps_ttm: ind.ps_ttm,
      pb: stock.pb ?? ind.pb,
      roe_ttm: stock.roe_ttm ?? (ind.roe ? ind.roe / 100 : undefined),
      total_mv: stock.total_mv ?? (ind.market_cap ? ind.market_cap * 1e8 : undefined),
      dividend_yield: stock.dividend_yield ?? (ind.dividend_yield ? ind.dividend_yield / 100 : undefined),
      dividend_yield_ttm: ind.dividend_yield_ttm,
      turnover_rate_f: ind.turnover_rate_f,
      free_share: ind.free_share,
      limit_status: ind.limit_status,
      eps: ind.eps,
      rd_exp: ind.rd_exp,
      money_cap: ind.money_cap,
      inventories: ind.inventories,
      goodwill: ind.goodwill,
      fix_assets: ind.fix_assets,
      revenue_yoy: stock.revenue_yoy ?? ind.revenue_yoy,
      revenue_yoy_reliable: stock.revenue_yoy_reliable ?? ind.revenue_yoy_reliable,
      revenue_yoy_note: stock.revenue_yoy_note ?? ind.revenue_yoy_note,
      profit_yoy: stock.profit_yoy ?? ind.profit_yoy ?? ind.net_profit_yoy,
      profit_yoy_raw: stock.profit_yoy_raw ?? ind.profit_yoy_raw,
      profit_yoy_reliable: stock.profit_yoy_reliable ?? ind.profit_yoy_reliable,
      profit_yoy_note: stock.profit_yoy_note ?? ind.profit_yoy_note,
      profit_yoy_change: stock.profit_yoy_change ?? ind.profit_yoy_change,
      profit_yoy_period: stock.profit_yoy_period ?? ind.profit_yoy_period,
      growth_granularity: stock.growth_granularity ?? ind.growth_granularity,
      close: stock.close ?? (stock.kline?.length ? stock.kline[stock.kline.length-1].close : undefined),
      volume: stock.volume,
      amount: stock.amount,
      turnover_rate: stock.turnover_rate,
      volume_ratio: ind.volume_ratio,
      total_share: ind.total_share,
      float_share: ind.float_share,
    };
  }, [stock]);

  const chartKlineData = useMemo(() => {
    if (klinePeriod === '5min') return klineData;
    if (klineData.length > 0) return klineData;
    return stockData?.kline || [];
  }, [klinePeriod, klineData, stockData?.kline]);

  if (state === 'loading') return <div className="p-8"><StockDetailSkeleton /></div>;
  if (state === 'error' || !stockData) return <div className="p-8 text-center text-muted-foreground">股票未找到: {code}</div>;

  // 分时比库里的日线新就用分时的最新价,和下面的图一致;并写明是哪天的价
  const ymd = (d?: string | null) => (d ?? "").replace(/-/g, "").slice(0, 8);
  const lastBar = intradayBars[intradayBars.length - 1];
  const dailyDate = stockData.kline?.length ? stockData.kline[stockData.kline.length - 1].date : "";
  const useIntraday = lastBar?.price != null && ymd(intradayTradeDate) >= ymd(dailyDate);
  const price = useIntraday ? lastBar.price : stockData.close ?? stockData.price;
  const prevClose = useIntraday ? intradayPrevClose : stockData.kline?.[stockData.kline.length - 2]?.close;
  const chg = price != null && prevClose ? (Number(price) / prevClose - 1) * 100 : null;
  const d8 = ymd(useIntraday ? intradayTradeDate : dailyDate);
  const priceAsof = d8 ? `${Number(d8.slice(4, 6))} 月 ${Number(d8.slice(6, 8))} 日${useIntraday && lastBar.time ? ` ${String(lastBar.time).slice(0, 2)}:${String(lastBar.time).slice(-2)}` : "收盘"}` : "";
  const priceStr = price != null ? `¥${Number(price).toFixed(2)}` : "--";

  const inds = [stockData.industry_sw, stockData.industry_sw2, stockData.industry_sw3].filter((x: string, i: number, arr: string[]) => x && arr.indexOf(x) === i);
  const yi = (v?: number | null) => (v != null ? <>{Math.round(v / 1e8).toLocaleString()}<span className="ml-1 font-sans text-sm font-normal">亿</span></> : '—');
  const q = stockData.profit_yoy_period ? `${stockData.profit_yoy_period.slice(0, 4)} 年${QUARTER[stockData.profit_yoy_period.slice(5, 7)] ?? ''}` : '最近一季';

  return (
    <div>
      <header className="mb-4 flex flex-wrap items-end gap-x-6 gap-y-2">
        <div className="min-w-0 flex-1">
          <h1 className="text-[25px] font-semibold leading-snug tracking-[-0.01em]">
            {stockData.name} <span className="num text-base font-normal text-muted-foreground">{stockData.code}</span>
          </h1>
          <div className="mt-0.5 flex flex-wrap items-baseline gap-x-3">
            <span className="num text-[28px] font-semibold leading-tight">{priceStr}</span>
            <span className={`num text-lg ${tone(chg)}`}>{signed(chg, 2)}</span>
            <span className="text-sm text-muted-foreground">{[priceAsof, inds.join(' › ')].filter(Boolean).join(' · ')}</span>
          </div>
        </div>
        {stockId > 0 && (
          <a href={api.reportExportUrl(stockId)} target="_blank" rel="noopener noreferrer" className="afr-glass inline-flex shrink-0 items-center gap-1.5 rounded-lg px-4 py-2 text-[13px] hover:bg-[var(--glass-strong)]">
            <Download className="h-3.5 w-3.5" />导出报告
          </a>
        )}
      </header>

      <KpiStrip items={[
        { label: '市盈率 TTM', value: stockData.pe_ttm != null ? (stockData.pe_ttm < 0 ? '亏损' : stockData.pe_ttm.toFixed(1)) : '—', sub: stockData.pb != null ? `市净率 ${stockData.pb.toFixed(2)}` : undefined },
        { label: '总市值', value: yi(stockData.total_mv), sub: stockData.dividend_yield_ttm != null ? `近一年股息率 ${Number(stockData.dividend_yield_ttm).toFixed(2)}%` : undefined },
        { label: `${q}净利润同比`, value: <span className={tone(stockData.profit_yoy)}>{stockData.profit_yoy_reliable ? signed(stockData.profit_yoy) : '—'}</span>, sub: stockData.profit_yoy_reliable ? '单季，和去年同季比' : stockData.profit_yoy_note ?? '没有可比数据' },
        { label: `${q}营收同比`, value: <span className={tone(stockData.revenue_yoy)}>{stockData.revenue_yoy_reliable ? signed(stockData.revenue_yoy) : '—'}</span>, sub: stockData.revenue_yoy_reliable ? '单季，和去年同季比' : stockData.revenue_yoy_note ?? '没有可比数据' },
      ]} />

      <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-4 lg:grid-cols-[minmax(0,1.9fr)_minmax(0,1fr)]">
        <Panel
          title={klinePeriod === 'intraday' ? '今天走势' : '价格走势'}
          actions={
            <div className="ml-auto flex gap-0.5">
              {([['intraday', '分时'], ['5min', '5 分'], ['daily', '日'], ['weekly', '周'], ['monthly', '月']] as const).map(([p, label]) => (
                <button key={p} onClick={() => setKlinePeriod(p)} aria-pressed={klinePeriod === p}
                  className={`rounded-lg px-2.5 py-1 text-[13px] ${klinePeriod === p ? 'bg-[var(--glass-sel)] font-medium text-primary' : 'text-muted-foreground hover:text-foreground'}`}>
                  {label}
                </button>
              ))}
            </div>
          }
        >
          <ErrorBoundary>
            {klinePeriod === 'intraday' ? (
              <IntradayChart bars={intradayBars} prevClose={intradayPrevClose} tradeDate={intradayTradeDate} height={360} />
            ) : chartKlineData.length > 0 ? (
              <KLineChart height={400} key={klinePeriod} data={chartKlineData} minuteBars={klinePeriod === '5min'} />
            ) : (
              <div className="flex h-[220px] items-center justify-center text-sm text-muted-foreground">没有{klinePeriod === '5min' ? ' 5 分钟' : ''}行情数据</div>
            )}
          </ErrorBoundary>
        </Panel>
        <V5ScorePanel stockId={stockId} />
      </div>

      <SegTabs tabs={TABS} value={tab} onChange={setTab} />
      {tab === 'report' && <>
        <QuarterlySection stockId={stockId} />
        <Two><EarningsAlertsCard stockId={stockId} />{stock?.code && <ConsensusEpsCard code={stock.code} />}</Two>
      </>}
      {tab === 'peers' && <>
        <PeerDeepPanel stockId={stockId} />
        <Panel title="评分变化"><ScoreTrendChart stockId={stockId} /></Panel>
      </>}
      {tab === 'flow' && <Two>
        <MoneyFlowDetailCard stockId={stockId} />
        <LhbPeriodStatsCard stockId={stockId} />
        {stock?.code && <StockMarketSignalsPanel code={stock.code} />}
        <AlphaFactorsCard stockId={stockId} />
      </Two>}
      {tab === 'news' && <Two>
        <NewsSection stockId={stockId} />
        <AnnouncementsSection stockId={stockId} />
      </Two>}
      {tab === 'profile' && <>
        <AllMetrics s={stockData} />
        <Two><CompanyInfoCard stockId={stockId} />{stock?.code && <ConceptBoardsCard code={stock.code} />}<MarketFundamentalsCard stockId={stockId} /></Two>
      </>}
      {tab === 'ai' && <Two>
        <StockAiCommentarySection stockId={stockId} />
        <ReportRagPanel stockId={stockId} />
      </Two>}
    </div>
  );
}

/** 两栏瀑布:卡片高矮不一也不留大空 */
function Two({ children }: { children: React.ReactNode }) {
  return <div className="gap-4 lg:columns-2 [&>*]:mb-4 [&>*]:break-inside-avoid">{children}</div>;
}

// ========== 全部指标(原来全挤在页头) ==========
function AllMetrics({ s }: { s: any }) {
  const yi = (v: any, d = 2) => (v != null ? `${(v / 1e8).toFixed(d)} 亿` : null);
  const shares = (v: any) => (v != null ? `${(v / 1e4).toFixed(2)} 亿股` : null);
  const num = (v: any, d: number, unit = '') => (v != null ? `${Number(v).toFixed(d)}${unit}` : null);
  const groups: [string, [string, string | null][]][] = [
    ['估值', [['市盈率 TTM', num(s.pe_ttm, 1)], ['市盈率（上年）', num(s.pe, 1)], ['市净率', num(s.pb, 2)], ['市销率 TTM', num(s.ps_ttm, 2)], ['股息率', s.dividend_yield != null ? num(s.dividend_yield * 100, 2, '%') : null], ['股息率 TTM', num(s.dividend_yield_ttm, 2, '%')]]],
    ['上一交易日', [['成交额', yi(s.amount)], ['成交量', s.volume != null ? `${(s.volume / 1e4).toFixed(1)} 万股` : null], ['换手率', num(s.turnover_rate, 2, '%')], ['自由流通换手率', num(s.turnover_rate_f, 2, '%')], ['量比', num(s.volume_ratio, 2)], ['涨跌状态', s.limit_status ? LIMIT_STATUS_LABELS[s.limit_status] ?? null : null]]],
    ['股本', [['总股本', shares(s.total_share)], ['流通股本', shares(s.float_share)], ['自由流通股本', shares(s.free_share)], ['每股收益', num(s.eps, 2, ' 元')]]],
    ['最近财报', [['货币资金', yi(s.money_cap)], ['存货', yi(s.inventories)], ['固定资产', yi(s.fix_assets)], ['商誉', yi(s.goodwill)], ['研发费用', yi(s.rd_exp)]]],
  ];
  return (
    <Panel title="全部指标">
      <div className="grid gap-x-10 gap-y-5 sm:grid-cols-2 lg:grid-cols-4">
        {groups.map(([name, rows]) => {
          const have = rows.filter(([, v]) => v != null);
          return have.length > 0 && (
            <div key={name}>
              <h3 className="mb-1 text-[13px] font-medium">{name}</h3>
              <dl>{have.map(([k, v]) => (
                <div key={k} className="flex justify-between border-b border-[var(--hair)] py-1 text-[13px] last:border-0"><dt className="text-muted-foreground">{k}</dt><dd className="num">{v}</dd></div>
              ))}</dl>
            </div>
          );
        })}
      </div>
    </Panel>
  );
}

// ========== 财报趋势 ==========
function QuarterlySection({ stockId }: { stockId: number }) {
  const [data, setData] = useState<any>(null);
  useEffect(() => {
    if (!stockId) return;
    fetch(`/api/stocks/${stockId}/quarterly`).then((r) => r.json()).then(setData).catch(() => {});
  }, [stockId]);
  if (!data) return null;
  if (!data.quarters?.length) return <Panel title="每季营收和利润"><p className="text-sm text-muted-foreground">还没有这只股票的季报。</p></Panel>;

  const yi = (v: number | null) => (v == null ? null : +(v / 1e8).toFixed(2));
  const rows = data.quarters.map((r: any) => ({
    period: `${r.period_end_date.slice(2, 4)}Q${r.report_type.slice(1)}`,
    营收: yi(r.revenue), 净利润: yi(r.net_profit_parent),
    营收同比: r.revenue_yoy_reliable ? r.revenue_yoy : null, 利润同比: r.profit_yoy_reliable ? r.profit_yoy : null,
  }));
  const last = rows[rows.length - 1];
  const tip = { contentStyle: { fontSize: 12, borderRadius: 10, border: '1px solid var(--border)', background: 'var(--popover)' } };
  return (
    <Panel
      title={last.利润同比 != null ? `${last.period} 净利润${last.利润同比 >= 0 ? '增长' : '下降'} ${Math.abs(last.利润同比).toFixed(1)}%` : '每季营收和利润'}
      source={data.yoy_note}
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-6 lg:grid-cols-2">
        <div>
          <h3 className="mb-1 text-[13px] text-muted-foreground">单季金额（亿元）</h3>
          <ResponsiveContainer width="100%" height={240} minWidth={0}>
            <BarChart data={rows} margin={{ top: 8, right: 4, left: 0, bottom: 0 }} barGap={2}>
              <CartesianGrid vertical={false} stroke="var(--hair)" />
              <XAxis dataKey="period" tick={{ fontSize: 12, fill: 'var(--muted-foreground)' }} tickLine={false} axisLine={false} />
              <YAxis tick={{ fontSize: 12, fill: 'var(--muted-foreground)' }} tickLine={false} axisLine={false} width={44} />
              <Tooltip {...tip} cursor={{ fill: 'var(--hair)' }} formatter={(v) => `${v} 亿`} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Bar dataKey="营收" isAnimationActive={false} fill="var(--chart-1)" radius={[4, 4, 0, 0]} maxBarSize={22} />
              <Bar dataKey="净利润" isAnimationActive={false} fill="var(--chart-2)" radius={[4, 4, 0, 0]} maxBarSize={22} />
            </BarChart>
          </ResponsiveContainer>
        </div>
        <div>
          <h3 className="mb-1 text-[13px] text-muted-foreground">和去年同季比</h3>
          <ResponsiveContainer width="100%" height={240} minWidth={0}>
            <LineChart data={rows} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
              <CartesianGrid vertical={false} stroke="var(--hair)" />
              <XAxis dataKey="period" tick={{ fontSize: 12, fill: 'var(--muted-foreground)' }} tickLine={false} axisLine={false} />
              <YAxis tickFormatter={(v) => `${v}%`} tick={{ fontSize: 12, fill: 'var(--muted-foreground)' }} tickLine={false} axisLine={false} width={48} />
              <ReferenceLine y={0} stroke="var(--border)" />
              <Tooltip {...tip} formatter={(v) => `${v}%`} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Line dataKey="营收同比" isAnimationActive={false} stroke="var(--chart-1)" strokeWidth={2} dot={{ r: 3 }} />
              <Line dataKey="利润同比" isAnimationActive={false} stroke="var(--chart-2)" strokeWidth={2} dot={{ r: 3 }} />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </div>
    </Panel>
  );
}

// ========== 公告 ==========
function AnnouncementsSection({ stockId }: { stockId: number }) {
  const [items, setItems] = useState<any[]>([]);

  useEffect(() => {
    fetch(`/api/stocks/${stockId}/announcements`)
      .then((r) => r.json())
      .then((d) => {
        const rows = d?.announcements || [];
        if (rows.length) setItems(rows.slice(0, 8));
        else {
          fetch(`/api/stocks/${stockId}/announcements/fetch`, { method: 'POST' })
            .then((r2) => r2.json())
            .then(() =>
              fetch(`/api/stocks/${stockId}/announcements`)
                .then((r3) => r3.json())
                .then((d3) => setItems((d3?.announcements || []).slice(0, 8)))
            )
            .catch(() => {});
        }
      })
      .catch(() => {});
  }, [stockId]);

  if (!items.length) return <Panel title="公告"><p className="text-sm text-muted-foreground">没有公告。</p></Panel>;

  return (
    <Panel title="公告">
        {items.map((a, i) => (
          <a
            key={a.art_code || i}
            href={a.pdf_url || a.url || '#'}
            target="_blank"
            rel="noopener"
            className="-mx-2 block rounded-lg px-2 py-1.5 hover:bg-[var(--glass-sel)]"
          >
            <div className="line-clamp-2 text-sm">{a.title}</div>
            <div className="text-xs text-muted-foreground flex gap-2 mt-0.5 flex-wrap">
              {a.ann_type && <span>{a.ann_type}</span>}
              <span>{a.source}</span>
              <span>{a.pub_date}</span>
            </div>
          </a>
        ))}
    </Panel>
  );
}

// ========== 新闻 ==========
function NewsSection({ stockId }: { stockId: number }) {
  const [news, setNews] = useState<any[]>([]);

  useEffect(() => {
    fetch(`/api/stocks/${stockId}/news`)
      .then((r) => r.json())
      .then((d) => {
        if (Array.isArray(d)) setNews(d.slice(0, 5));
        else if (d?.news) setNews(d.news.slice(0, 5));
      })
      .catch(() => {});
  }, [stockId]);

  if (!news.length) return <Panel title="新闻"><p className="text-sm text-muted-foreground">没有新闻。</p></Panel>;

  return (
    <Panel title="新闻">
        {news.map((n, i) => (
          <a
            key={i}
            href={n.url || '#'}
            target="_blank"
            rel="noopener"
            className="-mx-2 block rounded-lg px-2 py-1.5 hover:bg-[var(--glass-sel)]"
          >
            <div className="line-clamp-2 text-sm">{n.title}</div>
            <div className="text-xs text-muted-foreground flex gap-2 mt-0.5">
              <span>{n.source}</span>
              <span>{n.pub_date || n.date}</span>
            </div>
          </a>
        ))}
    </Panel>
  );
}
