# Stock Pilot — 前端设计规范

买方研究工作台的视觉工程约定。加新页 / 改 UI 前先读这份,保证与已硬化的十页一致。
源自 Leonxlnx taste-skill brief:冷 Slate 底、单一强调色、mono 数字、dashboard 硬化、暗色安全。

**铁律:纯视觉层。** 不动 API / 路由 / `AFR_ENABLE_*` 开关 / 后端数据。只改 className、token、图标。

---

## 0. 界面 v3(2026-12 起):玻璃 + 按问题分类

- **导航**:`lib/nav.ts` 一份配置,6 类(今日 / 市场 / 选股 / 研究 / 组合 / 系统)。侧栏、⌘K、功能地图都读它;加新页先在这里登记(标签、一句话问题、搜索关键词)。
- **外观(2026-12-16 Harry 选定样稿 A)**:很淡的冷色渐变底(`--wall`),圆角统一 `rounded-panel`(16px),按钮和输入框 `rounded-lg`。不要彩色背景。
- **少用框(2026-12-17 Harry 定:"太多这种卡片了")**:
  - 玻璃(`.afr-glass` / `<Panel glass>`)只给侧栏、切换按钮、搜索框,和**每页最多一个**要动手操作的主面板(个股走势图、回测参数)。
  - 其余内容用 `Panel`(默认不带框)直接放在底上,靠留白和一条细线(`border-border`)分开。不要再写卡片套卡片,不要新用 shadcn `Card`。
  - **一种信息一种样子,全站同一个意思**(`components/Shapes.tsx`):一行行情 `Ticker`;多个盈亏一起看 `HeatGrid`;持仓占比 `HoldingsBar`;接下来的事 `Timeline`;在两头之间的位置 `Scale`;-2 到 +2 的档位 `Dots`;在全部股票里的位置 `PositionHist`;分布兼筛选 `ScoreBands`;同行 `PeerScatter`;单季财报 `QuarterBars`。
  - 要处理的事:`TodoBar`,淡黄底(`bg-amber-500/[0.16]`)。**淡黄底只用在这里**。
  - 页内分页 `SegTabs`(文字加下划线);同一张图换范围 / 口径用 `Switch`(胶囊)。分页下面再分,用 `Switch`。
  - 主内容 + 窄栏用 `Split`,中间一条竖线。
- **侧栏全部展开**:17 页一次看全,不折叠;页头不再写面包屑。
- **先说结论**:页面 / 详情的标题直接写结果(“反转Top10 亏了 30.3%”),要处理的事紧跟其后,再往下才是图和表。同一个数一页只出现一次。
- **界面文字**:用大白话,不露内部名(`dual_ma`、`composite_v5`);汉字之间用全角逗号。
- **两条收益线对比**用 `components/LineCompare.tsx`(线名写在线尾;中间填色,红 = 领先,绿 = 落后,换色位置由 `lib/leadFill.ts` 算);多个盈亏排名用 `MiniCharts` 的 `PnlBars`(从 0 往两边)。
- **页面骨架**(`components/PageShell.tsx`):`PageHeader`(结论)→ `KpiStrip`(最多 4 个数,不装框)→ 主图 → 细节用 `SegTabs` 分页。
- **口径标签**:示意 / 快照数据用 `SourceTag` 标出来。
- **分页记在网址 #**:`lib/useHashTab.ts`,链接可以直达某个分页(如 `/data#quality`、`/global#xasset`)。并页时旧网址留一个跳转页。
- **小图**(`components/MiniCharts.tsx`):`Histogram`(分布)、`HBars`(横条排名,可点选、可每行定色)、`ForestPlot`(t 值森林图,研究结论用)。长清单(上百项)不铺卡片:先给图,清单按类折叠。
- **清单页**用 `components/QuoteTable.tsx`(搜索、表头排序、分页;手机上名称和代码叠成两行,次要列标 `wide` 会收起)。涨跌用里面的 `Chg`,大数用 `big`(万 / 亿 / 万亿)。
- **详情页**(美股、ETF)用 `components/UsBits.tsx`:`QuoteHead` 页头、`Facts` 一列事实、`Intro` 中文介绍、`UsKline` 走势图。
- **涨跌颜色**:只有美股的列表和详情按美国习惯涨绿跌红(传 `greenUp`),其他页面(含全球)一律涨红跌绿。
- **后端文字**显示前过一遍 `lib/zh.ts` 的 `zh()`,把半角标点换成全角。
- **研究结论**:做完一项研究,在 `backend/services/research_registry.py` 加一条(数字照抄 `docs/重构清单.md` 并写出处),页面和测试自动跟上。
- **实验记录**(`/qlib#log`、`/qlib#baseline`):数据是开发机实验账本的快照 `backend/services/experiment_log.json`。做完新实验,在 `backend/scripts/export_experiments.py` 的 `META` 补一条白话说明再重跑脚本,页面自动跟上;漏写说明脚本会报错。
- **功能地图**(`/map`)由 `lib/nav.ts` 生成,不用单独维护。
- **手机**:每页在 375 宽下不能整体横向溢出;宽表格放进 `overflow-x-auto`。状态类页面(如数据健康)关键数字放在操作按钮之前。
- 下面第 1–N 节的颜色、数字、涨跌规则仍然有效。

---

## 1. 颜色:全部走 token,不写死

颜色定义在 [`app/globals.css`](app/globals.css) 的 `:root` / `.dark`,经 `@theme inline` 暴露为 Tailwind 工具类。
**改一处 token 值,全站生效** —— 永远不要在页面里写 `bg-blue-500` / `#3b82f6` / `rgba(...)`。

| 用途 | token / 类 | 说明 |
|------|-----------|------|
| 背景 / 卡片 | `bg-background` `bg-card` | 深色是 deep slate,**不是纯黑 #000** |
| 边框 | `border-border` | 所有 `border` 都显式带 `border-border` |
| 主文字 / 次要 | `text-foreground` `text-muted-foreground` | |
| **强调(唯一)** | `text-primary` `bg-primary` `border-primary/20` | 电光蓝。全站唯一强调色 |
| 危险 / 删除 | `text-destructive` `bg-destructive/10` | 删除、强否决、错误 |

### 涨跌 = 功能色,红绿只用在这
A 股约定 **涨=红 / 跌=绿**。红绿是**保留的功能色**,只用于价格/损益/买卖方向,不做装饰。

```
--up   = 红(涨 / 正收益 / 买入)   → 类 text-up / bg-up,或 style={{ background: "var(--up)" }}
--down = 绿(跌 / 负收益 / 卖出)   → 类 text-down / bg-down
```

用法:`className={pnl >= 0 ? "text-up" : "text-down"}`。买按钮红、卖按钮绿。

### 评分 ≠ 涨跌:用单色顺序蓝标度
评分质量若也用红绿黄,会和涨跌撞语义。统一走 [`lib/scoreColors.ts`](lib/scoreColors.ts):
高分=强调蓝加粗、中分=foreground、低分=muted;热力背景用 `bg-primary/15 → /[0.06] → muted`。
**任何"分数着色"都调 `scoreTextClass()` / `scoreBgClass()`,不要自己写三档红绿黄。**

### 分类色(不得已才用)
报告类型这种真·多分类、且颜色是唯一信号(月历格子)时,才用分类调色板。约束:
- **禁**:紫/indigo(AI 味)、neon、纯红纯绿(留给涨跌)
- 用暗色安全写法:`bg-amber-500/15 text-amber-700 dark:text-amber-500`(opacity 底 + dark: 文字)
- 首选顺序:强调蓝 → amber → sky → 中性 muted

### 暗色安全自查
- ❌ `bg-blue-50` `bg-green-100` `text-blue-800`(粉彩底,深色下发白/看不见)
- ✅ `bg-primary/5` `bg-amber-500/10` + `dark:text-amber-500`
- 图表/canvas 用 `var(--border)` / `var(--primary)` / `var(--up)`;canvas 里 `getComputedStyle(document.documentElement).getPropertyValue("--primary")`
- 半透明热力:`color-mix(in oklab, var(--up) ${pct}%, transparent)`

---

## 2. 数字:全部 mono + 等宽对齐

价格、分数、百分比、金额、日期、股数 —— 一律 `font-mono tabular-nums`。
`globals.css` 已给 `.font-mono/code/kbd` 加了 `font-variant-numeric: tabular-nums`;显式加类最稳。

```jsx
<span className="font-mono tabular-nums">{price.toFixed(2)}</span>
```

---

## 3. 密度与形状:硬化,不装饰

- **页头**:每页顶部 `border-b border-border pb-3` + `<h1 className="text-xl font-semibold tracking-tight">`。副标题 `text-sm text-muted-foreground`。**不用** `text-2xl font-bold`。
- **圆角收紧**:`--radius: 0.375rem`。用 `rounded-md`;**不用** `rounded-xl` / `rounded-2xl`。药丸/chip 也用 `rounded-md`,不用 `rounded-full`。
- **Card**([`components/ui/card.tsx`](components/ui/card.tsx)):已改为 `rounded-md border border-border shadow-none`,间距收紧。直接用,别加回阴影。
- **分区优先 border / divide**:多用 `border-b` `divide-x divide-border` `divide-y`,少用彩色卡片堆叠。
- 状态条这类并列指标 → `grid divide-x divide-border` + `StatTile`。

---

## 4. 图标:lucide,零 emoji

**禁一切 emoji**(🚀📊⚠️✅🔔🔒⚡ …),包括后端返回的标签(用展示层 `stripEmoji()` 剥离,不改 API)。
用 [`lucide-react`](https://lucide.dev):告警=`AlertTriangle`、成功=`CheckCircle2`、提醒=`Bell`、锁=`Lock`、刷新=`RotateCw`、筛选=`Filter`…
标题图标一般 `text-muted-foreground`,尺寸 `h-3.5 w-3.5`(内联)/ `h-5 w-5`(页头)。

---

## 5. 状态:骨架 / 空 / 错,可行动

复用 [`components/ui/data-ui.tsx`](components/ui/data-ui.tsx):`Skeleton` / `EmptyState` / `ErrorState({onRetry})` / `StatTile`。
- Loading:与真实布局**同构**的骨架(不是一个转圈)。
- Error:`<ErrorState message onRetry={reload} />`,永远给重试。
- 成功/警告状态徽章:成功=muted(安静)、失败=destructive、警告=amber、就绪=primary。**不要**用 emerald(撞跌绿)。

---

## 6. 共享件(改这些 = 多页同时生效)

| 文件 | 影响 |
|------|------|
| [`app/globals.css`](app/globals.css) | 全站 token |
| [`lib/scoreColors.ts`](lib/scoreColors.ts) | 所有评分着色 |
| [`components/ui/card.tsx`](components/ui/card.tsx) | 所有卡片 |
| [`components/ui/data-ui.tsx`](components/ui/data-ui.tsx) | 骨架/空/错/StatTile |
| [`components/BetaShell.tsx`](components/BetaShell.tsx) | 回测/模拟交易/因子实验室 三页外壳 |
| [`components/MarketOpsButtons.tsx`](components/MarketOpsButtons.tsx) | 数据管理工具栏 |
| [`components/V5ScorePanel.tsx`](components/V5ScorePanel.tsx) | 个股/相关页的 V5 评分 |

**优先改共享件**;能在 token / lib / 共享组件解决的,不要在单页硬编码。

---

## 7. 新页 checklist

- [ ] 页头 `border-b` + `text-xl font-semibold tracking-tight` + 副标题
- [ ] 所有颜色走 token(grep 自查:`text-(red|green|blue|purple|indigo|gray)-[0-9]` 应为空,amber 警告除外)
- [ ] 红绿只在涨跌/损益/买卖;评分走 `scoreColors`
- [ ] 数字全 `font-mono tabular-nums`
- [ ] 零 emoji(grep 自查),图标用 lucide
- [ ] `rounded-md`、`border-border`、无 `rounded-xl`/`rounded-full`
- [ ] Loading 骨架同构、Error 可重试
- [ ] 深浅色都过一遍(preview `preview_resize` colorScheme dark/light)
- [ ] `npm run build` 通过

---

*十页硬化提交:`5248704`(设计系统)→ `075c7d8`(收官)。见 git log `UI 第N步`。*
