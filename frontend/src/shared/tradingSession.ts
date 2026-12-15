import type { HoldingRow, IntradayCurveResponse } from '@/api/types'

/**
 * Trading session utilities for Chinese financial markets (Beijing time / Asia/Shanghai).
 *
 * Core principles:
 * 1. China A-share has 240 trading minutes:
 *    - Morning: 09:30 - 11:30 (120 minutes)
 *    - Afternoon: 13:00 - 15:00 (120 minutes)
 * 2. Lunch break (11:30 - 13:00) is compressed with a fixed visual gap (16-20px),
 *    never linearly interpolated across the 90-minute break.
 * 3. Beijing time is strictly enforced, never relying on browser local timezone.
 */

export type TradingSessionType = 'cn-a' | 'continuous' | 'raw'

/** 仅对已知境内权益类的单日分时使用 A 股轴，不能裁掉跨日或时段外的实际报价。 */
export function intradaySessionType(
  fund: Pick<HoldingRow, 'valuation_market' | 'market_calendar' | 'fund_type'>,
  points: IntradayCurveResponse['points'],
): TradingSessionType {
  if (fund.valuation_market !== 'CN' || fund.market_calendar !== 'CN_STOCK'
    || !['domestic_index', 'domestic_equity', 'domestic_hybrid'].includes(fund.fund_type ?? '')) return 'raw'
  const day = points[0]?.date
  if (!day) return 'raw'
  return points.every(point => point.date === day
    && ['morning', 'afternoon'].includes(toTradingMinute(point.datetime || point.time).session))
    ? 'cn-a' : 'raw'
}

export interface TradingMinuteInfo {
  session: 'morning' | 'afternoon' | 'closed' | 'out_of_range'
  sessionMinute: number // Morning: 0..120, Afternoon: 0..120
  tradingMinute: number // 0..240 across full day
  isBreak: boolean
}

export interface TradingAxisLayout {
  left: number
  right: number
  plotWidth: number
  morningWidth: number
  afternoonWidth: number
  breakGap: number
  morningStartX: number
  morningEndX: number
  afternoonStartX: number
  afternoonEndX: number
  breakCenterX: number
}

export interface IntradayPoint {
  x: string
  y: number
  nav?: number | null
}

export interface SplitSessionsResult<T> {
  morning: T[]
  afternoon: T[]
}

/**
 * Normalizes an intraday time string (e.g. "13:48" or "2026-09-02 13:48:00" or ISO)
 * into a Beijing time [hours, minutes, seconds] tuple.
 */
export function parseBeijingTime(timeInput: string): [number, number, number] | null {
  if (!timeInput || typeof timeInput !== 'string') return null
  const trimmed = timeInput.trim()

  // Match ISO or full datetime like "2026-09-02T13:48:00+08:00" or "2026-09-02 13:48:00"
  const isoMatch = trimmed.match(/(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?/)
  if (isoMatch) {
    const hasTz = /(?:Z|[+-]\d{2}:?\d{2})$/.test(trimmed)
    if (hasTz) {
      const d = new Date(trimmed)
      if (!Number.isNaN(d.getTime())) {
        // Convert to Beijing time (UTC+8)
        const utc = d.getTime() + d.getTimezoneOffset() * 60000
        const bjDate = new Date(utc + 8 * 3600000)
        return [bjDate.getHours(), bjDate.getMinutes(), bjDate.getSeconds()]
      }
    }
    // Datetime without timezone offset is considered Beijing local time by convention
    const hours = Number(isoMatch[4])
    const minutes = Number(isoMatch[5])
    const seconds = Number(isoMatch[6] || 0)
    return [hours, minutes, seconds]
  }

  // Pure time string "HH:mm" or "HH:mm:ss"
  const timeMatch = trimmed.match(/^(\d{1,2}):(\d{2})(?::(\d{2}))?$/)
  if (timeMatch) {
    const hours = Number(timeMatch[1])
    const minutes = Number(timeMatch[2])
    const seconds = Number(timeMatch[3] || 0)
    if (hours >= 0 && hours < 24 && minutes >= 0 && minutes < 60) {
      return [hours, minutes, seconds]
    }
  }

  return null
}

/**
 * Maps a Beijing time to China A-share trading minutes.
 */
export function toTradingMinute(timeStr: string): TradingMinuteInfo {
  const bj = parseBeijingTime(timeStr)
  if (!bj) {
    return {
      session: 'out_of_range',
      sessionMinute: -1,
      tradingMinute: -1,
      isBreak: false,
    }
  }

  const [h, m] = bj
  const totalMinutes = h * 60 + m

  const morningStart = 9 * 60 + 30 // 09:30 (570)
  const morningEnd = 11 * 60 + 30 // 11:30 (690)
  const afternoonStart = 13 * 60 // 13:00 (780)
  const afternoonEnd = 15 * 60 // 15:00 (900)

  if (totalMinutes < morningStart) {
    return {
      session: 'out_of_range',
      sessionMinute: 0,
      tradingMinute: 0,
      isBreak: false,
    }
  }

  if (totalMinutes <= morningEnd) {
    const min = totalMinutes - morningStart
    return {
      session: 'morning',
      sessionMinute: min,
      tradingMinute: min,
      isBreak: false,
    }
  }

  if (totalMinutes < afternoonStart) {
    return {
      session: 'closed',
      sessionMinute: 120,
      tradingMinute: 120,
      isBreak: true,
    }
  }

  if (totalMinutes <= afternoonEnd) {
    const min = totalMinutes - afternoonStart
    return {
      session: 'afternoon',
      sessionMinute: min,
      tradingMinute: 120 + min,
      isBreak: false,
    }
  }

  return {
    session: 'closed',
    sessionMinute: 120,
    tradingMinute: 240,
    isBreak: false,
  }
}

/**
 * Computes horizontal layout coordinates for A-share trading chart
 * with a dedicated lunch break gap (default 36px for visual breathing room).
 */
export function computeTradingAxisLayout(
  totalWidth: number,
  plotLeft: number,
  plotRight: number,
  breakGap = 36,
): TradingAxisLayout {
  const plotWidth = totalWidth - plotLeft - plotRight
  const effectiveWidth = Math.max(plotWidth - breakGap, 100)
  const morningWidth = effectiveWidth / 2
  const afternoonWidth = effectiveWidth / 2

  const morningStartX = plotLeft
  const morningEndX = plotLeft + morningWidth
  const afternoonStartX = morningEndX + breakGap
  const afternoonEndX = afternoonStartX + afternoonWidth
  const breakCenterX = morningEndX + breakGap / 2

  return {
    left: plotLeft,
    right: plotRight,
    plotWidth,
    morningWidth,
    afternoonWidth,
    breakGap,
    morningStartX,
    morningEndX,
    afternoonStartX,
    afternoonEndX,
    breakCenterX,
  }
}

/**
 * Maps a trading minute (0..240) to pixel X coordinate using layout.
 */
export function mapTradingMinuteToX(
  tradingMinuteInfo: TradingMinuteInfo,
  layout: TradingAxisLayout,
): number {
  if (tradingMinuteInfo.session === 'morning') {
    const fraction = Math.min(Math.max(tradingMinuteInfo.sessionMinute / 120, 0), 1)
    return layout.morningStartX + fraction * layout.morningWidth
  }

  if (tradingMinuteInfo.session === 'afternoon') {
    const fraction = Math.min(Math.max(tradingMinuteInfo.sessionMinute / 120, 0), 1)
    return layout.afternoonStartX + fraction * layout.afternoonWidth
  }

  if (tradingMinuteInfo.isBreak) {
    // Falls in the break gap: snap to morning end
    return layout.morningEndX
  }

  if (tradingMinuteInfo.tradingMinute >= 240) {
    return layout.afternoonEndX
  }

  return layout.morningStartX
}

/**
 * Splits intraday points into morning and afternoon sessions.
 * Points inside the lunch break (11:31 - 12:59) are filtered out,
 * ensuring no artificial connection line across the break.
 */
export function splitTradingSessions<T extends { x: string }>(
  points: T[],
): SplitSessionsResult<T> {
  const morning: T[] = []
  const afternoon: T[] = []

  for (const point of points) {
    const info = toTradingMinute(point.x)
    if (info.session === 'morning') {
      morning.push(point)
    } else if (info.session === 'afternoon') {
      afternoon.push(point)
    }
  }

  return { morning, afternoon }
}

/**
 * Finds the latest valid point in an array of points.
 */
export function getLatestValidPoint<T extends { x: string; y: number }>(
  points: T[],
): T | null {
  if (!points || !points.length) return null
  for (let i = points.length - 1; i >= 0; i--) {
    const p = points[i]
    if (p && typeof p.y === 'number' && !Number.isNaN(p.y)) {
      return p
    }
  }
  return null
}

// ---------------------------------------------------------------------------
// Generic intraday trading session axis (continuous, break, cross-midnight)
// ---------------------------------------------------------------------------

export type TimeRangeTuple = readonly [string, string]

export interface NormalizedSessionSegment {
  startLabel: string
  endLabel: string
  startMin: number // 0..1439
  endMin: number // 0..1439
  durationMin: number // > 0
  wrapsMidnight: boolean
}

export interface SessionBreakZone {
  startX: number
  endX: number
  centerX: number
  width: number
  leftLabel: string
  rightLabel: string
}

export interface SessionSegmentLayout extends NormalizedSessionSegment {
  startX: number
  endX: number
  width: number
}

export interface SessionAxisLayout {
  left: number
  right: number
  plotWidth: number
  breakGap: number
  isOvernight: boolean
  segments: SessionSegmentLayout[]
  breaks: SessionBreakZone[]
  // Backward-compatible fields when 2 segments exist (e.g. A-share / HK)
  morningStartX: number
  morningEndX: number
  afternoonStartX: number
  afternoonEndX: number
  breakCenterX: number
}

export interface AxisTick {
  label: string
  position: number
  align?: 'start' | 'center' | 'end'
  kind?: 'edge' | 'mid' | 'session-edge' | 'session-mid'
}

export interface NiceYAxisResult {
  minY: number
  maxY: number
  step: number
  ticks: number[]
  decimals: number
}

const CN_A_DEFAULT_RANGES: TimeRangeTuple[] = [
  ['09:30', '11:30'],
  ['13:00', '15:00'],
]

function formatMinuteClock(minuteOfDay: number): string {
  const normalized = ((Math.round(minuteOfDay) % 1440) + 1440) % 1440
  const h = Math.floor(normalized / 60)
  const m = normalized % 60
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`
}

function parseClockMinutes(clock: string): number | null {
  const parsed = parseBeijingTime(clock)
  if (!parsed) return null
  return parsed[0] * 60 + parsed[1]
}

/**
 * Normalizes raw HH:MM time ranges into contiguous segments.
 * Adjacent segments with zero gap (e.g. US ["21:30","00:30"] + ["00:30","04:00"])
 * are merged into a single continuous cross-midnight segment ["21:30","04:00"].
 */
export function normalizeSessionRanges(
  rawRanges?: ReadonlyArray<TimeRangeTuple> | null,
): NormalizedSessionSegment[] {
  if (!rawRanges || !rawRanges.length) return []
  const parsed: Array<{ startMin: number; endMin: number }> = []
  for (const pair of rawRanges) {
    if (!pair || pair.length !== 2) continue
    const startMin = parseClockMinutes(pair[0])
    const endMin = parseClockMinutes(pair[1])
    if (startMin === null || endMin === null || startMin === endMin) continue
    parsed.push({ startMin, endMin })
  }
  if (!parsed.length) return []

  const merged: Array<{ startMin: number; endMin: number }> = [parsed[0]]
  for (let i = 1; i < parsed.length; i++) {
    const prev = merged[merged.length - 1]
    const curr = parsed[i]
    if (prev.endMin === curr.startMin && prev.startMin !== curr.endMin) {
      prev.endMin = curr.endMin
    } else {
      merged.push({ ...curr })
    }
  }

  return merged.map(({ startMin, endMin }) => {
    const wrapsMidnight = endMin < startMin
    const durationMin = wrapsMidnight ? (1440 - startMin) + endMin : endMin - startMin
    return {
      startLabel: formatMinuteClock(startMin),
      endLabel: formatMinuteClock(endMin),
      startMin,
      endMin,
      durationMin,
      wrapsMidnight,
    }
  }).filter((seg) => seg.durationMin > 0)
}

export function isOvernightSegments(segments: NormalizedSessionSegment[]): boolean {
  if (!segments.length) return false
  if (segments.some((seg) => seg.wrapsMidnight)) return true
  for (let i = 0; i < segments.length - 1; i++) {
    if (segments[i].startMin > segments[i + 1].startMin) return true
  }
  return false
}

function extractBeijingDate(timeInput: string): string | null {
  const match = timeInput.trim().match(/^(\d{4}-\d{2}-\d{2})/)
  return match ? match[1] : null
}

function dayDiff(dateA: string, dateB: string): number {
  const a = Date.parse(`${dateA}T00:00:00Z`)
  const b = Date.parse(`${dateB}T00:00:00Z`)
  if (Number.isNaN(a) || Number.isNaN(b)) return Infinity
  return Math.round((b - a) / 86400000)
}

export interface SessionPointPlacement {
  segmentIndex: number
  offsetMinutes: number // 0..segment.durationMin (float with seconds)
}

/**
 * Maps a timestamp into one of the normalized trading segments.
 * Returns null if the point falls outside every trading segment (e.g. lunch break or out-of-session).
 */
export function locatePointInSession(
  timeStr: string,
  segments: NormalizedSessionSegment[],
): SessionPointPlacement | null {
  const bj = parseBeijingTime(timeStr)
  if (!bj || !segments.length) return null
  const [h, m, s] = bj
  const minuteFloat = h * 60 + m + s / 60

  for (let i = 0; i < segments.length; i++) {
    const seg = segments[i]
    if (!seg.wrapsMidnight) {
      if (minuteFloat >= seg.startMin && minuteFloat <= seg.endMin) {
        return { segmentIndex: i, offsetMinutes: minuteFloat - seg.startMin }
      }
    } else if (minuteFloat >= seg.startMin) {
      return { segmentIndex: i, offsetMinutes: minuteFloat - seg.startMin }
    } else if (minuteFloat <= seg.endMin) {
      return { segmentIndex: i, offsetMinutes: (1440 - seg.startMin) + minuteFloat }
    }
  }
  return null
}

/**
 * Resolves effective trading session segments for intraday chart rendering.
 * Never crops points: if any point lies outside the declared trading session or spans
 * multiple sessions, falls back to null (continuous raw time axis).
 */
export function resolveSessionSegments(
  points: ReadonlyArray<{ x: string }>,
  sessionType: TradingSessionType,
  timeRanges?: ReadonlyArray<TimeRangeTuple> | null,
): NormalizedSessionSegment[] | null {
  if (!points.length) return null
  const raw = timeRanges && timeRanges.length
    ? timeRanges
    : sessionType === 'cn-a'
      ? CN_A_DEFAULT_RANGES
      : null
  if (!raw) return null

  const segments = normalizeSessionRanges(raw)
  if (!segments.length) return null

  const overnight = isOvernightSegments(segments)
  const dates = new Set<string>()

  for (const pt of points) {
    if (!locatePointInSession(pt.x, segments)) return null
    const d = extractBeijingDate(pt.x)
    if (d) dates.add(d)
  }

  if (dates.size > 1) {
    if (!overnight || dates.size > 2) return null
    const sortedDates = [...dates].sort()
    if (dayDiff(sortedDates[0], sortedDates[1]) !== 1) return null
    // Verify chronological consistency across midnight:
    // day 0 points must be before midnight (>= first segment start), day 1 after midnight.
    const openStart = segments[0].startMin
    for (const pt of points) {
      const d = extractBeijingDate(pt.x)
      const bj = parseBeijingTime(pt.x)
      if (!d || !bj) continue
      const m = bj[0] * 60 + bj[1]
      if (d === sortedDates[0] && m < openStart) return null
      if (d === sortedDates[1] && m >= openStart) return null
    }
  }

  return segments
}

/**
 * Computes pixel layout for 1+ trading segments.
 * Segment widths are proportional to each segment's trading duration so minute density stays uniform.
 */
export function computeSessionAxisLayout(
  segments: NormalizedSessionSegment[],
  totalWidth: number,
  plotLeft: number,
  plotRight: number,
  breakGap = 36,
): SessionAxisLayout {
  const plotWidth = Math.max(totalWidth - plotLeft - plotRight, 100)
  const breakCount = Math.max(0, segments.length - 1)
  const effectiveBreakGap = breakCount > 0 ? breakGap : 0
  const effectiveWidth = Math.max(plotWidth - breakCount * effectiveBreakGap, 100)
  const totalMinutes = Math.max(
    segments.reduce((sum, seg) => sum + seg.durationMin, 0),
    1,
  )

  const laidOut: SessionSegmentLayout[] = []
  const breaks: SessionBreakZone[] = []
  let cursor = plotLeft

  for (let i = 0; i < segments.length; i++) {
    const seg = segments[i]
    const segWidth = (seg.durationMin / totalMinutes) * effectiveWidth
    const startX = cursor
    const endX = startX + segWidth
    laidOut.push({ ...seg, startX, endX, width: segWidth })
    cursor = endX

    if (i < segments.length - 1) {
      const next = segments[i + 1]
      const breakEndX = cursor + effectiveBreakGap
      breaks.push({
        startX: cursor,
        endX: breakEndX,
        centerX: cursor + effectiveBreakGap / 2,
        width: effectiveBreakGap,
        leftLabel: seg.endLabel,
        rightLabel: next.startLabel,
      })
      cursor = breakEndX
    }
  }

  const first = laidOut[0]
  const second = laidOut[1]
  const firstBreak = breaks[0]

  return {
    left: plotLeft,
    right: plotRight,
    plotWidth,
    breakGap: effectiveBreakGap,
    isOvernight: isOvernightSegments(segments),
    segments: laidOut,
    breaks,
    morningStartX: first?.startX ?? plotLeft,
    morningEndX: first?.endX ?? plotLeft + plotWidth,
    afternoonStartX: second?.startX ?? (first?.endX ?? plotLeft + plotWidth),
    afternoonEndX: laidOut[laidOut.length - 1]?.endX ?? plotLeft + plotWidth,
    breakCenterX: firstBreak?.centerX ?? (plotLeft + plotWidth / 2),
  }
}

export function mapSessionTimeToX(
  timeStr: string,
  layout: SessionAxisLayout,
): number {
  const located = locatePointInSession(timeStr, layout.segments)
  if (located) {
    const seg = layout.segments[located.segmentIndex]
    const ratio = Math.min(Math.max(located.offsetMinutes / seg.durationMin, 0), 1)
    return seg.startX + ratio * seg.width
  }
  return layout.left
}

export function splitPointsBySegments<T extends { x: string }>(
  points: ReadonlyArray<T>,
  segments: NormalizedSessionSegment[],
): T[][] {
  const buckets: T[][] = segments.map(() => [])
  for (const pt of points) {
    const located = locatePointInSession(pt.x, segments)
    if (located) buckets[located.segmentIndex].push(pt)
  }
  return buckets
}

/**
 * Generates non-overlapping X axis ticks for an intraday trading session.
 */
export function buildSessionXTicks(
  layout: SessionAxisLayout,
  compact: boolean,
): AxisTick[] {
  const ticks: AxisTick[] = []
  const segCount = layout.segments.length
  if (!segCount) return ticks

  if (segCount === 1) {
    const seg = layout.segments[0]
    ticks.push({ label: seg.startLabel, position: seg.startX, align: 'start', kind: 'edge' })

    const targetInterior = compact ? 1 : seg.width >= 480 ? 3 : 2
    const minSpacing = compact ? 68 : 76
    const stepCandidates = [30, 60, 90, 120, 180]
    const idealStep = seg.durationMin / (targetInterior + 1)
    const step = stepCandidates.find((c) => c >= idealStep) ?? 180

    // Align interior ticks to clean clock multiples when possible (e.g. :00 or :30).
    const startClock = seg.startMin
    const firstTickOffset = (() => {
      const mod = startClock % step
      return mod === 0 ? step : step - mod
    })()

    let lastX = seg.startX
    for (let offset = firstTickOffset; offset < seg.durationMin; offset += step) {
      const x = seg.startX + (offset / seg.durationMin) * seg.width
      if (x - lastX < minSpacing || seg.endX - x < minSpacing) continue
      ticks.push({
        label: formatMinuteClock(seg.startMin + offset),
        position: x,
        align: 'center',
        kind: 'mid',
      })
      lastX = x
    }

    ticks.push({ label: seg.endLabel, position: seg.endX, align: 'end', kind: 'edge' })
    return ticks
  }

  // Multi-segment (e.g. A-share 09:30-11:30 | 13:00-15:00 or HK 09:30-11:30 | 13:00-16:00)
  for (let i = 0; i < segCount; i++) {
    const seg = layout.segments[i]
    const isFirst = i === 0
    const isLast = i === segCount - 1

    if (isFirst) {
      ticks.push({ label: seg.startLabel, position: seg.startX, align: 'start', kind: 'edge' })
    }

    // Add interior tick(s) inside each segment on desktop when width allows
    if (!compact && seg.width >= 130) {
      const minSpacing = 62
      const step = seg.durationMin <= 150 ? 60 : seg.width >= 260 ? 60 : 90
      // Prefer midpoint if segment is 120m (e.g. 09:30-11:30 -> 10:30, 13:00-15:00 -> 14:00)
      const offsets: number[] = []
      if (seg.durationMin === 120) {
        offsets.push(60)
      } else {
        const firstOffset = seg.startMin % step === 0 ? step : step - (seg.startMin % step)
        for (let off = firstOffset; off < seg.durationMin; off += step) {
          offsets.push(off)
        }
      }
      let prevX = seg.startX
      for (const offset of offsets) {
        const x = seg.startX + (offset / seg.durationMin) * seg.width
        if (x - prevX >= minSpacing && seg.endX - x >= minSpacing) {
          ticks.push({
            label: formatMinuteClock(seg.startMin + offset),
            position: x,
            align: 'center',
            kind: 'mid',
          })
          prevX = x
        }
      }
    }

    if (!isLast) {
      const brk = layout.breaks[i]
      ticks.push({
        label: brk.leftLabel,
        position: brk.startX,
        align: 'end',
        kind: 'session-edge',
      })
      ticks.push({
        label: brk.rightLabel,
        position: brk.endX,
        align: 'start',
        kind: 'session-edge',
      })
      ticks.push({
        label: `${brk.leftLabel}·${brk.rightLabel}`,
        position: brk.centerX,
        align: 'center',
        kind: 'session-mid',
      })
    } else {
      ticks.push({ label: seg.endLabel, position: seg.endX, align: 'end', kind: 'edge' })
    }
  }

  return ticks
}

/**
 * Selects evenly-spaced observed date ticks for date-mode charts (performance, nav, profit, trend).
 * Always preserves actual observation dates without inventing synthetic dates.
 */
export function buildDateXTicks(
  sortedDates: ReadonlyArray<string>,
  scaleX: (x: string) => number,
  plotLeft: number,
  plotWidth: number,
  compact: boolean,
): AxisTick[] {
  if (!sortedDates.length) return []
  const firstDate = sortedDates[0]
  const lastDate = sortedDates[sortedDates.length - 1]
  const spansMultipleYears = firstDate.slice(0, 4) !== lastDate.slice(0, 4)

  const formatDateTick = (iso: string, isEdge: boolean): string => {
    if (iso.length < 10) return iso
    if (spansMultipleYears && (isEdge || iso.slice(5, 7) === '01')) {
      return iso.slice(2, 10) // YY-MM-DD
    }
    return iso.slice(5, 10) // MM-DD
  }

  if (sortedDates.length === 1 || firstDate === lastDate) {
    return [{ label: formatDateTick(firstDate, true), position: plotLeft, align: 'start', kind: 'edge' }]
  }

  const endX = plotLeft + plotWidth
  const ticks: AxisTick[] = [
    { label: formatDateTick(firstDate, true), position: plotLeft, align: 'start', kind: 'edge' },
  ]

  const minSpacing = compact ? 84 : 96
  const maxInterior = compact ? 1 : plotWidth >= 520 ? 3 : 2
  const interiorCount = Math.min(maxInterior, Math.max(0, Math.floor(plotWidth / minSpacing) - 1))

  if (interiorCount > 0 && sortedDates.length > 2) {
    let prevX = plotLeft
    const used = new Set<string>([firstDate, lastDate])
    for (let slot = 1; slot <= interiorCount; slot++) {
      const targetX = plotLeft + (slot / (interiorCount + 1)) * plotWidth
      let bestDate: string | null = null
      let bestDist = Infinity
      let bestX = targetX
      for (const d of sortedDates) {
        if (used.has(d)) continue
        const px = scaleX(d)
        const dist = Math.abs(px - targetX)
        if (dist < bestDist) {
          bestDist = dist
          bestDate = d
          bestX = px
        }
      }
      if (bestDate && bestX - prevX >= minSpacing && endX - bestX >= minSpacing) {
        used.add(bestDate)
        ticks.push({
          label: formatDateTick(bestDate, false),
          position: bestX,
          align: 'center',
          kind: 'mid',
        })
        prevX = bestX
      }
    }
  }

  ticks.push({ label: formatDateTick(lastDate, true), position: endX, align: 'end', kind: 'edge' })
  return ticks
}

/**
 * Computes adaptive equal-interval nice Y-axis ticks.
 * - Intraday/percent curves include 0 without forcing symmetry or a fixed ±0.50% floor,
 *   so low-volatility bond funds and high-volatility equity funds both read naturally.
 */
export function computeNiceYAxis(
  values: ReadonlyArray<number>,
  options: {
    includeZero: boolean
    valueKind: 'percent' | 'money' | 'nav'
  },
): NiceYAxisResult {
  const finite = values.filter((v) => Number.isFinite(v))
  if (!finite.length) {
    return { minY: -0.1, maxY: 0.1, step: 0.05, ticks: [-0.1, -0.05, 0, 0.05, 0.1], decimals: 2 }
  }

  const rawMin = Math.min(...finite)
  const rawMax = Math.max(...finite)
  let domainMin = options.includeZero ? Math.min(rawMin, 0) : rawMin
  let domainMax = options.includeZero ? Math.max(rawMax, 0) : rawMax
  let span = domainMax - domainMin

  // Handle flat series cleanly with scale-appropriate tiny span
  if (span <= 1e-9) {
    const half = options.valueKind === 'nav'
      ? Math.max(Math.abs(domainMin) * 0.002, 0.002)
      : options.valueKind === 'money'
        ? Math.max(Math.abs(domainMin) * 0.05, 10)
        : 0.04
    domainMin -= half
    domainMax += half
    span = domainMax - domainMin
  }

  // Slight breathing room on non-zero edges so peaks don't clip the plot border
  const edgePad = span * 0.06
  const paddedMin = options.includeZero && rawMin >= 0 ? 0 : domainMin - edgePad
  const paddedMax = options.includeZero && rawMax <= 0 ? 0 : domainMax + edgePad
  const paddedSpan = Math.max(paddedMax - paddedMin, 1e-9)

  const niceMultipliers = [1, 2, 2.5, 5, 10]
  const rawStep = paddedSpan / 4
  const exponent = Math.floor(Math.log10(rawStep))
  const base = 10 ** exponent

  // Evaluate candidate steps across adjacent magnitudes to pick 4..5 intervals (5..6 ticks)
  const candidates: number[] = []
  for (const expOffset of [-1, 0, 1]) {
    const scale = 10 ** (exponent + expOffset)
    for (const m of niceMultipliers) {
      const s = Number((m * scale).toPrecision(10))
      if (s > 0 && !candidates.includes(s)) candidates.push(s)
    }
  }
  candidates.sort((a, b) => a - b)

  let chosenStep = niceMultipliers[0] * base
  let chosenMin = 0
  let chosenMax = 0
  let bestScore = Infinity

  for (const step of candidates) {
    // Quantize bounds to step multiples; if includeZero, 0 is automatically an exact tick.
    const minTick = Math.floor(paddedMin / step + 1e-9) * step
    const maxTick = Math.ceil(paddedMax / step - 1e-9) * step
    const intervals = Math.round((maxTick - minTick) / step)
    if (intervals < 3 || intervals > 6) continue

    // Prefer 4 intervals (5 grid lines), then 5, then 3; also penalize excessive wasted headroom.
    const countPenalty = Math.abs(intervals - 4) * 0.35
    const utilization = span / Math.max(maxTick - minTick, 1e-9)
    const wastePenalty = utilization < 0.45 ? (0.45 - utilization) * 2 : 0
    const score = countPenalty + wastePenalty

    if (score < bestScore) {
      bestScore = score
      chosenStep = step
      chosenMin = minTick
      chosenMax = maxTick
    }
  }

  if (bestScore === Infinity) {
    const fallbackStep = Number((Math.ceil(rawStep / base) * base).toPrecision(10)) || 0.01
    chosenStep = fallbackStep
    chosenMin = Math.floor(paddedMin / fallbackStep + 1e-9) * fallbackStep
    chosenMax = Math.ceil(paddedMax / fallbackStep - 1e-9) * fallbackStep
  }

  const intervals = Math.max(1, Math.round((chosenMax - chosenMin) / chosenStep))
  const ticks: number[] = []
  for (let i = 0; i <= intervals; i++) {
    const raw = chosenMin + i * chosenStep
    const clean = Math.abs(raw) < chosenStep * 1e-6 ? 0 : Number(raw.toPrecision(10))
    ticks.push(clean)
  }

  const stepStr = chosenStep.toFixed(8).replace(/0+$/, '')
  const stepDecimals = stepStr.includes('.') ? stepStr.split('.')[1].length : 0
  const decimals = options.valueKind === 'percent'
    ? Math.max(2, Math.min(stepDecimals, 3))
    : options.valueKind === 'nav'
      ? Math.max(3, Math.min(stepDecimals, 4))
      : Math.min(stepDecimals, 2)

  return {
    minY: ticks[0],
    maxY: ticks[ticks.length - 1],
    step: chosenStep,
    ticks,
    decimals,
  }
}
