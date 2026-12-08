import type {
  DisplaySession,
  HoldingRow,
  HoldingsSummary,
  MarketSessionStatus,
  ProfitMeasurement,
  SessionProfit,
  TodayProfitKind,
  TodayProfitSummary,
  ValueState,
} from '@/api/types'

export const CDB_CURVE_ESTIMATE_SOURCE = 'cfets_cdb_curve_estimate'
export const CDB_CURVE_ESTIMATE_LABEL = '国开债曲线估算'

export interface TodayDisplay {
  amount: number | null
  kind: TodayProfitKind
  label: string
  confirmed: boolean
  returnDate: string | null
}

export interface SessionProfitView {
  amount: number | null
  returnPct: number | null
  returnDate: string | null
  kind: 'official_measurement' | 'estimate' | null
  inSession: boolean
  badges: string[]
  isCash: boolean
}

export type RowSessionProfit = SessionProfitView

export interface TodayHeroCopyResult {
  label: string
  amount: number | null
  ratePct: number | null
  hint?: string
  mode?: 'today' | 'latest_official'
  displayDate?: string | null
  count?: number
  total?: number
  officialCount?: number
  estimateCount?: number
  infoDetails: string[]
}

const REASON_LABELS: Record<string, string> = {
  basis_unconfirmed: '金额净值日待确认',
  baseline_nav_missing: '缺少基准日官方净值',
  baseline_nav_revised: '基准净值已修订，需重新确认',
  distribution_or_split: '发现分红或拆分，需重新确认基准',
  nav_return_mismatch: '净值与官方涨幅不一致',
  history_gap_detected: '历史净值缺少已确认的中间净值日',
  history_fetch_failed: '官方历史净值读取失败',
  nav_update_failed: '净值更新失败',

  amount_basis_unknown: '金额基准日未确认',
  amount_basis_unverified: '金额日期未能与涨跌前净值基准对应',
  amount_basis_mismatch: '金额基准日与收益日不匹配',
  amount_missing: '缺少持仓金额',
  official_nav_not_target_date: '官方净值不属于该收益日',
  official_nav_missing: '缺少当日官方净值',
  official_requires_amount_basis: '官方净值已披露，但金额基准未确认',
  estimate_not_target_date: '盘中估值不属于该收益日',
  estimate_incomplete: '盘中估值不完整',
  estimate_basis_unverified: '估值涨跌基准待核验',
  estimate_basis_conflict: '净值比与来源涨跌幅不一致',
  estimate_return_date_unverified: '海外收益归属日未确认',
  sina_pre_date_not_return_date: '未将估值点日期当作海外收益日',
  previous_nav_not_pre_value: '估值前值日期必须早于估值日',
  imported_undated: '历史导入收益没有日期',
  cash_asset: '现金资产不计算基金当日收益',
  holding_profit_source_conflict: '持有收益金额与导入收益率口径不一致',
}

function parseMMDD(dateStr: string | null | undefined): string {
  if (!dateStr) return ''
  const trimmed = dateStr.trim()
  if (trimmed.length >= 10 && trimmed[4] === '-') {
    return trimmed.slice(5, 10)
  }
  return trimmed
}

function formatSimpleDateTime(isoStr: string | null | undefined): string {
  if (!isoStr) return ''
  try {
    const d = new Date(isoStr)
    if (isNaN(d.getTime())) return isoStr
    const m = String(d.getMonth() + 1).padStart(2, '0')
    const day = String(d.getDate()).padStart(2, '0')
    const h = String(d.getHours()).padStart(2, '0')
    const min = String(d.getMinutes()).padStart(2, '0')
    return `${m}-${day} ${h}:${min}`
  } catch {
    return isoStr
  }
}

export function reasonLabel(code: string): string {
  return REASON_LABELS[code] || code
}

export function kindLabel(kind: TodayProfitKind | null | undefined, confirmed = false): string {
  if (kind === 'official_measurement') return confirmed ? '已披露净值测算' : '官方情景'
  if (kind === 'estimate') return confirmed ? '未披露预估' : '预估情景'
  return '无法确认'
}

export function rowTodayDisplay(row: HoldingRow): TodayDisplay {
  const value = row.monitoring_profit
  return {
    amount: value?.amount ?? null,
    kind: value?.kind ?? 'unknown',
    label: value?.amount != null
      ? (value.kind === 'official_measurement' ? '官方测算' : '盘中预估')
      : (row.overseas_recent ? '海外日期待确认' : '暂无'),
    confirmed: false,
    returnDate: value?.return_date ?? null,
  }
}

export function rowSessionProfitView(
  row: HoldingRow,
  displaySession?: DisplaySession | null,
): SessionProfitView {
  if (row.is_cash_asset) {
    return {
      amount: null,
      returnPct: null,
      returnDate: null,
      kind: null,
      inSession: false,
      badges: [],
      isCash: true,
    }
  }

  const sp: SessionProfit | null | undefined = row.session_profit
  const amount = sp?.amount ?? null
  const returnPct = sp?.return_pct ?? null
  const returnDate = sp?.return_date ?? null
  const kind = sp?.kind ?? null
  const inSession = sp?.in_session ?? false

  const badges: string[] = []
  const displayDate = displaySession?.date ?? null
  const mode = displaySession?.mode ?? 'today'

  if (kind === 'estimate') {
    badges.push('预估')
  } else if (kind === 'official_measurement') {
    badges.push(returnDate && returnDate === row.updated_nav_date_today ? '已更新' : '官方')
  } else if (row.updated_nav_date_today) {
    badges.push('净值已更新')
  }

  const isEarlierDate = Boolean(returnDate && displayDate && returnDate < displayDate)
  if (isEarlierDate) {
    const mmdd = parseMMDD(returnDate)
    if (mmdd) {
      badges.push(mmdd)
    }
  }

  if (badges.length < 2 && kind !== 'official_measurement' && (kind === 'estimate' || !row.updated_nav_date_today)) {
    const awaitingNav = row.nav_update_status === 'pending' || row.nav_update_status === 'overdue'
    if (mode === 'today' && row.estimated_status === 'stale') {
      badges.push('延迟')
    } else if (awaitingNav) {
      badges.push('待更新')
    } else if (mode === 'today' && kind == null && !isEarlierDate) {
      if (row.estimated_status !== 'available' && !row.estimated_nav && !row.overseas_recent) {
        badges.push('无估值')
      }
    }
  }

  return {
    amount,
    returnPct,
    returnDate,
    kind,
    inSession,
    badges,
    isCash: false,
  }
}

export function todayHeroCopy(summary: TodayProfitSummary | null | undefined): TodayHeroCopyResult {
  const ds = summary?.display_session
  if (ds) {
    const isToday = ds.mode === 'today'
    const count = ds.count ?? 0
    const total = ds.total ?? 0
    const isPartial = total > 0 && count < total
    const dateMMDD = parseMMDD(ds.date)

    let baseTitle = ''
    if (isToday) {
      baseTitle = (ds.estimate_count ?? 0) > 0 ? '今日预估' : '今日收益'
    } else {
      baseTitle = dateMMDD ? `${dateMMDD} 当日收益` : '当日收益'
    }

    const label = isPartial ? `${baseTitle} · 已更新 ${count}/${total}` : baseTitle

    const infoDetails: string[] = []
    infoDetails.push('按当前持仓金额情景测算，非实际结算收益。')

    if (ds.official_count > 0 || ds.estimate_count > 0) {
      infoDetails.push(`计入合计：官方净值 ${ds.official_count} 只，盘中预估 ${ds.estimate_count} 只（共 ${count}/${total} 只）。`)
    }

    if (!isToday && isPartial) {
      infoDetails.push(`未计入的 ${total - count} 只基金可能因净值披露较晚（例如海外 QDII 基金）或缺少当日净值。`)
    }

    const hint = ds.updated_at ? `更新于 ${formatSimpleDateTime(ds.updated_at)}` : undefined

    return {
      label,
      amount: ds.profit ?? null,
      ratePct: ds.rate_pct ?? null,
      hint,
      mode: ds.mode,
      displayDate: ds.date,
      count,
      total,
      officialCount: ds.official_count,
      estimateCount: ds.estimate_count,
      infoDetails,
    }
  }

  const monitor = summary?.monitoring
  const hasOfficial = (monitor?.official_count ?? 0) > 0
  const partial = monitor != null && monitor.count < monitor.total
  return {
    label: hasOfficial ? '今日更新合计' : '今日盘中预估',
    amount: monitor?.profit ?? null,
    ratePct: null,
    hint: monitor
      ? `${monitor.return_date} · ${partial ? '部分预估 · ' : ''}覆盖 ${monitor.count}/${monitor.total} 只 · 官方 ${monitor.official_count}＋预估 ${monitor.estimate_count}`
      : '等待行情',
    mode: 'today',
    displayDate: monitor?.return_date ?? null,
    count: monitor?.count ?? 0,
    total: monitor?.total ?? 0,
    officialCount: monitor?.official_count ?? 0,
    estimateCount: monitor?.estimate_count ?? 0,
    infoDetails: ['按当前持仓金额情景测算，非实际结算收益。'],
  }
}

export function measurementReasons(item: ProfitMeasurement | null | undefined): string[] {
  return (item?.reason_codes ?? []).map(reasonLabel)
}

export interface EstimateView {
  nav: number | null
  pct: number | null
  state: ValueState
  at: string | null
  source: string | null
  /** 海外最近估值：只展示，不计入今日合计 */
  overseas: boolean
  basisDate: string | null
  basisNav: number | null
  conflict: boolean
}

/**
 * 行内与详情共用的估值视图。海外基金展示最近一次来源估值（可能不是今天），
 * 其余基金只展示当日估值。
 */
export function rowEstimateView(row: HoldingRow): EstimateView {
  const recent = row.overseas_recent
  if (recent) {
    return {
      nav: recent.estimated_nav,
      pct: recent.return_pct,
      state: signedState(recent.return_pct),
      at: recent.estimated_at,
      source: recent.source,
      overseas: true,
      basisDate: recent.previous_nav_date,
      basisNav: recent.previous_nav,
      conflict: recent.basis_status === 'conflict',
    }
  }
  return {
    nav: row.estimated_nav,
    pct: row.estimated_return_pct,
    state: row.estimated_return_state,
    at: row.estimated_at,
    source: row.estimated_source,
    overseas: false,
    basisDate: null,
    basisNav: null,
    conflict: false,
  }
}

// 本文件由 scripts/check-today-profit.mjs 单独转译执行，保持无运行时依赖。
function signedState(value: number | null | undefined): ValueState {
  if (value == null || value === 0) return 'muted'
  return value > 0 ? 'rise' : 'fall'
}

export function navTrackingReason(reason: string | null | undefined): string {
  return REASON_LABELS[reason ?? ''] ?? '净值更新待核验'
}

export function accuracyReason(reason: string | null): string {
  const labels: Record<string, string> = {
    official_baseline_rolled: '官方披露后前值滚动，原报价保留',
    quote_revision_ambiguous: '同一时点存在报价冲突',
    source_mode_unverified: '来源模式未确认',
    source_date_unverified: '收益归属日未确认',
    legacy_evidence_missing: '历史原始证据缺失',
    official_missing: '等待官方净值',
    baseline_missing: '缺少官方前值',
    baseline_mismatch: '涨跌基准不一致',
    not_session_close: '非收盘时点',
    calendar_uncovered: '交易日历未覆盖',
    quote_time_invalid: '来源报价时间异常',
  }
  return reason === null ? '已按同基准核对' : labels[reason] ?? '证据待核验'
}

export type ValuationSummaryMode = 'nav_updates' | 'intraday_estimate' | 'latest_official' | 'empty'

export interface ValuationSummarySecondary {
  kind: 'pending_estimate' | 'disclosure_progress'
  label: string
  amount?: number | null
  ratePct?: number | null
  progressText?: string
  hint: string
}

export interface ValuationSummaryView {
  mode: ValuationSummaryMode
  title: string
  badge?: string
  badgeTone?: 'neutral' | 'info' | 'warning'
  amount: number | null
  ratePct: number | null
  valueToneLevel: 'strong' | 'muted'
  isZero: boolean
  hint: string
  infoDetails: string[]
  secondary: ValuationSummarySecondary | null
  totalAmount: number | null
  holdingProfit: number | null
}

export type RowValuationBucket =
  | 'updated_verified'
  | 'updated_pending'
  | 'estimate'
  | 'awaiting'
  | 'basis_pending_history'
  | 'latest'
  | 'cash'

export interface RowValuationView {
  bucket: RowValuationBucket
  amount: number | null
  amountToneLevel: 'strong' | 'muted'
  isEstimatedAmount: boolean
  returnPct: number | null
  preserveSmallChanges?: boolean
  returnPctToneLevel: 'strong' | 'muted'
  statusLabel: string
  statusTone: 'info' | 'warning' | 'error' | 'neutral' | 'muted'
  statusSubLabel: string | null
  mobileStatusLabel: string
  priorNote: string | null
  isCrossDay: boolean
  isPendingVerify: boolean
  isAwaitingToday: boolean
  hasAnomaly: boolean
  isCash: boolean
}

function formatSimpleMoney(value: number): string {
  const abs = Math.abs(value).toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })
  if (value > 0) return `+${abs}`
  if (value < 0) return `-${abs}`
  return abs
}

function formatSimplePct(value: number): string {
  const sign = value > 0 ? '+' : ''
  return `${sign}${value.toFixed(2)}%`
}

export function buildValuationSummaryView(
  summary: HoldingsSummary | null | undefined,
  options: { marketSessionStatus?: MarketSessionStatus | null } = {},
): ValuationSummaryView {
  const today = summary?.today
  const todayDate = today?.return_date ?? summary?.return_date ?? null
  const updates = today?.nav_updates
  const ds = today?.display_session
  const est = today?.monitoring?.estimate
  const totalFunds = summary?.fund_holding_count ?? ds?.total ?? today?.fund_count ?? 0
  const totalAmount = summary?.total_amount ?? null
  const holdingProfit = summary?.total_holding_profit ?? null

  const received = updates?.received_count ?? 0
  const verified = updates?.count ?? 0
  const pending = updates?.pending_count ?? 0
  const expected = updates?.expected_count ?? totalFunds
  const awaiting = updates?.awaiting_count ?? Math.max(expected - received, 0)
  const byDate = updates?.by_nav_date ?? []
  const retro = today?.retroactive_verifications ?? []
  const estimateTag = options.marketSessionStatus === 'closed' ? '收盘估算' : '盘中估算'

  const retroNote = retro.length > 0
    ? `今日另补核对 ${retro.length} 笔历史净值（${Array.from(new Set(retro.map((item) => parseMMDD(item.nav_date)).filter(Boolean))).join('、')}），已计入总资产与持有收益，不计入今日新披露收益。`
    : null

  // 1. 今日已有新官方净值：官方结果接管主位
  if (received > 0) {
    const amount = updates?.profit ?? null
    const isZero = amount === 0
    const crossBuckets = todayDate ? byDate.filter((item) => item.nav_date < todayDate) : []
    const crossVerified = crossBuckets.reduce((sum, item) => sum + item.verified_count, 0)
    const crossReceived = crossBuckets.reduce((sum, item) => sum + item.received_count, 0)
    const crossDates = crossBuckets.map((item) => parseMMDD(item.nav_date)).filter(Boolean)
    const crossDateText = crossDates.length === 1 ? `${crossDates[0]} 净值` : '前日净值'

    const infoDetails: string[] = [
      '按北京时间今日首次收到的新官方净值汇总，仅计入持仓基准已确认的核对收益。',
    ]
    for (const item of byDate) {
      const mmdd = parseMMDD(item.nav_date) || item.nav_date
      const segs: string[] = []
      if (item.verified_count > 0) {
        const profitStr = item.profit != null ? `（${formatSimpleMoney(item.profit)}）` : ''
        segs.push(`已核对 ${item.verified_count} 只${profitStr}`)
      }
      if (item.pending_count > 0) {
        segs.push(`${item.pending_count} 只待核对未计入`)
      }
      infoDetails.push(`${mmdd} 净值：${segs.join('，') || `已收到 ${item.received_count} 只`}。`)
    }
    if (retroNote) infoDetails.push(retroNote)

    let badge: string | undefined
    let badgeTone: ValuationSummaryView['badgeTone']
    let hint = ''

    if (amount == null) {
      badge = '待核对'
      badgeTone = 'warning'
      const coverage = expected > 0 ? `${received}/${expected}` : `${received}`
      const crossSuffix = crossReceived > 0 ? `（含 ${crossReceived} 只 ${crossDateText}）` : ''
      hint = `已出净值 ${coverage} 只${crossSuffix} · ${pending} 只待核对，暂无可核对金额`
    } else {
      const allVerified = expected > 0 && verified >= expected && pending === 0 && awaiting === 0
      if (!allVerified) {
        badge = '部分'
        badgeTone = 'neutral'
      }
      const parts: string[] = []
      const baseCoverage = allVerified
        ? `今日 ${expected} 只已全部核对`
        : (expected > 0 ? `已核对 ${verified}/${expected} 只` : `已核对 ${verified} 只`)
      const crossSuffix = crossVerified > 0 ? `（含 ${crossVerified} 只 ${crossDateText}）` : ''
      parts.push(`${baseCoverage}${crossSuffix}`)
      if (isZero) parts.push('持平')
      if (pending > 0) parts.push(`${pending} 只待核对`)
      if (awaiting > 0) parts.push(`${awaiting} 只待披露`)
      hint = parts.join(' · ')
    }

    const secondary: ValuationSummarySecondary | null = est && est.count > 0 && est.profit != null
      ? {
          kind: 'pending_estimate',
          label: '未披露预估',
          amount: est.profit,
          ratePct: est.rate_pct,
          hint: `剩余 ${est.count} 只${estimateTag}`,
        }
      : null

    return {
      mode: 'nav_updates',
      title: '今日已核对收益',
      badge,
      badgeTone,
      amount,
      ratePct: null,
      valueToneLevel: 'strong',
      isZero,
      hint,
      infoDetails,
      secondary,
      totalAmount,
      holdingProfit,
    }
  }

  // 2. 盘中或刚收盘尚无新官方净值，有盘中预估：预估占主位
  if (ds?.mode === 'today' && est && est.count > 0 && est.profit != null) {
    const isZero = est.profit === 0
    const missingCount = Math.max(totalFunds - est.count, 0)
    const parts = [`覆盖 ${est.count}/${totalFunds} 只`]
    if (isZero) parts.push('持平')
    if (missingCount > 0) parts.push(`${missingCount} 只无盘中估值`)

    const infoDetails = [
      '按当前持仓金额和盘中估值测算，非官方实际结算收益。',
      missingCount > 0
        ? `未计入的 ${missingCount} 只主要为海外 QDII 或缺少盘中估值源的基金。`
        : '全部持仓基金均有今日盘中估值。',
    ]
    if (retroNote) infoDetails.push(retroNote)

    const secondary: ValuationSummarySecondary | null = expected > 0
      ? {
          kind: 'disclosure_progress',
          label: '今日新净值',
          progressText: `0/${expected} 只`,
          hint: '今晚 19:00 后陆续披露',
        }
      : null

    return {
      mode: 'intraday_estimate',
      title: '今日预估',
      badge: estimateTag,
      badgeTone: 'info',
      amount: est.profit,
      ratePct: est.rate_pct,
      valueToneLevel: 'muted',
      isZero,
      hint: parts.join(' · '),
      infoDetails,
      secondary,
      totalAmount,
      holdingProfit,
    }
  }

  // 3. 休市 / 周末 / 盘前：展示最近交易日官方结果
  if (ds?.mode === 'latest_official') {
    const mmdd = parseMMDD(ds.date)
    const amount = ds.profit ?? null
    const isZero = amount === 0
    const isPartial = ds.total > 0 && ds.count < ds.total
    const parts: string[] = []
    if (amount == null) {
      parts.push('暂无官方净值记录')
    } else {
      parts.push(`已覆盖 ${ds.count}/${ds.total} 只`)
      if (isZero) parts.push('持平')
      parts.push(expected > 0 ? `今晚预计披露 ${expected} 只` : '今日无新披露计划')
    }
    const infoDetails = [
      '休市或盘前时段展示最近交易日官方净值收益。',
      ...(isPartial ? [`未计入的 ${ds.total - ds.count} 只净值日早于 ${mmdd || '该日'}（例如海外 QDII）。`] : []),
      ...(retroNote ? [retroNote] : []),
    ]
    return {
      mode: 'latest_official',
      title: mmdd ? `${mmdd} 官方收益` : '最近官方收益',
      badge: amount != null && isPartial ? '部分' : undefined,
      badgeTone: amount != null && isPartial ? 'neutral' : undefined,
      amount,
      ratePct: ds.rate_pct ?? null,
      valueToneLevel: 'strong',
      isZero,
      hint: parts.join(' · '),
      infoDetails,
      secondary: null,
      totalAmount,
      holdingProfit,
    }
  }

  // 4. 交易日但无预估且无新净值
  return {
    mode: 'empty',
    title: '今日变动',
    amount: null,
    ratePct: null,
    valueToneLevel: 'muted',
    isZero: false,
    hint: expected > 0 ? `暂无盘中预估 · 今日新净值 0/${expected} 只待披露` : '暂无盘中预估与新净值',
    infoDetails: [
      '当前尚无可用盘中估值，也未收到今日新官方净值。',
      ...(retroNote ? [retroNote] : []),
    ],
    secondary: null,
    totalAmount,
    holdingProfit,
  }
}

export function rowValuationView(
  row: HoldingRow,
  displaySession?: DisplaySession | null,
  todayDate?: string | null,
  options: { marketSessionStatus?: MarketSessionStatus | null } = {},
): RowValuationView {
  if (row.is_cash_asset) {
    return {
      bucket: 'cash',
      amount: null,
      amountToneLevel: 'muted',
      isEstimatedAmount: false,
      returnPct: null,
      returnPctToneLevel: 'muted',
      statusLabel: '现金',
      statusTone: 'neutral',
      statusSubLabel: null,
      mobileStatusLabel: '现金',
      priorNote: null,
      isCrossDay: false,
      isPendingVerify: false,
      isAwaitingToday: false,
      hasAnomaly: false,
      isCash: true,
    }
  }

  const refToday = todayDate ?? (displaySession?.mode === 'today' ? displaySession.date : null)
  const navUpdate = row.today_nav_update
  const receivedToday = Boolean(navUpdate?.received_today || row.updated_nav_date_today)
  const historyBasisPending = row.nav_tracking?.status === 'blocked'

  // 1. 今日收到新官方净值
  if (receivedToday) {
    const navDate = navUpdate?.nav_date ?? row.updated_nav_date_today ?? row.nav_date
    const mmdd = parseMMDD(navDate)
    const isCrossDay = Boolean(navDate && refToday && navDate < refToday)
    const isVerified = navUpdate
      ? navUpdate.verification_status === 'verified'
      : Boolean(row.nav_tracking?.status === 'ready' && row.nav_tracking.latest?.nav_date === navDate)
    const returnPct = navUpdate?.return_pct ?? row.daily_return_pct ?? row.session_profit?.return_pct ?? null

    if (isVerified) {
      const amount = navUpdate ? navUpdate.verified_profit : (row.session_profit?.amount ?? null)
      const multiCount = navUpdate && navUpdate.update_count > 1 ? `今日收到 ${navUpdate.update_count} 日` : '今日收到'
      return {
        bucket: 'updated_verified',
        amount,
        amountToneLevel: 'strong',
        isEstimatedAmount: false,
        returnPct,
        returnPctToneLevel: 'strong',
        statusLabel: isCrossDay && mmdd ? `已核对 · ${mmdd}净值` : '已核对',
        statusTone: 'info',
        statusSubLabel: isCrossDay ? multiCount : (mmdd ? `${mmdd} 净值` : null),
        mobileStatusLabel: isCrossDay && mmdd ? `已核对 ${mmdd}` : '已核对',
        priorNote: null,
        isCrossDay,
        isPendingVerify: false,
        isAwaitingToday: false,
        hasAnomaly: false,
        isCash: false,
      }
    }

    const estOfficial = navUpdate ? navUpdate.estimated_official_profit : (row.session_profit?.amount ?? null)
    return {
      bucket: 'updated_pending',
      amount: estOfficial,
      amountToneLevel: 'muted',
      isEstimatedAmount: estOfficial != null,
      returnPct,
      returnPctToneLevel: 'strong',
      statusLabel: isCrossDay && mmdd ? `待核对 · ${mmdd}净值` : '待核对',
      statusTone: 'warning',
      statusSubLabel: estOfficial != null
        ? (isCrossDay ? '官方测算 · 今日收到' : '官方测算 · 基准待确认')
        : '缺少持仓基准',
      mobileStatusLabel: isCrossDay && mmdd ? `待核对 ${mmdd}` : '待核对',
      priorNote: null,
      isCrossDay,
      isPendingVerify: true,
      isAwaitingToday: false,
      hasAnomaly: false,
      isCash: false,
    }
  }

  const navMMDD = parseMMDD(row.nav_date)
  const priorNote = navMMDD
    ? `上期 ${navMMDD}${row.daily_return_pct != null ? ` ${formatSimplePct(row.daily_return_pct)}` : ''}`
    : null

  // 2. 休市 / 盘前展示最近官方交易日
  if (displaySession?.mode === 'latest_official') {
    const sp = row.session_profit
    if (sp?.in_session && sp.amount != null) {
      const spMMDD = parseMMDD(sp.return_date)
      const isVerified = !historyBasisPending
        && row.nav_tracking?.status === 'ready'
        && row.nav_tracking.latest?.nav_date === sp.return_date
      return {
        bucket: historyBasisPending ? 'basis_pending_history' : 'latest',
        amount: sp.amount,
        amountToneLevel: isVerified ? 'strong' : 'muted',
        isEstimatedAmount: !isVerified,
        returnPct: sp.return_pct,
        returnPctToneLevel: 'strong',
        statusLabel: historyBasisPending ? '待核对' : (isVerified ? '已核对' : '官方测算'),
        statusTone: historyBasisPending ? 'warning' : (isVerified ? 'info' : 'neutral'),
        statusSubLabel: spMMDD ? `${spMMDD} 净值` : null,
        mobileStatusLabel: historyBasisPending ? '待核对' : (isVerified ? '已核对' : '官方测算'),
        priorNote: null,
        isCrossDay: false,
        isPendingVerify: historyBasisPending,
        isAwaitingToday: false,
        hasAnomaly: false,
        isCash: false,
      }
    }
    return {
      bucket: historyBasisPending ? 'basis_pending_history' : 'latest',
      amount: null,
      amountToneLevel: 'muted',
      isEstimatedAmount: false,
      returnPct: null,
      returnPctToneLevel: 'muted',
      statusLabel: historyBasisPending
        ? (navMMDD ? `历史待核对 · ${navMMDD}` : '历史待核对')
        : (navMMDD ? `停留在 ${navMMDD}` : '暂无净值'),
      statusTone: historyBasisPending ? 'warning' : 'muted',
      statusSubLabel: historyBasisPending ? '需确认持仓基准' : priorNote,
      mobileStatusLabel: historyBasisPending ? '基准待核对' : (navMMDD ? `停留在 ${navMMDD}` : '暂无净值'),
      priorNote,
      isCrossDay: false,
      isPendingVerify: historyBasisPending,
      isAwaitingToday: false,
      hasAnomaly: false,
      isCash: false,
    }
  }

  const isOverdue = row.nav_update_status === 'overdue'
  const isSourceFailed = row.nav_update_status === 'source_failed'
  const isAwaitingToday = isOverdue
    || (row.nav_update_status === 'pending' && Boolean(refToday) && row.next_disclosure_date === refToday)
  const targetMMDD = parseMMDD(row.target_nav_date)
  const nextMMDD = parseMMDD(row.next_disclosure_date)

  // 3. 交易日未收到新净值，有今日有效盘中预估
  if (row.monitoring_profit?.kind === 'estimate' && row.monitoring_profit.amount != null) {
    const isStale = row.estimated_status === 'stale'
    const isCdbCurve = row.monitoring_profit.source === CDB_CURVE_ESTIMATE_SOURCE
    const estPrefix = isCdbCurve
      ? CDB_CURVE_ESTIMATE_LABEL
      : (options.marketSessionStatus === 'closed' ? '收盘预估' : '盘中预估')
    const mobileLabel = isCdbCurve ? CDB_CURVE_ESTIMATE_LABEL : '预估'
    const statusLabel = isStale
      ? '估值延迟'
      : (isAwaitingToday ? `${estPrefix} · 待更新` : estPrefix)
    const statusSub = historyBasisPending
      ? '另需确认持仓基准'
      : (isAwaitingToday && targetMMDD ? `今晚披 ${targetMMDD}` : null)
    return {
      bucket: 'estimate',
      amount: row.monitoring_profit.amount,
      amountToneLevel: 'muted',
      isEstimatedAmount: false,
      returnPct: row.monitoring_profit.return_pct,
      preserveSmallChanges: isCdbCurve,
      returnPctToneLevel: 'muted',
      statusLabel,
      statusTone: isStale ? 'warning' : 'neutral',
      statusSubLabel: statusSub,
      mobileStatusLabel: isStale ? '预估 · 延迟' : (isAwaitingToday ? `${mobileLabel} · 待更新` : mobileLabel),
      priorNote: null,
      isCrossDay: false,
      isPendingVerify: historyBasisPending,
      isAwaitingToday,
      hasAnomaly: isStale || isSourceFailed || isOverdue,
      isCash: false,
    }
  }

  // 4. 交易日无今日进展（QDII / 无估值源）：主位严格为 null（渲染为 —），绝不拿旧日冒充今天
  if (isOverdue) {
    return {
      bucket: 'awaiting',
      amount: null,
      amountToneLevel: 'muted',
      isEstimatedAmount: false,
      returnPct: null,
      returnPctToneLevel: 'muted',
      statusLabel: targetMMDD ? `已滞后 · 缺${targetMMDD}` : '已滞后',
      statusTone: 'error',
      statusSubLabel: priorNote,
      mobileStatusLabel: targetMMDD ? `已滞后 ${targetMMDD}` : '已滞后',
      priorNote,
      isCrossDay: false,
      isPendingVerify: historyBasisPending,
      isAwaitingToday: true,
      hasAnomaly: true,
      isCash: false,
    }
  }

  if (isSourceFailed) {
    return {
      bucket: 'awaiting',
      amount: null,
      amountToneLevel: 'muted',
      isEstimatedAmount: false,
      returnPct: null,
      returnPctToneLevel: 'muted',
      statusLabel: '源刷新失败',
      statusTone: 'error',
      statusSubLabel: priorNote,
      mobileStatusLabel: '源失败',
      priorNote,
      isCrossDay: false,
      isPendingVerify: historyBasisPending,
      isAwaitingToday: true,
      hasAnomaly: true,
      isCash: false,
    }
  }

  if (isAwaitingToday) {
    return {
      bucket: 'awaiting',
      amount: null,
      amountToneLevel: 'muted',
      isEstimatedAmount: false,
      returnPct: null,
      returnPctToneLevel: 'muted',
      statusLabel: targetMMDD ? `待更新 · 今晚披${targetMMDD}` : '待更新',
      statusTone: 'warning',
      statusSubLabel: historyBasisPending ? '另需确认持仓基准' : priorNote,
      mobileStatusLabel: targetMMDD ? `待更新(披${targetMMDD})` : '待更新',
      priorNote,
      isCrossDay: false,
      isPendingVerify: historyBasisPending,
      isAwaitingToday: true,
      hasAnomaly: false,
      isCash: false,
    }
  }

  if (historyBasisPending) {
    return {
      bucket: 'basis_pending_history',
      amount: null,
      amountToneLevel: 'muted',
      isEstimatedAmount: false,
      returnPct: null,
      returnPctToneLevel: 'muted',
      statusLabel: navMMDD ? `历史待核对 · ${navMMDD}` : '历史待核对',
      statusTone: 'warning',
      statusSubLabel: '需确认持仓基准',
      mobileStatusLabel: '基准待核对',
      priorNote,
      isCrossDay: false,
      isPendingVerify: true,
      isAwaitingToday: false,
      hasAnomaly: false,
      isCash: false,
    }
  }

  return {
    bucket: 'latest',
    amount: null,
    amountToneLevel: 'muted',
    isEstimatedAmount: false,
    returnPct: null,
    returnPctToneLevel: 'muted',
    statusLabel: navMMDD ? `已最新 · ${navMMDD}净值` : '暂无净值',
    statusTone: 'muted',
    statusSubLabel: nextMMDD
      ? `下次 ${nextMMDD} 晚间`
      : (row.nav_update_status === 'unknown_rule' ? (priorNote ?? '披露规则待核验') : priorNote),
    mobileStatusLabel: navMMDD ? `已最新 ${navMMDD}` : '暂无净值',
    priorNote,
    isCrossDay: false,
    isPendingVerify: false,
    isAwaitingToday: false,
    hasAnomaly: false,
    isCash: false,
  }
}
