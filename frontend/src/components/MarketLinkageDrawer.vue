<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { AlertTriangle, ChevronRight, Filter, TrendingUp } from '@lucide/vue'

import { fetchMarketHistory } from '@/api/client'
import {
  MARKET_TREND_OPTIONS,
  type HoldingRow,
  type MarketHistoryResponse,
  type MarketLinkageQuoteSummary,
  type MarketQuoteItem,
  type MarketQuotesResponse,
  type PerformanceBenchmarkOption,
  type PortfolioMarketLinkage,
  type SelectedBenchmarkCode,
  type ValueState,
} from '@/api/types'
import EmptyState from '@/components/EmptyState.vue'
import FundCurveChart from '@/components/FundCurveChart.vue'
import Drawer from '@/components/ui/Drawer.vue'
import { sourceDisplayName } from '@/shared/dataStatus'
import {
  formatBeijingDateTime,
  formatMoney,
  formatMonthDay,
  formatPercent,
  formatQuoteChange,
  quoteSnapshotLabel,
  signedState,
  valueStateClass,
} from '@/shared/formatters'
import { chartColors } from '@/theme'

const props = defineProps<{
  show: boolean
  quotes: MarketQuotesResponse | null | undefined
  linkage: PortfolioMarketLinkage | null | undefined
  activeSymbol?: string | null
  initialSymbol?: string | null
  rows?: HoldingRow[]
}>()

const emit = defineEmits<{
  'update:show': [value: boolean]
  'select-symbol': [symbol: string]
  'open-fund': [payload: { code: string; name: string }]
  close: []
}>()

const visible = computed({
  get: () => props.show,
  set: (value: boolean) => emit('update:show', value),
})

const trendSymbolSet = new Set<string>(MARKET_TREND_OPTIONS.map((item) => item.symbol))

function resolveTrendSymbol(symbol: string | null | undefined): string | null {
  const key = (symbol ?? '').trim().toUpperCase()
  if (!key) return null
  return trendSymbolSet.has(key) ? key : null
}

const trendOptions = computed(() => {
  const linkedOrder = new Map<string, number>()
  ;(props.linkage?.index_groups ?? []).forEach((group, idx) => {
    const resolved = resolveTrendSymbol(group.symbol)
    if (resolved && !linkedOrder.has(resolved)) linkedOrder.set(resolved, idx)
  })
  return [...MARKET_TREND_OPTIONS].sort((a, b) => {
    const aRank = linkedOrder.has(a.symbol) ? linkedOrder.get(a.symbol)! : 100
    const bRank = linkedOrder.has(b.symbol) ? linkedOrder.get(b.symbol)! : 100
    if (aRank !== bRank) return aRank - bRank
    return 0
  })
})

const trendRanges: Array<{ value: MarketHistoryResponse['range']; label: string }> = [
  { value: '1m', label: '近1月' },
  { value: '3m', label: '近3月' },
  { value: '6m', label: '近6月' },
  { value: '1y', label: '近1年' },
  { value: '3y', label: '近3年' },
]

const selectedTrendSymbol = ref<string>('AU9999')
const trendRange = ref<MarketHistoryResponse['range']>('3m')
const compareSymbol = ref<string>('')
const trendData = ref<MarketHistoryResponse | null>(null)
const trendLoading = ref(false)
const trendError = ref<string | null>(null)
const trendCache = new Map<string, MarketHistoryResponse>()
const trendTopRef = ref<HTMLElement | null>(null)
const trendTabsRef = ref<HTMLElement | null>(null)
let trendRequestId = 0

function scrollActiveTabIntoView(): void {
  nextTick(() => {
    const active = trendTabsRef.value?.querySelector<HTMLElement>('.linkage-trend-tab.is-active')
    active?.scrollIntoView({ inline: 'nearest', block: 'nearest' })
  })
}

const compareOptions = computed<PerformanceBenchmarkOption[]>(() => [
  { code: '' as SelectedBenchmarkCode, name: '不叠加对比' },
  ...trendOptions.value
    .filter((item) => item.symbol !== selectedTrendSymbol.value)
    .map((item) => ({
      code: item.symbol as SelectedBenchmarkCode,
      name: item.label,
    })),
])

const selectedQuote = computed<MarketQuoteItem | null>(() => (
  quotesBySymbol.value.get(selectedTrendSymbol.value) ?? null
))

const trendSeries = computed(() => {
  const payload = trendData.value
  if (!payload?.points.length) return []
  const list = [
    {
      name: payload.name,
      color: chartColors.fund,
      points: payload.points.map((point) => ({
        x: point.date,
        y: point.return_pct,
      })),
    },
  ]
  if (payload.compare?.points.length) {
    list.push({
      name: payload.compare.name,
      color: chartColors.benchmark,
      points: payload.compare.points.map((point) => ({
        x: point.date,
        y: point.return_pct,
      })),
    })
  }
  return list
})

const matchedLinkedRows = computed<HoldingRow[]>(() => {
  const sym = selectedTrendSymbol.value
  if (!sym || !props.rows?.length) return []
  const matchSymbols = new Set<string>([sym])
  if (sym === 'USDCNH') matchSymbols.add('USDCNY_PARITY')
  if (sym === 'HKDCNH') matchSymbols.add('HKDCNY_PARITY')
  return props.rows
    .filter((row) => !row.is_cash_asset && (row.market_linkage?.filter_symbols ?? []).some((s) => matchSymbols.has(s)))
    .sort((a, b) => (b.amount ?? 0) - (a.amount ?? 0))
})

async function loadTrend(
  symbol = selectedTrendSymbol.value,
  range = trendRange.value,
  compare = compareSymbol.value,
): Promise<void> {
  const normalizedCompare = compare === symbol ? '' : compare
  const cacheKey = `${symbol}:${range}:${normalizedCompare}`
  const requestId = ++trendRequestId
  trendLoading.value = true
  trendError.value = null
  try {
    const payload = trendCache.get(cacheKey) ?? await fetchMarketHistory(symbol, range, normalizedCompare)
    if (requestId !== trendRequestId) return
    if (!normalizedCompare || payload.compare) trendCache.set(cacheKey, payload)
    trendData.value = payload
    selectedTrendSymbol.value = symbol
    trendRange.value = range
    compareSymbol.value = normalizedCompare
  } catch (caught) {
    if (requestId !== trendRequestId) return
    trendError.value = caught instanceof Error ? caught.message : '加载市场历史走势失败'
  } finally {
    if (requestId === trendRequestId) trendLoading.value = false
  }
}

function selectTrendSymbol(symbol: string, scrollTop = false): void {
  const resolved = resolveTrendSymbol(symbol)
  if (!resolved) return
  const nextCompare = compareSymbol.value === resolved ? '' : compareSymbol.value
  selectedTrendSymbol.value = resolved
  compareSymbol.value = nextCompare
  scrollActiveTabIntoView()
  void loadTrend(resolved, trendRange.value, nextCompare)
  if (scrollTop) {
    trendTopRef.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
}

function selectTrendRange(range: MarketHistoryResponse['range']): void {
  if (range === trendRange.value && trendData.value && !trendError.value) return
  void loadTrend(selectedTrendSymbol.value, range, compareSymbol.value)
}

function selectCompareSymbol(code: string): void {
  void loadTrend(selectedTrendSymbol.value, trendRange.value, code)
}

function defaultDrawerSymbol(): string {
  const fromInit = resolveTrendSymbol(props.initialSymbol)
  if (fromInit) return fromInit
  const fromActive = resolveTrendSymbol(props.activeSymbol)
  if (fromActive) return fromActive
  return trendOptions.value[0]?.symbol ?? 'AU9999'
}

watch(
  () => [props.show, props.initialSymbol] as const,
  ([isOpen]) => {
    if (!isOpen) return
    const target = defaultDrawerSymbol()
    if (compareSymbol.value === target) compareSymbol.value = ''
    selectedTrendSymbol.value = target
    scrollActiveTabIntoView()
    void loadTrend(target, trendRange.value, compareSymbol.value)
  },
  { immediate: true },
)

function openHolding(row: HoldingRow): void {
  emit('open-fund', { code: row.code, name: row.name })
  emit('update:show', false)
}

function formatTrendPrice(value: number | null | undefined): string {
  if (value == null) return '—'
  const dec = selectedQuote.value?.decimals ?? 2
  return value.toLocaleString('zh-CN', {
    minimumFractionDigits: dec,
    maximumFractionDigits: dec,
  })
}

const futuresLinks = [
  { name: '纳指 100 期货 NQ', url: 'https://www.tradingview.com/symbols/CME_MINI-NQ1%21/' },
  { name: '标普 500 期货 ES', url: 'https://www.tradingview.com/symbols/CME_MINI-ES1%21/' },
]

const quotesBySymbol = computed(() => {
  const map = new Map<string, MarketQuoteItem>()
  for (const item of props.quotes?.items ?? []) {
    map.set(item.symbol, item)
  }
  return map
})

const linkedCountBySymbol = computed(() => {
  const map = new Map<string, number>()
  for (const g of props.linkage?.index_groups ?? []) {
    map.set(g.symbol, g.holding_count)
  }
  for (const fx of props.linkage?.fx_groups ?? []) {
    map.set(fx.parity_symbol, fx.holding_count)
    map.set(fx.spot_symbol, fx.holding_count)
  }
  return map
})

const marketSections = computed(() => {
  const definitions: Array<{
    key: string
    title: string
    note?: string
    symbols: string[]
  }> = [
    {
      key: 'cn',
      title: 'A 股与商品',
      symbols: ['CSI_ALL_SHARE', 'CSI300', 'CSI_DIGITAL_ECON', 'AU9999', 'CSI_DIV_LOW_VOL', 'CSI_BANKS'],
    },
    {
      key: 'hk',
      title: '港股与港股通',
      symbols: ['CSI_HKC_INTERNET', 'HSI'],
    },
    {
      key: 'us',
      title: '美股',
      symbols: ['NDX', 'SPX'],
    },
    {
      key: 'bond',
      title: '债券与利率',
      note: '收益率变动按 bp 计，收益率上行对应债价承压；中证综合债为日终收盘',
      symbols: ['CN10Y_YIELD', 'CN10Y_CDB_YIELD', 'CSI_AGG_BOND'],
    },
  ]
  return definitions
    .map((sec) => ({
      ...sec,
      items: sec.symbols
        .map((sym) => quotesBySymbol.value.get(sym))
        .filter((item): item is MarketQuoteItem => Boolean(item)),
    }))
    .filter((sec) => sec.items.length > 0)
})

function formatQuotePrice(item: { last_price: number | null; decimals?: number; instrument_type?: string }): string {
  if (item.last_price == null) return '—'
  const dec = item.decimals ?? 2
  const text = item.last_price.toLocaleString('zh-CN', {
    minimumFractionDigits: dec,
    maximumFractionDigits: dec,
  })
  return item.instrument_type === 'bond_yield' ? `${text}%` : text
}

function quoteState(item: { change_pct: number | null; status: string; instrument_type?: string }): ValueState {
  if (item.status !== 'fresh' || item.instrument_type === 'bond_yield') return 'muted'
  return signedState(item.change_pct)
}

function sessionDotClass(item: { status: string; session_status: string }): string {
  if (item.status === 'failed' || item.status === 'stale' || item.status === 'missing') {
    return 'is-warning'
  }
  if (item.session_status === 'trading') return 'is-live'
  return 'is-muted'
}

function quoteTimeLabel(item: Pick<MarketLinkageQuoteSummary, 'quoted_at' | 'trade_date' | 'quote_cadence'>): string {
  if (item.quote_cadence === 'eod') {
    return item.trade_date ? `${formatMonthDay(item.trade_date)} 日终` : '暂无日期'
  }
  if (item.quoted_at) return `${formatBeijingDateTime(item.quoted_at, '时间未知')} 北京时间`
  if (item.trade_date) return formatMonthDay(item.trade_date)
  return '未记录'
}

function barWidth(weight: number | null | undefined): string {
  if (weight == null || weight <= 0) return '0%'
  return `${Math.min(weight, 100)}%`
}

function chooseSymbol(symbol: string): void {
  emit('select-symbol', symbol)
  emit('update:show', false)
}
</script>

<template>
  <Drawer
    v-model:show="visible"
    title="市场趋势与持仓关联"
    width="clamp(600px, 46vw, 780px)"
    @close="emit('close')"
  >
    <template #header>
      <div class="min-w-0 pr-4">
        <h2 class="truncate text-[20px] font-medium leading-7">
          市场趋势与持仓关联
        </h2>
        <p
          v-if="linkage"
          class="mt-1 text-[12px] leading-[18px] text-(--text-secondary) font-numeric"
        >
          可关联盘中行情 {{ linkage.coverage.linked_count }}/{{ linkage.coverage.total_count }} 只（{{ formatPercent(linkage.coverage.linked_weight_pct, { signed: false }) }}）
          · 点品种看多周期趋势与对应持仓
        </p>
      </div>
    </template>

    <div class="linkage-drawer">
      <!-- 0. 大类与市场多周期趋势（支持黄金/美股/港股/A股与同屏对比） -->
      <section
        ref="trendTopRef"
        class="linkage-card linkage-trend-card"
        aria-label="市场趋势"
      >
        <div
          ref="trendTabsRef"
          class="linkage-trend-tabs"
          role="tablist"
          aria-label="选择市场趋势品种"
        >
          <button
            v-for="opt in trendOptions"
            :key="opt.symbol"
            type="button"
            role="tab"
            class="linkage-trend-tab ui-press"
            :class="{ 'is-active': selectedTrendSymbol === opt.symbol }"
            :aria-selected="selectedTrendSymbol === opt.symbol"
            @click="selectTrendSymbol(opt.symbol)"
          >
            <span>{{ opt.label }}</span>
            <span
              v-if="quotesBySymbol.get(opt.symbol)?.change_pct != null"
              class="linkage-trend-tab__pct font-numeric"
              :class="valueStateClass(quoteState(quotesBySymbol.get(opt.symbol)!))"
            >{{ formatPercent(quotesBySymbol.get(opt.symbol)?.change_pct) }}</span>
          </button>
        </div>

        <div class="linkage-trend-head">
          <div class="linkage-trend-title-group">
            <div class="linkage-trend-title-row">
              <span
                v-if="selectedQuote"
                class="linkage-dot"
                :class="sessionDotClass(selectedQuote)"
              />
              <h3 class="linkage-trend-name">
                {{ selectedQuote?.name || trendData?.name || selectedTrendSymbol }}
              </h3>
              <span
                v-if="selectedQuote"
                class="linkage-trend-session"
              >{{ selectedQuote.session_label }}</span>
            </div>
            <p class="linkage-trend-sub font-numeric">
              <template v-if="trendData">
                日线收盘 {{ trendData.start_date }} 至 {{ trendData.end_date }}
              </template>
              <template v-if="selectedQuote?.quoted_at">
                · 最新报价 {{ formatBeijingDateTime(selectedQuote.quoted_at, '—') }}
              </template>
            </p>
          </div>
          <button
            v-if="(linkedCountBySymbol.get(selectedTrendSymbol) ?? 0) > 0"
            type="button"
            class="linkage-filter-chip ui-press"
            :class="activeSymbol === selectedTrendSymbol ? 'is-active' : ''"
            @click="chooseSymbol(selectedTrendSymbol)"
          >
            <Filter
              class="h-3.5 w-3.5 shrink-0"
              :stroke-width="1.75"
            />
            <span>{{ activeSymbol === selectedTrendSymbol ? '取消主表筛选' : `在主表筛 ${linkedCountBySymbol.get(selectedTrendSymbol)} 只` }}</span>
          </button>
        </div>

        <div
          v-if="trendData"
          class="linkage-trend-metrics font-numeric"
        >
          <div class="linkage-trend-metric">
            <span class="linkage-trend-metric__label">区间涨跌</span>
            <strong
              class="linkage-trend-metric__val"
              :class="valueStateClass(signedState(trendData.period_return_pct))"
            >{{ formatPercent(trendData.period_return_pct) }}</strong>
          </div>
          <div class="linkage-trend-metric">
            <span class="linkage-trend-metric__label">最新收盘</span>
            <strong class="linkage-trend-metric__val">{{ formatTrendPrice(trendData.latest_close) }}</strong>
          </div>
          <div class="linkage-trend-metric">
            <span class="linkage-trend-metric__label">区间低 / 高</span>
            <strong class="linkage-trend-metric__val">{{ formatTrendPrice(trendData.period_low) }} / {{ formatTrendPrice(trendData.period_high) }}</strong>
          </div>
          <div class="linkage-trend-metric">
            <span class="linkage-trend-metric__label">最大回撤</span>
            <strong
              class="linkage-trend-metric__val"
              :class="trendData.max_drawdown_pct != null && trendData.max_drawdown_pct < 0 ? valueStateClass('fall', 'muted') : ''"
            >{{ trendData.max_drawdown_pct == null ? '—' : `${trendData.max_drawdown_pct.toFixed(2)}%` }}</strong>
          </div>
        </div>

        <div
          v-if="trendLoading && !trendData"
          class="skeleton skeleton--block loading-state [--skeleton-min-height:13rem]"
          role="status"
        >
          加载历史趋势
        </div>
        <div
          v-else-if="trendError && !trendSeries.length"
          class="alert-banner alert-banner--error"
        >
          {{ trendError }}
        </div>
        <FundCurveChart
          v-else-if="trendSeries.length"
          :series="trendSeries"
          x-mode="date"
          :benchmark-options="compareOptions"
          :benchmark-code="compareSymbol"
          :refreshing="trendLoading"
          @update:benchmark-code="selectCompareSymbol"
        >
          <template #toolbar-prefix>
            <div class="text-filters">
              <button
                v-for="item in trendRanges"
                :key="item.value"
                type="button"
                class="text-filter ui-press"
                :aria-pressed="trendRange === item.value"
                :class="trendRange === item.value ? 'is-active' : ''"
                @click="selectTrendRange(item.value)"
              >
                {{ item.label }}
              </button>
            </div>
          </template>
        </FundCurveChart>
        <EmptyState
          v-else
          title="暂无历史走势数据"
        />

        <p
          v-if="trendData?.warnings?.length"
          class="linkage-warn-line"
        >
          <AlertTriangle
            class="h-3.5 w-3.5 shrink-0"
            :stroke-width="1.75"
          />
          <span>{{ trendData.warnings.join('；') }}</span>
        </p>

        <p
          v-if="selectedQuote?.warning"
          class="linkage-warn-line"
        >
          <AlertTriangle
            class="h-3.5 w-3.5 shrink-0"
            :stroke-width="1.75"
          />
          <span>{{ quoteSnapshotLabel(selectedQuote) }} · {{ selectedQuote.warning }}</span>
        </p>

        <div
          v-if="matchedLinkedRows.length"
          class="linkage-trend-holdings"
        >
          <div class="linkage-trend-holdings__head">
            <span>你的关联持仓（{{ matchedLinkedRows.length }} 只）</span>
            <span class="linkage-trend-holdings__hint">点击查看基金详情与净值</span>
          </div>
          <ul class="linkage-trend-holdings__list">
            <li
              v-for="row in matchedLinkedRows"
              :key="row.code"
            >
              <button
                type="button"
                class="linkage-trend-holding-row ui-press"
                @click="openHolding(row)"
              >
                <span class="linkage-trend-holding-row__left">
                  <span class="linkage-trend-holding-row__name">{{ row.name }}</span>
                  <span class="linkage-trend-holding-row__meta font-numeric">
                    {{ row.code }} · {{ row.amount != null ? `¥${formatMoney(row.amount)}` : '—' }}
                  </span>
                </span>
                <span class="linkage-trend-holding-row__right font-numeric">
                  <span
                    v-if="row.daily_return_pct != null"
                    :class="valueStateClass(signedState(row.daily_return_pct))"
                  >{{ formatPercent(row.daily_return_pct) }}</span>
                  <span
                    v-else
                    class="text-(--text-tertiary)"
                  >—</span>
                  <ChevronRight
                    class="h-3.5 w-3.5 text-(--text-tertiary)"
                    :stroke-width="1.75"
                  />
                </span>
              </button>
            </li>
          </ul>
        </div>
      </section>

      <p
        v-if="linkage?.basis_note"
        class="linkage-drawer__note"
      >
        {{ linkage.basis_note }}
      </p>

      <!-- 1. 按基准指数的持仓集中度 -->
      <section
        v-if="linkage?.index_groups.length"
        class="linkage-card"
      >
        <header class="linkage-card__head">
          <h3>已核验基准集中度</h3>
          <p>按持仓金额归组 · 点击筛选关联持仓</p>
        </header>
        <ul class="linkage-index-list">
          <li
            v-for="group in linkage.index_groups"
            :key="group.symbol"
          >
            <button
              type="button"
              class="linkage-index-btn ui-press"
              :class="activeSymbol === group.symbol ? 'is-active' : ''"
              @click="chooseSymbol(group.symbol)"
            >
              <div class="linkage-index-btn__top">
                <div class="linkage-index-btn__title">
                  <span
                    class="linkage-dot"
                    :class="sessionDotClass(group.quote)"
                  />
                  <span class="linkage-index-btn__name">{{ group.name }}</span>
                  <span class="linkage-pill font-numeric">{{ group.holding_count }} 只</span>
                </div>
                <div class="linkage-index-btn__nums font-numeric">
                  <span
                    class="linkage-index-btn__pct"
                    :class="valueStateClass(quoteState(group.quote))"
                  >{{ formatPercent(group.quote.change_pct) }}</span>
                  <span class="linkage-index-btn__weight">{{ formatPercent(group.weight_pct, { signed: false }) }}</span>
                </div>
              </div>
              <div class="weight-bar__track linkage-track">
                <div
                  class="weight-bar__fill"
                  :style="{ width: barWidth(group.weight_pct) }"
                />
              </div>
              <div class="linkage-index-btn__meta">
                <span class="font-numeric">¥{{ formatMoney(group.amount) }} · {{ group.note }}</span>
                <span class="font-numeric">
                  {{ group.quote.trade_date ? `交易日 ${formatMonthDay(group.quote.trade_date)}` : '待更新' }}
                  · {{ group.quote.session_label }}
                  <template v-if="group.quote.quoted_at && group.quote.quote_cadence !== 'eod'"> · {{ quoteTimeLabel(group.quote) }}</template>
                </span>
              </div>
              <p
                v-if="group.quote.warning"
                class="linkage-warn-line"
              >
                <AlertTriangle
                  class="h-3.5 w-3.5 shrink-0"
                  :stroke-width="1.75"
                />
                <span>{{ quoteSnapshotLabel(group.quote) }} · {{ group.quote.warning }}</span>
              </p>
            </button>
          </li>
        </ul>
      </section>

      <!-- 2. 必要汇率 -->
      <section
        v-if="linkage?.fx_groups.length"
        class="linkage-card"
      >
        <header class="linkage-card__head">
          <h3>必要汇率（估值口径 vs 盘中参考）</h3>
          <p>{{ linkage.fx_boundary_note }}</p>
        </header>
        <div class="linkage-fx-list">
          <article
            v-for="fx in linkage.fx_groups"
            :key="fx.currency"
            class="linkage-fx-item"
          >
            <div class="linkage-fx-item__head">
              <div>
                <h4 class="linkage-fx-item__pair">
                  {{ fx.pair }}
                </h4>
                <p class="linkage-fx-item__rel">
                  {{ fx.relevance_note }} ·
                  <span class="font-numeric">{{ fx.holding_count }} 只 · ¥{{ formatMoney(fx.amount) }}（{{ formatPercent(fx.weight_pct, { signed: false }) }}）</span>
                </p>
              </div>
              <button
                v-if="fx.holding_count > 0"
                type="button"
                class="linkage-filter-chip ui-press"
                :class="activeSymbol === fx.parity_symbol ? 'is-active' : ''"
                @click="chooseSymbol(fx.parity_symbol)"
              >
                <Filter
                  class="h-3.5 w-3.5 shrink-0"
                  :stroke-width="1.75"
                />
                <span>筛 {{ fx.holding_count }} 只</span>
              </button>
            </div>

            <div class="linkage-fx-grid">
              <div class="linkage-fx-box">
                <div class="linkage-fx-box__label">
                  <span
                    class="linkage-dot"
                    :class="sessionDotClass(fx.parity)"
                  />
                  <span>09:15 中间价（估值基准）</span>
                </div>
                <div class="linkage-fx-box__val font-numeric">
                  <strong>{{ formatQuotePrice(fx.parity) }}</strong>
                  <span :class="valueStateClass(quoteState(fx.parity))">{{ formatPercent(fx.parity.change_pct) }}</span>
                </div>
                <div class="linkage-fx-box__sub">
                  {{ quoteTimeLabel(fx.parity) }} · {{ sourceDisplayName(fx.parity.source, true) }}
                </div>
                <p
                  v-if="fx.parity.warning"
                  class="linkage-warn-line"
                >
                  {{ quoteSnapshotLabel(fx.parity) }} · {{ fx.parity.warning }}
                </p>
              </div>

              <div class="linkage-fx-box">
                <div class="linkage-fx-box__label">
                  <span
                    class="linkage-dot"
                    :class="sessionDotClass(fx.spot)"
                  />
                  <span>离岸实时（盘中参考）</span>
                </div>
                <div class="linkage-fx-box__val font-numeric">
                  <strong>{{ formatQuotePrice(fx.spot) }}</strong>
                  <span :class="valueStateClass(quoteState(fx.spot))">{{ formatPercent(fx.spot.change_pct) }}</span>
                </div>
                <div class="linkage-fx-box__sub">
                  {{ quoteTimeLabel(fx.spot) }} · {{ sourceDisplayName(fx.spot.source, true) }}
                </div>
                <p
                  v-if="fx.spot.warning"
                  class="linkage-warn-line"
                >
                  {{ quoteSnapshotLabel(fx.spot) }} · {{ fx.spot.warning }}
                </p>
              </div>
            </div>
          </article>
        </div>
      </section>

      <!-- 3. 分市场行情与报价时点 -->
      <section
        v-if="marketSections.length"
        class="linkage-card"
      >
        <header class="linkage-card__head">
          <h3>分市场行情与交易状态</h3>
          <p>区分盘中、已收盘与日终 · 报价时间统一按北京时间展示</p>
        </header>
        <div class="linkage-market-groups">
          <div
            v-for="section in marketSections"
            :key="section.key"
            class="linkage-market-group"
          >
            <h4 class="linkage-market-group__title">
              {{ section.title }}
            </h4>
            <p
              v-if="section.note"
              class="linkage-market-group__note"
            >
              {{ section.note }}
            </p>
            <ul class="linkage-market-list">
              <li
                v-for="item in section.items"
                :key="item.symbol"
                class="linkage-market-row"
              >
                <div class="linkage-market-row__left">
                  <div class="linkage-market-row__name-row">
                    <span
                      class="linkage-dot"
                      :class="sessionDotClass(item)"
                    />
                    <span class="linkage-market-row__name">{{ item.name }}</span>
                    <span class="linkage-market-row__session">{{ item.session_label }}</span>
                  </div>
                  <div class="linkage-market-row__sub font-numeric">
                    <span>交易日 {{ item.trade_date ? formatMonthDay(item.trade_date) : '—' }}</span>
                    <span v-if="item.quote_cadence === 'eod'">· 日终收盘</span>
                    <span v-else>· 报价 {{ item.quoted_at ? `${formatBeijingDateTime(item.quoted_at, '—')} 北京时间` : '—' }}</span>
                    <span>· {{ sourceDisplayName(item.source, true) }}</span>
                  </div>
                  <p
                    v-if="item.warning"
                    class="linkage-warn-line"
                  >
                    {{ quoteSnapshotLabel(item) }} · {{ item.warning }}
                  </p>
                </div>
                <div class="linkage-market-row__right font-numeric">
                  <div class="linkage-market-row__price">
                    {{ formatQuotePrice(item) }}
                  </div>
                  <div
                    class="linkage-market-row__pct"
                    :class="valueStateClass(quoteState(item))"
                  >
                    {{ formatQuoteChange(item) }}
                  </div>
                  <div class="linkage-market-row__actions">
                    <button
                      v-if="resolveTrendSymbol(item.symbol)"
                      type="button"
                      class="linkage-mini-filter ui-press"
                      @click="selectTrendSymbol(item.symbol, true)"
                    >
                      <TrendingUp
                        class="h-3.5 w-3.5 shrink-0"
                        :stroke-width="1.75"
                      />
                      <span>趋势</span>
                    </button>
                    <button
                      v-if="(linkedCountBySymbol.get(item.symbol) ?? 0) > 0"
                      type="button"
                      class="linkage-mini-filter ui-press"
                      @click="chooseSymbol(item.symbol)"
                    >
                      筛 {{ linkedCountBySymbol.get(item.symbol) }} 只
                    </button>
                  </div>
                </div>
              </li>
            </ul>
            <div
              v-if="section.key === 'us'"
              class="mt-3"
            >
              <h5 class="linkage-market-group__title">
                股指期货 · TradingView · 延迟 10 分钟
              </h5>
              <div class="linkage-market-list">
                <a
                  v-for="link in futuresLinks"
                  :key="link.url"
                  :href="link.url"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="linkage-market-row min-h-[44px] items-center! hover:underline"
                >
                  <span class="linkage-market-row__name">{{ link.name }}</span>
                  <span class="text-[13px] text-(--text-secondary)">查看 ↗</span>
                </a>
              </div>
            </div>
          </div>
        </div>
      </section>

      <!-- 4. 保留未知与非盘中项 -->
      <section
        v-if="linkage?.unknown_breakdown.length"
        class="linkage-card"
      >
        <header class="linkage-card__head">
          <h3>暂无实时指数关联（保留未知）</h3>
          <p class="font-numeric">
            共 {{ linkage.coverage.unlinked_realtime_count }} 只 · ¥{{ formatMoney(linkage.coverage.unlinked_realtime_amount) }}（{{ formatPercent(linkage.coverage.unlinked_realtime_weight_pct, { signed: false }) }}）
          </p>
        </header>
        <ul class="linkage-unknown-list">
          <li
            v-for="bucket in linkage.unknown_breakdown"
            :key="bucket.key"
            class="linkage-unknown-item"
          >
            <div class="linkage-unknown-item__head">
              <span class="linkage-unknown-item__label">{{ bucket.label }}</span>
              <span class="font-numeric text-(--text-primary)">
                {{ bucket.count }} 只 · {{ formatPercent(bucket.weight_pct, { signed: false }) }}
              </span>
            </div>
            <p class="linkage-unknown-item__reason">
              {{ bucket.reason }}
            </p>
            <p class="linkage-unknown-item__codes font-numeric">
              ¥{{ formatMoney(bucket.amount) }} · {{ bucket.codes.join('、') }}
            </p>
          </li>
        </ul>
      </section>
    </div>
  </Drawer>
</template>

<style scoped>
.linkage-drawer {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.linkage-drawer__note {
  margin: 0;
  font-size: 12px;
  line-height: 18px;
  color: var(--text-secondary);
}

.linkage-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 14px;
  border-radius: var(--radius-container);
  background: var(--bg-surface);
}

.linkage-card__head h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 500;
  color: var(--text-primary);
}

.linkage-card__head p {
  margin: 4px 0 0;
  font-size: 12px;
  line-height: 18px;
  color: var(--text-secondary);
}

.linkage-dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  flex-shrink: 0;
}

.linkage-dot.is-live {
  color: var(--status-live);
}

.linkage-dot.is-warning {
  color: var(--status-warning);
}

.linkage-dot.is-muted {
  color: var(--text-tertiary);
}

.linkage-index-list,
.linkage-market-list,
.linkage-unknown-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.linkage-index-btn {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  min-height: 44px;
  border: 0;
  border-radius: var(--radius-control);
  background: var(--bg-elevated);
  text-align: left;
  cursor: pointer;
  touch-action: manipulation;
  color: inherit;
}

.linkage-index-btn:hover {
  background: var(--bg-elevated-hover);
}

.linkage-index-btn.is-active {
  box-shadow: inset 0 0 0 1px var(--border-subtle);
}

.linkage-index-btn__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.linkage-index-btn__title {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.linkage-index-btn__name {
  font-size: 14px;
  font-weight: 500;
  color: var(--text-primary);
}

.linkage-pill {
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--bg-surface);
  font-size: 12px;
  color: var(--text-secondary);
}

.linkage-index-btn__nums {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-shrink: 0;
}

.linkage-index-btn__pct {
  font-size: 13px;
  font-weight: 500;
}

.linkage-index-btn__weight {
  font-size: 13px;
  color: var(--text-primary);
}

.linkage-track {
  width: 100%;
}

.linkage-index-btn__meta {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 4px 12px;
  font-size: 12px;
  color: var(--text-secondary);
}

.linkage-warn-line {
  display: flex;
  align-items: center;
  gap: 5px;
  margin: 2px 0 0;
  font-size: 12px;
  line-height: 18px;
  color: var(--status-warning);
}

.linkage-fx-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.linkage-fx-item {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
  border-radius: var(--radius-control);
  background: var(--bg-elevated);
}

.linkage-fx-item__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.linkage-fx-item__pair {
  margin: 0;
  font-size: 14px;
  font-weight: 500;
  color: var(--text-primary);
}

.linkage-fx-item__rel {
  margin: 3px 0 0;
  font-size: 12px;
  line-height: 18px;
  color: var(--text-secondary);
}

.linkage-filter-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
  min-height: 44px;
  min-width: 44px;
  padding: 0 10px;
  border: 0;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  touch-action: manipulation;
}

.linkage-filter-chip:hover {
  background: var(--bg-surface-hover);
}

.linkage-fx-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.linkage-fx-box {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
}

.linkage-fx-box__label {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: var(--text-secondary);
}

.linkage-fx-box__val {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px;
  font-size: 14px;
}

.linkage-fx-box__val strong {
  font-weight: 500;
  color: var(--text-primary);
}

.linkage-fx-box__sub {
  font-size: 12px;
  color: var(--text-secondary);
}

.linkage-market-groups {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.linkage-market-group__title {
  margin: 0 0 4px;
  font-size: 12px;
  font-weight: 500;
  color: var(--text-secondary);
}

.linkage-market-group__note {
  margin: 0 0 8px;
  font-size: 12px;
  line-height: 18px;
  color: var(--text-tertiary);
}

.linkage-market-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border-radius: var(--radius-control);
  background: var(--bg-elevated);
}

.linkage-market-row__left {
  min-width: 0;
  flex: 1 1 auto;
}

.linkage-market-row__name-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.linkage-market-row__name {
  font-size: 14px;
  font-weight: 500;
  color: var(--text-primary);
}

.linkage-market-row__session {
  font-size: 12px;
  color: var(--text-secondary);
}

.linkage-market-row__sub {
  margin-top: 4px;
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  font-size: 12px;
  line-height: 18px;
  color: var(--text-secondary);
}

.linkage-market-row__right {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
  flex-shrink: 0;
}

.linkage-market-row__price {
  font-size: 14px;
  font-weight: 500;
  color: var(--text-primary);
}

.linkage-market-row__pct {
  font-size: 13px;
  font-weight: 500;
}

.linkage-mini-filter {
  margin-top: 2px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 44px;
  padding: 0 10px;
  border: 0;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: 12px;
  cursor: pointer;
  touch-action: manipulation;
}

.linkage-market-row__actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.linkage-trend-tabs {
  display: flex;
  align-items: center;
  gap: 6px;
  overflow-x: auto;
  overscroll-behavior-x: none;
  scrollbar-width: none;
  -webkit-overflow-scrolling: touch;
  padding-bottom: 2px;
}

.linkage-trend-tabs::-webkit-scrollbar {
  display: none;
}

.linkage-trend-tab {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex-shrink: 0;
  min-height: 44px;
  padding: 0 12px;
  border: 1px solid transparent;
  border-radius: var(--radius-control);
  background: var(--bg-elevated);
  color: var(--text-secondary);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  touch-action: manipulation;
}

.linkage-trend-tab:hover {
  background: var(--bg-elevated-hover);
  color: var(--text-primary);
}

.linkage-trend-tab.is-active {
  border-color: var(--brand-accent);
  background: var(--bg-surface);
  color: var(--text-primary);
}

.linkage-trend-tab__pct {
  font-size: 12px;
  font-weight: 400;
}

.linkage-trend-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px 12px;
}

.linkage-trend-title-group {
  min-width: 0;
}

.linkage-trend-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.linkage-trend-name {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
}

.linkage-trend-session {
  font-size: 12px;
  color: var(--text-secondary);
}

.linkage-trend-sub {
  margin: 3px 0 0;
  font-size: 12px;
  line-height: 18px;
  color: var(--text-secondary);
}

.linkage-trend-metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.linkage-trend-metric {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border-radius: var(--radius-control);
  background: var(--bg-elevated);
  color: var(--text-primary);
}

.linkage-trend-metric__label {
  font-size: 12px;
  color: var(--text-secondary);
}

.linkage-trend-metric__val {
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.linkage-trend-holdings {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-top: 8px;
  border-top: 1px solid var(--border-subtle);
}

.linkage-trend-holdings__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: var(--text-secondary);
}

.linkage-trend-holdings__hint {
  color: var(--text-tertiary);
}

.linkage-trend-holdings__list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.linkage-trend-holding-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  min-height: 44px;
  padding: 8px 10px;
  border: 0;
  border-radius: var(--radius-control);
  background: var(--bg-elevated);
  text-align: left;
  cursor: pointer;
  touch-action: manipulation;
}

.linkage-trend-holding-row:hover {
  background: var(--bg-elevated-hover);
}

.linkage-trend-holding-row__left {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.linkage-trend-holding-row__name {
  font-size: 13px;
  font-weight: 500;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.linkage-trend-holding-row__meta {
  font-size: 12px;
  color: var(--text-secondary);
}

.linkage-trend-holding-row__right {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
  font-size: 13px;
  font-weight: 500;
}

.linkage-mini-filter:hover {
  background: var(--bg-surface-hover);
  color: var(--text-primary);
}

.linkage-unknown-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px;
  border-radius: var(--radius-control);
  background: var(--bg-elevated);
}

.linkage-unknown-item__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
}

.linkage-unknown-item__label {
  font-weight: 500;
  color: var(--text-primary);
}

.linkage-unknown-item__reason,
.linkage-unknown-item__codes {
  margin: 0;
  font-size: 12px;
  line-height: 18px;
  color: var(--text-secondary);
}

:root:not([data-theme="dark"]) .linkage-card {
  background: var(--bg-canvas);
}

:root:not([data-theme="dark"]) .linkage-index-btn,
:root:not([data-theme="dark"]) .linkage-fx-item,
:root:not([data-theme="dark"]) .linkage-market-row,
:root:not([data-theme="dark"]) .linkage-unknown-item,
:root:not([data-theme="dark"]) .linkage-trend-tab,
:root:not([data-theme="dark"]) .linkage-trend-metric,
:root:not([data-theme="dark"]) .linkage-trend-holding-row {
  background: var(--bg-surface);
}

:root:not([data-theme="dark"]) .linkage-fx-box,
:root:not([data-theme="dark"]) .linkage-filter-chip,
:root:not([data-theme="dark"]) .linkage-mini-filter,
:root:not([data-theme="dark"]) .linkage-pill {
  background: var(--bg-canvas);
}

@media (max-width: 520px) {
  .linkage-fx-grid {
    grid-template-columns: 1fr;
  }

  .linkage-trend-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
