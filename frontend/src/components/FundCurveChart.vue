<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'

import type { PerformanceBenchmarkOption } from '@/api/types'
import { chartColors } from '@/theme'
import BenchmarkSelect from '@/components/BenchmarkSelect.vue'
import { formatMonthDay, signedMoney } from '@/shared/formatters'
import {
  type AxisTick,
  type TimeRangeTuple,
  type TradingSessionType,
  buildDateXTicks,
  buildSessionXTicks,
  computeNiceYAxis,
  computeSessionAxisLayout,
  computeTradingAxisLayout,
  getLatestValidPoint,
  locatePointInSession,
  mapSessionTimeToX,
  resolveSessionSegments,
  splitPointsBySegments,
} from '@/shared/tradingSession'

export interface CurvePoint {
  x: string
  y: number
  nav?: number | null
}

export interface CurveSeries {
  name: string
  color: string
  sourceLabel?: string
  points: CurvePoint[]
}

interface Props {
  series: CurveSeries[]
  xMode: 'date' | 'time'
  sessionType?: TradingSessionType
  timeRanges?: TimeRangeTuple[]
  valueKind?: 'percent' | 'money' | 'nav'
  benchmarkOptions?: PerformanceBenchmarkOption[]
  benchmarkCode?: string
  refreshing?: boolean
  readoutTarget?: HTMLElement | null
}

const props = withDefaults(defineProps<Props>(), {
  sessionType: 'raw',
  timeRanges: undefined,
  valueKind: 'percent',
  benchmarkOptions: () => [],
  benchmarkCode: '',
  refreshing: false,
  readoutTarget: null,
})

const emit = defineEmits<{
  'update:benchmarkCode': [code: string]
  inspect: []
}>()

const areaGradientId = `curve-area-${Math.random().toString(36).slice(2, 9)}`

const height = ref(290)
const plot = reactive({ left: 68, right: 16, top: 16, bottom: 30 })
const plotHeight = computed(() => height.value - plot.top - plot.bottom)

// SVG 坐标与容器像素 1:1，坐标轴标签用 HTML 渲染，字号不随图表宽度缩放。
const containerRef = ref<HTMLDivElement | null>(null)
const measuredWidth = ref(720)
let resizeObserver: ResizeObserver | null = null

onMounted(() => {
  watch(containerRef, (el) => {
    resizeObserver?.disconnect()
    if (!el) return
    const measure = () => {
      measuredWidth.value = el.clientWidth
      height.value = el.clientHeight
      plot.left = Number(getComputedStyle(el).getPropertyValue('--curve-plot-left'))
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

const width = computed(() => measuredWidth.value)
const plotWidth = computed(() => Math.max(width.value - plot.left - plot.right, 100))
const isCompact = computed(() => plot.left <= 56 || width.value <= 480)

// undefined 展示最新值，null 表示当前读点处没有可用数据。
const activeXKey = ref<string | null>()
let selectionInput = 'mouse'

function xValue(value: string): number {
  if (props.xMode === 'date') return new Date(`${value}T00:00:00`).getTime()
  if (value.includes('-') || value.includes('T') || value.includes(' ')) {
    return new Date(value.replace(' ', 'T')).getTime()
  }
  const [hours = 0, minutes = 0, seconds = 0] = value.split(':').map(Number)
  return hours * 3600 + minutes * 60 + seconds
}

function buildAreaPath(coords: Array<[number, number]>, baselineY: number): string {
  if (coords.length < 2) return ''
  const path = coords.map(([x, y], index) => `${index === 0 ? 'M' : 'L'}${x},${y}`).join(' ')
  const firstX = coords[0][0]
  const lastX = coords[coords.length - 1][0]
  return `${path} L${lastX},${baselineY} L${firstX},${baselineY} Z`
}

const resolvedSessionSegments = computed(() => {
  if (props.xMode !== 'time') return null
  const allPoints = props.series.flatMap((item) => item.points)
  if (!allPoints.length) return null
  return resolveSessionSegments(allPoints, props.sessionType, props.timeRanges)
})

const isSessionAxis = computed(() => Boolean(resolvedSessionSegments.value?.length))

const sessionLayout = computed(() => {
  const segments = resolvedSessionSegments.value
  if (!segments?.length) return null
  const baseLayout = computeSessionAxisLayout(segments, width.value, plot.left, plot.right, 36)
  // 兼容标准两段等长 A 股轴像素计算
  if (segments.length === 2 && segments[0].durationMin === segments[1].durationMin) {
    const cnA = computeTradingAxisLayout(width.value, plot.left, plot.right, 36)
    return {
      ...baseLayout,
      morningStartX: cnA.morningStartX,
      morningEndX: cnA.morningEndX,
      afternoonStartX: cnA.afternoonStartX,
      afternoonEndX: cnA.afternoonEndX,
      breakCenterX: cnA.breakCenterX,
    }
  }
  return baseLayout
})

const chart = computed(() => {
  const populated = props.series.filter((item) => item.points.length > 0)
  const allPoints = populated.flatMap((item) => item.points)
  if (!allPoints.length) return null

  const ys = allPoints.map((point) => point.y)
  const includeZero = props.xMode === 'time' && props.valueKind === 'percent'
  const yAxis = computeNiceYAxis(ys, {
    includeZero,
    valueKind: props.valueKind,
  })
  const { minY, maxY, ticks: yTicks, decimals: yDecimals } = yAxis
  const ySpan = Math.max(maxY - minY, 1e-9)

  const scaleY = (value: number) => (
    plot.top + ((maxY - value) / ySpan) * plotHeight.value
  )
  const plotBottomY = height.value - plot.bottom
  const zeroY = minY <= 0 && maxY >= 0 ? scaleY(0) : null

  if (isSessionAxis.value && resolvedSessionSegments.value && sessionLayout.value) {
    const segments = resolvedSessionSegments.value
    const layout = sessionLayout.value
    const scaleX = (value: string) => mapSessionTimeToX(value, layout)

    const lines = populated.map((item) => {
      const buckets = splitPointsBySegments(item.points, segments)
      const segmentPolylines = buckets.map((bucket) => (
        bucket.map((p) => `${scaleX(p.x)},${scaleY(p.y)}`).join(' ')
      ))
      const segmentAreaPaths = buckets.map((bucket) => (
        buildAreaPath(bucket.map((p) => [scaleX(p.x), scaleY(p.y)]), plotBottomY)
      ))
      const morningPolyline = segmentPolylines[0] ?? ''
      const afternoonPolyline = segmentPolylines[1] ?? ''
      const lastPoint = getLatestValidPoint(item.points) || item.points[item.points.length - 1]
      const lastX = scaleX(lastPoint.x)
      const lastY = scaleY(lastPoint.y)

      return {
        ...item,
        polyline: '',
        areaPath: '',
        morningPolyline,
        afternoonPolyline,
        segmentPolylines,
        segmentAreaPaths,
        last: lastPoint,
        lastX,
        lastY,
      }
    })

    const xTicks = buildSessionXTicks(layout, isCompact.value)

    return {
      minY,
      maxY,
      yTicks,
      yDecimals,
      scaleX,
      scaleY,
      zeroY,
      lines,
      isSession: true,
      isCnA: segments.length === 2,
      layout,
      xTicks,
      xLabels: null as [string, string] | null,
    }
  }

  // General continuous date / raw time mode
  const xs = allPoints.map((point) => xValue(point.x))
  const minX = Math.min(...xs)
  const maxX = Math.max(...xs)
  const scaleX = (value: string) => (
    plot.left + ((xValue(value) - minX) / Math.max(maxX - minX, 1)) * plotWidth.value
  )

  const lines = populated.map((item) => {
    const coords = item.points.map((point): [number, number] => [scaleX(point.x), scaleY(point.y)])
    const polyline = coords.map(([x, y]) => `${x},${y}`).join(' ')
    const areaPath = buildAreaPath(coords, plotBottomY)
    const lastPoint = getLatestValidPoint(item.points) || item.points[item.points.length - 1]
    const lastX = scaleX(lastPoint.x)
    const lastY = scaleY(lastPoint.y)

    return {
      ...item,
      polyline,
      areaPath,
      morningPolyline: '',
      afternoonPolyline: '',
      segmentPolylines: [] as string[],
      segmentAreaPaths: [] as string[],
      last: lastPoint,
      lastX,
      lastY,
    }
  })

  const uniqueOrderedX = [...new Set(allPoints.map((p) => p.x))].sort((a, b) => xValue(a) - xValue(b))
  const firstXLabel = uniqueOrderedX[0]
  const lastXLabel = uniqueOrderedX[uniqueOrderedX.length - 1]

  let xTicks: AxisTick[]
  if (props.xMode === 'date') {
    xTicks = buildDateXTicks(uniqueOrderedX, scaleX, plot.left, plotWidth.value, isCompact.value)
  } else {
    xTicks = buildRawTimeXTicks(uniqueOrderedX, scaleX, plot.left, plotWidth.value, isCompact.value)
  }

  return {
    minY,
    maxY,
    yTicks,
    yDecimals,
    scaleX,
    scaleY,
    zeroY,
    lines,
    isSession: false,
    isCnA: false,
    layout: null,
    xTicks,
    xLabels: [firstXLabel, lastXLabel] as [string, string],
  }
})

function buildRawTimeXTicks(
  sortedKeys: string[],
  scaleX: (x: string) => number,
  left: number,
  pWidth: number,
  compact: boolean,
): AxisTick[] {
  if (!sortedKeys.length) return []
  const first = sortedKeys[0]
  const last = sortedKeys[sortedKeys.length - 1]
  if (sortedKeys.length === 1 || first === last) {
    return [{ label: formatX(first), position: left, align: 'start', kind: 'edge' }]
  }
  const endX = left + pWidth
  const ticks: AxisTick[] = [
    { label: formatX(first), position: left, align: 'start', kind: 'edge' },
  ]
  const minSpacing = compact ? 84 : 96
  const maxInterior = compact ? 1 : pWidth >= 520 ? 3 : 2
  const interiorCount = Math.min(maxInterior, Math.max(0, Math.floor(pWidth / minSpacing) - 1))
  if (interiorCount > 0 && sortedKeys.length > 2) {
    let prevX = left
    const used = new Set<string>([first, last])
    for (let slot = 1; slot <= interiorCount; slot++) {
      const targetX = left + (slot / (interiorCount + 1)) * pWidth
      let bestKey: string | null = null
      let bestDist = Infinity
      let bestX = targetX
      for (const key of sortedKeys) {
        if (used.has(key)) continue
        const px = scaleX(key)
        const dist = Math.abs(px - targetX)
        if (dist < bestDist) {
          bestDist = dist
          bestKey = key
          bestX = px
        }
      }
      if (bestKey && bestX - prevX >= minSpacing && endX - bestX >= minSpacing) {
        used.add(bestKey)
        ticks.push({ label: formatX(bestKey), position: bestX, align: 'center', kind: 'mid' })
        prevX = bestX
      }
    }
  }
  ticks.push({ label: formatX(last), position: endX, align: 'end', kind: 'edge' })
  return ticks
}

const uniqueXList = computed(() => {
  const primary = props.series.find((s) => s.points.length > 0)
  const points = primary?.points ?? []
  const valid = isSessionAxis.value && resolvedSessionSegments.value
    ? points.filter((p) => locatePointInSession(p.x, resolvedSessionSegments.value!) !== null)
    : points
  return [...new Set(valid.map((p) => p.x))].sort((a, b) => xValue(a) - xValue(b))
})

function timeDeltaSeconds(a: string, b: string): number {
  const va = xValue(a)
  const vb = xValue(b)
  // Date-containing strings return ms from Date.getTime(); pure HH:mm strings return seconds.
  const isMs = a.includes('-') || a.includes('T') || a.includes(' ')
  return Math.abs(vb - va) / (isMs ? 1000 : 1)
}

interface TimePointMeta {
  key: string
  px: number
  segmentIndex: number
}

const timeSnapMetrics = computed(() => {
  if (props.xMode !== 'time' || !chart.value || uniqueXList.value.length < 2) return null
  const segments = resolvedSessionSegments.value
  const metas: TimePointMeta[] = uniqueXList.value.map((key) => ({
    key,
    px: chart.value!.scaleX(key),
    segmentIndex: segments ? (locatePointInSession(key, segments)?.segmentIndex ?? -1) : 0,
  }))

  const sameSegSecSteps: number[] = []
  const sameSegPxSteps: number[] = []
  for (let i = 1; i < metas.length; i++) {
    if (metas[i].segmentIndex !== metas[i - 1].segmentIndex) continue
    const dt = timeDeltaSeconds(metas[i - 1].key, metas[i].key)
    const dp = metas[i].px - metas[i - 1].px
    if (dt > 0) sameSegSecSteps.push(dt)
    if (dp > 0) sameSegPxSteps.push(dp)
  }

  sameSegSecSteps.sort((a, b) => a - b)
  sameSegPxSteps.sort((a, b) => a - b)

  const midSec = sameSegSecSteps.length
    ? sameSegSecSteps[Math.floor((sameSegSecSteps.length - 1) / 2)]
    : 60
  const minPx = sameSegPxSteps.length ? sameSegPxSteps[0] : 8
  const midPx = sameSegPxSteps.length
    ? sameSegPxSteps[Math.floor((sameSegPxSteps.length - 1) / 2)]
    : 8

  // 明显缺失数据的间隔阈值：高频（≤1分钟）采样 ≥5分钟视为断档，常规采样 > 2.5 倍中位间隔且 ≥7分钟视为断档。
  const missingGapSec = midSec <= 65
    ? Math.max(midSec * 3, 240)
    : Math.max(midSec * 2.5, 420)
  // 在数据边界外（含未来未开盘区）及明显缺口内的贴点吸附半径，避免产生虚假读数。
  const edgeSnapPx = Math.min(Math.max(minPx * 0.5, 3), Math.min(midPx * 0.5, 10))

  return { metas, missingGapSec, edgeSnapPx }
})

interface HoverItem {
  name: string
  color: string
  value: number
  nav?: number | null
  yPos: number
}

const activeHover = computed<{
  xKey: string
  xPos: number
  primaryYPos: number
  primaryValue: number
  items: HoverItem[]
} | null>(() => {
  if (!activeXKey.value || !chart.value || uniqueXList.value.length < 2) return null
  const xKey = activeXKey.value
  if (!uniqueXList.value.includes(xKey)) return null
  const xPos = chart.value.scaleX(xKey)

  const rawItems: Array<HoverItem | null> = chart.value.lines.map((line) => {
    const exactPoint = line.points.length > 1 ? line.points.find((p) => p.x === xKey) : null
    if (exactPoint) {
      return {
        name: line.name,
        color: line.color,
        value: exactPoint.y,
        nav: exactPoint.nav,
        yPos: chart.value!.scaleY(exactPoint.y),
      }
    }

    return null
  })

  const items = rawItems.filter((item): item is HoverItem => item !== null)
  if (!items.length) return null

  return {
    xKey,
    xPos,
    primaryYPos: items[0].yPos,
    primaryValue: items[0].value,
    items,
  }
})

const legendItems = computed(() => chart.value?.lines.map((line) => ({
  ...line,
  point: activeXKey.value === undefined
    ? { value: line.last.y, nav: line.last.nav }
    : activeHover.value?.items.find((item) => item.name === line.name),
})) ?? [])

function formatValue(value: number): string {
  if (props.valueKind === 'nav') return String(Number(value.toFixed(8)))
  if (props.valueKind === 'money') return signedMoney(value)
  return `${value > 0 ? '+' : ''}${value.toFixed(2)}%`
}

function formatAxisValue(value: number): string {
  if (props.valueKind === 'money') {
    if (plot.left <= 56 && Math.abs(value) >= 100) {
      // 手机金额轴缩写，顶部读数仍保留完整金额。
      return value.toLocaleString('en', {
        notation: 'compact', signDisplay: 'exceptZero',
        maximumSignificantDigits: Math.abs(value) < 1000 ? 4 : 3,
      })
    }
    if (value === 0) return '0.00'
    return signedMoney(value)
  }
  const decimals = chart.value?.yDecimals ?? (props.valueKind === 'nav' ? 4 : 2)
  if (props.valueKind === 'nav') {
    return value.toFixed(decimals)
  }
  if (Math.abs(value) < 1e-9) return `${(0).toFixed(decimals)}%`
  return `${value > 0 ? '+' : ''}${value.toFixed(decimals)}%`
}

function formatX(value: string): string {
  if (props.xMode === 'time') {
    if (value.includes('-') || value.includes(' ')) {
      const parts = value.split(/[ T]/)
      return (parts[1] || value).slice(0, 5)
    }
    return value.slice(0, 5)
  }
  return formatMonthDay(value, value.slice(5))
}

function formatTooltipTime(value: string): string {
  if (props.xMode === 'time') {
    if (value.includes('-') || value.includes(' ')) {
      const [datePart = '', timePart = ''] = value.split(/[ T]/)
      const md = datePart.length >= 10 ? datePart.slice(5) : datePart
      return `${md} ${timePart.slice(0, 5)}`
    }
    return value.slice(0, 5)
  }
  return formatX(value)
}

function seriesDisplayLabel(item: { name: string; sourceLabel?: string }, timeStr: string): string {
  if (props.xMode === 'time') {
    return `${item.sourceLabel || item.name} · ${formatX(timeStr)}`
  }
  return item.name
}

function resolveHoveredTimeKey(relSvgX: number): string | null {
  const metrics = timeSnapMetrics.value
  if (!metrics) return null
  const { metas, missingGapSec, edgeSnapPx } = metrics

  // 光标落在任意休市带内，不产生读数。
  if (chart.value?.layout?.breaks.length) {
    for (const brk of chart.value.layout.breaks) {
      if (relSvgX > brk.startX && relSvgX < brk.endX) return null
    }
  }

  // 光标落在首点之前或末点之后（含未来未开盘区），仅紧贴端点时吸附，绝不外推。
  const first = metas[0]
  const last = metas[metas.length - 1]
  if (relSvgX < first.px) {
    return first.px - relSvgX <= edgeSnapPx ? first.key : null
  }
  if (relSvgX > last.px) {
    return relSvgX - last.px <= edgeSnapPx ? last.key : null
  }

  // 找到包裹光标位置的左右相邻观测点。
  let leftIndex = 0
  for (let i = 0; i < metas.length - 1; i++) {
    if (relSvgX >= metas[i].px && relSvgX <= metas[i + 1].px) {
      leftIndex = i
      break
    }
  }
  const leftMeta = metas[leftIndex]
  const rightMeta = metas[leftIndex + 1]
  const distLeft = Math.abs(relSvgX - leftMeta.px)
  const distRight = Math.abs(rightMeta.px - relSvgX)
  const nearest = distLeft <= distRight ? leftMeta : rightMeta
  const nearestDist = Math.min(distLeft, distRight)

  // 跨交易段（如上午末点与下午首点之间），仅紧贴段端点吸附。
  if (leftMeta.segmentIndex !== rightMeta.segmentIndex) {
    return nearestDist <= edgeSnapPx ? nearest.key : null
  }

  // 明显缺失数据的间隔区间内，仅紧贴真实端点吸附，不在缺口中产生误导性读数。
  const gapSec = timeDeltaSeconds(leftMeta.key, rightMeta.key)
  if (gapSec >= missingGapSec) {
    return nearestDist <= edgeSnapPx ? nearest.key : null
  }

  return nearest.key
}

function readPointer(e: PointerEvent): boolean {
  selectionInput = e.pointerType
  if (!chart.value || !containerRef.value) return false
  if (uniqueXList.value.length < 2) {
    activeXKey.value = null
    return false
  }
  const rect = containerRef.value.getBoundingClientRect()
  const relSvgX = (e.clientX - rect.left) * (width.value / rect.width)
  const relY = e.clientY - rect.top
  if (relSvgX < plot.left || relSvgX > width.value - plot.right
    || relY < plot.top || relY > height.value - plot.bottom) {
    activeXKey.value = null
    return false
  }
  emit('inspect')

  if (props.xMode === 'time') {
    activeXKey.value = resolveHoveredTimeKey(relSvgX)
    return true
  }

  let bestKey = uniqueXList.value[0]
  let bestDist = Infinity
  for (const k of uniqueXList.value) {
    const px = chart.value.scaleX(k)
    const dist = Math.abs(px - relSvgX)
    if (dist < bestDist) {
      bestDist = dist
      bestKey = k
    }
  }
  activeXKey.value = bestKey
  return true
}

let touchPointerId: number | null = null
let previousXKey: string | null | undefined
let previousInput = 'mouse'

function handlePointerDown(e: PointerEvent) {
  if (!e.isPrimary || e.button !== 0) return
  if (e.pointerType === 'mouse') {
    readPointer(e)
    return
  }
  if (touchPointerId !== null) return
  previousXKey = activeXKey.value
  previousInput = selectionInput
  if (!readPointer(e)) return
  touchPointerId = e.pointerId
  containerRef.value?.setPointerCapture(e.pointerId)
}

function handlePointerMove(e: PointerEvent) {
  if (e.pointerType === 'mouse' || e.pointerId === touchPointerId) readPointer(e)
}

function handlePointerUp(e: PointerEvent) {
  if (e.pointerId === touchPointerId) touchPointerId = null
}

function handlePointerCancel(e: PointerEvent) {
  if (e.pointerId !== touchPointerId) return
  // 浏览器接管纵向滚动时撤销本次轻触，保留上一次读数。
  activeXKey.value = previousXKey
  selectionInput = previousInput
  touchPointerId = null
}

function handlePointerLeave(e: PointerEvent) {
  if (e.pointerType === 'mouse' && selectionInput === 'mouse') activeXKey.value = undefined
}

function handleKeydown(e: KeyboardEvent) {
  const keys = uniqueXList.value
  if (keys.length < 2 || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return
  e.preventDefault()
  emit('inspect')
  selectionInput = 'keyboard'
  const index = activeXKey.value ? keys.indexOf(activeXKey.value) : keys.length - 1
  const next = e.key === 'Home' ? 0 : e.key === 'End' ? keys.length - 1
    : index + (e.key === 'ArrowLeft' ? -1 : 1)
  activeXKey.value = keys[Math.max(0, Math.min(keys.length - 1, next))]
}

const showBenchmarkSelect = computed(() => props.benchmarkOptions.length > 0)

const benchmarkLine = computed(() => {
  if (!chart.value || chart.value.lines.length < 2) return null
  return chart.value.lines[1]
})
</script>

<template>
  <div
    v-if="chart"
    class="curve-chart"
    :class="{ 'is-refreshing': refreshing, 'is-unreadable': uniqueXList.length < 2 }"
  >
    <div class="curve-chart__toolbar">
      <slot name="toolbar-prefix" />
      <Teleport
        :to="readoutTarget || 'body'"
        :disabled="!readoutTarget"
      >
        <div class="curve-chart__legend">
          <time
            class="curve-chart__readout-date"
          >{{ activeXKey !== undefined && !activeHover ? '—' : formatTooltipTime(activeHover?.xKey ?? chart.lines[0].last.x) }}</time>
          <div
            v-for="(item, index) in legendItems"
            :key="item.name"
            class="curve-chart__legend-item"
          >
            <span
              class="curve-chart__swatch"
              :style="{ background: item.color }"
            />
            <BenchmarkSelect
              v-if="showBenchmarkSelect && index > 0"
              :options="benchmarkOptions"
              :model-value="benchmarkCode"
              @update:model-value="emit('update:benchmarkCode', $event)"
            />
            <template v-else>
              <span class="curve-chart__series-label">{{ seriesDisplayLabel(item, activeHover ? activeHover.xKey : item.last.x) }}</span>
              <span class="curve-chart__readout-label">{{ item.sourceLabel || item.name }}</span>
            </template>
            <strong
              v-if="item.point"
              :class="valueKind === 'nav' ? '' : item.point.value >= 0 ? 'value-rise' : 'value-fall'"
            >
              {{ formatValue(item.point.value) }}
            </strong>
            <strong v-else>—</strong>
            <span
              v-if="item.last.nav != null"
              class="curve-chart__readout-nav font-numeric"
            >
              估值 {{ item.point?.nav != null ? item.point.nav.toFixed(4) : '—' }}
            </span>
          </div>
          <div
            v-if="showBenchmarkSelect && !benchmarkLine"
            class="curve-chart__legend-item"
          >
            <span
              class="curve-chart__swatch"
              :style="{ background: chartColors.benchmark }"
            />
            <BenchmarkSelect
              :options="benchmarkOptions"
              :model-value="benchmarkCode"
              @update:model-value="emit('update:benchmarkCode', $event)"
            />
            <strong class="text-[var(--text-muted)]">—</strong>
          </div>
        </div>
      </Teleport>
    </div>

    <div
      ref="containerRef"
      class="curve-chart__plot-wrapper"
      role="slider"
      aria-label="曲线时间点"
      aria-orientation="horizontal"
      :tabindex="uniqueXList.length > 1 ? 0 : -1"
      :aria-disabled="uniqueXList.length < 2"
      :aria-valuemin="0"
      :aria-valuemax="Math.max(0, uniqueXList.length - 1)"
      :aria-valuenow="activeXKey === undefined ? uniqueXList.length - 1 : Math.max(0, uniqueXList.indexOf(activeHover?.xKey ?? ''))"
      :aria-valuetext="activeHover ? `${formatTooltipTime(activeHover.xKey)} ${activeHover.items.map(item => `${item.name} ${formatValue(item.value)}`).join('，')}` : '未选择时间点'"
      @pointerdown="handlePointerDown"
      @pointermove="handlePointerMove"
      @pointerup="handlePointerUp"
      @pointercancel="handlePointerCancel"
      @pointerleave="handlePointerLeave"
      @keydown="handleKeydown"
    >
      <svg
        class="curve-chart__plot"
        :viewBox="`0 0 ${width} ${height}`"
        preserveAspectRatio="none"
        aria-hidden="true"
      >
        <defs>
          <linearGradient
            :id="areaGradientId"
            x1="0"
            y1="0"
            x2="0"
            y2="1"
          >
            <stop
              offset="0%"
              stop-color="var(--chart-area-top)"
            />
            <stop
              offset="100%"
              stop-color="var(--chart-area-bottom)"
            />
          </linearGradient>
        </defs>

        <!-- Horizontal grid lines aligned 1:1 with Y ticks -->
        <line
          v-for="tick in chart.yTicks"
          :key="`grid-${tick}`"
          :x1="plot.left"
          :x2="width - plot.right"
          :y1="chart.scaleY(tick)"
          :y2="chart.scaleY(tick)"
          :class="tick === 0 ? 'curve-chart__zero' : 'curve-chart__grid'"
        />

        <!-- Zero line fallback when 0 is inside range but not on a tick -->
        <line
          v-if="chart.zeroY !== null && !chart.yTicks.includes(0)"
          :x1="plot.left"
          :x2="width - plot.right"
          :y1="chart.zeroY"
          :y2="chart.zeroY"
          class="curve-chart__zero"
        />

        <!-- Trading Session Axis: break visual zones (e.g. lunch break) -->
        <g
          v-if="chart.isSession && chart.layout?.breaks.length"
          class="curve-chart__break-group"
        >
          <template
            v-for="(brk, brkIndex) in chart.layout.breaks"
            :key="`break-${brkIndex}`"
          >
            <rect
              :x="brk.startX"
              :y="plot.top"
              :width="brk.width"
              :height="plotHeight"
              class="curve-chart__break-zone"
            />
            <line
              :x1="brk.startX"
              :x2="brk.startX"
              :y1="plot.top"
              :y2="height - plot.bottom"
              class="curve-chart__break-border"
            />
            <line
              :x1="brk.endX"
              :x2="brk.endX"
              :y1="plot.top"
              :y2="height - plot.bottom"
              class="curve-chart__break-border"
            />
            <text
              :x="brk.centerX"
              :y="plot.top + plotHeight / 2"
              text-anchor="middle"
              dominant-baseline="central"
              class="curve-chart__break-text"
            >休市</text>
          </template>
        </g>

        <!-- Area fill (primary curve only, linear segments, no smoothing) + Polylines -->
        <template v-if="chart.isSession">
          <g
            v-for="(item, index) in chart.lines"
            :key="item.name"
          >
            <template v-if="index === 0">
              <path
                v-for="(area, segIdx) in item.segmentAreaPaths"
                v-show="area"
                :key="`area-${segIdx}`"
                :d="area"
                :fill="`url(#${areaGradientId})`"
                class="curve-chart__area"
              />
            </template>
            <polyline
              v-for="(segLine, segIdx) in item.segmentPolylines"
              v-show="segLine"
              :key="`seg-${segIdx}`"
              :points="segLine"
              :stroke="item.color"
              :class="['curve-chart__line', index > 0 ? 'is-benchmark' : '']"
            />
          </g>
        </template>
        <template v-else>
          <path
            v-if="chart.lines[0]?.areaPath"
            :d="chart.lines[0].areaPath"
            :fill="`url(#${areaGradientId})`"
            class="curve-chart__area"
          />
          <polyline
            v-for="(item, index) in chart.lines"
            :key="item.name"
            :points="item.polyline"
            :stroke="item.color"
            :class="['curve-chart__line', index > 0 ? 'is-benchmark' : '']"
          />
        </template>

        <!-- Static last point circle (no pulse/breathing animation) -->
        <circle
          v-for="item in chart.lines"
          :key="`${item.name}-last`"
          :cx="item.lastX"
          :cy="item.lastY"
          r="3.5"
          :fill="item.color"
          class="curve-chart__last-point"
        />

        <!-- Hover crosshair (vertical + horizontal) and hover circle -->
        <g
          v-if="activeHover"
          class="curve-chart__hover-group"
        >
          <line
            :x1="activeHover.xPos"
            :x2="activeHover.xPos"
            :y1="plot.top"
            :y2="height - plot.bottom"
            class="curve-chart__crosshair"
          />
          <line
            :x1="plot.left"
            :x2="width - plot.right"
            :y1="activeHover.primaryYPos"
            :y2="activeHover.primaryYPos"
            class="curve-chart__crosshair curve-chart__crosshair--h"
          />
          <circle
            v-for="pt in activeHover.items"
            :key="`hover-point-${pt.name}`"
            :cx="activeHover.xPos"
            :cy="pt.yPos"
            r="4.5"
            :fill="pt.color"
            class="curve-chart__hover-point"
          />
        </g>
      </svg>

      <slot
        name="markers"
        :scale-x="chart.scaleX"
        :scale-y="chart.scaleY"
      />

      <!-- Y axis labels (HTML, fixed font size, 1:1 aligned with horizontal grid lines) -->
      <div
        class="curve-chart__y-labels"
        aria-hidden="true"
      >
        <span
          v-for="tick in chart.yTicks"
          :key="`y-label-${tick}`"
          class="curve-chart__axis-label curve-chart__axis-label--y"
          :class="{ 'is-zero': tick === 0 }"
          :style="{ top: `${chart.scaleY(tick)}px`, width: `${plot.left - 8}px` }"
        >{{ formatAxisValue(tick) }}</span>
        <span
          v-if="activeHover"
          class="curve-chart__y-badge font-numeric"
          :style="{ top: `${activeHover.primaryYPos}px`, left: `${plot.left - 6}px` }"
        >{{ formatAxisValue(activeHover.primaryValue) }}</span>
      </div>

      <!-- X axis labels (HTML, fixed font size) -->
      <div
        class="curve-chart__x-labels"
        aria-hidden="true"
      >
        <span
          v-for="(tick, idx) in chart.xTicks"
          :key="`x-tick-${idx}-${tick.label}`"
          class="curve-chart__axis-label"
          :class="{
            'curve-chart__axis-label--end': tick.align === 'end',
            'curve-chart__axis-label--center': tick.align === 'center',
            'curve-chart__axis-label--session-edge': tick.kind === 'session-edge',
            'curve-chart__axis-label--session-mid': tick.kind === 'session-mid',
          }"
          :style="{ left: `${tick.position}px` }"
        >{{ tick.label }}</span>
      </div>

      <!-- Hover Tooltip -->
      <div
        v-if="activeHover"
        class="curve-chart__tooltip"
        :style="{
          left: `${activeHover.xPos}px`,
          transform: activeHover.xPos > width / 2
            ? 'translate(-108%, 0)'
            : 'translate(8%, 0)',
        }"
      >
        <div class="tooltip-header font-numeric">
          {{ formatTooltipTime(activeHover.xKey) }}
        </div>
        <div class="tooltip-body">
          <div
            v-for="item in activeHover.items"
            :key="`tooltip-${item.name}`"
            class="tooltip-row"
          >
            <div class="tooltip-label">
              <span
                class="tooltip-dot"
                :style="{ background: item.color }"
              />
              <span>{{ item.name }}</span>
            </div>
            <div class="flex items-baseline gap-2">
              <span
                v-if="item.nav != null"
                class="font-numeric text-[12px] text-[var(--text-tertiary)]"
              >
                估值 {{ item.nav.toFixed(4) }}
              </span>
              <strong
                class="font-numeric tooltip-value"
                :class="valueKind === 'nav' ? '' : item.value >= 0 ? 'value-rise' : 'value-fall'"
              >
                {{ formatValue(item.value) }}
              </strong>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.curve-chart {
  display: grid;
  gap: 12px;
}

.curve-chart.is-refreshing .curve-chart__plot {
  opacity: 0.45;
  transition: opacity var(--dur-ui) var(--ease-out);
}

.curve-chart__toolbar {
  position: relative;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  min-height: 28px;
}

.curve-chart__toolbar:empty {
  display: none;
}

.curve-chart__legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 18px;
  margin-left: auto;
}

.curve-chart__legend-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--text-secondary);
  font-size: 12px;
}

.curve-chart__legend-item strong {
  font-family: var(--font-mono);
  font-size: 13px;
}

.curve-chart__swatch {
  width: 16px;
  height: 2px;
  border-radius: 999px;
}

.curve-chart__readout-date,
.curve-chart__readout-nav,
.curve-chart__readout-label,
.curve-chart__axis-label--session-mid {
  display: none;
}

/* 纵向滚动由浏览器接管，并通过 pointercancel 撤销当次读点。 */
.curve-chart__plot-wrapper {
  --curve-plot-left: 68;
  position: relative;
  width: 100%;
  height: 290px;
  cursor: crosshair;
  touch-action: pan-y;
}

.curve-chart__plot {
  width: 100%;
  height: 100%;
  display: block;
  background: transparent;
}

/* 层次：午休底色 < 面积渐变 < 网格 < 零线 < 基准线 < 主曲线，取值见 main.css 的 --chart-* token。 */
.curve-chart__area {
  pointer-events: none;
}

.curve-chart__grid {
  stroke: var(--chart-grid);
  stroke-width: var(--chart-stroke-grid);
  vector-effect: non-scaling-stroke;
}

.curve-chart__zero {
  stroke: var(--chart-zero-line);
  stroke-width: var(--chart-stroke-zero);
  stroke-dasharray: 4 4;
  vector-effect: non-scaling-stroke;
}

.curve-chart__break-zone {
  fill: var(--chart-break-fill);
  pointer-events: none;
}

.curve-chart__break-border {
  stroke: var(--chart-grid);
  stroke-width: var(--chart-stroke-grid);
  stroke-dasharray: 2 3;
  vector-effect: non-scaling-stroke;
  pointer-events: none;
}

.curve-chart__break-text {
  fill: var(--text-secondary);
  font-size: 12px;
  letter-spacing: 0.12em;
  font-family: var(--font-ui);
  user-select: none;
  pointer-events: none;
}

.curve-chart__line {
  fill: none;
  stroke-width: var(--chart-stroke-primary);
  stroke-linecap: round;
  stroke-linejoin: round;
  vector-effect: non-scaling-stroke;
}

.curve-chart__line.is-benchmark {
  stroke-width: var(--chart-stroke-benchmark);
}

.curve-chart__last-point {
  stroke: var(--chart-surface);
  stroke-width: 2;
  vector-effect: non-scaling-stroke;
}

.curve-chart__crosshair {
  stroke: var(--chart-crosshair);
  stroke-width: var(--chart-stroke-zero);
  vector-effect: non-scaling-stroke;
  stroke-dasharray: 4 4;
  pointer-events: none;
}

.curve-chart__crosshair--h {
  opacity: 0.65;
}

.curve-chart__hover-point {
  stroke: var(--chart-surface);
  stroke-width: 2;
  pointer-events: none;
}

.curve-chart__y-labels,
.curve-chart__x-labels {
  position: absolute;
  inset: 0;
  pointer-events: none;
}

.curve-chart__axis-label {
  position: absolute;
  color: var(--text-tertiary);
  font-family: var(--font-ui);
  font-size: 12px;
  line-height: 16px;
  font-variant-numeric: tabular-nums lining-nums;
  white-space: nowrap;
}

.curve-chart__axis-label--y {
  left: 0;
  text-align: right;
  transform: translateY(-50%);
}

.curve-chart__axis-label--y.is-zero {
  color: var(--text-secondary);
  font-weight: 500;
}

.curve-chart__y-badge {
  position: absolute;
  transform: translate(-100%, -50%);
  padding: 1px 6px;
  border-radius: var(--radius-control);
  background: var(--bg-elevated);
  color: var(--text-primary);
  font-size: 12px;
  line-height: 16px;
  box-shadow: var(--shadow-overlay);
  white-space: nowrap;
  z-index: 5;
}

.curve-chart__x-labels .curve-chart__axis-label {
  bottom: 4px;
}

.curve-chart__axis-label--end {
  transform: translateX(-100%);
}

.curve-chart__axis-label--center {
  transform: translateX(-50%);
}

.curve-chart__tooltip {
  position: absolute;
  top: 16px;
  pointer-events: none;
  z-index: 20;
  min-width: 160px;
  width: max-content;
  white-space: nowrap;
  background: var(--bg-elevated);
  border-radius: var(--radius-panel);
  box-shadow: var(--shadow-overlay);
  padding: 8px 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.tooltip-header {
  font-size: 12px;
  color: var(--text-secondary);
  border-bottom: 1px solid var(--border-default);
  padding-bottom: 4px;
  white-space: nowrap;
}

.tooltip-body {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.tooltip-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  font-size: 12px;
  white-space: nowrap;
}

.tooltip-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--text-secondary);
  white-space: nowrap;
  flex-shrink: 0;
}

.tooltip-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
}

.tooltip-value {
  font-family: var(--font-mono);
  font-weight: 600;
  white-space: nowrap;
  flex-shrink: 0;
}

@media (max-width: 768px) {
  .curve-chart__plot-wrapper {
    --curve-plot-left: 56;
    height: 240px;
  }

  .curve-chart__axis-label--session-edge,
  .curve-chart__series-label,
  .curve-chart__y-badge,
  .curve-chart.is-unreadable .curve-chart__readout-date,
  .curve-chart.is-unreadable .curve-chart__readout-nav,
  .curve-chart.is-unreadable .curve-chart__legend-item strong,
  .curve-chart__tooltip {
    display: none;
  }

  .curve-chart__axis-label--session-mid {
    display: block;
    transform: translateX(-50%);
  }

  .curve-chart__legend {
    width: 100%;
    margin-left: 0;
    gap: 8px 16px;
  }

  .curve-chart__readout-date {
    display: block;
    width: 100%;
    color: var(--text-secondary);
    font-size: 12px;
    font-variant-numeric: tabular-nums;
  }

  .curve-chart__readout-nav {
    display: inline;
    color: var(--text-tertiary);
    font-size: 12px;
  }

  .curve-chart__readout-label {
    display: inline;
  }

  .curve-chart__legend-item {
    flex-wrap: wrap;
  }
}
</style>
