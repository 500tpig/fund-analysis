<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { PortfolioCashDailyRow, PortfolioCashLedger, PortfolioCashLedgerScenario } from '@/api/types'
import { formatCompactMoney, formatMonthDay } from '@/shared/formatters'

interface Props {
  ledger: PortfolioCashLedger
  cashFloor: string | number | null | undefined
}

const props = defineProps<Props>()

type StressKey = 'combined_stress' | 'salary_delayed' | 'without_pending' | 'redemption_delayed'

const stressTabs: Array<{ key: StressKey; label: string }> = [
  { key: 'combined_stress', label: '组合压力' },
  { key: 'salary_delayed', label: '工资晚到' },
  { key: 'without_pending', label: '赎回未到' },
  { key: 'redemption_delayed', label: '赎回晚到' },
]

const activeStress = ref<StressKey>('combined_stress')
const hoverIndex = ref<number | null>(null)
const containerRef = ref<HTMLDivElement | null>(null)
const svgWidth = ref(640)
let resizeObserver: ResizeObserver | null = null

const height = 188
const plot = { left: 60, right: 14, top: 18, bottom: 26 }
const plotHeight = height - plot.top - plot.bottom
const breachClipId = `cash-breach-clip-${Math.random().toString(36).slice(2, 8)}`

function formatMoney(val: number): string {
  const abs = Math.abs(val)
  return `${val < 0 ? '-' : ''}¥${formatCompactMoney(abs)}`
}

onMounted(() => {
  watch(containerRef, (el) => {
    resizeObserver?.disconnect()
    if (!el) return
    const measure = () => {
      if (el.clientWidth > 0) svgWidth.value = el.clientWidth
    }
    measure()
    resizeObserver = new ResizeObserver(measure)
    resizeObserver.observe(el)
  }, { immediate: true, flush: 'post' })
})

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  resizeObserver = null
})

const floorValue = computed<number | null>(() => {
  if (props.cashFloor == null || props.cashFloor === '') return null
  const num = Number(props.cashFloor)
  return Number.isFinite(num) ? num : null
})

const normalScenario = computed<PortfolioCashLedgerScenario | null>(() => (
  props.ledger.scenarios?.normal ?? null
))

const stressScenario = computed<PortfolioCashLedgerScenario | null>(() => (
  props.ledger.scenarios?.[activeStress.value]
  ?? props.ledger.scenarios?.combined_stress
  ?? normalScenario.value
))

const availableStressTabs = computed(() => (
  stressTabs.filter(tab => Boolean(props.ledger.scenarios?.[tab.key]?.daily?.length))
))

const normalRows = computed<PortfolioCashDailyRow[]>(() => normalScenario.value?.daily ?? [])
const stressRows = computed<PortfolioCashDailyRow[]>(() => stressScenario.value?.daily ?? [])

const defaultInspectIndex = computed(() => {
  if (!stressRows.value.length) return 0
  const idx = stressRows.value.findIndex(row => row.is_min_day)
  return idx >= 0 ? idx : 0
})

const activeIndex = computed(() => {
  const len = normalRows.value.length
  if (!len) return 0
  const raw = hoverIndex.value ?? defaultInspectIndex.value
  return Math.max(0, Math.min(len - 1, raw))
})

const inspectedDay = computed(() => {
  const normal = normalRows.value[activeIndex.value] ?? null
  const stress = stressRows.value[activeIndex.value] ?? normal
  if (!normal && !stress) return null
  const row = stress ?? normal
  const stressEvents = stress?.events ?? []
  const normalEvents = normal?.events ?? []
  const deferredInStress = stressEvents.length === 0 && normalEvents.length > 0 && stress !== normal
  return {
    date: row.date,
    normalMin: normal ? Number(normal.intraday_min_balance) : null,
    stressMin: stress ? Number(stress.intraday_min_balance) : null,
    isMinDay: Boolean(stress?.is_min_day),
    breachesFloor: Boolean(stress?.breaches_floor),
    events: stressEvents,
    deferredNormalEvents: deferredInStress ? normalEvents : [],
  }
})

const plotWidth = computed(() => Math.max(120, svgWidth.value - plot.left - plot.right))

const chart = computed(() => {
  const nRows = normalRows.value
  const sRows = stressRows.value
  const count = Math.max(nRows.length, sRows.length)
  if (!count) return null

  const values: number[] = []
  for (const row of nRows) {
    const num = Number(row.intraday_min_balance)
    if (Number.isFinite(num)) values.push(num)
  }
  for (const row of sRows) {
    const num = Number(row.intraday_min_balance)
    if (Number.isFinite(num)) values.push(num)
  }
  if (floorValue.value != null && Number.isFinite(floorValue.value)) values.push(floorValue.value)
  if (!values.length) return null

  const rawMin = Math.min(...values)
  const rawMax = Math.max(...values)
  const span = Math.max(rawMax - rawMin, Math.max(Math.abs(rawMax) * 0.1, 1000))
  const minY = rawMin < 0 ? rawMin - span * 0.14 : Math.max(0, rawMin - span * 0.14)
  const maxY = rawMax + span * 0.14
  const ySpan = Math.max(maxY - minY, 1)

  const scaleX = (index: number) => (
    count === 1 ? plot.left + plotWidth.value / 2 : plot.left + (index / (count - 1)) * plotWidth.value
  )
  const scaleY = (val: number) => (
    plot.top + ((maxY - val) / ySpan) * plotHeight
  )

  const safeNum = (raw: string) => {
    const parsed = Number(raw)
    return Number.isFinite(parsed) ? parsed : 0
  }

  const normalPoints = nRows.map((row, idx) => {
    const val = safeNum(row.intraday_min_balance)
    return { x: scaleX(idx), y: scaleY(val), val, row }
  })
  const stressPoints = sRows.map((row, idx) => {
    const val = safeNum(row.intraday_min_balance)
    return { x: scaleX(idx), y: scaleY(val), val, row }
  })

  const toPolyline = (pts: Array<{ x: number; y: number }>) => (
    pts.map(p => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ')
  )

  const floorY = floorValue.value != null ? scaleY(floorValue.value) : null
  const zeroY = minY < 0 && maxY > 0 ? scaleY(0) : null
  const stressMinPoint = stressPoints.find(p => p.row.is_min_day) ?? stressPoints[0] ?? null

  // 跌破保留线区间阴影：闭合折线配合 clipPath (y >= floorY) 精确裁剪，交点零误差
  let breachPath = ''
  if (floorY != null && floorValue.value != null && stressPoints.length && stressPoints.some(p => p.val < floorValue.value!)) {
    const startX = stressPoints[0].x.toFixed(1)
    const endX = stressPoints[stressPoints.length - 1].x.toFixed(1)
    const lineSegs = stressPoints.map(p => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' L ')
    breachPath = `M ${startX},${floorY.toFixed(1)} L ${lineSegs} L ${endX},${floorY.toFixed(1)} Z`
  }

  const yTicks = [maxY, minY + ySpan * 0.5, minY].map((val, idx) => ({
    id: idx,
    value: val,
    y: scaleY(val),
    label: formatAxisMoney(val),
  }))

  const xIndices = count <= 2
    ? [0, count - 1].filter((v, i, arr) => arr.indexOf(v) === i)
    : [0, Math.floor((count - 1) / 2), count - 1]
  const xTicks = xIndices.map((idx, pos) => ({
    id: `${idx}-${pos}`,
    x: scaleX(idx),
    label: formatMonthDay((nRows[idx] ?? sRows[idx]).date),
    align: count === 1 ? 'center' : idx === 0 ? 'left' : idx === count - 1 ? 'right' : 'center',
  }))

  return {
    count,
    normalPolyline: toPolyline(normalPoints),
    stressPolyline: toPolyline(stressPoints),
    normalPoints,
    stressPoints,
    floorY,
    zeroY,
    breachPath,
    stressMinPoint,
    yTicks,
    xTicks,
    activeX: scaleX(activeIndex.value),
    activeNormalPoint: normalPoints[activeIndex.value] ?? null,
    activeStressPoint: stressPoints[activeIndex.value] ?? null,
  }
})

function formatAxisMoney(val: number): string {
  const abs = Math.abs(val)
  if (abs >= 10000) {
    const wan = val / 10000
    return `${wan.toFixed(abs % 10000 === 0 ? 0 : 1)}万`
  }
  return `${Math.round(val)}`
}

function updateHoverFromClientX(clientX: number): void {
  const el = containerRef.value
  const current = chart.value
  if (!el || !current || current.count <= 1) return
  const rect = el.getBoundingClientRect()
  const rel = Math.max(0, Math.min(plotWidth.value, clientX - rect.left - plot.left))
  const idx = Math.round((rel / plotWidth.value) * (current.count - 1))
  hoverIndex.value = Math.max(0, Math.min(current.count - 1, idx))
}

function onPointerMove(event: PointerEvent): void {
  if (event.pointerType === 'mouse' || event.buttons > 0) {
    updateHoverFromClientX(event.clientX)
  }
}

function onPointerDown(event: PointerEvent): void {
  updateHoverFromClientX(event.clientX)
}

function onPointerLeave(event: PointerEvent): void {
  if (event.pointerType === 'mouse') {
    hoverIndex.value = null
  }
}
</script>

<template>
  <div
    v-if="chart"
    class="cash-chart"
  >
    <div class="cash-chart__top">
      <div
        v-if="inspectedDay"
        class="cash-chart__readout font-numeric"
        aria-live="polite"
      >
        <span class="cash-chart__date">
          {{ formatMonthDay(inspectedDay.date) }}
          <em
            v-if="inspectedDay.isMinDay"
            class="cash-chart__tag"
            :class="{ 'is-danger': inspectedDay.breachesFloor }"
          >
            {{ inspectedDay.breachesFloor ? '低于保留线' : '压力最低日' }}
          </em>
        </span>
        <span
          v-if="inspectedDay.normalMin != null"
          class="cash-chart__val"
        >
          正常 <strong>{{ formatMoney(inspectedDay.normalMin) }}</strong>
        </span>
        <span
          v-if="inspectedDay.stressMin != null"
          class="cash-chart__val"
          :class="{ 'is-danger': inspectedDay.breachesFloor }"
        >
          压力 <strong>{{ formatMoney(inspectedDay.stressMin) }}</strong>
        </span>
        <button
          v-if="hoverIndex != null && hoverIndex !== defaultInspectIndex"
          type="button"
          class="cash-chart__reset"
          @click="hoverIndex = null"
        >
          回到最低日
        </button>
      </div>

      <div
        v-if="availableStressTabs.length > 1"
        class="cash-chart__tabs"
        role="tablist"
        aria-label="切换压力情景折线"
      >
        <button
          v-for="tab in availableStressTabs"
          :key="tab.key"
          type="button"
          role="tab"
          :aria-selected="activeStress === tab.key"
          class="cash-chart__tab"
          :class="{ 'is-active': activeStress === tab.key }"
          @click="activeStress = tab.key"
        >
          {{ tab.label }}
        </button>
      </div>
    </div>

    <p
      v-if="inspectedDay"
      class="cash-chart__events font-numeric"
    >
      <template v-if="inspectedDay.events.length">
        当日收支（{{ stressScenario?.label ?? '压力情景' }}）：
        <span
          v-for="(ev, idx) in inspectedDay.events"
          :key="idx"
          class="cash-chart__event-item"
        >
          {{ ev.label }} {{ ev.direction === 'inflow' ? '+' : '-' }}¥{{ formatCompactMoney(Number(ev.amount)) }}
        </span>
      </template>
      <template v-else-if="inspectedDay.deferredNormalEvents.length">
        {{ stressScenario?.label ?? '当前压力情景' }}下当日入账延后/未到账（正常计划原定：
        <span
          v-for="(ev, idx) in inspectedDay.deferredNormalEvents"
          :key="idx"
          class="cash-chart__event-item"
        >
          {{ ev.label }} {{ ev.direction === 'inflow' ? '+' : '-' }}¥{{ formatCompactMoney(Number(ev.amount)) }}
        </span>）
      </template>
      <template v-else>
        当日无收支变动 · 滑过或点击图表查看任意一天余额
      </template>
    </p>

    <div
      ref="containerRef"
      class="cash-chart__canvas"
      role="img"
      :aria-label="`未来资金安全水位折线图，从 ${ledger.horizon_start} 至 ${ledger.horizon_end}`"
      @pointermove="onPointerMove"
      @pointerdown="onPointerDown"
      @pointerleave="onPointerLeave"
    >
      <svg
        :viewBox="`0 0 ${svgWidth} ${height}`"
        preserveAspectRatio="none"
        class="cash-chart__svg"
      >
        <defs v-if="chart.floorY != null">
          <clipPath :id="breachClipId">
            <rect
              :x="plot.left"
              :y="chart.floorY"
              :width="plotWidth"
              :height="Math.max(0, height - plot.bottom - chart.floorY)"
            />
          </clipPath>
        </defs>

        <line
          v-for="tick in chart.yTicks"
          :key="tick.id"
          :x1="plot.left"
          :x2="svgWidth - plot.right"
          :y1="tick.y"
          :y2="tick.y"
          stroke="var(--chart-grid)"
          stroke-width="1"
        />

        <!-- 0 元参考线（仅负余额场景展示） -->
        <line
          v-if="chart.zeroY != null"
          :x1="plot.left"
          :x2="svgWidth - plot.right"
          :y1="chart.zeroY"
          :y2="chart.zeroY"
          stroke="var(--border-strong)"
          stroke-width="1"
          stroke-dasharray="2 3"
        />

        <!-- 跌破保留线的红色警戒阴影（经 clipPath 精确裁剪在保留线下方） -->
        <path
          v-if="chart.breachPath"
          :d="chart.breachPath"
          :clip-path="`url(#${breachClipId})`"
          fill="var(--status-error)"
          fill-opacity="0.16"
        />

        <!-- 保留线红虚线 -->
        <line
          v-if="chart.floorY != null"
          :x1="plot.left"
          :x2="svgWidth - plot.right"
          :y1="chart.floorY"
          :y2="chart.floorY"
          stroke="var(--status-error)"
          stroke-width="1.5"
          stroke-dasharray="5 4"
        />

        <!-- 正常水位实线 -->
        <polyline
          v-if="chart.normalPolyline"
          :points="chart.normalPolyline"
          fill="none"
          stroke="var(--status-info)"
          stroke-width="2"
          stroke-linejoin="round"
          stroke-linecap="round"
        />

        <!-- 压力水位虚线 -->
        <polyline
          v-if="chart.stressPolyline"
          :points="chart.stressPolyline"
          fill="none"
          stroke="var(--status-warning)"
          stroke-width="1.75"
          stroke-dasharray="4 3"
          stroke-linejoin="round"
          stroke-linecap="round"
        />

        <!-- 交互竖线与点 -->
        <line
          :x1="chart.activeX"
          :x2="chart.activeX"
          :y1="plot.top"
          :y2="height - plot.bottom"
          stroke="var(--chart-crosshair)"
          stroke-width="1"
        />

        <circle
          v-if="chart.activeNormalPoint"
          :cx="chart.activeNormalPoint.x"
          :cy="chart.activeNormalPoint.y"
          r="3.5"
          fill="var(--status-info)"
        />
        <circle
          v-if="chart.activeStressPoint"
          :cx="chart.activeStressPoint.x"
          :cy="chart.activeStressPoint.y"
          r="4"
          :fill="chart.activeStressPoint.row.breaches_floor ? 'var(--status-error)' : 'var(--status-warning)'"
        />
      </svg>

      <!-- HTML Y 轴刻度（字号不随 SVG 缩放） -->
      <span
        v-for="tick in chart.yTicks"
        :key="`y-${tick.id}`"
        class="cash-chart__y-label font-numeric"
        :style="{ top: `${tick.y}px` }"
      >
        {{ tick.label }}
      </span>

      <!-- 保留线悬浮标签 -->
      <span
        v-if="chart.floorY != null && floorValue != null"
        class="cash-chart__floor-label font-numeric"
        :style="{ top: `${Math.max(plot.top, Math.min(height - plot.bottom - 18, chart.floorY - 19))}px` }"
      >
        保留线 {{ formatAxisMoney(floorValue) }}
      </span>

      <!-- HTML X 轴刻度 -->
      <span
        v-for="tick in chart.xTicks"
        :key="`x-${tick.id}`"
        class="cash-chart__x-label font-numeric"
        :class="`is-${tick.align}`"
        :style="{ left: `${tick.x}px` }"
      >
        {{ tick.label }}
      </span>
    </div>

    <div class="cash-chart__legend">
      <span class="cash-chart__legend-item">
        <i class="cash-chart__line cash-chart__line--normal" />
        正常计划
      </span>
      <span class="cash-chart__legend-item">
        <i class="cash-chart__line cash-chart__line--stress" />
        {{ stressScenario?.label ?? '压力情景' }}
      </span>
      <span
        v-if="floorValue != null"
        class="cash-chart__legend-item"
      >
        <i class="cash-chart__line cash-chart__line--floor" />
        现金保留线
      </span>
    </div>
  </div>
</template>

<style scoped>
.cash-chart {
  display: grid;
  gap: 8px;
}

.cash-chart__top {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
}

.cash-chart__readout {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 12px;
  font-size: 12px;
  color: var(--text-secondary);
}

.cash-chart__date {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-weight: 600;
  color: var(--text-primary);
}

.cash-chart__tag {
  font-style: normal;
  font-weight: 500;
  padding: 1px 6px;
  border-radius: var(--radius-control);
  background: var(--status-warning-bg);
  color: var(--status-warning);
}

.cash-chart__tag.is-danger {
  background: var(--status-error-bg);
  color: var(--status-error);
}

.cash-chart__val strong {
  color: var(--text-primary);
  font-weight: 600;
}

.cash-chart__val.is-danger strong {
  color: var(--status-error);
}

.cash-chart__reset {
  padding: 2px 6px;
  border-radius: var(--radius-control);
  font-size: 12px;
  color: var(--status-info);
  background: transparent;
  cursor: pointer;
  touch-action: manipulation;
}

.cash-chart__reset:hover {
  background: var(--status-info-bg);
}

.cash-chart__tabs {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 8px 6px;
}

.cash-chart__tab {
  position: relative;
  min-height: 32px;
  padding: 0 10px;
  border-radius: var(--radius-control);
  font-size: 12px;
  color: var(--text-secondary);
  background: transparent;
  cursor: pointer;
  touch-action: manipulation;
}

.cash-chart__tab::after {
  content: '';
  position: absolute;
  inset: -6px 0;
}

.cash-chart__tab:hover {
  color: var(--text-primary);
  background: var(--bg-surface-hover);
}

.cash-chart__tab.is-active {
  background: var(--bg-surface-hover);
  color: var(--text-primary);
  box-shadow: inset 0 0 0 1px var(--border-default);
}

.cash-chart__events {
  margin: 0;
  font-size: 12px;
  line-height: 1.45;
  color: var(--text-tertiary);
}

.cash-chart__event-item + .cash-chart__event-item::before {
  content: ' · ';
  color: var(--text-tertiary);
}

.cash-chart__canvas {
  position: relative;
  width: 100%;
  height: 188px;
  user-select: none;
  touch-action: pan-y;
}

.cash-chart__svg {
  display: block;
  width: 100%;
  height: 100%;
}

.cash-chart__y-label {
  position: absolute;
  left: 0;
  width: 56px;
  transform: translateY(-50%);
  text-align: right;
  font-size: 12px;
  line-height: 14px;
  color: var(--text-tertiary);
  white-space: nowrap;
  pointer-events: none;
}

.cash-chart__floor-label {
  position: absolute;
  right: 14px;
  padding: 0 6px;
  border-radius: var(--radius-control);
  background: var(--status-error-bg);
  color: var(--status-error);
  font-size: 12px;
  line-height: 18px;
  white-space: nowrap;
  pointer-events: none;
}

.cash-chart__x-label {
  position: absolute;
  bottom: 2px;
  font-size: 12px;
  line-height: 16px;
  color: var(--text-tertiary);
  pointer-events: none;
  white-space: nowrap;
}

.cash-chart__x-label.is-center {
  transform: translateX(-50%);
}

.cash-chart__x-label.is-right {
  transform: translateX(-100%);
}

.cash-chart__legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
  font-size: 12px;
  color: var(--text-tertiary);
}

.cash-chart__legend-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.cash-chart__line {
  display: inline-block;
  width: 14px;
  height: 0;
  border-top: 2px solid currentColor;
}

.cash-chart__line--normal {
  border-top-color: var(--status-info);
}

.cash-chart__line--stress {
  border-top-style: dashed;
  border-top-color: var(--status-warning);
}

.cash-chart__line--floor {
  border-top-style: dashed;
  border-top-color: var(--status-error);
}
</style>
