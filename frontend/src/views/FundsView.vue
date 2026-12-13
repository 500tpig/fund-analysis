<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  RefreshCw,
  Copy,
  Check,
  AlertCircle,
  Search,
  X,
  Images,
  Compass,
  FileText,
} from '@lucide/vue'

import {
  fetchFunds,
  refreshFunds,
  searchFunds,
} from '@/api/client'
import {
  type FundSearchHit,
  type FundsRefreshResponse,
  type FundsResponse,
  type HoldingRow,
} from '@/api/types'
import DataToolbar from '@/components/DataToolbar.vue'
import DailyBriefDrawer from '@/components/DailyBriefDrawer.vue'
import DailyContributionBar from '@/components/DailyContributionBar.vue'
import EmptyState from '@/components/EmptyState.vue'
import FundDetailDrawer from '@/components/FundDetailDrawer.vue'
import MarketLinkageDrawer from '@/components/MarketLinkageDrawer.vue'
import MarketQuoteStrip from '@/components/MarketQuoteStrip.vue'
import PortfolioAnalysisPanel from '@/components/PortfolioAnalysisPanel.vue'
import MarketValue from '@/components/MarketValue.vue'
import SortableTh from '@/components/SortableTh.vue'
import TodayDecisionDrawer from '@/components/TodayDecisionDrawer.vue'
import ValuationSummary from '@/components/ValuationSummary.vue'
import WorkbenchPageHeader from '@/components/WorkbenchPageHeader.vue'
import Button from '@/components/ui/Button.vue'
import Input from '@/components/ui/Input.vue'
import {
  inventoryLabel,
  resolveIntradayStatus,
  resolveOfficialStatus,
  sourceDisplayName,
} from '@/shared/dataStatus'
import {
  formatClock,
  formatMoney,
  formatDateTime,
  formatMonthDay,
  formatPercent,
  signedMoney,
  signedState,
  valueStateClass,
} from '@/shared/formatters'
import {
  CHECK_TICK_MS,
  MAX_AUTO_FAILURES,
  describeSourceUpdates,
  diffSourceUpdates,
  isFailedRun,
  pollingInterval,
  shouldAutoRefresh,
  shouldInitialBackfill,
} from '@/shared/refreshPolicy'
import {
  type RowValuationView,
  buildValuationSummaryView,
  rowValuationView,
} from '@/shared/todayProfit'
import { useMessage } from '@/shared/toast'
import { isEditableTarget, useHotkeys } from '@/shared/hotkeys'
import { compareNullableNumbers } from '@/shared/sorting'

type SortField =
  | 'name'
  | 'amount'
  | 'estimated_return_pct'
  | 'today_profit'
  | 'holding_profit'

type SortOrder = 'asc' | 'desc' | null
type ValuationFilter = 'all' | 'updated' | 'awaiting' | 'pending_verify' | 'anomaly'

const funds = ref<FundsResponse | null>(null)
const loading = ref(true)
const refreshing = ref(false)
const error = ref<string | null>(null)
type StatusPart = { text: string; tone: 'neutral' | 'warning' }

// 页首状态按片段保留语义，失败片段单独着色；纯文本由 parts 拼回。
const refreshNoteParts = ref<StatusPart[] | null>(null)
const refreshNote = computed(() => refreshNoteParts.value?.map((part) => part.text).join(' · ') ?? null)
const autoFailures = ref(0)
let refreshInFlight = false
let syncInFlight = false
let pageActive = false
let initialBackfillPending = false
let lastAttemptAt: number | null = null
let loadedAt = 0
let checkTimer: ReturnType<typeof setInterval> | null = null

const searchQuery = ref('')
const publicSearchHits = ref<FundSearchHit[]>([])
const publicSearching = ref(false)
const publicSearchError = ref<string | null>(null)
const statusFilter = ref<ValuationFilter>('all')
const marketFilterSymbol = ref<string | null>(null)
const marketDrawerOpen = ref(false)
const marketDrawerSymbol = ref<string | null>(null)
const dailyBrief = ref<InstanceType<typeof DailyBriefDrawer> | null>(null)
const todayDecision = ref<InstanceType<typeof TodayDecisionDrawer> | null>(null)
const mobileSearchOpen = ref(false)
const searchVisible = computed(() => mobileSearchOpen.value || Boolean(searchQuery.value))

const selectedFund = ref<HoldingRow | null>(null)
const drawerOpen = ref(false)

const copiedCode = ref<string | null>(null)
const tablePressing = ref(false)

const router = useRouter()
// 区分「组合本身为空」与「筛选后无匹配」，前者给出录入入口。
const hasFundRows = computed(() => (funds.value?.rows.length ?? 0) > 0)

const sortField = ref<SortField | null>(null)
const sortOrder = ref<SortOrder>(null)
const message = useMessage()

const csiSessionStatus = computed(() => (
  funds.value?.market_quotes?.items?.find((item) => item.symbol === 'CSI_ALL_SHARE')?.session_status ?? null
))

const todayDateISO = computed(() => (
  funds.value?.summary.today.return_date ?? funds.value?.summary.return_date ?? null
))

const valuationSummaryView = computed(() => (
  buildValuationSummaryView(funds.value?.summary, funds.value?.rows ?? [], { marketSessionStatus: csiSessionStatus.value })
))

// 只有跨日新披露时，监控仍可能回退到上期。此时不能把未更新行的旧收益放在今日列。
const displaySession = computed(() => (
  valuationSummaryView.value.mode === 'nav_updates' ? null : funds.value?.summary.today.display_session
))

const rowValuationMap = computed(() => {
  const map = new Map<number | string, RowValuationView>()
  for (const row of funds.value?.rows ?? []) {
    map.set(row.id, rowValuationView(row, displaySession.value, todayDateISO.value, {
      marketSessionStatus: csiSessionStatus.value,
    }))
  }
  return map
})

const isLatestOfficialView = computed(() => valuationSummaryView.value.mode === 'latest_official')

const sessionDateLabel = computed(() => {
  const dsDate = funds.value?.summary.today.display_session?.date
  return dsDate ? formatMonthDay(dsDate) : ''
})

const changePctHeaderLabel = computed(() => (
  isLatestOfficialView.value && sessionDateLabel.value ? `${sessionDateLabel.value} 涨跌` : '今日涨跌'
))

const changeAmountHeaderLabel = computed(() => (
  isLatestOfficialView.value && sessionDateLabel.value ? `${sessionDateLabel.value} 收益` : '今日变动'
))

function matchesValuationFilter(row: HoldingRow, filter: ValuationFilter): boolean {
  if (filter === 'all') return true
  const view = rowValuationMap.value.get(row.id)
  if (!view || view.isCash) return false
  if (filter === 'updated') return view.bucket === 'updated_verified' || view.bucket === 'updated_pending'
  if (filter === 'awaiting') return view.isAwaitingToday
  if (filter === 'pending_verify') return view.isPendingVerify
  if (filter === 'anomaly') return view.hasAnomaly
  return true
}

const filterCounts = computed(() => {
  const rows = funds.value?.rows ?? []
  const fundRows = rows.filter((r) => !r.is_cash_asset)
  const cashRows = rows.filter((r) => r.is_cash_asset)
  let updated = 0
  let awaiting = 0
  let pendingVerify = 0
  let anomaly = 0
  for (const row of fundRows) {
    const view = rowValuationMap.value.get(row.id)
    if (!view) continue
    if (view.bucket === 'updated_verified' || view.bucket === 'updated_pending') updated += 1
    if (view.isAwaitingToday) awaiting += 1
    if (view.isPendingVerify) pendingVerify += 1
    if (view.hasAnomaly) anomaly += 1
  }
  return {
    all: cashRows.length > 0 ? rows.length : fundRows.length,
    updated,
    awaiting,
    pendingVerify,
    anomaly,
  }
})

watch(isLatestOfficialView, (latest) => {
  if (latest && (statusFilter.value === 'updated' || statusFilter.value === 'awaiting' || statusFilter.value === 'anomaly')) {
    statusFilter.value = 'all'
  }
})

const filterOptions = computed<Array<{ key: ValuationFilter; label: string; count: number }>>(() => {
  const counts = filterCounts.value
  const list: Array<{ key: ValuationFilter; label: string; count: number }> = [
    { key: 'all', label: '全部', count: counts.all },
  ]
  if (!isLatestOfficialView.value) {
    if (counts.updated > 0 || statusFilter.value === 'updated') {
      list.push({ key: 'updated', label: '今日已更新', count: counts.updated })
    }
    if (counts.awaiting > 0 || statusFilter.value === 'awaiting') {
      list.push({ key: 'awaiting', label: '待更新', count: counts.awaiting })
    }
  }
  if (counts.pendingVerify > 0 || statusFilter.value === 'pending_verify') {
    list.push({ key: 'pending_verify', label: '待核对', count: counts.pendingVerify })
  }
  if (!isLatestOfficialView.value && (counts.anomaly > 0 || statusFilter.value === 'anomaly')) {
    list.push({ key: 'anomaly', label: '估值异常', count: counts.anomaly })
  }
  return list
})

const mobileFilterOptions = computed<Array<{ key: ValuationFilter; label: string; count: number }>>(() => {
  const counts = filterCounts.value
  const list: Array<{ key: ValuationFilter; label: string; count: number }> = [
    { key: 'all', label: '全部', count: counts.all },
  ]
  if (!isLatestOfficialView.value) {
    if (counts.updated > 0 || statusFilter.value === 'updated') {
      list.push({ key: 'updated', label: '已更新', count: counts.updated })
    }
    if (counts.awaiting > 0 || statusFilter.value === 'awaiting') {
      list.push({ key: 'awaiting', label: '待更新', count: counts.awaiting })
    }
  }
  if (counts.pendingVerify > 0 || statusFilter.value === 'pending_verify') {
    list.push({ key: 'pending_verify', label: '待核对', count: counts.pendingVerify })
  }
  if (!isLatestOfficialView.value && (counts.anomaly > 0 || statusFilter.value === 'anomaly')) {
    list.push({ key: 'anomaly', label: '异常', count: counts.anomaly })
  }
  return list
})

async function copyCode(code: string, event?: Event) {
  if (event) event.stopPropagation()
  if (!code || code === 'CASH') return
  try {
    await navigator.clipboard.writeText(code)
    copiedCode.value = code
    message.success(`已复制基金代码 ${code}`)
    setTimeout(() => {
      if (copiedCode.value === code) copiedCode.value = null
    }, 1500)
  } catch {
    message.warning(`基金代码：${code}`)
  }
}

function toggleSort(field: SortField) {
  if (sortField.value === field) {
    if (sortOrder.value === 'desc') {
      sortOrder.value = 'asc'
    } else if (sortOrder.value === 'asc') {
      sortField.value = null
      sortOrder.value = null
    } else {
      sortOrder.value = 'desc'
    }
  } else {
    sortField.value = field
    sortOrder.value = field === 'name' ? 'asc' : 'desc'
  }
}

const displayRows = computed(() => {
  const query = searchQuery.value.trim().toLowerCase()
  const activeSymbol = marketFilterSymbol.value
  const rows = (funds.value?.rows ?? []).filter((row) => {
    if (!matchesValuationFilter(row, statusFilter.value)) return false
    if (activeSymbol) {
      const symbols = row.market_linkage?.filter_symbols ?? []
      if (!symbols.includes(activeSymbol)) return false
    }
    if (!query) return true
    return (
      row.name.toLowerCase().includes(query)
      || row.code.toLowerCase().includes(query)
      || (row.theme ?? '').toLowerCase().includes(query)
    )
  })

  const viewMap = rowValuationMap.value
  if (!sortField.value || !sortOrder.value) {
    // 默认智能排序：有当期收益的基金优先（按收益绝对值降序，突出当日核心拉动与拖累），
    // 其次按持仓金额降序，停留在前一期（—）的 QDII 与现金自然沉底。
    return [...rows].sort((a, b) => {
      if (a.is_cash_asset !== b.is_cash_asset) return a.is_cash_asset ? 1 : -1
      const amtA = viewMap.get(a.id)?.amount ?? null
      const amtB = viewMap.get(b.id)?.amount ?? null
      const hasA = amtA != null
      const hasB = amtB != null
      if (hasA !== hasB) return hasA ? -1 : 1
      if (hasA && hasB) {
        const diff = Math.abs(amtB) - Math.abs(amtA)
        if (diff !== 0) return diff
      }
      return compareNullableNumbers(a.amount, b.amount, -1)
    })
  }

  const field = sortField.value
  const orderFactor = sortOrder.value === 'asc' ? 1 : -1
  return [...rows].sort((a, b) => {
    if (field === 'name') {
      return orderFactor * a.name.localeCompare(b.name, 'zh-CN')
    }

    let valA: number | null = null
    let valB: number | null = null
    if (field === 'amount') {
      valA = a.amount
      valB = b.amount
    } else if (field === 'estimated_return_pct') {
      valA = viewMap.get(a.id)?.returnPct ?? null
      valB = viewMap.get(b.id)?.returnPct ?? null
    } else if (field === 'today_profit') {
      valA = viewMap.get(a.id)?.amount ?? null
      valB = viewMap.get(b.id)?.amount ?? null
    } else if (field === 'holding_profit') {
      valA = a.holding_profit
      valB = b.holding_profit
    }

    return compareNullableNumbers(valA, valB, orderFactor)
  })
})

function statusBadgeToneClass(tone: RowValuationView['statusTone'] | undefined): string {
  if (tone === 'warning') return 'is-warning'
  if (tone === 'info') return 'is-info'
  if (tone === 'error') return 'is-error'
  return ''
}

function rowAmountClass(
  value: number | null | undefined,
  level: 'strong' | 'muted' = 'strong',
): string {
  if (value == null) return 'value-muted'
  if (value === 0) return 'value-flat'
  return valueStateClass(signedState(value), level)
}

function rowStatusTitle(row: HoldingRow): string {
  if (row.is_cash_asset) return '现金资产'
  const parts: string[] = []
  if (row.name) parts.push(row.name)
  if (row.code) parts.push(`(${row.code})`)
  if (row.today_nav_update?.first_seen_at) {
    parts.push(`今日收到 ${formatDateTime(row.today_nav_update.first_seen_at)}`)
  }
  if (row.nav_date) parts.push(`最新官方净值日：${row.nav_date}`)
  if (row.estimated_at) parts.push(`估值时间：${formatDateTime(row.estimated_at)}`)
  if (row.estimated_source) parts.push(`来源：${sourceDisplayName(row.estimated_source)}`)
  const intraday = resolveIntradayStatus(row)
  if (intraday.detail) parts.push(intraday.detail)
  const official = resolveOfficialStatus(row)
  if (official.detail) parts.push(official.detail)
  return parts.join(' · ')
}

function applyMonitor(monitor: FundsResponse): void {
  funds.value = monitor
  loadedAt = Date.now()
  const selected = selectedFund.value
  if (!selected) return
  const next = monitor.rows.find((row) => row.code === selected.code)
  if (next) selectedFund.value = next
}

async function loadFunds() {
  loading.value = true
  error.value = null
  try {
    applyMonitor(await fetchFunds())
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : '加载基金监控失败'
  } finally {
    loading.value = false
  }
}

/** 只读本地库，更新交易时段与披露状态判断；不请求上游来源。 */
async function syncLocalState(): Promise<void> {
  if (syncInFlight || refreshInFlight || !funds.value) return
  syncInFlight = true
  try {
    const monitor = await fetchFunds()
    if (!refreshInFlight) applyMonitor(monitor)
  } catch {
    // 保留当前数据；下次检查或手动刷新会再次尝试。
  } finally {
    syncInFlight = false
  }
}

function nowClock(): string {
  return formatClock(new Date().toISOString())
}

async function runRefresh(options: { auto?: boolean } = {}): Promise<void> {
  if (refreshInFlight) return
  refreshInFlight = true
  refreshing.value = true
  lastAttemptAt = Date.now()
  // 已有数据时不插入或移除页首提示，避免已读过的数据发生闪烁或高度变化。
  if (!funds.value) error.value = null
  const previous = funds.value
  try {
    const result: FundsRefreshResponse = await refreshFunds()
    const updates = diffSourceUpdates(previous, result.monitor)
    applyMonitor(result.monitor)
    autoFailures.value = isFailedRun(result) ? autoFailures.value + 1 : 0
    const noteParts: StatusPart[] = [
      { text: `${nowClock()} ${result.coalesced ? '已合并进行中的刷新' : '已刷新'}`, tone: 'neutral' },
      { text: describeSourceUpdates(updates), tone: 'neutral' },
    ]
    if (result.failure || result.estimate_failure || result.quote_failure) {
      noteParts.push({ text: '部分来源失败', tone: 'warning' })
    }
    if (result.holding_nav_failure) noteParts.push({ text: '持仓更新异常', tone: 'warning' })
    refreshNoteParts.value = noteParts
    if (!options.auto) {
      if (result.has_failure) message.warning(result.message)
      else message.success(result.message)
    } else if (autoFailures.value === 1) {
      message.warning(result.message)
    }
  } catch (caught) {
    autoFailures.value += 1
    const msg = caught instanceof Error ? caught.message : '刷新行情失败'
    refreshNoteParts.value = [{ text: `${nowClock()} 刷新失败 · 保留此前数据`, tone: 'warning' }]
    if (!funds.value) error.value = msg
    if (!options.auto || autoFailures.value === 1) message.error(msg)
  } finally {
    refreshing.value = false
    refreshInFlight = false
  }
}

function doRefresh(): void {
  autoFailures.value = 0
  void runRefresh()
}

async function maybeAutoRefresh(): Promise<void> {
  if (!pageActive || refreshInFlight) return
  if (document.visibilityState !== 'visible') return
  const now = Date.now()
  if (!shouldAutoRefresh({
    monitor: funds.value,
    now,
    lastAttemptAt,
    failures: autoFailures.value,
  })) {
    // 非轮询时段定期重读本地状态，以便及时反映盘中/盘后切换与官方披露推进。
    if (pollingInterval(funds.value) == null && now - loadedAt >= 5 * 60_000) {
      await syncLocalState()
    }
    return
  }
  await runRefresh({ auto: true })
}

async function maybeInitialBackfill(): Promise<void> {
  if (!pageActive || !initialBackfillPending || refreshInFlight) return
  if (document.visibilityState !== 'visible' || !funds.value) return
  initialBackfillPending = false
  const now = Date.now()
  const input = {
    monitor: funds.value,
    now,
    lastAttemptAt,
    failures: autoFailures.value,
  }
  if (shouldInitialBackfill(input)) {
    await runRefresh({ auto: true })
  }
}

function startChecks(): void {
  stopChecks()
  checkTimer = setInterval(() => void maybeAutoRefresh(), CHECK_TICK_MS)
}

function stopChecks(): void {
  if (checkTimer) clearInterval(checkTimer)
  checkTimer = null
}

function onVisibilityChange(): void {
  if (!pageActive) return
  if (document.visibilityState !== 'visible') {
    stopChecks()
    return
  }
  autoFailures.value = 0
  startChecks()
  // 恢复可见前，其他标签页可能已刷新；先同步服务端时间再判断冷却。
  void syncLocalState().then(() => (
    initialBackfillPending ? maybeInitialBackfill() : maybeAutoRefresh()
  ))
}

onMounted(() => {
  pageActive = true
  initialBackfillPending = true
  document.addEventListener('visibilitychange', onVisibilityChange)
  void loadFunds().then(() => {
    if (!pageActive) return
    if (document.visibilityState === 'visible') startChecks()
    return maybeInitialBackfill()
  })
})

onBeforeUnmount(() => {
  pageActive = false
  initialBackfillPending = false
  stopChecks()
  if (flashTimer) clearTimeout(flashTimer)
  document.removeEventListener('visibilitychange', onVisibilityChange)
})

const autoPaused = computed(() => autoFailures.value >= MAX_AUTO_FAILURES)

const csiAllShareQuote = computed(() => (
  funds.value?.market_quotes?.items?.find((item) => item.symbol === 'CSI_ALL_SHARE')
))

// 读取 funds.market_quotes 中 CSI_ALL_SHARE 的 session_status / session_label
const headerPhaseStatus = computed(() => {
  if (refreshing.value) return '刷新中'
  const quote = csiAllShareQuote.value
  const ds = funds.value?.summary.today.display_session
  const dateStr = (quote?.trade_date || ds?.date) ? formatMonthDay(quote?.trade_date || ds?.date) : ''

  if (quote) {
    if (quote.session_status === 'trading') {
      const timeStr = quote.quoted_at ? formatClock(quote.quoted_at) : nowClock()
      return `盘中 ${timeStr}`
    }
    if (quote.session_status === 'break') {
      return '午间休市'
    }
    return dateStr ? `${dateStr} 收盘` : (quote.session_label || '收盘')
  }

  if (ds?.mode === 'today') {
    return dateStr ? `${dateStr} 盘中` : '盘中'
  }
  return dateStr ? `${dateStr} 收盘` : '收盘'
})

// 手机端紧凑状态展示：在暂停或失败时展示简短提示
const mobileHeaderStatus = computed(() => {
  if (refreshing.value) return '刷新中'
  if (autoPaused.value) return '刷新已暂停'
  if (refreshNote.value && (refreshNote.value.includes('失败') || refreshNote.value.includes('部分来源失败'))) {
    return '刷新失败'
  }
  return headerPhaseStatus.value
})

const headerStatusParts = computed<StatusPart[]>(() => {
  const parts: StatusPart[] = [{ text: headerPhaseStatus.value, tone: 'neutral' }]
  if (refreshing.value) {
    parts.push({ text: '正在刷新行情', tone: 'neutral' })
  } else if (refreshNoteParts.value) {
    parts.push(...refreshNoteParts.value)
  }
  if (autoPaused.value) {
    parts.push({ text: '连续失败，自动刷新已暂停', tone: 'warning' })
  }
  return parts.filter((part) => part.text)
})

const headerStatusLine = computed(() => headerStatusParts.value.map((part) => part.text).join(' · '))

useHotkeys((event) => {
  if (drawerOpen.value) return
  if (event.isComposing || isEditableTarget(event.target)) return
  if (event.metaKey || event.ctrlKey || event.altKey) return
  if (event.key === 'r' || event.key === 'R') {
    event.preventDefault()
    void doRefresh()
  }
  if (event.key === '/') {
    event.preventDefault()
    openSearch()
  }
})

// 数值更新微光：仅在金额或当日收益确实变化时播放一次，替代无提示的整体重绘。
const flashedIds = ref<Set<string | number>>(new Set())
let flashTimer: ReturnType<typeof setTimeout> | null = null

const rowValueSignature = computed(() => {
  const signature = new Map<string | number, string>()
  for (const row of displayRows.value) {
    const view = rowValuationMap.value.get(row.id)
    signature.set(row.id, `${row.amount ?? ''}|${view?.amount ?? ''}|${view?.returnPct ?? ''}`)
  }
  return signature
})

watch(rowValueSignature, (next, prev) => {
  if (!prev || prev.size === 0) return
  const changed: Array<string | number> = []
  for (const [id, value] of next) {
    const before = prev.get(id)
    if (before !== undefined && before !== value) changed.push(id)
  }
  if (changed.length === 0) return
  flashedIds.value = new Set(changed)
  if (flashTimer) clearTimeout(flashTimer)
  flashTimer = setTimeout(() => {
    flashedIds.value = new Set()
    flashTimer = null
  }, 1000)
})

const heldCodeSet = computed(() => new Set(
  (funds.value?.rows ?? [])
    .filter((row) => !row.is_cash_asset)
    .map((row) => row.code),
))

watch(() => searchQuery.value.trim(), (key, _, onCleanup) => {
  publicSearchError.value = null
  if (key.length < 2) {
    publicSearchHits.value = []
    publicSearching.value = false
    return
  }
  publicSearching.value = true
  let current = true
  const timer = setTimeout(async () => {
    try {
      const res = await searchFunds(key, 8)
      if (!current) return
      publicSearchHits.value = res.items
    } catch (caught) {
      if (!current) return
      publicSearchError.value = caught instanceof Error ? caught.message : '全市场基金搜索暂不可用'
      publicSearchHits.value = []
    } finally {
      if (current) publicSearching.value = false
    }
  }, 260)
  onCleanup(() => {
    current = false
    clearTimeout(timer)
  })
})

function buildUnheldLookupRow(code: string, name: string): HoldingRow {
  const emptyProfit = {
    amount: null,
    kind: 'unknown' as const,
    return_date: null,
    source: null,
    basis_amount: null,
    basis_status: 'unknown' as const,
    included: false,
    reason_codes: [],
    return_pct: null,
  }
  return {
    id: -1,
    code,
    name: name || code,
    amount: null,
    shares: null,
    weight_pct: null,
    cost: null,
    amount_nav_date: null,
    amount_basis_status: 'unknown',
    amount_basis_source: null,
    daily_return_pct: null,
    daily_return_state: 'muted',
    daily_profit: null,
    daily_profit_state: 'muted',
    today_profit: emptyProfit,
    monitoring_profit: emptyProfit,
    overseas_recent: null,
    official_scenario: null,
    estimate_scenario: null,
    imported_daily_profit: null,
    estimated_nav: null,
    estimated_return_pct: null,
    estimated_return_state: 'muted',
    estimated_daily_profit: null,
    estimated_daily_profit_state: 'muted',
    estimate_basis_status: null,
    estimate_basis_reason_codes: [],
    estimated_at: null,
    estimated_source: null,
    estimated_status: null,
    estimated_warning: null,
    estimated_unavailable_reason: null,
    holding_profit: null,
    holding_profit_state: 'muted',
    holding_profit_rate: null,
    holding_profit_rate_state: 'muted',
    holding_profit_amount_source: null,
    holding_profit_rate_source: null,
    profit_snapshot_date: null,
    profit_source: null,
    holding_profit_conflict: false,
    holding_profit_conflict_reason_codes: [],
    cumulative_profit: null,
    cumulative_profit_state: 'muted',
    year_profit: null,
    year_profit_state: 'muted',
    asset_type: null,
    is_cash_asset: false,
    is_fund_asset: true,
    asset_class: null,
    theme: null,
    latest_nav: null,
    nav_date: null,
    fetched_at: null,
    market_status: 'missing',
    accuracy: null,
    is_unheld_lookup: true,
  }
}

function openFundByCode(payload: { code: string; name: string }): void {
  const code = payload.code.trim()
  if (!code) return
  const existing = (funds.value?.rows ?? []).find((row) => row.code === code)
  if (existing) {
    openFundDrawer(existing)
    return
  }
  openFundDrawer(buildUnheldLookupRow(code, payload.name))
}

function openFundDrawer(row: HoldingRow): void {
  selectedFund.value = row
  drawerOpen.value = true
}

function closeFundDrawer(): void {
  drawerOpen.value = false
  selectedFund.value = null
}

function onRowKeydown(event: KeyboardEvent, row: HoldingRow) {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    openFundDrawer(row)
  }
}

const sortLabel = computed(() => {
  if (!sortField.value) return ''
  const labels: Record<SortField, string> = {
    name: '名称',
    amount: '金额',
    estimated_return_pct: changePctHeaderLabel.value,
    today_profit: changeAmountHeaderLabel.value,
    holding_profit: '持有收益',
  }
  return `${labels[sortField.value]} · ${sortOrder.value === 'asc' ? '升序' : '降序'}`
})

const activeMarketFilterLabel = computed(() => {
  const sym = marketFilterSymbol.value
  if (!sym) return null
  const item = funds.value?.market_quotes?.items?.find((q) => q.symbol === sym)
  return item?.short_name || item?.name || sym
})

function toggleMarketFilter(symbol: string): void {
  marketFilterSymbol.value = marketFilterSymbol.value === symbol ? null : symbol
}

function openMarketTrend(symbol?: string | null): void {
  marketDrawerSymbol.value = symbol ?? null
  marketDrawerOpen.value = true
}

function clearMarketFilter(): void {
  marketFilterSymbol.value = null
}

const hasActiveMobileMeta = computed(() => Boolean(
  sortField.value || statusFilter.value !== 'all' || marketFilterSymbol.value,
))
const hasActiveFilterOrSort = computed(() => hasActiveMobileMeta.value || Boolean(searchQuery.value.trim()))
const showHoldingsList = computed(() => loading.value || displayRows.value.length > 0
  || (!publicSearching.value && !publicSearchHits.value.length))

function resetFiltersAndSort() {
  searchQuery.value = ''
  statusFilter.value = 'all'
  marketFilterSymbol.value = null
  sortField.value = null
  sortOrder.value = null
  mobileSearchOpen.value = false
}

function openSearch() {
  mobileSearchOpen.value = true
  nextTick(() => {
    document.getElementById('funds-search')?.focus()
  })
}

function closeSearch(event: KeyboardEvent | MouseEvent) {
  if (event instanceof KeyboardEvent && event.isComposing) return
  mobileSearchOpen.value = false
  searchQuery.value = ''
  nextTick(() => {
    const trigger = document.querySelector<HTMLButtonElement>('.mobile-search-trigger')
    if (trigger?.offsetWidth) trigger.focus()
    else document.getElementById('funds-search')?.focus()
  })
}
</script>

<template>
  <div class="workbench-container funds-page flex flex-col gap-3 min-w-0 max-w-full overflow-x-clip">
    <div
      v-if="error"
      class="alert-banner alert-banner--error shrink-0"
      role="alert"
    >
      <AlertCircle
        class="h-4 w-4 shrink-0"
        :stroke-width="1.75"
      />
      <span class="flex-1">{{ error }}</span>
      <button
        type="button"
        class="cursor-pointer text-[12px] opacity-75 hover:opacity-100"
        @click="error = null"
      >
        关闭
      </button>
    </div>

    <div
      class="sr-only"
      aria-live="polite"
    >
      {{ headerStatusLine }}
    </div>

    <WorkbenchPageHeader title="基金估值">
      <template #meta>
        <p class="valuation-desktop-only page-header__status text-[13px] text-(--text-secondary)">
          <span
            v-for="(part, index) in headerStatusParts"
            :key="index"
            class="page-header__status-part"
            :class="part.tone === 'warning' ? 'is-warning' : ''"
          >{{ part.text }}</span>
        </p>
      </template>

      <template #actions>
        <div class="valuation-desktop-only items-center gap-2 shrink-0">
          <Button
            variant="accent"
            size="compact"
            @click="todayDecision?.openDecision()"
          >
            <template #icon>
              <Compass
                class="h-3.5 w-3.5 text-(--brand-accent)"
                :stroke-width="1.75"
              />
            </template>
            今日决策
          </Button>
          <Button
            variant="ghost"
            size="compact"
            @click="dailyBrief?.analyze(null)"
          >
            <template #icon>
              <FileText
                class="h-3.5 w-3.5"
                :stroke-width="1.75"
              />
            </template>
            行情日报
          </Button>
          <Button
            variant="ghost"
            size="icon-sm"
            :loading="refreshing"
            aria-label="刷新行情"
            title="刷新行情 (R)"
            @click="doRefresh"
          >
            <template #icon>
              <RefreshCw
                class="h-3.5 w-3.5"
                :stroke-width="1.75"
              />
            </template>
          </Button>
        </div>

        <div class="valuation-mobile-only mobile-header-tools items-center gap-2 shrink-0">
          <span class="font-numeric text-[12px] text-(--text-secondary)">
            {{ mobileHeaderStatus }}
          </span>
          <button
            type="button"
            class="mobile-refresh-icon-btn ui-press min-w-[44px] min-h-[44px] flex items-center justify-center rounded-(--radius-control) text-(--text-secondary) hover:text-(--text-primary) active:bg-(--bg-surface-hover)"
            :disabled="refreshing"
            aria-label="刷新行情"
            @click="doRefresh"
          >
            <RefreshCw
              class="h-4 w-4"
              :class="refreshing ? 'animate-spin' : ''"
              :stroke-width="1.75"
            />
          </button>
        </div>
      </template>
    </WorkbenchPageHeader>

    <ValuationSummary :view="valuationSummaryView" />

    <div class="valuation-mobile-only daily-brief-actions">
      <Button
        variant="accent"
        size="compact"
        class="whitespace-nowrap"
        @click="todayDecision?.openDecision()"
      >
        <template #icon>
          <Compass
            class="h-3.5 w-3.5 text-(--brand-accent)"
            :stroke-width="1.75"
          />
        </template>
        今天动不动？
      </Button>
      <Button
        variant="ghost"
        size="compact"
        class="whitespace-nowrap"
        @click="dailyBrief?.analyze(null)"
      >
        <template #icon>
          <FileText
            class="h-3.5 w-3.5"
            :stroke-width="1.75"
          />
        </template>
        行情日报
      </Button>
    </div>

    <div class="funds-context-band">
      <DailyContributionBar
        v-if="valuationSummaryView.contributions.length"
        class="funds-contrib-desktop"
        :items="valuationSummaryView.contributions"
        :date-hint="isLatestOfficialView && sessionDateLabel ? sessionDateLabel : ''"
        :aria-label="isLatestOfficialView && sessionDateLabel ? `${sessionDateLabel} 主要拉动与拖累` : '今日主要拉动与拖累'"
        mode="strip"
        clickable
        @select="openFundByCode({ code: $event, name: '' })"
      />

      <MarketQuoteStrip
        :quotes="funds?.market_quotes"
        :linkage="funds?.market_linkage"
        :active-symbol="marketFilterSymbol"
        :session-date="displaySession?.date ?? todayDateISO"
        @select-symbol="toggleMarketFilter"
        @open-trend="openMarketTrend"
        @open-drawer="openMarketTrend(null)"
      />
    </div>

    <section
      class="funds-blotter blotter flex min-w-0 flex-col"
      :class="tablePressing ? 'is-pressing' : ''"
      @mousedown="tablePressing = true"
      @mouseup="tablePressing = false"
      @mouseleave="tablePressing = false"
    >
      <DataToolbar
        :class="{
          'is-mobile-search-open': searchVisible,
          'has-mobile-meta': hasActiveMobileMeta,
        }"
      >
        <template #search>
          <div class="w-full valuation-search-container">
            <Input
              id="funds-search"
              v-model="searchQuery"
              placeholder="搜持仓或全市场代码、名称"
              size="sm"
              autocomplete="off"
              aria-label="搜索基金"
              @keydown.esc="closeSearch"
            >
              <template #prefix>
                <Search
                  class="h-3.5 w-3.5 text-(--text-tertiary)"
                  :stroke-width="1.75"
                />
              </template>
              <template
                v-if="searchVisible"
                #suffix
              >
                <button
                  type="button"
                  class="min-w-[44px] min-h-[44px] flex items-center justify-center text-(--text-tertiary) hover:text-(--text-primary)"
                  aria-label="关闭搜索"
                  @click="closeSearch"
                >
                  <X
                    class="h-3.5 w-3.5"
                    :stroke-width="1.75"
                  />
                </button>
              </template>
            </Input>
          </div>
        </template>

        <template #filters>
          <div
            class="text-filters text-filters--desktop valuation-desktop-only"
            role="tablist"
            aria-label="按盘中状态筛选"
          >
            <button
              v-for="item in filterOptions"
              :key="item.key"
              type="button"
              role="tab"
              class="text-filter ui-press"
              :class="statusFilter === item.key ? 'is-active' : ''"
              :aria-selected="statusFilter === item.key"
              @click="statusFilter = item.key"
            >
              {{ item.label }} {{ item.count }}
            </button>
          </div>

          <div
            v-if="!searchVisible"
            class="toolbar-mobile-row valuation-mobile-only flex items-center justify-between w-full gap-2"
          >
            <div
              class="flex items-center gap-1.5 overflow-x-auto no-scrollbar"
              role="tablist"
              aria-label="按盘中状态筛选"
            >
              <button
                v-for="item in mobileFilterOptions"
                :key="`m-${item.key}`"
                type="button"
                role="tab"
                class="mobile-filter-tab ui-press px-2.5 py-1 rounded-(--radius-control) text-[12px] font-medium font-numeric"
                :class="statusFilter === item.key ? 'bg-(--bg-surface-hover) text-(--text-primary)' : 'text-(--text-secondary) hover:text-(--text-primary)'"
                :aria-selected="statusFilter === item.key"
                @click="statusFilter = item.key"
              >
                {{ item.label }} {{ item.count }}
              </button>
            </div>
            <button
              type="button"
              class="mobile-search-trigger ui-press min-w-[44px] min-h-[44px] flex items-center justify-center rounded-(--radius-control) text-(--text-secondary) hover:text-(--text-primary)"
              aria-label="展开搜索"
              @click="openSearch"
            >
              <Search
                class="h-4 w-4"
                :stroke-width="1.75"
              />
            </button>
          </div>
        </template>

        <template #meta>
          <button
            v-if="activeMarketFilterLabel"
            type="button"
            class="market-filter-pill ui-press"
            :aria-label="`清除行情关联筛选：${activeMarketFilterLabel}`"
            @click="clearMarketFilter"
          >
            <span>关联：{{ activeMarketFilterLabel }} · {{ displayRows.length }} 只</span>
            <X
              class="h-3.5 w-3.5 shrink-0"
              :stroke-width="1.75"
            />
          </button>
          <span class="valuation-desktop-only">{{ inventoryLabel(funds?.rows ?? [], displayRows) }}</span>
          <div
            v-if="sortField"
            class="valuation-mobile-only inline-flex items-center gap-1 rounded-(--radius-control) bg-(--bg-surface) px-2 py-0.5 text-[12px] text-(--text-secondary)"
          >
            <span>{{ sortLabel }}</span>
          </div>
          <button
            v-if="hasActiveFilterOrSort"
            type="button"
            class="cursor-pointer text-[12px] text-(--text-secondary) transition-colors duration-(--dur-micro) ease-(--ease-out) hover:text-(--text-primary) min-h-[44px] min-w-[44px] flex items-center justify-center"
            @click="resetFiltersAndSort"
          >
            重置
          </button>
        </template>
      </DataToolbar>

      <!-- 手机端列表（两列：左名称+金额+状态，右今日变动） -->
      <div
        v-if="showHoldingsList"
        class="fund-mobile-list"
      >
        <div class="fund-mobile-list__head">
          <div class="fund-mobile-list__head-left">
            <button
              type="button"
              @click="toggleSort('name')"
            >
              <SortableTh
                label="基金"
                :active="sortField === 'name'"
                :order="sortOrder"
              />
            </button>
            <button
              type="button"
              @click="toggleSort('amount')"
            >
              <SortableTh
                label="金额"
                :active="sortField === 'amount'"
                :order="sortOrder"
              />
            </button>
          </div>
          <button
            type="button"
            @click="toggleSort('today_profit')"
          >
            <SortableTh
              :label="changeAmountHeaderLabel"
              align="right"
              :active="sortField === 'today_profit'"
              :order="sortOrder"
            />
          </button>
        </div>

        <div
          v-if="loading"
          class="fund-mobile-list__loading"
          aria-label="正在加载基金"
        >
          <div
            v-for="index in 6"
            :key="`mobile-sk-${index}`"
            class="fund-mobile-row"
          >
            <span class="skeleton w-44" />
            <span class="skeleton w-16" />
          </div>
        </div>

        <EmptyState
          v-else-if="displayRows.length === 0"
          :title="hasFundRows ? '暂无匹配的基金' : '还没有持仓'"
          :description="hasFundRows ? '调整筛选或搜索条件后重试' : '从持仓截图识别录入，或在持仓页手动新增'"
        >
          <Button
            v-if="!hasFundRows"
            variant="primary"
            @click="router.push({ name: 'import' })"
          >
            <template #icon>
              <Images
                class="h-4 w-4"
                :stroke-width="1.75"
              />
            </template>
            去录入
          </Button>
        </EmptyState>

        <button
          v-for="row in displayRows"
          v-else
          :key="`mobile-${row.id}`"
          type="button"
          class="fund-mobile-row ui-press ui-press--row"
          :class="selectedFund?.id === row.id ? 'is-active' : ''"
          @click="openFundDrawer(row)"
        >
          <span class="fund-mobile-row__identity">
            <span
              class="fund-mobile-row__name"
              :title="row.name"
            >{{ row.name }}</span>
            <span class="fund-mobile-row__subline">
              <span class="fund-mobile-row__sub-amount font-numeric">
                {{ row.amount != null ? `¥${formatMoney(row.amount)}` : '—' }}
              </span>
              <span class="fund-mobile-row__sub-sep">·</span>
              <span
                class="fund-mobile-row__status"
                :class="statusBadgeToneClass(rowValuationMap.get(row.id)?.statusTone)"
              >{{ rowValuationMap.get(row.id)?.mobileStatusLabel }}</span>
            </span>
          </span>

          <span
            class="fund-mobile-row__profit"
            :class="{ 'value-flash': flashedIds.has(row.id) }"
          >
            <span class="fund-mobile-row__profit-line">
              <span
                v-if="rowValuationMap.get(row.id)?.isEstimatedAmount"
                class="fund-mobile-row__est-tag"
              >测算</span>
              <span
                class="fund-mobile-row__profit-amount"
                :class="rowAmountClass(rowValuationMap.get(row.id)?.amount, rowValuationMap.get(row.id)?.amountToneLevel)"
              >
                {{ row.is_cash_asset ? '—' : signedMoney(rowValuationMap.get(row.id)?.amount) }}
              </span>
            </span>
            <span
              v-if="!row.is_cash_asset && rowValuationMap.get(row.id)?.returnPct != null"
              class="fund-mobile-row__profit-pct"
              :class="rowAmountClass(rowValuationMap.get(row.id)?.returnPct, rowValuationMap.get(row.id)?.returnPctToneLevel)"
            >
              {{ formatPercent(rowValuationMap.get(row.id)?.returnPct, {
                preserveSmallChanges: rowValuationMap.get(row.id)?.preserveSmallChanges,
              }) }}
            </span>
          </span>
        </button>
      </div>

      <!-- 桌面表格随页面滚动，点击基金行打开阅读模式。 -->
      <div
        v-if="showHoldingsList"
        class="funds-table-scroll blotter-scroll"
      >
        <table class="data-dense-table funds-table">
          <thead>
            <tr>
              <th
                class="w-[29%] min-w-[190px] cursor-pointer text-left"
                @click="toggleSort('name')"
              >
                <SortableTh
                  label="基金"
                  :active="sortField === 'name'"
                  :order="sortOrder"
                />
              </th>
              <th class="w-[19%] min-w-[156px] text-left">
                状态
              </th>
              <th
                class="w-[13%] min-w-[100px] cursor-pointer text-right"
                @click="toggleSort('amount')"
              >
                <SortableTh
                  label="持仓金额"
                  align="right"
                  :active="sortField === 'amount'"
                  :order="sortOrder"
                />
              </th>
              <th
                class="w-[12%] min-w-[90px] cursor-pointer text-right"
                @click="toggleSort('estimated_return_pct')"
              >
                <SortableTh
                  :label="changePctHeaderLabel"
                  align="right"
                  :active="sortField === 'estimated_return_pct'"
                  :order="sortOrder"
                />
              </th>
              <th
                class="w-[14%] min-w-[108px] cursor-pointer text-right"
                @click="toggleSort('today_profit')"
              >
                <SortableTh
                  :label="changeAmountHeaderLabel"
                  align="right"
                  :active="sortField === 'today_profit'"
                  :order="sortOrder"
                />
              </th>
              <th
                class="funds-table__holding-col w-[13%] min-w-[104px] cursor-pointer text-right"
                @click="toggleSort('holding_profit')"
              >
                <SortableTh
                  label="持有收益"
                  align="right"
                  :active="sortField === 'holding_profit'"
                  :order="sortOrder"
                />
              </th>
            </tr>
          </thead>
          <tbody>
            <template v-if="loading">
              <tr
                v-for="index in 10"
                :key="`sk-${index}`"
              >
                <td><span class="skeleton w-40" /></td>
                <td><span class="skeleton w-28" /></td>
                <td class="text-right">
                  <span class="skeleton w-16" />
                </td>
                <td class="text-right">
                  <span class="skeleton w-12" />
                </td>
                <td class="text-right">
                  <span class="skeleton w-16" />
                </td>
                <td class="funds-table__holding-col text-right">
                  <span class="skeleton w-16" />
                </td>
              </tr>
            </template>
            <tr v-else-if="displayRows.length === 0">
              <td colspan="6">
                <EmptyState
                  :title="hasFundRows ? '暂无匹配的基金' : '还没有持仓'"
                  :description="hasFundRows ? '调整筛选或搜索条件后重试' : '从持仓截图识别录入，或在持仓页手动新增'"
                >
                  <Button
                    v-if="!hasFundRows"
                    variant="primary"
                    @click="router.push({ name: 'import' })"
                  >
                    <template #icon>
                      <Images
                        class="h-4 w-4"
                        :stroke-width="1.75"
                      />
                    </template>
                    去录入
                  </Button>
                </EmptyState>
              </td>
            </tr>
            <tr
              v-for="row in displayRows"
              :key="row.id"
              :class="['group cursor-pointer', selectedFund?.id === row.id ? 'is-active' : '']"
              tabindex="0"
              :title="rowStatusTitle(row)"
              @click="openFundDrawer(row)"
              @keydown="onRowKeydown($event, row)"
            >
              <td>
                <span
                  class="fund-name"
                  :title="row.name"
                >{{ row.name }}</span>
                <div class="fund-code flex items-center gap-1.5">
                  <span>{{ row.is_cash_asset ? '现金' : row.code }}</span>
                  <button
                    v-if="!row.is_cash_asset"
                    type="button"
                    class="row-action rounded-(--radius-control) p-0.5 text-(--text-tertiary) hover:text-(--text-primary)"
                    aria-label="复制基金代码"
                    @click="copyCode(row.code, $event)"
                  >
                    <Check
                      v-if="copiedCode === row.code"
                      class="h-3 w-3"
                      :stroke-width="1.75"
                    />
                    <Copy
                      v-else
                      class="h-3 w-3"
                      :stroke-width="1.75"
                    />
                  </button>
                </div>
              </td>
              <td>
                <div class="funds-status-cell">
                  <span
                    class="funds-status-cell__primary"
                    :class="statusBadgeToneClass(rowValuationMap.get(row.id)?.statusTone)"
                  >
                    <span
                      class="funds-status-cell__dot"
                      aria-hidden="true"
                    />
                    <span>{{ rowValuationMap.get(row.id)?.statusLabel }}</span>
                  </span>
                  <span
                    v-if="rowValuationMap.get(row.id)?.statusSubLabel"
                    class="funds-status-cell__sub font-numeric"
                  >{{ rowValuationMap.get(row.id)?.statusSubLabel }}</span>
                </div>
              </td>
              <td class="text-right">
                <MarketValue :value="row.amount" />
              </td>
              <td class="text-right">
                <MarketValue
                  :value="rowValuationMap.get(row.id)?.returnPct"
                  kind="percent"
                  :preserve-small-changes="rowValuationMap.get(row.id)?.preserveSmallChanges"
                  :state="signedState(rowValuationMap.get(row.id)?.returnPct)"
                  :tone-level="rowValuationMap.get(row.id)?.returnPctToneLevel"
                />
              </td>
              <td class="text-right">
                <div
                  class="funds-change-cell"
                  :class="{ 'value-flash': flashedIds.has(row.id) }"
                >
                  <span
                    v-if="rowValuationMap.get(row.id)?.isEstimatedAmount"
                    class="funds-change-cell__tag"
                  >测算</span>
                  <span
                    class="font-numeric tabular-nums"
                    :class="rowAmountClass(rowValuationMap.get(row.id)?.amount, rowValuationMap.get(row.id)?.amountToneLevel)"
                  >{{ row.is_cash_asset ? '—' : signedMoney(rowValuationMap.get(row.id)?.amount) }}</span>
                </div>
              </td>
              <td class="funds-table__holding-col text-right">
                <MarketValue
                  :value="row.holding_profit"
                  kind="signed-money"
                  :state="row.holding_profit_state"
                  tone-level="muted"
                />
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 全市场查基金结果（不新增页面，点击直接在估值页同一详情面板打开） -->
      <div
        v-if="searchQuery.trim().length >= 2 && (publicSearching || publicSearchError || publicSearchHits.length)"
        class="public-fund-lookup"
        aria-label="全市场查基金结果"
      >
        <div class="public-fund-lookup__head">
          <span class="public-fund-lookup__title">查全市场基金</span>
          <span class="public-fund-lookup__hint">点击在当前页打开档案、费率与重叠检查</span>
        </div>
        <p
          v-if="publicSearching"
          class="public-fund-lookup__status"
        >
          正在查询公开基金目录…
        </p>
        <p
          v-else-if="publicSearchError"
          class="public-fund-lookup__status is-warn"
        >
          {{ publicSearchError }}
        </p>
        <div
          v-else
          class="public-fund-lookup__list"
        >
          <button
            v-for="hit in publicSearchHits"
            :key="`pub-${hit.code}`"
            type="button"
            class="public-fund-lookup__item ui-press"
            @click="openFundByCode(hit)"
          >
            <span class="public-fund-lookup__item-main">
              <span class="public-fund-lookup__name">{{ hit.name }}</span>
              <span class="public-fund-lookup__code font-numeric">{{ hit.code }}</span>
            </span>
            <span
              class="inline-badge public-fund-lookup__badge"
              :class="heldCodeSet.has(hit.code) ? '' : 'is-info'"
            >
              {{ heldCodeSet.has(hit.code) ? '已持有' : '未持有 · 查档案' }}
            </span>
          </button>
        </div>
      </div>
    </section>

    <!-- 组合分析 -->
    <PortfolioAnalysisPanel
      v-if="funds?.portfolio_analysis"
      :analysis="funds.portfolio_analysis"
      :market-linkage="funds.market_linkage"
      :has-fund-holdings="(funds.summary.fund_holding_count ?? 0) > 0"
    />

    <MarketLinkageDrawer
      v-model:show="marketDrawerOpen"
      :quotes="funds?.market_quotes"
      :linkage="funds?.market_linkage"
      :active-symbol="marketFilterSymbol"
      :initial-symbol="marketDrawerSymbol"
      :rows="funds?.rows ?? []"
      @select-symbol="toggleMarketFilter"
      @open-fund="openFundByCode"
    />

    <FundDetailDrawer
      :show="drawerOpen"
      :fund="selectedFund"
      :display-session="displaySession"
      :today-date="todayDateISO"
      :market-session-status="csiSessionStatus"
      :rows="displayRows"
      :valuations="rowValuationMap"
      :summary="valuationSummaryView"
      :change-label="changeAmountHeaderLabel"
      @close="closeFundDrawer"
      @select="openFundDrawer"
      @copy-code="copyCode"
      @analyze-fund="closeFundDrawer(); dailyBrief?.analyze([$event])"
      @open-fund="openFundByCode"
    />
    <DailyBriefDrawer
      ref="dailyBrief"
      :funds="funds?.rows ?? []"
    />
    <TodayDecisionDrawer ref="todayDecision" />
  </div>
</template>

<style scoped>
.funds-context-band {
  display: flex;
  flex-direction: column;
  gap: 0;
  min-width: 0;
}

.daily-brief-actions {
  align-items: center;
  justify-content: flex-start;
  gap: 8px;
  height: 44px;
  margin-block: -6px;
  border-bottom: 1px solid var(--border-subtle);
}

.funds-status-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  min-width: 0;
}

.funds-status-cell__primary {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  line-height: 18px;
  color: var(--text-secondary);
  white-space: nowrap;
}

.funds-status-cell__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--text-tertiary);
  flex-shrink: 0;
}

.funds-status-cell__primary.is-info {
  color: var(--text-secondary);
}

.funds-status-cell__primary.is-info .funds-status-cell__dot {
  background: var(--text-tertiary);
}

.funds-status-cell__primary.is-warning {
  color: var(--status-warning);
}

.funds-status-cell__primary.is-warning .funds-status-cell__dot {
  background: var(--status-warning);
}

.funds-status-cell__primary.is-error {
  color: var(--status-error);
  font-weight: 500;
}

.funds-status-cell__primary.is-error .funds-status-cell__dot {
  background: var(--status-error);
}

.funds-status-cell__sub {
  font-size: 12px;
  line-height: 16px;
  color: var(--text-tertiary);
  padding-left: 12px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 100%;
}

.funds-change-cell {
  display: inline-flex;
  align-items: baseline;
  justify-content: flex-end;
  gap: 5px;
  white-space: nowrap;
}

.funds-change-cell__tag,
.fund-mobile-row__est-tag {
  font-size: 12px;
  line-height: 16px;
  color: var(--text-tertiary);
  font-weight: 400;
}

.value-flat {
  color: var(--color-flat);
}

.fund-mobile-row__sub-amount {
  color: var(--text-secondary);
}

.fund-mobile-row__sub-sep {
  color: var(--text-tertiary);
}

.fund-mobile-row__status {
  color: var(--text-tertiary);
}

.fund-mobile-row__status.is-info {
  color: var(--text-secondary);
}

.fund-mobile-row__status.is-warning {
  color: var(--status-warning);
}

.fund-mobile-row__status.is-error {
  color: var(--status-error);
  font-weight: 500;
}

.fund-mobile-row__profit-line {
  display: inline-flex;
  align-items: baseline;
  justify-content: flex-end;
  gap: 4px;
}

.market-filter-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 44px;
  padding: 0 10px;
  border: 0;
  border-radius: 999px;
  background: var(--bg-elevated);
  color: var(--text-primary);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  touch-action: manipulation;
}

.market-filter-pill:hover {
  background: var(--bg-elevated-hover);
}

.valuation-search-container :deep(input) {
  min-height: 44px;
  padding-right: 56px;
}

.public-fund-lookup {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 14px;
  border-bottom: 1px solid var(--border-subtle);
  background: var(--bg-elevated);
}

.public-fund-lookup__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 4px 10px;
}

.public-fund-lookup__title {
  font-size: 13px;
  font-weight: 500;
  color: var(--text-primary);
}

.public-fund-lookup__hint {
  font-size: 12px;
  color: var(--text-secondary);
}

.public-fund-lookup__status {
  margin: 0;
  font-size: 12px;
  color: var(--text-secondary);
}

.public-fund-lookup__status.is-warn {
  color: var(--status-warning);
}

.public-fund-lookup__list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 6px;
}

.public-fund-lookup__item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 44px;
  padding: 6px 10px;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  text-align: left;
  cursor: pointer;
  touch-action: manipulation;
  min-width: 0;
}

.public-fund-lookup__item:hover {
  background: var(--bg-surface-hover);
}

.public-fund-lookup__item-main {
  display: flex;
  flex-direction: column;
  min-width: 0;
  flex: 1;
}

.public-fund-lookup__name {
  font-size: 13px;
  font-weight: 500;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.public-fund-lookup__code {
  font-size: 12px;
  color: var(--text-secondary);
}

.public-fund-lookup__badge {
  font-size: 12px;
  line-height: 18px;
}

:root:not([data-theme="dark"]) .public-fund-lookup {
  background: var(--bg-soft);
}

@media (max-width: 768px) {
  .funds-page {
    gap: 2px;
  }

  .daily-brief-actions {
    min-height: 44px;
    height: 44px;
    align-items: center;
    margin-block: 0;
  }

  .funds-blotter :deep(.data-toolbar) {
    gap: 0;
    padding-top: 2px;
    padding-bottom: 2px;
  }

  .funds-blotter :deep(.data-toolbar__controls) {
    padding-top: 0;
    padding-bottom: 0;
  }

  .daily-brief-actions + :deep(.contrib--strip) {
    margin-block: 0;
  }

  .valuation-desktop-only,
  .funds-contrib-desktop {
    display: none !important;
  }

  .valuation-mobile-only {
    display: flex;
  }

  .text-filters--desktop {
    display: none !important;
  }

  /* 移动端搜索收起时，外层容器不占高度 */
  :deep(.data-toolbar:not(.is-mobile-search-open) .data-toolbar__search) {
    display: none !important;
  }

  .valuation-search-container :deep(input) {
    font-size: 16px;
  }

  .public-fund-lookup {
    padding: 6px 0;
  }

  .public-fund-lookup__hint {
    display: none;
  }

  .public-fund-lookup__name {
    font-size: 15px;
    white-space: normal;
    overflow-wrap: anywhere;
  }

  /* 移动端 meta 为空时不留空行 */
  :deep(.data-toolbar:not(.has-mobile-meta) .data-toolbar__meta) {
    display: none !important;
  }

  /* 移动端筛选 Tab 尺寸 ≥ 44×44，保持单行横向滑动不折行 */
  .mobile-filter-tab {
    min-height: 44px;
    min-width: 44px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    white-space: nowrap;
    box-sizing: border-box;
    /* 44px 触摸目标保留，外形收敛为胶囊，避免读起来像方形磁贴 */
    padding-left: 12px;
    padding-right: 12px;
    border-radius: 999px;
  }
}

@media (min-width: 769px) {
  /* 桌面持仓列表作为页面唯一主面板，承托表格与筛选栏；上方概览与行情带保持无框平铺。 */
  .funds-blotter {
    background: var(--bg-surface);
    border: 1px solid var(--border-subtle);
    border-radius: var(--radius-container);
  }

  .funds-blotter :deep(.data-toolbar) {
    padding: 10px 16px;
    border-bottom: 1px solid var(--border-subtle);
  }

  .valuation-desktop-only {
    display: flex;
  }

  .valuation-desktop-only.page-header__status {
    display: block;
  }

  .page-header__status-part + .page-header__status-part::before {
    color: var(--text-tertiary);
    content: ' · ';
  }

  .page-header__status-part.is-warning {
    color: var(--status-warning);
  }

  span.valuation-desktop-only {
    display: inline;
  }

  .valuation-mobile-only,
  .toolbar-mobile-row {
    display: none !important;
  }
}

/* 769px~1279px 紧凑桌面布局（含 1024×768）：隐藏最右持有收益列并固定列宽比例避免超长名称撑出右界，1280px+（1366/1440）完整显示 6 列 */
@media (min-width: 769px) and (max-width: 1279px) {
  .funds-table__holding-col {
    display: none;
  }

  .funds-table {
    table-layout: fixed;
  }

  :deep(.funds-table th),
  :deep(.funds-table td) {
    min-width: 0 !important;
    padding-left: 10px;
    padding-right: 10px;
  }

  :deep(.funds-table th:first-child),
  :deep(.funds-table td:first-child) {
    width: 33%;
    padding-left: 14px;
  }

  :deep(.funds-table th:nth-child(2)),
  :deep(.funds-table td:nth-child(2)) {
    width: 23%;
  }

  :deep(.funds-table th:nth-child(3)),
  :deep(.funds-table td:nth-child(3)) {
    width: 15%;
  }

  :deep(.funds-table th:nth-child(4)),
  :deep(.funds-table td:nth-child(4)) {
    width: 13%;
  }

  :deep(.funds-table th:nth-child(5)),
  :deep(.funds-table td:nth-child(5)) {
    width: 16%;
    padding-right: 14px;
  }
}

/* 769px~1366px 桌面头部紧凑适配，减少顶部占用高度 */
@media (min-width: 769px) and (max-width: 1366px) {
  :deep(.page-header) {
    display: flex !important;
    flex-direction: row !important;
    align-items: center !important;
    justify-content: space-between !important;
    gap: 16px !important;
    padding-bottom: 0 !important;
  }

  :deep(.page-header__heading) {
    display: flex !important;
    align-items: baseline !important;
    gap: 12px !important;
    flex-shrink: 0 !important;
  }

  :deep(.page-title) {
    font-size: 22px !important;
    line-height: 28px !important;
  }

  :deep(.page-header__tools) {
    display: flex !important;
    align-items: center !important;
    justify-content: flex-end !important;
    gap: 10px !important;
    flex: 1 !important;
    min-width: 0 !important;
  }

  :deep(.page-header__status) {
    display: block !important;
    white-space: nowrap !important;
    overflow: hidden !important;
    text-overflow: ellipsis !important;
  }
}
</style>
