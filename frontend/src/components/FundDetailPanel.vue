<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { AlertTriangle, ChevronRight, X } from '@lucide/vue'

import {
  fetchFundIntradayCurve,
  fetchFundOfficialProfit,
  fetchFundPerformance,
} from '@/api/client'
import {
  PERFORMANCE_BENCHMARK_OPTIONS,
  PERFORMANCE_BENCHMARKS,
  type DisplaySession,
  type FundDossierResponse,
  type FundPerformanceResponse,
  type HoldingRow,
  type IntradayCurveResponse,
  type MarketSessionStatus,
  type OfficialDailyProfitResponse,
  type SelectedBenchmarkCode,
} from '@/api/types'
import EmptyState from '@/components/EmptyState.vue'
import FundCurveChart from '@/components/FundCurveChart.vue'
import FundDossierSection from '@/components/FundDossierSection.vue'
import Button from '@/components/ui/Button.vue'
import { sourceDisplayName } from '@/shared/dataStatus'
import {
  formatBeijingDateTime,
  formatDateTime,
  quoteSnapshotLabel,
  formatMoney,
  formatMonthDay,
  formatNav,
  formatPercent,
  signedMoney,
  signedState,
  valueStateClass,
} from '@/shared/formatters'
import {
  CDB_CURVE_ESTIMATE_SOURCE,
  accuracyReason,
  navTrackingReason,
  kindLabel,
  measurementReasons,
  rowEstimateView,
  rowValuationView,
} from '@/shared/todayProfit'
import { intradaySessionType } from '@/shared/tradingSession'
import { chartColors } from '@/theme'

const props = defineProps<{
  fund: HoldingRow | null
  displaySession?: DisplaySession | null
  todayDate?: string | null
  marketSessionStatus?: MarketSessionStatus | null
}>()

const emit = defineEmits<{
  'show-check': []
  'analyze-fund': [code: string]
  'open-fund': [payload: { code: string; name: string }]
}>()

const loadedDossier = ref<FundDossierResponse | null>(null)
const isUnheldLookup = computed(() => Boolean(props.fund?.is_unheld_lookup))
const effectiveLinkage = computed(() => (
  props.fund?.market_linkage ?? loadedDossier.value?.market_linkage ?? null
))

const detailTabs = computed(() => isUnheldLookup.value
  ? ['走势概览', '基金档案']
  : ['走势概览', '收益核对', '基金档案'])
const detailTab = ref('走势概览')
const tabBar = ref<HTMLElement | null>(null)
const checking = computed(() => detailTab.value === '收益核对' || !props.fund?.is_fund_asset)
const activeCurveTab = ref<'performance' | 'intraday'>('intraday')
const performanceRange = ref<FundPerformanceResponse['range']>('3m')
const selectedBenchmark = ref<SelectedBenchmarkCode>('')
const performance = ref<FundPerformanceResponse | null>(null)
const intradayCurve = ref<IntradayCurveResponse | null>(null)
const performanceLoading = ref(false)
let pendingPerformance: { range: FundPerformanceResponse['range']; benchmark: SelectedBenchmarkCode } | null = null
let benchmarkChosen = false
const intradayLoading = ref(false)
const performanceError = ref<string | null>(null)
const intradayError = ref<string | null>(null)
const performanceCache = new Map<string, FundPerformanceResponse>()
const officialProfit = ref<OfficialDailyProfitResponse | null>(null)
const officialProfitLoading = ref(false)
const officialProfitError = ref<string | null>(null)
const curveHintVisible = ref(false)
const readoutHost = ref<HTMLElement | null>(null)
const activeReadout = ref<'main' | 'official'>('main')
const compact = ref(false)

onMounted(() => {
  const media = window.matchMedia('(max-width: 768px)')
  const sync = () => { compact.value = media.matches }
  sync()
  media.addEventListener('change', sync)
  onBeforeUnmount(() => media.removeEventListener('change', sync))
})

const performanceRanges: Array<{ value: FundPerformanceResponse['range']; label: string }> = [
  { value: '1m', label: '近1月' },
  { value: '3m', label: '近3月' },
  { value: '6m', label: '近6月' },
  { value: '1y', label: '近1年' },
  { value: '3y', label: '近3年' },
]

const performanceSeries = computed(() => {
  if (!performance.value) return []
  const series = [
    {
      name: '本基金',
      color: chartColors.fund,
      points: performance.value.points.map((point) => ({ x: point.date, y: point.return_pct })),
    },
  ]
  if (performance.value.benchmark) {
    series.push({
      name: performance.value.benchmark.name,
      color: chartColors.benchmark,
      points: performance.value.benchmark.points.map((point) => ({
        x: point.date,
        y: point.return_pct,
      })),
    })
  }
  return series
})

const intradaySeries = computed(() => {
  if (!intradayCurve.value?.points.length) return []
  return [
    {
      name: '分时估值',
      sourceLabel: sourceDisplayName(intradayCurve.value.source, true),
      color: chartColors.fund,
      points: intradayCurve.value.points.map((point) => ({
        x: point.datetime || point.time,
        y: point.estimated_return_pct,
        nav: point.estimated_nav,
      })),
    },
  ]
})

const intradayDateLabel = computed(() => {
  if (!intradayCurve.value) return ''
  const dates = Array.from(
    new Set(intradayCurve.value.points.map((p) => p.date).filter((d): d is string => Boolean(d)))
  ).sort()
  if (dates.length > 1) return `${dates[0]} ~ ${dates[dates.length - 1]}`
  if (dates.length === 1) return dates[0]
  return intradayCurve.value.date
})

/** 分时数据不是今天时为最近交易日回放，显式标注，不冒充当日盘中。 */
const intradayIsLatestSession = computed(() => {
  const curve = intradayCurve.value
  if (!curve?.points.length) return false
  const pointDates = curve.points.map((p) => p.date).filter((d): d is string => Boolean(d))
  if (!pointDates.length) return false
  const latestPointDate = pointDates.reduce((a, b) => (a > b ? a : b))
  return latestPointDate !== curve.date
})

const officialProfitSeries = computed(() => {
  const items = officialProfit.value?.items ?? []
  if (!items.length) return []
  return [
    {
      name: '已记录日期合计',
      color: chartColors.fund,
      points: items.map((item) => ({
        x: item.nav_date,
        y: item.cumulative_profit,
      })),
    },
  ]
})

const mainReadoutTarget = computed(() => {
  const series = activeCurveTab.value === 'intraday' ? intradaySeries.value : performanceSeries.value
  return compact.value && activeReadout.value === 'main' && (series[0]?.points.length ?? 0) > 1
    ? readoutHost.value : null
})

const officialReadoutTarget = computed(() => (
  compact.value && activeReadout.value === 'official' && (officialProfitSeries.value[0]?.points.length ?? 0) > 1
    ? readoutHost.value : null
))

const officialProfitDaysDesc = computed(() => (
  [...(officialProfit.value?.items ?? [])].reverse()
))

const valuationView = computed(() => (
  props.fund
    ? rowValuationView(props.fund, props.displaySession, props.todayDate, {
        marketSessionStatus: props.marketSessionStatus,
      })
    : null
))

const detailChangeTitle = computed(() => {
  const view = valuationView.value
  if (!view) return '今日变动'
  if (view.bucket === 'updated_verified') return '今日已核对'
  if (view.bucket === 'updated_pending') return '官方测算 · 待核对'
  if (view.bucket === 'estimate') return '今日预估'
  if (props.displaySession?.mode === 'latest_official' && props.displaySession.date) {
    return `${formatMonthDay(props.displaySession.date)} ${view.isEstimatedAmount ? '测算收益' : '收益'}`
  }
  return '今日变动'
})

const estimateView = computed(() => (
  props.fund ? rowEstimateView(props.fund) : null
))

async function loadPerformance(
  range = performanceRange.value,
  benchmark = selectedBenchmark.value,
): Promise<void> {
  const code = props.fund?.code
  if (!code) return
  const key = `${code}:${range}:${benchmark}`
  // 加载期间沿用已展示的区间、图例和曲线。即使切回缓存，也要让此前的请求失效。
  const request = { range, benchmark }
  pendingPerformance = request
  performanceLoading.value = true
  performanceError.value = null
  try {
    const payload = performanceCache.get(key) ?? await fetchFundPerformance(code, range, benchmark)
    if (pendingPerformance !== request || props.fund?.code !== code) return
    if (!benchmark || payload.benchmark) performanceCache.set(key, payload)
    performance.value = payload
    performanceRange.value = range
    selectedBenchmark.value = benchmark
  } catch (caught) {
    if (pendingPerformance === request) {
      performanceError.value = caught instanceof Error ? caught.message : '加载历史业绩失败'
    }
  } finally {
    if (pendingPerformance === request) {
      pendingPerformance = null
      performanceLoading.value = false
    }
  }
}

async function loadIntradayCurve(): Promise<void> {
  const code = props.fund?.code
  if (!code) return
  intradayLoading.value = true
  intradayError.value = null
  try {
    const payload = await fetchFundIntradayCurve(code)
    if (props.fund?.code !== code) return
    intradayCurve.value = payload
  } catch (caught) {
    if (props.fund?.code !== code) return
    intradayError.value = caught instanceof Error ? caught.message : '加载盘中走势失败'
  } finally {
    if (props.fund?.code === code) intradayLoading.value = false
  }
}

async function loadOfficialProfit(): Promise<void> {
  const row = props.fund
  const code = row?.code
  if (!code || !row.is_fund_asset) {
    officialProfit.value = null
    officialProfitError.value = null
    officialProfitLoading.value = false
    return
  }
  officialProfitLoading.value = true
  officialProfitError.value = null
  try {
    const payload = await fetchFundOfficialProfit(code)
    if (props.fund?.code === code) officialProfit.value = payload
  } catch (caught) {
    if (props.fund?.code === code) {
      officialProfit.value = null
      officialProfitError.value = caught instanceof Error ? caught.message : '加载官方日收益失败'
    }
  } finally {
    if (props.fund?.code === code) officialProfitLoading.value = false
  }
}

function formatDisclosureRule(rule?: string | null): string {
  if (!rule) return '规则待核验'
  if (rule === 'cn_same_day_night') return '境内当日夜间披露（19:00 - 24:00）'
  if (rule === 'qdii_next_day_night') return 'QDII 次日夜间披露（T+1 19:00 - 24:00）'
  if (rule === 'cash_daily') return '按日收益结算'
  if (rule === 'unknown_rule') return '规则待核验'
  return rule
}

function defaultBenchmarkForRow(row: HoldingRow): SelectedBenchmarkCode {
  const linkageCode = row.market_linkage?.default_perf_benchmark?.trim() || ''
  if (linkageCode && PERFORMANCE_BENCHMARKS.some((item) => item.code === linkageCode)) {
    return linkageCode as SelectedBenchmarkCode
  }
  const mapped = row.benchmark_code?.trim() || ''
  if (PERFORMANCE_BENCHMARKS.some((item) => item.code === mapped)) {
    return mapped as SelectedBenchmarkCode
  }
  return ''
}

const performanceRelativeSummary = computed(() => {
  const perf = performance.value
  const linkage = props.fund?.market_linkage
  if (!perf?.benchmark || perf.benchmark.code !== selectedBenchmark.value) return null
  // 接口已按共同首尾日归一，文字和图例直接复用相同的期末读数。
  const fundReturn = perf.points[perf.points.length - 1]?.return_pct
  const bmReturn = perf.benchmark.points[perf.benchmark.points.length - 1]?.return_pct
  if (fundReturn == null || bmReturn == null) return null
  const isDefaultMatched = perf.benchmark.code === linkage?.default_perf_benchmark
  const eligible = Boolean(linkage?.excess_return_eligible && isDefaultMatched)
  const diff = eligible ? Number((fundReturn - bmReturn).toFixed(2)) : null
  return {
    startDate: perf.start_date,
    endDate: perf.end_date,
    fundReturn,
    bmReturn,
    bmName: perf.benchmark.name,
    eligible,
    diff,
    note: isDefaultMatched
      ? (linkage?.excess_return_note ?? null)
      : '自选对比基准仅供参考，未按汇率或复合权重折算',
  }
})

function formatLinkagePrice(value: number | null, decimals = 2): string {
  if (value == null) return '—'
  return value.toLocaleString('zh-CN', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })
}

function linkageDotClass(item: { status: string; session_status: string }): string {
  if (item.status === 'failed' || item.status === 'stale' || item.status === 'missing') {
    return 'is-warning'
  }
  if (item.session_status === 'trading') return 'is-live'
  return 'is-muted'
}

function linkageRoleLabel(role: string, trackingKind: string, weightPct: number | null): string {
  const weight = weightPct != null ? ` ${weightPct}%` : ''
  if (role === 'eod_reference') return `日终基准${weight}`
  const prefix = trackingKind === 'passive_track' ? '被动跟踪' : '主动基准'
  if (role === 'secondary') return `次基准${weight}`
  return `${prefix}${weight}`
}

function resetDetail(): void {
  loadedDossier.value = null
  performance.value = null
  intradayCurve.value = null
  officialProfit.value = null
  performanceError.value = null
  intradayError.value = null
  officialProfitError.value = null
  performanceLoading.value = false
  pendingPerformance = null
  benchmarkChosen = false
  intradayLoading.value = false
  officialProfitLoading.value = false
}

function defaultCurveTabForRow(row: HoldingRow): 'performance' | 'intraday' {
  if (row.is_unheld_lookup) return 'performance'
  // 休市、周末或无盘中分时估值时，直接落到「历史业绩」趋势图；交易时段有实时估值时默认「分时估值」。
  if (props.marketSessionStatus === 'trading' && row.estimated_status === 'available') {
    return 'intraday'
  }
  return 'performance'
}

function openDetail(row: HoldingRow): void {
  if (!row.is_fund_asset || !detailTabs.value.includes(detailTab.value)) detailTab.value = '走势概览'
  activeReadout.value = checking.value ? 'official' : 'main'
  selectedBenchmark.value = defaultBenchmarkForRow(row)
  activeCurveTab.value = defaultCurveTabForRow(row)
  resetDetail()
  curveHintVisible.value = false
  if (row.is_fund_asset && window.matchMedia('(max-width: 768px)').matches) {
    try {
      const key = 'fund-analysis:curve-touch-hint-seen'
      curveHintVisible.value = localStorage.getItem(key) !== '1'
      if (curveHintVisible.value) localStorage.setItem(key, '1')
    } catch (error) {
      console.warn('无法保存曲线操作提示状态', error)
    }
  }
  if (row.is_fund_asset) {
    if (activeCurveTab.value === 'performance') void loadPerformance()
    else void loadIntradayCurve()
    if (!row.is_unheld_lookup) void loadOfficialProfit()
  }
}

function onDossierLoaded(dossier: FundDossierResponse): void {
  if (props.fund?.code !== dossier.code) return
  loadedDossier.value = dossier
  if (!benchmarkChosen && !selectedBenchmark.value && dossier.market_linkage?.default_perf_benchmark) {
    const bm = dossier.market_linkage.default_perf_benchmark
    if (PERFORMANCE_BENCHMARKS.some((item) => item.code === bm)) {
      if (activeCurveTab.value === 'performance' || performance.value || pendingPerformance) {
        void loadPerformance(pendingPerformance?.range, bm as SelectedBenchmarkCode)
      } else {
        selectedBenchmark.value = bm as SelectedBenchmarkCode
      }
    }
  }
}

watch(
  () => props.fund?.code,
  (code, previousCode) => {
    if (!props.fund) {
      resetDetail()
      return
    }
    if (code !== previousCode) openDetail(props.fund)
  },
  { immediate: true },
)

watch(
  () => props.fund,
  (fund, previous) => {
    if (!fund?.is_fund_asset || fund.is_unheld_lookup || !previous) return
    if (previous.code !== fund.code || previous === fund) return
    void loadOfficialProfit()
  },
)

function selectDetailTab(tab: string) {
  detailTab.value = tab
  activeReadout.value = checking.value ? 'official' : 'main'
}

function openCheck() {
  selectDetailTab('收益核对')
  emit('show-check')
  void nextTick(() => tabBar.value?.querySelector<HTMLButtonElement>('[aria-pressed="true"]')?.focus({ preventScroll: true }))
}

function selectPerformanceRange(range: FundPerformanceResponse['range']): void {
  if ((pendingPerformance?.range ?? performanceRange.value) === range) return
  void loadPerformance(range, pendingPerformance?.benchmark)
}

function selectBenchmark(code: string): void {
  const next = code as SelectedBenchmarkCode
  benchmarkChosen = true
  if (pendingPerformance?.benchmark === next) return
  if (!pendingPerformance && selectedBenchmark.value === next && (!next || performance.value?.benchmark)) return
  void loadPerformance(pendingPerformance?.range, next)
}

function selectCurveTab(value: string): void {
  activeReadout.value = 'main'
  activeCurveTab.value = value === 'performance' ? 'performance' : 'intraday'
  if (activeCurveTab.value === 'performance' && performance.value === null) {
    void loadPerformance()
  } else if (activeCurveTab.value === 'intraday' && intradayCurve.value === null) {
    void loadIntradayCurve()
  }
}
</script>

<template>
  <div
    v-if="fund"
    class="fund-detail-panel flex flex-col gap-4"
  >
    <div
      v-if="isUnheldLookup"
      class="metric-band"
    >
      <div class="metric-band__item">
        <div class="metric-band__label">
          最新官方净值
        </div>
        <div class="metric-band__value font-numeric">
          {{ formatNav(loadedDossier?.basic.latest_nav ?? fund.latest_nav) }}
        </div>
        <div class="metric-band__sub font-numeric">
          {{ loadedDossier?.basic.nav_date ? `净值日 ${formatMonthDay(loadedDossier.basic.nav_date)}` : '加载公开净值中' }}
        </div>
      </div>
      <div class="metric-band__item">
        <div class="metric-band__label">
          官方日涨跌
        </div>
        <div
          class="metric-band__value font-numeric"
          :class="valueStateClass(signedState(loadedDossier?.basic.daily_return_pct ?? fund.daily_return_pct))"
        >
          {{ formatPercent(loadedDossier?.basic.daily_return_pct ?? fund.daily_return_pct) }}
        </div>
        <div class="metric-band__sub">
          {{ loadedDossier?.basic.fund_category_label || '公开档案查询' }}
        </div>
      </div>
      <div class="metric-band__item">
        <div class="metric-band__label">
          年化运作费
        </div>
        <div class="metric-band__value font-numeric">
          {{ loadedDossier?.fees.total_annual_fee_pct != null ? `${loadedDossier.fees.total_annual_fee_pct.toFixed(2)}%` : '—' }}
        </div>
        <div class="metric-band__sub font-numeric">
          {{ loadedDossier?.basic.fund_size_billion != null ? `规模 ${loadedDossier.basic.fund_size_billion.toFixed(2)} 亿` : '规模待补齐' }}
        </div>
      </div>
      <div class="metric-band__item">
        <div class="metric-band__label">
          申购状态
        </div>
        <div class="metric-band__value">
          {{ loadedDossier?.basic.purchase_status || '—' }}
        </div>
        <div class="metric-band__sub font-numeric">
          {{ loadedDossier?.basic.daily_limit_text || '以支付宝下单页为准' }}
        </div>
      </div>
    </div>
    <div
      v-else
      class="metric-band held-metrics"
    >
      <div class="metric-band__item">
        <div class="metric-band__label">
          {{ detailChangeTitle }}
        </div>
        <div
          class="metric-band__value"
          :class="valuationView && valuationView.amount != null ? (valuationView.amount === 0 ? 'value-muted' : valueStateClass(signedState(valuationView.amount), valuationView.amountToneLevel)) : 'value-muted'"
        >
          {{ signedMoney(valuationView?.amount) }}
        </div>
        <div class="metric-band__sub">
          <span>{{ valuationView?.statusLabel }}</span>
          <span v-if="valuationView?.statusSubLabel"> · {{ valuationView.statusSubLabel }}</span>
        </div>
      </div>
      <div class="metric-band__item">
        <div class="metric-band__label">
          持仓金额
        </div>
        <div class="metric-band__value">
          <span class="currency-symbol">¥</span>{{ formatMoney(fund.amount) }}
        </div>
        <div class="metric-band__sub">
          <span v-if="fund.amount_nav_date">金额净值日 {{ formatMonthDay(fund.amount_nav_date) }}</span>
          <span v-else>金额基准日未记录</span>
        </div>
      </div>
      <div class="metric-band__item">
        <div class="metric-band__label">
          持有收益
        </div>
        <div
          class="metric-band__value"
          :class="valueStateClass(fund.holding_profit_state, 'muted')"
        >
          {{ signedMoney(fund.holding_profit) }}
        </div>
        <div
          class="metric-band__sub"
          :class="valueStateClass(fund.holding_profit_rate_state, 'muted')"
        >
          <span v-if="fund.holding_profit_rate != null">{{ formatPercent(fund.holding_profit_rate) }}</span>
          <span v-if="fund.holding_profit_amount_source === 'confirmed_nav_ratio'"> 净值日 {{ fund.amount_nav_date }}</span>
          <template v-else-if="fund.holding_profit_amount_source === 'imported_snapshot'">
            {{ fund.profit_source }}
            <span v-if="fund.profit_snapshot_date && !fund.profit_source?.includes(fund.profit_snapshot_date)">{{ fund.profit_snapshot_date }}</span>
          </template>
          <span v-else-if="fund.profit_snapshot_date">{{ fund.profit_snapshot_date }}</span>
          <span v-if="fund.holding_profit_conflict"> · 口径冲突</span>
        </div>
      </div>
    </div>
    <div
      v-if="fund.is_fund_asset"
      ref="tabBar"
      class="detail-tabs"
    >
      <button
        v-for="tab in detailTabs"
        :key="tab"
        type="button"
        :aria-pressed="detailTab === tab"
        @click="selectDetailTab(tab)"
      >
        {{ tab }}
      </button>
      <Button
        v-if="!isUnheldLookup"
        variant="outline"
        size="compact"
        class="ml-auto!"
        @click="emit('analyze-fund', fund.code)"
      >
        分析这只
      </Button>
    </div>
    <div
      v-if="checking && fund.holding_profit_conflict"
      class="alert-banner alert-banner--warn"
    >
      <AlertTriangle
        class="h-4 w-4 shrink-0"
        :stroke-width="1.75"
      />
      <span>持有收益按记录成本测算，持有收益率来自导入值，两者口径不一致，未改成本。</span>
    </div>
    <section
      v-if="fund.is_fund_asset && detailTab === '走势概览'"
      class="fund-detail-panel__curve-scope flex flex-col gap-4"
    >
      <div class="curve-options">
        <div class="segmented-control">
          <button
            type="button"
            :class="['segmented-item', activeCurveTab === 'intraday' ? 'segmented-item--active' : '']"
            @click="selectCurveTab('intraday')"
          >
            分时估值
          </button>
          <button
            type="button"
            :class="['segmented-item', activeCurveTab === 'performance' ? 'segmented-item--active' : '']"
            @click="selectCurveTab('performance')"
          >
            历史业绩
          </button>
        </div>
        <span
          v-if="activeCurveTab === 'intraday' && intradayCurve?.points.length"
          class="font-numeric text-[12px] text-(--text-secondary)"
        >
          {{ sourceDisplayName(intradayCurve.source, true) }} · {{ intradayDateLabel }}<template v-if="intradayIsLatestSession"> 回放</template>
        </span>
        <span
          v-else-if="activeCurveTab === 'performance' && performance"
          class="text-[12px] text-(--text-secondary)"
        >
          {{ performance.nav_basis === 'unit_nav' ? '东方财富 · 单位净值（不含分红）' : sourceDisplayName(performance.source) }} · {{ performance.start_date }} 至 {{ performance.end_date }}
          <template v-if="performance.warnings?.some(message => message.includes('历史更新失败，沿用缓存'))">
            · 更新失败，沿用缓存
          </template>
        </span>
      </div>

      <div
        v-if="curveHintVisible"
        class="curve-touch-hint"
      >
        <span>按住曲线可查看任意时间点</span>
        <button
          type="button"
          aria-label="关闭曲线操作提示"
          @click="curveHintVisible = false"
        >
          <X
            class="h-4 w-4"
            :stroke-width="1.75"
          />
        </button>
      </div>

      <div
        ref="readoutHost"
        class="fund-detail-panel__readout"
      />
      <section class="fund-detail-panel__curve-section flex flex-col gap-4">
        <div
          v-if="activeCurveTab === 'intraday'"
          class="space-y-3"
        >
          <div
            v-if="intradayLoading"
            class="skeleton skeleton--block loading-state [--skeleton-min-height:14rem]"
            role="status"
          >
            拉取盘中分时
          </div>
          <div
            v-else-if="intradayError"
            class="alert-banner alert-banner--error"
          >
            {{ intradayError }}
          </div>
          <FundCurveChart
            v-else-if="intradayCurve && intradaySeries.length"
            :series="intradaySeries"
            x-mode="time"
            :session-type="intradaySessionType(fund, intradayCurve.points)"
            :time-ranges="intradayCurve.time_ranges"
            :readout-target="mainReadoutTarget"
            @inspect="activeReadout = 'main'"
          />
          <EmptyState
            v-else
            title="暂无分时估值数据"
          />
        </div>

        <div
          v-else
          class="space-y-3"
        >
          <div
            v-if="performanceLoading && !performance"
            class="skeleton skeleton--block loading-state [--skeleton-min-height:14rem]"
            role="status"
          >
            加载历史业绩
          </div>
          <div
            v-else-if="performanceError && !performanceSeries.length"
            class="alert-banner alert-banner--error"
          >
            {{ performanceError }}
          </div>
          <FundCurveChart
            v-else-if="performanceSeries.length"
            :series="performanceSeries"
            x-mode="date"
            :benchmark-options="PERFORMANCE_BENCHMARK_OPTIONS"
            :benchmark-code="selectedBenchmark"
            :refreshing="performanceLoading"
            :readout-target="mainReadoutTarget"
            @inspect="activeReadout = 'main'"
            @update:benchmark-code="selectBenchmark"
          >
            <template #toolbar-prefix>
              <div class="text-filters">
                <button
                  v-for="item in performanceRanges"
                  :key="item.value"
                  type="button"
                  class="text-filter ui-press"
                  :aria-pressed="performanceRange === item.value"
                  :class="performanceRange === item.value ? 'is-active' : ''"
                  @click="selectPerformanceRange(item.value)"
                >
                  {{ item.label }}
                </button>
              </div>
            </template>
          </FundCurveChart>
          <EmptyState
            v-else
            title="暂无历史业绩数据"
          />
          <div
            v-if="performanceRelativeSummary"
            class="linkage-relative-bar"
          >
            <div class="linkage-relative-bar__row font-numeric">
              <span>{{ formatMonthDay(performanceRelativeSummary.startDate) }} 至 {{ formatMonthDay(performanceRelativeSummary.endDate) }} · 本基金 {{ formatPercent(performanceRelativeSummary.fundReturn) }} · {{ performanceRelativeSummary.bmName }} {{ formatPercent(performanceRelativeSummary.bmReturn) }}</span>
              <span
                v-if="performanceRelativeSummary.eligible && performanceRelativeSummary.diff != null"
                :class="valueStateClass(signedState(performanceRelativeSummary.diff))"
              >
                相对基准 {{ performanceRelativeSummary.diff > 0 ? '+' : '' }}{{ performanceRelativeSummary.diff.toFixed(2) }} 百分点
              </span>
            </div>
            <p
              v-if="performanceRelativeSummary.note"
              class="linkage-relative-bar__note"
            >
              {{ performanceRelativeSummary.note }}
            </p>
          </div>
        </div>
      </section>
    </section>

    <button
      v-if="fund.is_fund_asset && !isUnheldLookup && detailTab === '走势概览'"
      type="button"
      class="check-link"
      @click="openCheck"
    >
      收益核对
      <span
        class="ml-auto! text-right text-[13px] text-(--text-secondary)"
        :class="{ 'text-(--status-warning)!': valuationView?.isPendingVerify }"
      >
        {{ fund.nav_tracking?.status === 'blocked' ? navTrackingReason(fund.nav_tracking.reason) : valuationView?.statusLabel }}
      </span>
      <ChevronRight class="size-4 shrink-0" />
    </button>
    <section
      v-if="detailTab === '走势概览' && fund.is_fund_asset && effectiveLinkage"
      class="detail-linkage-section"
      aria-label="关联行情与日期对照"
    >
      <div class="detail-linkage-section__header">
        <h3 class="detail-linkage-section__title">
          关联行情与日期对照
        </h3>
        <span class="detail-linkage-section__badge">
          {{
            effectiveLinkage.status === 'linked'
              ? '已核验关联基准'
              : effectiveLinkage.status === 'eod_only'
                ? '仅日终收盘（非盘中）'
                : '实时指数未知'
          }}
        </span>
      </div>

      <div
        v-if="effectiveLinkage.components.length"
        class="detail-linkage-list"
      >
        <article
          v-for="comp in effectiveLinkage.components"
          :key="comp.symbol"
          class="detail-linkage-item"
        >
          <div class="detail-linkage-item__top">
            <div class="detail-linkage-item__title">
              <span
                class="detail-linkage-dot"
                :class="linkageDotClass(comp)"
              />
              <span class="detail-linkage-item__name">{{ comp.name }}</span>
              <span class="detail-linkage-item__role font-numeric">
                {{ linkageRoleLabel(comp.role, comp.tracking_kind, comp.weight_pct) }}
              </span>
            </div>
            <div class="detail-linkage-item__nums font-numeric">
              <span class="detail-linkage-item__price">{{ formatLinkagePrice(comp.last_price, comp.decimals) }}</span>
              <span
                class="detail-linkage-item__pct"
                :class="valueStateClass(comp.status !== 'fresh' ? 'muted' : signedState(comp.change_pct))"
              >{{ formatPercent(comp.change_pct) }}</span>
            </div>
          </div>
          <div class="detail-linkage-item__meta font-numeric">
            <span v-if="comp.date_alignment.relation === 'market_ahead' && comp.quote_cadence !== 'eod'">
              交易日 {{ formatMonthDay(comp.trade_date) }} · 基金最新净值 {{ formatMonthDay(comp.date_alignment.fund_nav_date) }}
            </span>
            <span v-else>{{ comp.date_alignment.label }}</span>
            <span>
              {{ comp.session_label }}
              <template v-if="comp.quote_cadence !== 'eod' && comp.quoted_at"> · 北京时间 {{ formatBeijingDateTime(comp.quoted_at, '—') }}</template>
              · {{ sourceDisplayName(comp.source, true) }}
            </span>
          </div>
          <p class="detail-linkage-item__note">
            {{ comp.note }}
          </p>
          <p
            v-if="comp.warning"
            class="detail-linkage-item__warn"
          >
            {{ quoteSnapshotLabel(comp) }} · {{ comp.warning }}
          </p>
        </article>
      </div>

      <p
        v-else
        class="detail-linkage-unknown"
      >
        {{ effectiveLinkage.unknown_reason || '暂无公开免费行情源，保留未知' }}
      </p>

      <div
        v-if="effectiveLinkage.fx_references.length"
        class="detail-linkage-fx-wrap"
      >
        <div
          v-for="fx in effectiveLinkage.fx_references"
          :key="fx.currency"
          class="detail-linkage-fx"
        >
          <div class="detail-linkage-fx__head">
            <span class="detail-linkage-fx__pair">{{ fx.pair }} 必要汇率参考</span>
            <span class="detail-linkage-fx__role">{{ fx.role === 'primary' ? '主要折算' : '次要折算' }}</span>
          </div>
          <div class="detail-linkage-fx__grid font-numeric">
            <div class="detail-linkage-fx__cell">
              <span class="detail-linkage-fx__label">09:15 中间价</span>
              <span class="detail-linkage-fx__val">
                {{ formatLinkagePrice(fx.parity.last_price, fx.parity.decimals) }}
                <em :class="valueStateClass(fx.parity.status !== 'fresh' ? 'muted' : signedState(fx.parity.change_pct))">
                  {{ formatPercent(fx.parity.change_pct) }}
                </em>
              </span>
              <span class="detail-linkage-fx__time">
                {{ fx.parity.quoted_at ? formatBeijingDateTime(fx.parity.quoted_at, '—') : '未记录' }} · {{ sourceDisplayName(fx.parity.source, true) }}
              </span>
              <span
                v-if="fx.parity.warning"
                class="detail-linkage-item__warn"
              >{{ quoteSnapshotLabel(fx.parity) }} · {{ fx.parity.warning }}</span>
            </div>
            <div class="detail-linkage-fx__cell">
              <span class="detail-linkage-fx__label">离岸参考</span>
              <span class="detail-linkage-fx__val">
                {{ formatLinkagePrice(fx.spot.last_price, fx.spot.decimals) }}
                <em :class="valueStateClass(fx.spot.status !== 'fresh' ? 'muted' : signedState(fx.spot.change_pct))">
                  {{ formatPercent(fx.spot.change_pct) }}
                </em>
              </span>
              <span class="detail-linkage-fx__time">
                {{ fx.spot.quoted_at ? formatBeijingDateTime(fx.spot.quoted_at, '—') : '未记录' }} · {{ sourceDisplayName(fx.spot.source, true) }}
              </span>
              <span
                v-if="fx.spot.warning"
                class="detail-linkage-item__warn"
              >{{ quoteSnapshotLabel(fx.spot) }} · {{ fx.spot.warning }}</span>
            </div>
          </div>
          <p class="detail-linkage-item__note">
            {{ fx.note }}
          </p>
        </div>
      </div>
    </section>

    <!-- 公开净值、费率与关联行情也依赖档案加载结果，切换标签保留试算输入。 -->
    <FundDossierSection
      v-if="fund.is_fund_asset"
      v-show="detailTab === '基金档案'"
      :key="fund.code"
      :code="fund.code"
      :is-held="!isUnheldLookup"
      @open-fund="emit('open-fund', $event)"
      @dossier-loaded="onDossierLoaded"
    />

    <section
      v-if="checking && fund.is_fund_asset"
      class="profit-section"
    >
      <h3 class="profit-section__title">
        按收益归属日核对
      </h3>
      <div class="profit-section__row">
        <span class="profit-section__date">今日 {{ todayDate }}</span>
        <span class="profit-section__amount">{{ signedMoney(fund.today_profit.amount) }}</span>
      </div>
      <p class="profit-section__empty">
        {{ fund.today_profit.source === 'eastmoney_lsjz_confirmed_basis' && fund.today_profit.amount != null
          ? '官方净值已核对'
          : measurementReasons(fund.today_profit).join('、') || kindLabel(fund.today_profit.kind, fund.today_profit.included) }}
      </p>
      <div
        v-if="fund.nav_tracking?.latest && fund.nav_tracking.status === 'ready' && fund.nav_tracking.latest.nav_date !== todayDate"
        class="profit-section__row"
      >
        <span class="profit-section__date">最近核对 {{ fund.nav_tracking.latest.nav_date }}</span>
        <span class="profit-section__amount">{{ signedMoney(Number(fund.nav_tracking.latest.daily_profit)) }}</span>
      </div>
      <template v-if="fund.imported_daily_profit">
        <div class="profit-section__row">
          <span class="profit-section__date">导入 {{ fund.imported_daily_profit.return_date || '日期未记录' }}</span>
          <span class="profit-section__amount">{{ signedMoney(fund.imported_daily_profit.amount) }}</span>
        </div>
        <p class="profit-section__empty">
          {{ fund.imported_daily_profit.source || '来源未记录' }} · 不计入今日收益
        </p>
      </template>
    </section>

    <section
      v-if="checking && fund.nav_tracking"
      class="profit-section"
    >
      <h3 class="profit-section__title">
        确认基准净值更新
      </h3>
      <p class="profit-section__empty">
        {{ fund.nav_tracking.nav_date ?? '日期待确认' }} · ¥{{ formatMoney(Number(fund.nav_tracking.amount)) }}
        <template v-if="fund.nav_tracking.nav">
          · 单位净值 {{ fund.nav_tracking.nav }}
        </template>
      </p>
      <p
        v-if="fund.nav_tracking.status === 'blocked'"
        class="text-[12px] text-(--status-warning)"
      >
        {{ navTrackingReason(fund.nav_tracking.reason) }}
      </p>
      <div
        v-for="item in [...(officialProfit?.confirmed_nav?.items ?? [])].reverse()"
        :key="item.nav_date"
        class="profit-section__row"
      >
        <span class="profit-section__date">{{ item.nav_date }}</span>
        <span class="profit-section__amount">¥{{ formatMoney(Number(item.amount)) }} · {{ signedMoney(Number(item.daily_profit)) }}</span>
      </div>
    </section>

    <section
      v-if="checking"
      class="compare-sheet"
    >
      <div class="compare-sheet__col">
        <h3>官方数据</h3>
        <div class="compare-sheet__row">
          <span class="compare-sheet__label">净值</span>
          <span class="compare-sheet__value">{{ formatNav(fund.latest_nav) }}</span>
        </div>
        <div class="compare-sheet__row">
          <span class="compare-sheet__label">日涨跌</span>
          <span
            class="compare-sheet__value"
            :class="valueStateClass(fund.daily_return_state)"
          >{{ formatPercent(fund.daily_return_pct) }}</span>
        </div>
        <div class="compare-sheet__row">
          <span class="compare-sheet__label">当日官方情景</span>
          <span
            class="compare-sheet__value"
            :class="valueStateClass(fund.official_scenario?.amount == null || fund.official_scenario.amount === 0 ? 'muted' : fund.official_scenario.amount > 0 ? 'rise' : 'fall')"
          >{{ signedMoney(fund.official_scenario?.amount ?? null) }}</span>
        </div>
        <div class="compare-sheet__row">
          <span class="compare-sheet__label">净值所属日</span>
          <span class="compare-sheet__value">{{ formatMonthDay(fund.nav_date, '未记录') }}</span>
        </div>
        <div
          v-if="fund.today_nav_update?.first_seen_at"
          class="compare-sheet__row"
        >
          <span class="compare-sheet__label">系统收到</span>
          <span class="compare-sheet__value">{{ formatDateTime(fund.today_nav_update.first_seen_at, '—') }}</span>
        </div>
        <div
          v-if="fund.nav_tracking?.latest?.updated_at"
          class="compare-sheet__row"
        >
          <span class="compare-sheet__label">核对完成</span>
          <span class="compare-sheet__value">{{ formatDateTime(fund.nav_tracking.latest.updated_at, '—') }}</span>
        </div>
        <div
          v-if="fund.is_fund_asset"
          class="compare-sheet__row"
        >
          <span class="compare-sheet__label">下次披露</span>
          <span class="compare-sheet__value">{{ fund.next_disclosure_date ? `${formatMonthDay(fund.next_disclosure_date)} 晚间` : '—' }}</span>
        </div>
        <div class="compare-sheet__row">
          <span class="compare-sheet__label">同步时间</span>
          <span class="compare-sheet__value">{{ formatDateTime(fund.fetched_at, '未记录') }}</span>
        </div>
      </div>
      <div class="compare-sheet__col">
        <h3>{{ estimateView?.overseas ? '海外最近估值' : '盘中估算' }}</h3>
        <div class="compare-sheet__row">
          <span class="compare-sheet__label">估值</span>
          <span class="compare-sheet__value">{{ formatNav(estimateView?.nav) }}</span>
        </div>
        <div class="compare-sheet__row">
          <span class="compare-sheet__label">估算涨跌</span>
          <span
            class="compare-sheet__value"
            :class="valueStateClass(estimateView?.state)"
          >{{ formatPercent(estimateView?.pct, {
            preserveSmallChanges: estimateView?.source === CDB_CURVE_ESTIMATE_SOURCE,
          }) }}</span>
        </div>
        <div
          v-if="estimateView?.overseas"
          class="compare-sheet__row"
        >
          <span class="compare-sheet__label">涨跌基准</span>
          <span class="compare-sheet__value">{{ estimateView.basisDate ? `${formatMonthDay(estimateView.basisDate)} 净值 ${formatNav(estimateView.basisNav)}` : '未知' }}{{ estimateView.conflict ? ' · 冲突' : '' }}</span>
        </div>
        <div
          v-else
          class="compare-sheet__row"
        >
          <span class="compare-sheet__label">预估情景</span>
          <span
            class="compare-sheet__value"
            :class="valueStateClass(fund.estimate_scenario?.amount == null || fund.estimate_scenario.amount === 0 ? 'muted' : fund.estimate_scenario.amount > 0 ? 'rise' : 'fall')"
          >{{ signedMoney(fund.estimate_scenario?.amount ?? null) }}</span>
        </div>
        <div class="compare-sheet__row">
          <span class="compare-sheet__label">来源时间</span>
          <span class="compare-sheet__value">{{ formatDateTime(estimateView?.at, '未记录') }}</span>
        </div>
        <div class="compare-sheet__row">
          <span class="compare-sheet__label">数据来源</span>
          <span class="compare-sheet__value">{{ sourceDisplayName(estimateView?.source, true) }}</span>
        </div>
        <p
          v-if="fund.estimated_warning"
          class="col-span-full text-[12px] leading-5 text-(--status-warning)"
        >
          {{ fund.estimated_warning }}
        </p>
      </div>
    </section>
    <section
      v-if="checking && fund.is_fund_asset"
      class="profit-section"
    >
      <div class="profit-section__header">
        <h3 class="profit-section__title">
          历史首次金额测算
        </h3>
      </div>

      <template v-if="!officialProfitLoading && officialProfit && officialProfit.record_count > 0 && officialProfit.latest">
        <p class="profit-section__empty">
          {{ officialProfit.basis_note }}。已记录日期合计，不补齐未记录日期。
        </p>
        <div class="profit-section__metrics">
          <div class="profit-section__metric">
            <div class="profit-section__label">
              最近记录日 · {{ officialProfit.latest.nav_date }}
            </div>
            <div
              class="profit-section__value"
              :class="valueStateClass(officialProfit.latest.profit_amount > 0 ? 'rise' : officialProfit.latest.profit_amount < 0 ? 'fall' : 'muted')"
            >
              {{ signedMoney(officialProfit.latest.profit_amount) }}
            </div>
          </div>
          <div class="profit-section__metric">
            <div class="profit-section__label">
              已记录日期合计
            </div>
            <div
              class="profit-section__value"
              :class="valueStateClass(officialProfit.cumulative_profit > 0 ? 'rise' : officialProfit.cumulative_profit < 0 ? 'fall' : 'muted')"
            >
              {{ signedMoney(officialProfit.cumulative_profit) }}
            </div>
          </div>
        </div>
        <div
          ref="readoutHost"
          class="fund-detail-panel__readout"
        />
        <FundCurveChart
          v-if="officialProfitSeries.length"
          :series="officialProfitSeries"
          x-mode="date"
          value-kind="money"
          :readout-target="officialReadoutTarget"
          @inspect="activeReadout = 'official'"
        />
        <p
          v-if="officialProfit.observed_dates.length"
          class="profit-section__empty"
        >
          观测日期 {{ officialProfit.observed_dates.join('、') }}
          <template v-if="officialProfit.completeness === 'gapped_recorded_dates'">
            ；日期有缺口，不是连续完整收益区间
          </template>
        </p>
        <div class="profit-section__list">
          <div
            v-for="item in officialProfitDaysDesc"
            :key="item.nav_date"
            class="profit-section__row"
          >
            <span class="profit-section__date">{{ item.nav_date }}</span>
            <span
              class="profit-section__amount"
              :class="valueStateClass(item.profit_amount > 0 ? 'rise' : item.profit_amount < 0 ? 'fall' : 'muted')"
            >{{ signedMoney(item.profit_amount) }}</span>
          </div>
        </div>
      </template>
      <p
        v-else-if="!officialProfitLoading"
        class="profit-section__empty"
      >
        {{ officialProfitError || '暂无官方日收益记录' }}
      </p>
    </section>

    <section
      v-if="checking && fund.is_fund_asset"
      class="accuracy-section"
    >
      <div class="accuracy-section__header">
        <h3 class="accuracy-section__title">
          历史估值误差
        </h3>
        <span
          v-if="fund.accuracy?.sample_count"
          class="accuracy-section__meta"
        >
          {{ sourceDisplayName(fund.accuracy.source, true) }} · 近 {{ fund.accuracy.window }} 个对账样本
        </span>
      </div>

      <template v-if="fund.accuracy && fund.accuracy.mae_pct_points != null && fund.accuracy.bias_pct_points != null">
        <div class="accuracy-section__grid">
          <div class="accuracy-section__item">
            <span class="accuracy-section__label">平均绝对误差</span>
            <span class="accuracy-section__value">
              {{ fund.accuracy.mae_pct_points.toFixed(2) }} 百分点
            </span>
          </div>
          <div class="accuracy-section__item">
            <span class="accuracy-section__label">平均偏差</span>
            <span
              class="accuracy-section__value"
            >
              {{ fund.accuracy.bias_pct_points > 0 ? '+' : '' }}{{ fund.accuracy.bias_pct_points.toFixed(2) }} 百分点
              <template v-if="fund.accuracy.bias_pct_points !== 0">
                {{ fund.accuracy.bias_pct_points > 0 ? '偏高' : '偏低' }}
              </template>
            </span>
          </div>
          <div class="accuracy-section__item">
            <span class="accuracy-section__label">最大绝对误差</span>
            <span class="accuracy-section__value">
              {{ fund.accuracy.max_abs_error_pct_points != null ? fund.accuracy.max_abs_error_pct_points.toFixed(2) + ' 百分点' : '—' }}
            </span>
          </div>
          <div class="accuracy-section__item">
            <span class="accuracy-section__label">有效样本数</span>
            <span class="accuracy-section__value">
              {{ fund.accuracy.sample_count }} 条
            </span>
          </div>
        </div>
      </template>
      <template v-else-if="fund.accuracy && fund.accuracy.sample_count > 0">
        <p class="accuracy-section__empty">
          对账样本积累中（已记录 {{ fund.accuracy.sample_count }}/3 条）
        </p>
      </template>
      <template v-else-if="fund.accuracy && (fund.accuracy.pending_count ?? 0) > 0">
        <p class="accuracy-section__empty">
          估值样本尚未满足对账条件
        </p>
      </template>
      <template v-else>
        <p class="accuracy-section__empty">
          暂无对账数据
        </p>
      </template>
      <div
        v-for="(sample, index) in fund.accuracy?.recent_samples ?? []"
        :key="index"
        class="profit-section__row"
      >
        <span class="profit-section__date">{{ sample.target_nav_date ?? sample.observed_date }}</span>
        <span class="text-right text-[12px] text-(--text-secondary)">
          <template v-if="sample.error_pct_points != null">{{ sample.error_pct_points > 0 ? '+' : '' }}{{ sample.error_pct_points.toFixed(2) }} 个百分点 · </template>
          {{ accuracyReason(sample.attribution_reason) }}
        </span>
      </div>
    </section>

    <section
      v-if="detailTab === '基金档案' && !isUnheldLookup"
      class="fund-profile-section"
    >
      <div class="fund-profile-section__header">
        <h3 class="fund-profile-section__title">
          基础档案与披露规则
        </h3>
        <span
          v-if="fund.verified_at"
          class="fund-profile-section__meta"
        >
          已核验 · {{ fund.verified_at }}
        </span>
      </div>

      <div class="fund-profile-section__grid">
        <div class="fund-profile-section__item">
          <span class="fund-profile-section__label">基金类型</span>
          <span class="fund-profile-section__value">
            {{ fund.fund_type_label || fund.asset_class || '未分类' }}
          </span>
        </div>
        <div class="fund-profile-section__item">
          <span class="fund-profile-section__label">估值市场</span>
          <span class="fund-profile-section__value">
            {{ fund.valuation_market && fund.market_calendar ? `${fund.valuation_market}（${fund.market_calendar}）` : '未核验' }}
          </span>
        </div>
        <div class="fund-profile-section__item">
          <span class="fund-profile-section__label">净值披露规则</span>
          <span class="fund-profile-section__value">
            {{ formatDisclosureRule(fund.nav_disclosure_rule) }}
          </span>
        </div>
        <div class="fund-profile-section__item">
          <span class="fund-profile-section__label">对比基准</span>
          <span
            class="fund-profile-section__value truncate"
            :title="fund.benchmark_name || '暂无跟踪基准'"
          >
            {{ fund.benchmark_name || '暂无跟踪基准' }}
          </span>
        </div>
      </div>
      <p
        v-if="fund.source_url"
        class="mt-2 text-[12px] text-(--text-tertiary)"
      >
        档案来源：
        <a
          :href="fund.source_url"
          target="_blank"
          rel="noopener noreferrer"
          class="underline hover:text-(--text-primary)"
        >
          {{ fund.source_url }}
        </a>
      </p>
    </section>
  </div>
</template>

<style scoped>
.fund-detail-panel {
  margin-top: 20px;
}

.detail-tabs > button, .check-link {
  cursor: pointer;
}

.metric-band {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.held-metrics {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.metric-band .metric-band__item + .metric-band__item {
  border-left: 1px solid var(--border-subtle);
  padding-left: clamp(12px, 1.8vw, 32px);
}

.metric-band__value {
  font-size: clamp(20px, 1.8vw, 30px);
  line-height: 1.3;
}

.detail-tabs, .check-link, .curve-options {
  display: flex;
  align-items: center;
  gap: 12px;
}

.detail-tabs {
  gap: clamp(12px, 2vw, 32px);
  border-bottom: 1px solid var(--border-subtle);
}

.detail-tabs > button[aria-pressed] {
  min-height: 44px;
  color: var(--text-secondary);
  font-size: 14px;
  font-weight: 500;
}

.detail-tabs > button[aria-pressed="true"],
.text-filter[aria-pressed="true"] {
  color: var(--text-primary);
  box-shadow: inset 0 -2px var(--brand-accent);
}

.text-filter[aria-pressed="false"]:hover {
  background: transparent;
}

.curve-options {
  justify-content: space-between;
  flex-wrap: wrap;
  row-gap: 6px;
}

.check-link {
  min-height: 48px;
  border-block: 1px solid var(--border-subtle);
  font-size: 14px;
}

.check-link:hover, .detail-tabs > button[aria-pressed]:hover {
  color: var(--brand-accent);
}

@media (max-width: 768px) {
  .metric-band {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    row-gap: 12px;
  }

  .held-metrics .metric-band__item:first-child {
    grid-column: 1 / -1;
    display: flex;
    align-items: center;
    gap: 4px 12px;
    flex-wrap: wrap;
  }

  .metric-band .metric-band__item {
    padding-right: 0;
  }

  .held-metrics .metric-band__item:nth-child(2),
  .metric-band:not(.held-metrics) .metric-band__item:nth-child(3) {
    border-left: 0;
    padding-left: 0;
  }

  .metric-band__value {
    font-size: 19px;
  }

  .held-metrics .metric-band__item:first-child .metric-band__value {
    font-size: 23px;
  }

  .metric-band__label, .metric-band__sub {
    margin-block: 2px;
  }

  .metric-band__sub {
    text-wrap: balance;
    word-break: keep-all;
  }

  .detail-tabs {
    flex-wrap: wrap;
    row-gap: 0;
  }

  .detail-tabs > button[aria-pressed] {
    font-size: 13px;
    white-space: nowrap;
  }
}


.linkage-relative-bar {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border-radius: var(--radius-control);
  background: var(--bg-elevated);
  font-size: 12px;
  line-height: 18px;
}

.linkage-relative-bar__row {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 4px 12px;
  color: var(--text-primary);
}

.linkage-relative-bar__note {
  margin: 0;
  color: var(--text-secondary);
}

.detail-linkage-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.detail-linkage-section__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.detail-linkage-section__title {
  margin: 0;
  font-size: 14px;
  font-weight: 500;
  color: var(--text-primary);
}

.detail-linkage-section__badge {
  font-size: 12px;
  color: var(--text-secondary);
}

.detail-linkage-list,
.detail-linkage-fx-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.detail-linkage-item,
.detail-linkage-fx {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border-radius: var(--radius-control);
  background: var(--bg-elevated);
}

.detail-linkage-item__top,
.detail-linkage-fx__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.detail-linkage-item__title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
}

.detail-linkage-dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  flex-shrink: 0;
}

.detail-linkage-dot.is-live {
  color: var(--status-live);
}

.detail-linkage-dot.is-warning {
  color: var(--status-warning);
}

.detail-linkage-dot.is-muted {
  color: var(--text-tertiary);
}

.detail-linkage-item__name,
.detail-linkage-fx__pair {
  font-size: 13px;
  font-weight: 500;
  color: var(--text-primary);
}

.detail-linkage-item__role,
.detail-linkage-fx__role {
  font-size: 12px;
  color: var(--text-secondary);
}

.detail-linkage-item__nums {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-shrink: 0;
  font-size: 13px;
}

.detail-linkage-item__price {
  color: var(--text-primary);
  font-weight: 500;
}

.detail-linkage-item__pct {
  font-weight: 500;
}

.detail-linkage-item__meta {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 4px 10px;
  font-size: 12px;
  line-height: 18px;
  color: var(--text-secondary);
}

.detail-linkage-item__note,
.detail-linkage-unknown {
  margin: 0;
  font-size: 12px;
  line-height: 18px;
  color: var(--text-secondary);
}

.detail-linkage-item__warn {
  margin: 0;
  font-size: 12px;
  line-height: 18px;
  color: var(--status-warning);
}

.detail-linkage-fx__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.detail-linkage-fx__cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
}

.detail-linkage-fx__label,
.detail-linkage-fx__time {
  font-size: 12px;
  color: var(--text-secondary);
}

.detail-linkage-fx__val {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px;
  font-size: 13px;
  font-weight: 500;
  color: var(--text-primary);
}

.detail-linkage-fx__val em {
  font-style: normal;
  font-size: 12px;
}

.curve-touch-hint {
  display: none;
}

.fund-detail-panel__readout {
  display: none;
}

:root:not([data-theme="dark"]) .linkage-relative-bar,
:root:not([data-theme="dark"]) .detail-linkage-item,
:root:not([data-theme="dark"]) .detail-linkage-fx {
  background: var(--bg-canvas);
}

:root:not([data-theme="dark"]) .detail-linkage-fx__cell {
  background: var(--bg-surface);
}

@media (max-width: 768px) {
  .detail-linkage-section {
    padding-top: 20px;
    border-top: 1px solid var(--border-subtle);
  }

  .detail-linkage-fx__grid {
    grid-template-columns: 1fr;
  }
  .fund-detail-panel {
    margin-top: 14px;
    gap: 12px;
    min-width: 0;
  }

  .fund-detail-panel__curve-scope {
    display: contents;
  }

  .fund-detail-panel__readout:not(:empty) {
    position: sticky;
    top: 0;
    z-index: 3;
    display: block;
    flex-shrink: 0;
    margin-block: -12px;
    padding-block: 12px;
    border-bottom: 1px solid var(--border-subtle);
    background: var(--bg-surface);
  }

  .compare-sheet,
  .profit-section,
  .accuracy-section,
  .fund-profile-section {
    padding-top: 20px;
    border-top: 1px solid var(--border-subtle);
  }

  .compare-sheet__col h3 {
    margin-bottom: 12px;
  }

  .compare-sheet__col:last-child {
    margin-top: 20px;
    padding-top: 20px;
    border-top: 1px solid var(--border-subtle);
  }

  .compare-sheet__row,
  .profit-section__row {
    min-height: 32px;
  }

  .compare-sheet__label,
  .compare-sheet__value,
  .profit-section__date,
  .profit-section__amount,
  .fund-profile-section__value {
    font-size: 13px;
    line-height: 20px;
  }

  .fund-profile-section a {
    display: inline-flex;
    min-height: 44px;
    align-items: center;
  }

  .curve-touch-hint {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    color: var(--text-tertiary);
    font-size: 12px;
  }

  .curve-touch-hint button {
    display: grid;
    place-items: center;
    width: 44px;
    height: 44px;
    flex-shrink: 0;
    border-radius: var(--radius-control);
  }
}
</style>
