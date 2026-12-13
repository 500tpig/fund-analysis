<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import {
  AlertTriangle,
  CalendarDays,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
} from '@lucide/vue'
import { fetchProfitCalendar } from '@/api/client'
import type {
  ProfitCalendarCoverageStatus,
  ProfitCalendarDateBasis,
  ProfitCalendarDay,
  ProfitCalendarMonthSummary,
  ProfitCalendarResponse,
} from '@/api/types'
import { formatMoney, formatMonthDay } from '@/shared/formatters'

type CalendarMode = 'day' | 'month'

interface CalendarGridCell {
  key: string
  dayNumber: number | null
  dateKey: string | null
  record: ProfitCalendarDay | null
  isToday: boolean
}

const WEEKDAYS = ['一', '二', '三', '四', '五', '六', '日']

const expanded = ref(true)
const mode = ref<CalendarMode>('day')
const dateBasis = ref<ProfitCalendarDateBasis>('disclosure_date')
const loading = ref(true)
const error = ref('')
const data = ref<ProfitCalendarResponse | null>(null)
const selectedDate = ref<string | null>(null)

let requestSeq = 0

function parseMonthKey(monthKey: string): { year: number; month: number } {
  const [y, m] = monthKey.split('-').map(Number)
  return { year: y, month: m }
}

function shiftMonth(monthKey: string, delta: number): string {
  const { year, month } = parseMonthKey(monthKey)
  const total = year * 12 + (month - 1) + delta
  const nextYear = Math.floor(total / 12)
  const nextMonth = (total % 12) + 1
  return `${String(nextYear).padStart(4, '0')}-${String(nextMonth).padStart(2, '0')}`
}

async function loadCalendar(params?: { month?: string; year?: number; date_basis?: ProfitCalendarDateBasis }) {
  const seq = ++requestSeq
  loading.value = true
  error.value = ''
  const targetBasis = params?.date_basis ?? dateBasis.value
  try {
    const res = await fetchProfitCalendar({
      month: params?.month,
      year: params?.year,
      date_basis: targetBasis,
    })
    if (seq !== requestSeq) return
    data.value = res
    if (res.days.length > 0) {
      const stillExists = selectedDate.value && res.days.some((d) => d.date === selectedDate.value)
      selectedDate.value = stillExists ? selectedDate.value : res.days[res.days.length - 1].date
    } else {
      selectedDate.value = null
    }
  } catch (caught) {
    if (seq !== requestSeq) return
    error.value = caught instanceof Error ? caught.message : '读取盈亏日历失败'
  } finally {
    if (seq === requestSeq) {
      loading.value = false
    }
  }
}

function setDateBasis(nextBasis: ProfitCalendarDateBasis) {
  if (dateBasis.value === nextBasis) return
  dateBasis.value = nextBasis
  if (data.value) {
    void loadCalendar({ month: data.value.month, date_basis: nextBasis })
  } else {
    void loadCalendar({ date_basis: nextBasis })
  }
}

onMounted(() => {
  void loadCalendar()
})

const currentMonthKey = computed(() => data.value?.month ?? '')
const currentYear = computed(() => data.value?.year ?? new Date().getFullYear())
const todayDate = computed(() => data.value?.as_of_date ?? '')
const todayMonthKey = computed(() => (todayDate.value ? todayDate.value.slice(0, 7) : ''))

const monthTitle = computed(() => {
  if (!currentMonthKey.value) return '—'
  const { year, month } = parseMonthKey(currentMonthKey.value)
  return `${year} 年 ${month} 月`
})

const canGoNextMonth = computed(() => {
  if (!currentMonthKey.value || !todayMonthKey.value) return false
  return currentMonthKey.value < todayMonthKey.value
})

const canGoNextYear = computed(() => {
  if (!todayDate.value) return false
  return currentYear.value < Number(todayDate.value.slice(0, 4))
})

const dayMap = computed(() => {
  const map = new Map<string, ProfitCalendarDay>()
  for (const item of data.value?.days ?? []) {
    map.set(item.date, item)
  }
  return map
})

const calendarCells = computed<CalendarGridCell[]>(() => {
  if (!currentMonthKey.value) return []
  const { year, month } = parseMonthKey(currentMonthKey.value)
  const firstWeekday = (new Date(Date.UTC(year, month - 1, 1)).getUTCDay() + 6) % 7 // 周一=0
  const daysInMonth = new Date(Date.UTC(year, month, 0)).getUTCDate()

  const cells: CalendarGridCell[] = []
  for (let i = 0; i < firstWeekday; i += 1) {
    cells.push({ key: `pad-start-${i}`, dayNumber: null, dateKey: null, record: null, isToday: false })
  }
  for (let d = 1; d <= daysInMonth; d += 1) {
    const dateKey = `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-${String(d).padStart(2, '0')}`
    cells.push({
      key: dateKey,
      dayNumber: d,
      dateKey,
      record: dayMap.value.get(dateKey) ?? null,
      isToday: dateKey === todayDate.value,
    })
  }
  const trailing = (7 - (cells.length % 7)) % 7
  for (let i = 0; i < trailing; i += 1) {
    cells.push({ key: `pad-end-${i}`, dayNumber: null, dateKey: null, record: null, isToday: false })
  }
  return cells
})

const selectedDay = computed<ProfitCalendarDay | null>(() => {
  if (!selectedDate.value) return null
  return dayMap.value.get(selectedDate.value) ?? null
})

function numOf(value: string | null | undefined): number | null {
  if (value === null || value === undefined || value === '') return null
  const num = Number(value)
  return Number.isFinite(num) ? num : null
}

function toneClass(value: string | null | undefined): string {
  const num = numOf(value)
  if (num === null) return 'text-(--text-tertiary)'
  if (num > 0) return 'text-(--market-up-strong)'
  if (num < 0) return 'text-(--market-down-strong)'
  return 'text-(--color-flat)'
}

function signedFullMoney(value: string | null | undefined): string {
  const num = numOf(value)
  if (num === null) return '—'
  if (num === 0) return '0.00'
  const absText = formatMoney(Math.abs(num))
  return num > 0 ? `+${absText}` : `-${absText}`
}

/** 手机窄屏日历单元格专用紧凑金额（保持 >= 12px 且 7 列不溢出），明细始终展示完整两位小数。 */
function signedCompactCellMoney(value: string | null | undefined): string {
  const num = numOf(value)
  if (num === null) return '—'
  if (num === 0) return '0.00'
  const sign = num > 0 ? '+' : '-'
  const abs = Math.abs(num)
  if (abs >= 10000) return `${sign}${(abs / 10000).toFixed(1)}w`
  if (abs >= 1000) return `${sign}${(abs / 1000).toFixed(1)}k`
  if (abs >= 100) return `${sign}${Math.round(abs)}`
  if (abs >= 10) return `${sign}${Math.round(abs)}`
  return `${sign}${abs.toFixed(1)}`
}

function signedPct(value: string | null | undefined): string {
  const num = numOf(value)
  if (num === null) return '—'
  if (num === 0) return '0.00%'
  return `${num > 0 ? '+' : ''}${num.toFixed(2)}%`
}

function coverageBadgeText(summary: ProfitCalendarMonthSummary | null | undefined): string {
  if (!summary || summary.coverage_status === 'none') return '暂无记录'
  if (summary.coverage_status === 'complete') return '完整覆盖'
  if (summary.min_covered_holdings === summary.max_covered_holdings) {
    return `部分覆盖 · ${summary.max_covered_holdings}/${summary.total_holdings} 只`
  }
  return `部分覆盖 · ${summary.min_covered_holdings}–${summary.max_covered_holdings}/${summary.total_holdings} 只`
}

function coverageBadgeClass(status: ProfitCalendarCoverageStatus | undefined): string {
  if (status === 'complete') return 'pc-badge pc-badge--info'
  if (status === 'partial') return 'pc-badge pc-badge--warn'
  return 'pc-badge pc-badge--muted'
}

function formatFullDayHeading(dateKey: string): string {
  const [y, m, d] = dateKey.split('-').map(Number)
  return `${y} 年 ${m} 月 ${d} 日`
}

function monthLabel(monthKey: string): string {
  return `${Number(monthKey.slice(5, 7))} 月`
}

function stepPrev() {
  if (!data.value) return
  if (mode.value === 'day') {
    void loadCalendar({ month: shiftMonth(data.value.month, -1) })
  } else {
    void loadCalendar({ year: data.value.year - 1 })
  }
}

function stepNext() {
  if (!data.value) return
  if (mode.value === 'day') {
    if (!canGoNextMonth.value) return
    void loadCalendar({ month: shiftMonth(data.value.month, 1) })
  } else {
    if (!canGoNextYear.value) return
    void loadCalendar({ year: data.value.year + 1 })
  }
}

function jumpToTodayMonth() {
  if (!todayMonthKey.value) return
  mode.value = 'day'
  void loadCalendar({ month: todayMonthKey.value })
}

function openMonthFromYearView(monthItem: ProfitCalendarMonthSummary) {
  mode.value = 'day'
  if (data.value && monthItem.month === data.value.month) return
  void loadCalendar({ month: monthItem.month })
}

function selectDayCell(cell: CalendarGridCell) {
  if (!cell.record || !cell.dateKey) return
  selectedDate.value = cell.dateKey
}

function retry() {
  if (data.value) {
    void loadCalendar({ month: data.value.month })
  } else {
    void loadCalendar()
  }
}
</script>

<template>
  <section class="pc-panel">
    <div class="pc-header">
      <div class="min-w-0">
        <div class="flex flex-wrap items-center gap-2">
          <CalendarDays
            class="h-4 w-4 shrink-0 text-(--text-secondary)"
            :stroke-width="1.75"
            aria-hidden="true"
          />
          <h2 class="text-[15px] font-semibold text-(--text-primary)">
            收益分析 · 盈亏日历
          </h2>
          <span
            v-if="data"
            :class="coverageBadgeClass(data.month_summary.coverage_status)"
          >
            {{ coverageBadgeText(data.month_summary) }}
          </span>
        </div>
        <p class="mt-0.5 text-[12px] text-(--text-secondary)">
          {{
            dateBasis === 'disclosure_date'
              ? '按官方净值披露日（同支付宝收益明细口径）汇总；QDII 次日披露并入披露当天。'
              : '按官方净值所属交易日汇总；QDII 晚披露自动回填到所属交易日。'
          }}
        </p>
      </div>

      <button
        type="button"
        class="pc-icon-btn"
        :aria-expanded="expanded"
        :aria-label="expanded ? '收起盈亏日历' : '展开盈亏日历'"
        @click="expanded = !expanded"
      >
        <span class="text-[12px]">{{ expanded ? '收起' : '展开' }}</span>
        <ChevronUp
          v-if="expanded"
          class="h-4 w-4"
          :stroke-width="1.75"
          aria-hidden="true"
        />
        <ChevronDown
          v-else
          class="h-4 w-4"
          :stroke-width="1.75"
          aria-hidden="true"
        />
      </button>
    </div>

    <div
      v-if="expanded"
      class="mt-3 space-y-3"
    >
      <!-- 工具栏：口径切换 + 日/月视图切换 + 翻月/翻年 -->
      <div class="pc-toolbar">
        <div class="flex flex-wrap items-center gap-2">
          <div
            class="pc-segmented"
            role="group"
            aria-label="日历日期口径"
          >
            <button
              type="button"
              class="pc-seg-btn"
              :class="{ 'is-active': dateBasis === 'disclosure_date' }"
              :aria-pressed="dateBasis === 'disclosure_date'"
              :disabled="loading"
              @click="setDateBasis('disclosure_date')"
            >
              按披露日（同支付宝）
            </button>
            <button
              type="button"
              class="pc-seg-btn"
              :class="{ 'is-active': dateBasis === 'nav_date' }"
              :aria-pressed="dateBasis === 'nav_date'"
              :disabled="loading"
              @click="setDateBasis('nav_date')"
            >
              按净值日
            </button>
          </div>

          <div
            class="pc-segmented"
            role="group"
            aria-label="日历视图切换"
          >
            <button
              type="button"
              class="pc-seg-btn"
              :class="{ 'is-active': mode === 'day' }"
              :aria-pressed="mode === 'day'"
              @click="mode = 'day'"
            >
              日视图
            </button>
            <button
              type="button"
              class="pc-seg-btn"
              :class="{ 'is-active': mode === 'month' }"
              :aria-pressed="mode === 'month'"
              @click="mode = 'month'"
            >
              月视图
            </button>
          </div>
        </div>

        <div class="pc-nav">
          <button
            type="button"
            class="pc-nav-btn"
            :disabled="loading"
            :aria-label="mode === 'day' ? '上个月' : '上一年'"
            @click="stepPrev"
          >
            <ChevronLeft
              class="h-4 w-4"
              :stroke-width="1.75"
              aria-hidden="true"
            />
          </button>
          <span class="pc-nav-label font-numeric">
            {{ mode === 'day' ? monthTitle : `${currentYear} 年` }}
          </span>
          <button
            type="button"
            class="pc-nav-btn"
            :disabled="loading || (mode === 'day' ? !canGoNextMonth : !canGoNextYear)"
            :aria-label="mode === 'day' ? '下个月' : '下一年'"
            @click="stepNext"
          >
            <ChevronRight
              class="h-4 w-4"
              :stroke-width="1.75"
              aria-hidden="true"
            />
          </button>
          <button
            v-if="todayMonthKey && (mode === 'month' || currentMonthKey !== todayMonthKey)"
            type="button"
            class="pc-today-btn"
            :disabled="loading"
            @click="jumpToTodayMonth"
          >
            本月
          </button>
        </div>
      </div>

      <!-- 错误态 -->
      <div
        v-if="error"
        role="alert"
        class="alert-banner alert-banner--error"
      >
        <AlertTriangle
          class="h-4 w-4 shrink-0"
          :stroke-width="1.75"
          aria-hidden="true"
        />
        <span class="flex-1">{{ error }}</span>
        <button
          type="button"
          class="min-h-[44px] min-w-11 cursor-pointer text-[13px] underline"
          @click="retry"
        >
          重试
        </button>
      </div>

      <!-- 首次加载态 -->
      <div
        v-else-if="loading && !data"
        class="space-y-2.5"
        aria-busy="true"
      >
        <div class="skeleton h-16 w-full rounded-(--radius-control)" />
        <div class="skeleton h-52 w-full rounded-(--radius-control)" />
      </div>

      <template v-else-if="data">
        <!-- 月度核心概览 -->
        <div
          v-if="mode === 'day'"
          class="pc-summary"
          :class="{ 'opacity-65': loading }"
        >
          <div class="min-w-0">
            <p class="text-[12px] text-(--text-secondary)">
              {{ data.month_summary.coverage_status === 'complete' ? '本月已核对收益' : '本月已核对小计（部分覆盖）' }}
            </p>
            <p
              class="mt-0.5 text-[22px] font-semibold leading-tight font-numeric"
              :class="toneClass(data.month_summary.verified_profit)"
            >
              {{ data.month_summary.verified_profit !== null ? `${signedFullMoney(data.month_summary.verified_profit)} 元` : '—' }}
            </p>
          </div>
          <div class="pc-summary-meta font-numeric">
            <span class="text-[12px] text-(--text-secondary)">
              有记录 {{ data.month_summary.recorded_days }} 天
              <template v-if="data.month_summary.recorded_days > 0">
                （<span class="text-(--market-up-strong)">{{ data.month_summary.positive_days }} 盈</span> ·
                <span class="text-(--market-down-strong)">{{ data.month_summary.negative_days }} 亏</span><template v-if="data.month_summary.flat_days > 0"> · {{ data.month_summary.flat_days }} 平</template>）
              </template>
            </span>
            <span class="text-[12px] text-(--text-tertiary)">
              整账户收益率与走势：—（补齐全部基准后开放）
            </span>
          </div>
        </div>

        <!-- 日视图：7 列日历 -->
        <div
          v-if="mode === 'day'"
          class="space-y-3"
          :class="{ 'opacity-65': loading }"
        >
          <div
            class="pc-weekdays"
            aria-hidden="true"
          >
            <span
              v-for="label in WEEKDAYS"
              :key="label"
              class="pc-weekday"
            >
              {{ label }}
            </span>
          </div>

          <div
            class="pc-grid"
            role="grid"
            :aria-label="`${monthTitle}盈亏日历`"
          >
            <template
              v-for="cell in calendarCells"
              :key="cell.key"
            >
              <div
                v-if="cell.dayNumber === null"
                class="pc-cell pc-cell--pad"
                aria-hidden="true"
              />
              <button
                v-else-if="cell.record"
                type="button"
                class="pc-cell pc-cell--interactive"
                :class="{
                  'is-selected': selectedDate === cell.dateKey,
                  'is-today': cell.isToday,
                }"
                :aria-pressed="selectedDate === cell.dateKey"
                :aria-label="`${cell.dateKey}，已核对 ${cell.record.verified_count}/${cell.record.total_holdings} 只，收益 ${signedFullMoney(cell.record.verified_profit)} 元`"
                @click="selectDayCell(cell)"
              >
                <span class="pc-cell-day font-numeric">
                  {{ cell.dayNumber }}
                  <span
                    v-if="cell.record.coverage_status === 'partial'"
                    class="pc-partial-dot"
                    aria-hidden="true"
                  />
                </span>
                <span
                  class="pc-cell-val pc-cell-val--compact font-numeric"
                  :class="toneClass(cell.record.verified_profit)"
                >
                  {{ signedCompactCellMoney(cell.record.verified_profit) }}
                </span>
                <span
                  class="pc-cell-val pc-cell-val--full font-numeric"
                  :class="toneClass(cell.record.verified_profit)"
                >
                  {{ signedFullMoney(cell.record.verified_profit) }}
                </span>
              </button>
              <div
                v-else
                class="pc-cell pc-cell--empty"
                :class="{ 'is-today': cell.isToday }"
              >
                <span class="pc-cell-day font-numeric">{{ cell.dayNumber }}</span>
                <span class="pc-cell-val text-(--text-tertiary) font-numeric">—</span>
              </div>
            </template>
          </div>

          <!-- 选中日期明细 -->
          <div
            v-if="selectedDay"
            class="pc-detail"
          >
            <div class="pc-detail-head">
              <div class="min-w-0">
                <div class="flex flex-wrap items-center gap-2">
                  <h3 class="text-[14px] font-semibold text-(--text-primary) font-numeric">
                    {{ formatFullDayHeading(selectedDay.date) }}
                  </h3>
                  <span :class="coverageBadgeClass(selectedDay.coverage_status)">
                    已核对 {{ selectedDay.verified_count }}/{{ selectedDay.total_holdings }} 只
                  </span>
                </div>
                <p
                  v-if="selectedDay.has_delayed_disclosure"
                  class="mt-0.5 text-[12px] text-(--text-tertiary)"
                >
                  {{
                    dateBasis === 'disclosure_date'
                      ? '含跨日披露的 QDII 基金，下表已标注对应净值所属日。'
                      : '含跨日披露基金（如 QDII），下表已标注实际披露日期。'
                  }}
                </p>
              </div>
              <p
                class="shrink-0 text-[16px] font-semibold font-numeric"
                :class="toneClass(selectedDay.verified_profit)"
              >
                {{ signedFullMoney(selectedDay.verified_profit) }} 元
              </p>
            </div>

            <ul
              class="pc-fund-list"
              role="list"
            >
              <li
                v-for="item in selectedDay.items"
                :key="`${item.code}-${item.nav_date}`"
                class="pc-fund-row"
              >
                <div class="min-w-0 flex-1">
                  <p class="truncate text-[13px] font-medium text-(--text-primary)">
                    {{ item.name }}
                  </p>
                  <p class="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[12px] text-(--text-tertiary) font-numeric">
                    <span>{{ item.code }}</span>
                    <span
                      v-if="dateBasis === 'disclosure_date' && item.nav_date !== selectedDay.date"
                      class="pc-inline-tag"
                    >
                      {{ formatMonthDay(item.nav_date) }} 净值
                    </span>
                    <span
                      v-else-if="dateBasis === 'nav_date' && item.is_delayed_disclosure && item.first_seen_date"
                      class="pc-inline-tag"
                    >
                      披露于 {{ formatMonthDay(item.first_seen_date) }}
                    </span>
                  </p>
                </div>
                <div class="shrink-0 text-right font-numeric">
                  <p
                    class="text-[13px] font-medium"
                    :class="toneClass(item.daily_profit)"
                  >
                    {{ signedFullMoney(item.daily_profit) }}
                  </p>
                  <p
                    class="text-[12px]"
                    :class="toneClass(item.return_pct)"
                  >
                    {{ signedPct(item.return_pct) }}
                  </p>
                </div>
              </li>
            </ul>
          </div>

          <p
            v-else
            class="pc-empty-note"
          >
            {{ monthTitle }} 暂无已核对持仓净值收益记录。
          </p>
        </div>

        <!-- 月视图：当年 12 个月汇总 -->
        <div
          v-else
          class="pc-month-grid"
          :class="{ 'opacity-65': loading }"
        >
          <button
            v-for="m in data.months"
            :key="m.month"
            type="button"
            class="pc-month-card"
            :class="{
              'is-active': m.month === data.month,
              'is-empty': m.recorded_days === 0,
            }"
            :aria-label="`${m.month}，${m.recorded_days > 0 ? `已核对小计 ${signedFullMoney(m.verified_profit)} 元，记录 ${m.recorded_days} 天` : '暂无记录'}`"
            @click="openMonthFromYearView(m)"
          >
            <div class="flex items-center justify-between gap-1">
              <span class="text-[13px] font-medium text-(--text-primary) font-numeric">
                {{ monthLabel(m.month) }}
              </span>
              <span
                v-if="m.coverage_status === 'partial'"
                class="pc-partial-dot"
                title="部分覆盖"
                aria-hidden="true"
              />
            </div>
            <p
              class="mt-1.5 text-[14px] font-semibold font-numeric"
              :class="toneClass(m.verified_profit)"
            >
              {{ m.verified_profit !== null ? signedFullMoney(m.verified_profit) : '—' }}
            </p>
            <p class="mt-0.5 text-[12px] text-(--text-tertiary) font-numeric">
              {{ m.recorded_days > 0 ? `${m.recorded_days} 天 · ${m.min_covered_holdings}–${m.max_covered_holdings} 只` : '暂无记录' }}
            </p>
          </button>
        </div>

        <!-- 早期缺失披露时间的历史提示 -->
        <div
          v-if="dateBasis === 'disclosure_date' && data.unattributed_records > 0"
          class="pc-basis-hint"
        >
          <span>
            另有 {{ data.unattributed_records }} 条早期净值记录缺少披露时间，未计入按披露日视图。
          </span>
          <button
            type="button"
            class="pc-link-btn"
            :disabled="loading"
            @click="setDateBasis('nav_date')"
          >
            切到按净值日查看
          </button>
        </div>

        <!-- 覆盖说明与未确认基准折叠清单 -->
        <details
          v-if="data.account_coverage.unconfirmed_count > 0"
          class="pc-coverage-details"
        >
          <summary class="pc-coverage-summary">
            <span>
              当前 {{ data.account_coverage.verified_holdings }}/{{ data.account_coverage.total_holdings }} 只持仓已核对（金额占比 {{ data.account_coverage.verified_amount_pct }}%），{{ data.account_coverage.unconfirmed_count }} 只待补基准
            </span>
          </summary>
          <div class="mt-2 space-y-2 border-t border-(--border-subtle) pt-2 text-[12px] text-(--text-secondary)">
            <p>{{ data.account_coverage.account_curve_note }}</p>
            <ul
              class="space-y-1.5"
              role="list"
            >
              <li
                v-for="item in data.account_coverage.unconfirmed_holdings"
                :key="item.code"
                class="flex items-center justify-between gap-2 font-numeric"
              >
                <span class="min-w-0 truncate text-(--text-primary)">
                  {{ item.code }} {{ item.name }}
                </span>
                <span class="shrink-0 text-(--text-secondary)">
                  ¥{{ formatMoney(Number(item.amount)) }}
                </span>
              </li>
            </ul>
          </div>
        </details>
      </template>
    </div>
  </section>
</template>

<style scoped>
.pc-panel {
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-container);
  background: var(--bg-surface);
  padding: 14px 16px;
}

.pc-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.pc-icon-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 44px;
  min-width: 44px;
  padding: 0 10px;
  border-radius: var(--radius-control);
  border: 1px solid var(--border-subtle);
  background: var(--bg-soft);
  color: var(--text-secondary);
  cursor: pointer;
  touch-action: manipulation;
  flex-shrink: 0;
  transition: opacity var(--dur-micro) var(--ease-out);
}

.pc-icon-btn:hover {
  background: var(--bg-surface-hover);
  color: var(--text-primary);
}

.pc-icon-btn:focus-visible,
.pc-seg-btn:focus-visible,
.pc-nav-btn:focus-visible,
.pc-today-btn:focus-visible,
.pc-cell--interactive:focus-visible,
.pc-month-card:focus-visible,
.pc-coverage-summary:focus-visible {
  outline: var(--focus-ring);
  outline-offset: var(--focus-offset);
}

.pc-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.pc-segmented {
  display: inline-flex;
  padding: 2px;
  border-radius: var(--radius-control);
  border: 1px solid var(--border-subtle);
  background: var(--bg-soft);
}

.pc-seg-btn {
  min-height: 44px;
  min-width: 64px;
  padding: 0 12px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: var(--text-secondary);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  touch-action: manipulation;
}

.pc-seg-btn.is-active {
  background: var(--bg-surface);
  border-color: var(--border-subtle);
  color: var(--text-primary);
}

.pc-nav {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.pc-nav-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 44px;
  min-height: 44px;
  border-radius: var(--radius-control);
  border: 1px solid var(--border-subtle);
  background: var(--bg-surface);
  color: var(--text-primary);
  cursor: pointer;
  touch-action: manipulation;
}

.pc-nav-btn:hover:not(:disabled) {
  background: var(--bg-surface-hover);
}

.pc-nav-btn:disabled,
.pc-today-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.pc-nav-label {
  min-width: 104px;
  text-align: center;
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
}

.pc-today-btn {
  min-height: 44px;
  min-width: 48px;
  padding: 0 10px;
  border-radius: var(--radius-control);
  border: 1px solid var(--border-subtle);
  background: var(--bg-soft);
  color: var(--text-secondary);
  font-size: 12px;
  cursor: pointer;
  touch-action: manipulation;
}

.pc-today-btn:hover:not(:disabled) {
  background: var(--bg-surface-hover);
  color: var(--text-primary);
}

.pc-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 8px 16px;
  padding: 12px 14px;
  border-radius: var(--radius-control);
  background: var(--bg-soft);
  border: 1px solid var(--border-subtle);
}

.pc-summary-meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
  align-items: flex-end;
}

.pc-weekdays {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 4px;
}

.pc-weekday {
  text-align: center;
  font-size: 12px;
  color: var(--text-tertiary);
  padding: 2px 0;
}

.pc-grid {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 4px;
}

.pc-cell {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  min-height: 52px;
  min-width: 0;
  padding: 4px 2px;
  border-radius: var(--radius-control);
  border: 1px solid transparent;
  background: transparent;
}

.pc-cell--pad {
  visibility: hidden;
}

.pc-cell--empty {
  background: var(--bg-soft);
  opacity: 0.72;
}

.pc-cell--interactive {
  background: var(--bg-surface);
  border-color: var(--border-subtle);
  cursor: pointer;
  touch-action: manipulation;
  transition: transform var(--dur-micro) var(--ease-out);
}

.pc-cell--interactive:hover {
  background: var(--bg-surface-hover);
}

.pc-cell--interactive:active {
  transform: scale(0.98);
}

.pc-cell--interactive.is-selected {
  border-color: var(--brand-accent);
  background: var(--bg-elevated-hover);
  box-shadow: inset 0 0 0 1px var(--brand-accent);
}

.pc-cell.is-today .pc-cell-day {
  color: var(--brand-accent);
  font-weight: 700;
}

.pc-cell-day {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: 12px;
  line-height: 1.2;
  color: var(--text-secondary);
}

.pc-partial-dot {
  width: 5px;
  height: 5px;
  border-radius: 9999px;
  background: var(--status-warning);
  flex-shrink: 0;
}

.pc-cell-val {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  line-height: 1.2;
  font-weight: 500;
}

.pc-cell-val--full {
  display: none;
}

@media (min-width: 640px) {
  .pc-cell-val--compact {
    display: none;
  }

  .pc-cell-val--full {
    display: inline;
  }

  .pc-cell {
    min-height: 58px;
    padding: 6px 4px;
  }
}

@media (max-width: 480px) {
  .pc-panel {
    padding: 12px;
  }

  .pc-grid,
  .pc-weekdays {
    gap: 2px;
  }

  .pc-summary-meta {
    align-items: flex-start;
  }
}

.pc-detail {
  border-top: 1px solid var(--border-subtle);
  padding-top: 12px;
}

.pc-detail-head {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.pc-fund-list {
  margin-top: 10px;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-control);
  background: var(--bg-soft);
}

.pc-fund-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 9px 12px;
  border-top: 1px solid var(--border-subtle);
}

.pc-fund-row:first-child {
  border-top: 0;
}

.pc-inline-tag {
  display: inline-flex;
  align-items: center;
  padding: 0 6px;
  border-radius: 9999px;
  background: var(--status-info-bg);
  color: var(--status-info);
  font-size: 12px;
  line-height: 1.4;
}

.pc-empty-note {
  padding: 12px;
  border-radius: var(--radius-control);
  background: var(--bg-soft);
  text-align: center;
  font-size: 13px;
  color: var(--text-secondary);
}

.pc-month-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(96px, 1fr));
  gap: 8px;
}

.pc-month-card {
  display: flex;
  flex-direction: column;
  text-align: left;
  min-height: 76px;
  padding: 10px 12px;
  border-radius: var(--radius-control);
  border: 1px solid var(--border-subtle);
  background: var(--bg-surface);
  cursor: pointer;
  touch-action: manipulation;
  transition: transform var(--dur-micro) var(--ease-out);
}

.pc-month-card:hover {
  background: var(--bg-surface-hover);
}

.pc-month-card:active {
  transform: scale(0.98);
}

.pc-month-card.is-active {
  border-color: var(--brand-accent);
  box-shadow: inset 0 0 0 1px var(--brand-accent);
}

.pc-month-card.is-empty {
  background: var(--bg-soft);
}

.pc-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 9999px;
  font-size: 12px;
  line-height: 1.3;
  font-weight: 500;
  border: 1px solid transparent;
}

.pc-badge--info {
  background: var(--status-info-bg);
  border-color: var(--status-info-border);
  color: var(--status-info);
}

.pc-badge--warn {
  background: var(--status-warning-bg);
  border-color: var(--status-warning-border);
  color: var(--status-warning);
}

.pc-badge--muted {
  background: var(--status-muted-bg);
  color: var(--text-secondary);
}

.pc-coverage-details {
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-control);
  background: var(--bg-soft);
  padding: 8px 12px;
}

.pc-coverage-summary {
  display: flex;
  align-items: center;
  min-height: 44px;
  cursor: pointer;
  font-size: 12px;
  color: var(--text-secondary);
  list-style: none;
  touch-action: manipulation;
}

.pc-coverage-summary::-webkit-details-marker {
  display: none;
}

.pc-coverage-summary::before {
  content: '▸';
  margin-right: 6px;
  color: var(--text-tertiary);
  transition: transform var(--dur-micro) var(--ease-out);
}

.pc-coverage-details[open] > .pc-coverage-summary::before {
  transform: rotate(90deg);
}

.pc-basis-hint {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 12px;
  border-radius: var(--radius-control);
  border: 1px solid var(--border-subtle);
  background: var(--bg-soft);
  font-size: 12px;
  color: var(--text-secondary);
}

.pc-link-btn {
  min-height: 44px;
  padding: 0 4px;
  border: 0;
  background: transparent;
  color: var(--brand-accent);
  font-size: 12px;
  font-weight: 500;
  text-decoration: underline;
  text-underline-offset: 2px;
  cursor: pointer;
  touch-action: manipulation;
}

.pc-link-btn:focus-visible {
  outline: var(--focus-ring);
  outline-offset: var(--focus-offset);
}
</style>
