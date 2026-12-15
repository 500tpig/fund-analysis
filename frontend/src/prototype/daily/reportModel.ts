import type {
  AnalysisChangeReason,
  ContributionKind,
  CoolingStatus,
  DailyReport,
  DailyReportAllocationDirection,
  DailyReportContributionBatch,
  DailyReportHolding,
  DailyReportQuote,
  MarketEventKind,
  QuoteChangeUnit,
  QuoteMarket,
} from './types'

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/
const TIME_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/
const CODE_RE = /^\d{6}$/

const VALID_CONTRIBUTION_KINDS = new Set<ContributionKind>(['today', 'latest_official'])
const VALID_COOLING_STATUS = new Set<CoolingStatus>(['active', 'inactive', 'unknown'])
const VALID_MARKETS = new Set<QuoteMarket>(['US', 'CN', 'HK', 'FX'])
const VALID_UNITS = new Set<QuoteChangeUnit>(['%', 'bp'])
const VALID_EVENT_KINDS = new Set<MarketEventKind>(['effective', 'published', 'scheduled'])
const VALID_REASONS = new Set<AnalysisChangeReason>(['divergence', 'movement', 'announcement', 'thesis'])

export interface ValidationResult {
  ok: boolean
  data?: DailyReport
  errors: string[]
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0
}

function validateCodes(value: unknown, pathLabel: string, errors: string[]): void {
  if (!Array.isArray(value) || value.length === 0) {
    errors.push(`${pathLabel} 必须是非空基金代码数组`)
    return
  }
  const seen = new Set<string>()
  for (const item of value) {
    if (typeof item !== 'string' || !CODE_RE.test(item)) {
      errors.push(`${pathLabel} 包含非法基金代码：${String(item)}`)
      continue
    }
    if (seen.has(item)) {
      errors.push(`${pathLabel} 包含重复基金代码：${item}`)
    }
    seen.add(item)
  }
}

/** 对照 report.schema.json 的运行时契约校验，避免缺失字段被静默伪造。 */
export function validateDailyReport(raw: unknown): ValidationResult {
  const errors: string[] = []
  if (!isRecord(raw)) {
    return { ok: false, errors: ['根节点必须是 JSON 对象'] }
  }

  if (raw.version !== 'daily-report.v1') {
    errors.push(`version 必须为 "daily-report.v1"，当前为 ${String(raw.version)}`)
  }
  if (typeof raw.reportDate !== 'string' || !DATE_RE.test(raw.reportDate)) {
    errors.push('reportDate 必须为 YYYY-MM-DD 格式')
  }
  if (typeof raw.snapshotAt !== 'string' || !TIME_RE.test(raw.snapshotAt)) {
    errors.push('snapshotAt 必须为带时区偏移的 ISO 时间字符串')
  }

  // account
  if (!isRecord(raw.account)) {
    errors.push('缺少 account 对象')
  } else {
    const acc = raw.account
    if (!isFiniteNumber(acc.bookTotal) || acc.bookTotal < 0) errors.push('account.bookTotal 必须是非负数字')
    if (!isNonEmptyString(acc.basis)) errors.push('account.basis 必须是非空字符串')

    if (!Array.isArray(acc.holdings)) {
      errors.push('account.holdings 必须是数组')
    } else {
      acc.holdings.forEach((item, idx) => {
        if (!isRecord(item)) {
          errors.push(`account.holdings[${idx}] 必须是对象`)
          return
        }
        if (typeof item.code !== 'string' || !CODE_RE.test(item.code)) errors.push(`holdings[${idx}].code 格式非法`)
        if (typeof item.name !== 'string') errors.push(`holdings[${idx}].name 必须是字符串`)
        if (typeof item.direction !== 'string') errors.push(`holdings[${idx}].direction 必须是字符串`)
        if (!isFiniteNumber(item.amount) || item.amount < 0) errors.push(`holdings[${idx}].amount 必须是非负数字`)
        if (item.basisDate !== null && (typeof item.basisDate !== 'string' || !DATE_RE.test(item.basisDate))) {
          errors.push(`holdings[${idx}].basisDate 必须为 YYYY-MM-DD 或 null`)
        }
      })
    }

    if (!Array.isArray(acc.contributions)) {
      errors.push('account.contributions 必须是数组')
    } else {
      if (acc.contributions.length > 1) errors.push('account.contributions 只能有一个展示结果')
      acc.contributions.forEach((batch, idx) => {
        if (!isRecord(batch)) {
          errors.push(`account.contributions[${idx}] 必须是对象`)
          return
        }
        if (!VALID_CONTRIBUTION_KINDS.has(batch.kind as ContributionKind)) {
          errors.push(`contributions[${idx}].kind 非法：${String(batch.kind)}`)
        }
        if (typeof batch.date !== 'string' || !DATE_RE.test(batch.date)) {
          errors.push(`contributions[${idx}].date 必须为 YYYY-MM-DD`)
        }
        if (!isFiniteNumber(batch.coveredBookAmount) || batch.coveredBookAmount < 0) {
          errors.push(`contributions[${idx}].coveredBookAmount 必须是非负数字`)
        }
        if (!isFiniteNumber(batch.coveragePct) || batch.coveragePct < 0 || batch.coveragePct > 100) {
          errors.push(`contributions[${idx}].coveragePct 必须在 0-100 之间`)
        }
        if (batch.ratePct !== null && !isFiniteNumber(batch.ratePct)) errors.push(`contributions[${idx}].ratePct 非法`)
        if (!isFiniteNumber(batch.subtotal)) errors.push(`contributions[${idx}].subtotal 必须是数字`)
        if (!isNonEmptyString(batch.scope)) errors.push(`contributions[${idx}].scope 必须是非空字符串`)
        if (!Array.isArray(batch.items) || batch.items.length === 0) {
          errors.push(`contributions[${idx}].items 必须是非空数组`)
        } else {
          batch.items.forEach((it, itemIdx) => {
            if (!isRecord(it)) {
              errors.push(`contributions[${idx}].items[${itemIdx}] 必须是对象`)
              return
            }
            if (typeof it.code !== 'string' || !CODE_RE.test(it.code)) {
              errors.push(`contributions[${idx}].items[${itemIdx}].code 格式非法`)
            }
            if (!isFiniteNumber(it.amount)) errors.push(`contributions[${idx}].items[${itemIdx}].amount 必须是数字`)
            if (it.returnPct !== null && !isFiniteNumber(it.returnPct)) {
              errors.push(`contributions[${idx}].items[${itemIdx}].returnPct 必须是数字或 null`)
            }
            if (!['verified', 'measured', 'estimate'].includes(String(it.status))
              || (batch.kind === 'latest_official' && it.status !== 'verified')) {
              errors.push(`contributions[${idx}].items[${itemIdx}].status 非法`)
            }
            if (!(it.status === 'verified' && it.returnDate === null)
              && (typeof it.returnDate !== 'string' || !DATE_RE.test(it.returnDate))) {
              errors.push(`contributions[${idx}].items[${itemIdx}].returnDate 非法`)
            }
            if (it.status === 'estimate') {
              if (typeof it.observedAt !== 'string' || !TIME_RE.test(it.observedAt)) {
                errors.push(`估算 contributions[${idx}].items[${itemIdx}] 缺少有效 observedAt`)
              }
              if (!isNonEmptyString(it.source)) {
                errors.push(`估算 contributions[${idx}].items[${itemIdx}] 缺少 source`)
              }
            }
          })
        }
      })
    }

    if (!Array.isArray(acc.allocation)) {
      errors.push('account.allocation 必须是数组')
    } else {
      acc.allocation.forEach((dir, idx) => {
        if (!isRecord(dir)) {
          errors.push(`account.allocation[${idx}] 必须是对象`)
          return
        }
        if (!isNonEmptyString(dir.key) || !isNonEmptyString(dir.label)) {
          errors.push(`allocation[${idx}] 缺少 key 或 label`)
        }
        if (!isFiniteNumber(dir.amount) || dir.amount < 0) errors.push(`allocation[${idx}].amount 非法`)
        if (!isFiniteNumber(dir.weightPct) || dir.weightPct < 0 || dir.weightPct > 100) {
          errors.push(`allocation[${idx}].weightPct 非法`)
        }
        if (
          !Array.isArray(dir.targetPct)
          || dir.targetPct.length !== 2
          || !isFiniteNumber(dir.targetPct[0])
          || !isFiniteNumber(dir.targetPct[1])
        ) {
          errors.push(`allocation[${idx}].targetPct 必须是长度为 2 的数字数组`)
        }
        if (dir.limitPct !== null && (!isFiniteNumber(dir.limitPct) || dir.limitPct < 0 || dir.limitPct > 100)) {
          errors.push(`allocation[${idx}].limitPct 必须是 0-100 的数字或 null`)
        }
      })
    }

    if (!isRecord(acc.limits)) {
      errors.push('缺少 account.limits')
    } else {
      if (!isFiniteNumber(acc.limits.singlePct)) errors.push('account.limits.singlePct 非法')
      if (!isFiniteNumber(acc.limits.qdiiPct)) errors.push('account.limits.qdiiPct 非法')
    }

    if (!isRecord(acc.rules)) {
      errors.push('缺少 account.rules')
    } else {
      if (!isNonEmptyString(acc.rules.version)) errors.push('account.rules.version 缺失')
      if (typeof acc.rules.calculatedAt !== 'string' || !TIME_RE.test(acc.rules.calculatedAt)) {
        errors.push('account.rules.calculatedAt 格式非法')
      }
      if (typeof acc.rules.validUntil !== 'string' || !TIME_RE.test(acc.rules.validUntil)) {
        errors.push('account.rules.validUntil 格式非法')
      }
      if (typeof acc.rules.coverageReady !== 'boolean') errors.push('account.rules.coverageReady 必须是布尔值')
      if (!VALID_COOLING_STATUS.has(acc.rules.coolingStatus as CoolingStatus)) {
        errors.push(`account.rules.coolingStatus 非法：${String(acc.rules.coolingStatus)}`)
      }
      if (acc.rules.coverageReady === false && acc.rules.coolingStatus !== 'unknown') {
        errors.push('契约违反：coverageReady 为 false 时 coolingStatus 必须为 unknown')
      }
    }

    if (!Array.isArray(acc.tasks)) {
      errors.push('account.tasks 必须是数组')
    } else {
      acc.tasks.forEach((task, idx) => {
        if (!isRecord(task) || !isNonEmptyString(task.id) || !isNonEmptyString(task.text)) {
          errors.push(`account.tasks[${idx}] 缺少有效 id 或 text`)
        }
      })
    }
  }

  // market
  if (!isRecord(raw.market)) {
    errors.push('缺少 market 对象')
  } else {
    const mkt = raw.market
    if (!isNonEmptyString(mkt.eventBasis)) errors.push('market.eventBasis 必须是非空字符串')
    if (!Array.isArray(mkt.quotes)) {
      errors.push('market.quotes 必须是数组')
    } else {
      mkt.quotes.forEach((q, idx) => {
        if (!isRecord(q)) {
          errors.push(`market.quotes[${idx}] 必须是对象`)
          return
        }
        if (!isNonEmptyString(q.symbol) || !isNonEmptyString(q.name)) errors.push(`quotes[${idx}] 缺少 symbol/name`)
        if (!VALID_MARKETS.has(q.market as QuoteMarket)) errors.push(`quotes[${idx}].market 非法`)
        if (typeof q.tradeDate !== 'string' || !DATE_RE.test(q.tradeDate)) errors.push(`quotes[${idx}].tradeDate 非法`)
        if (q.quotedAt !== null && (typeof q.quotedAt !== 'string' || !TIME_RE.test(q.quotedAt))) {
          errors.push(`quotes[${idx}].quotedAt 非法`)
        }
        if (!isFiniteNumber(q.value) || !isFiniteNumber(q.change)) errors.push(`quotes[${idx}].value/change 必须是数字`)
        if (!VALID_UNITS.has(q.changeUnit as QuoteChangeUnit)) errors.push(`quotes[${idx}].changeUnit 非法`)
        validateCodes(q.codes, `market.quotes[${idx}].codes`, errors)
      })
    }
    if (!Array.isArray(mkt.events)) {
      errors.push('market.events 必须是数组')
    } else if (mkt.events.length > 3) {
      errors.push(`market.events 最多允许 3 条，实际收到 ${mkt.events.length} 条`)
    } else {
      mkt.events.forEach((ev, idx) => {
        if (!isRecord(ev)) {
          errors.push(`market.events[${idx}] 必须是对象`)
          return
        }
        if (typeof ev.date !== 'string' || !DATE_RE.test(ev.date)) errors.push(`events[${idx}].date 非法`)
        if (!VALID_EVENT_KINDS.has(ev.kind as MarketEventKind)) errors.push(`events[${idx}].kind 非法`)
        if (!isNonEmptyString(ev.title)) errors.push(`events[${idx}].title 不能为空`)
        if (!isNonEmptyString(ev.source)) errors.push(`events[${idx}].source 不能为空`)
        validateCodes(ev.codes, `market.events[${idx}].codes`, errors)
      })
    }
  }

  // analysis
  if (!isRecord(raw.analysis)) {
    errors.push('缺少 analysis 对象')
  } else {
    const ana = raw.analysis
    if (!isNonEmptyString(ana.verdict)) errors.push('analysis.verdict 必须是非空字符串')
    if (!Array.isArray(ana.changes)) {
      errors.push('analysis.changes 必须是数组')
    } else {
      ana.changes.forEach((ch, idx) => {
        if (!isRecord(ch)) {
          errors.push(`analysis.changes[${idx}] 必须是对象`)
          return
        }
        validateCodes(ch.codes, `analysis.changes[${idx}].codes`, errors)
        if (!VALID_REASONS.has(ch.reason as AnalysisChangeReason)) {
          errors.push(`analysis.changes[${idx}].reason 非法`)
        }
        if (!isNonEmptyString(ch.text)) errors.push(`analysis.changes[${idx}].text 不能为空`)
      })
    }
  }

  if (errors.length > 0) {
    return { ok: false, errors }
  }

  return reconcileReport(raw as unknown as DailyReport)
}

function sumAmounts(items: { amount: number }[]): number {
  return Math.round(items.reduce((sum, item) => sum + item.amount, 0) * 100) / 100
}

function reconcileReport(report: DailyReport): ValidationResult {
  const errors: string[] = []
  const { account, market, analysis } = report
  const holdings = buildHoldingsMap(account.holdings)
  const directions = buildDirectionLabelMap(account.allocation)
  if (holdings.size !== account.holdings.length) errors.push('account.holdings 包含重复基金代码')
  if (directions.size !== account.allocation.length) errors.push('account.allocation 包含重复方向')
  for (const holding of account.holdings) {
    if (!directions.has(holding.direction)) errors.push(`持仓 ${holding.code} 缺少对应方向 ${holding.direction}`)
  }

  function checkCodes(codes: string[], path: string) {
    for (const code of codes) {
      if (!holdings.has(code)) errors.push(`${path} 引用了未持有的基金 ${code}`)
    }
  }
  market.quotes.forEach((q, i) => checkCodes(q.codes, `market.quotes[${i}].codes`))
  market.events.forEach((ev, i) => checkCodes(ev.codes, `market.events[${i}].codes`))
  analysis.changes.forEach((ch, i) => checkCodes(ch.codes, `analysis.changes[${i}].codes`))

  const bookTotal = sumAmounts(account.holdings)
  function check(path: string, actual: number, expected: number) {
    if (Math.round(actual * 100) !== Math.round(expected * 100)) {
      errors.push(`${path} 与明细不符，应为 ${expected.toFixed(2)}`)
    }
  }
  function percentage(amount: number) {
    return bookTotal > 0 ? Math.round(amount / bookTotal * 10000) / 100 : 0
  }
  check('account.bookTotal', account.bookTotal, bookTotal)
  const contributions = account.contributions.map((batch, i) => {
    const path = `account.contributions[${i}]`
    const codes = batch.items.map((item) => item.code)
    checkCodes(codes, `${path}.items`)
    const covered = new Set(codes)
    if (covered.size !== codes.length) errors.push(`${path}.items 包含重复基金代码`)
    const subtotal = sumAmounts(batch.items)
    const coveredBookAmount = sumAmounts(account.holdings.filter((h) => covered.has(h.code)))
    const coveragePct = percentage(coveredBookAmount)
    check(`${path}.subtotal`, batch.subtotal, subtotal)
    check(`${path}.coveredBookAmount`, batch.coveredBookAmount, coveredBookAmount)
    check(`${path}.coveragePct`, batch.coveragePct, coveragePct)
    return { ...batch, subtotal, coveredBookAmount, coveragePct }
  })
  const allocation = account.allocation.map((dir, i) => {
    const amount = sumAmounts(account.holdings.filter((h) => h.direction === dir.key))
    const weightPct = percentage(amount)
    check(`account.allocation[${i}].amount`, dir.amount, amount)
    check(`account.allocation[${i}].weightPct`, dir.weightPct, weightPct)
    return { ...dir, amount, weightPct }
  })
  if (errors.length) return { ok: false, errors }
  const data = { ...report, account: { ...account, bookTotal, contributions, allocation } }
  return { ok: true, data, errors }
}

export type AllocationStatus = 'exceeds_limit' | 'above_target' | 'below_target' | 'in_range'

export interface ComputedAllocationRow extends DailyReportAllocationDirection {
  status: AllocationStatus
  statusLabel: string
  deviationText: string
  excessAmount: number | null
  holdings: DailyReportHolding[]
}

export interface RulesHealthView {
  version: string
  status: CoolingStatus
  expired: boolean
  coverageReady: boolean
  label: string
  detail: string
  calculatedAt: string
  validUntil: string
}

export interface PortfolioLimitsCheck {
  largestHolding: {
    holding: DailyReportHolding
    pct: number
    limitPct: number
    exceeded: boolean
  } | null
  qdiiTotal: {
    amount: number
    pct: number
    limitPct: number
    exceeded: boolean
    count: number
  }
}

export interface HoldingsSummary {
  count: number
  sumAmount: number
  bookDiff: number
  bookMatches: boolean
  pendingBasisCount: number
  pendingBasisAmount: number
  basisDateBuckets: Array<{
    date: string | null
    label: string
    count: number
    amount: number
  }>
}

export interface ContributionBatchView {
  batch: DailyReportContributionBatch
  kindLabel: string
  shortLabel: string
  coveredCount: number
  uncoveredCount: number
  uncoveredAmount: number
  uncoveredPct: number
  sortedItems: Array<{
    code: string
    name: string
    shortName: string
    directionLabel: string
    bookAmount: number
    amount: number
    returnPct: number | null
    observedAt?: string
    source?: string
    status: DailyReportContributionBatch['items'][number]['status']
    returnDate: string | null
    basisPending: boolean
  }>
  uncoveredHoldings: Array<{
    holding: DailyReportHolding
    directionLabel: string
    reasonTag: string
  }>
}

export interface MarketGroup {
  id: string
  title: string
  dateSummary: string
  hasPriorDate: boolean
  quotes: DailyReportQuote[]
}

export function shortFundName(name: string): string {
  return name
    .replace(/[（(][^）)]*(?:QDII|LOF|FOF)[^）)]*[）)]/gi, '')
    .replace(/发起式联接|发起式|ETF联接|联接/g, '')
    .replace(/人民币[AC]?$/i, '')
    .replace(/[AC]$/, '')
    .trim()
}

export function batchKindLabel(kind: ContributionKind): string {
  return kind === 'today' ? '今日变动' : '已核对收益'
}

export function reasonLabel(reason: AnalysisChangeReason): string {
  switch (reason) {
    case 'divergence':
      return '走势分化'
    case 'movement':
      return '显著波动'
    case 'announcement':
      return '公告变动'
    case 'thesis':
      return '逻辑跟踪'
  }
}

export function eventKindMeta(kind: MarketEventKind): {
  label: string
  tone: 'info' | 'warning' | 'muted'
  happened: boolean
} {
  switch (kind) {
    case 'effective':
      return { label: '已生效', tone: 'info', happened: true }
    case 'published':
      return { label: '已公布 · 待生效', tone: 'warning', happened: false }
    case 'scheduled':
      return { label: '未来日程 · 未发生', tone: 'muted', happened: false }
  }
}

export function buildHoldingsMap(holdings: DailyReportHolding[]): Map<string, DailyReportHolding> {
  return new Map(holdings.map((item) => [item.code, item]))
}

export function buildDirectionLabelMap(allocation: DailyReportAllocationDirection[]): Map<string, string> {
  return new Map(allocation.map((item) => [item.key, item.label]))
}

export function computeHoldingsSummary(report: DailyReport): HoldingsSummary {
  const holdings = report.account.holdings
  const sumAmount = sumAmounts(holdings)
  const bookDiff = Math.round((sumAmount - report.account.bookTotal) * 100) / 100
  const buckets = new Map<string, { date: string | null; count: number; amount: number }>()

  for (const item of holdings) {
    const key = item.basisDate ?? '__null__'
    const current = buckets.get(key) ?? { date: item.basisDate, count: 0, amount: 0 }
    current.count += 1
    current.amount = Math.round((current.amount + item.amount) * 100) / 100
    buckets.set(key, current)
  }

  const pending = buckets.get('__null__')
  const sortedBuckets = [...buckets.values()]
    .sort((a, b) => {
      if (a.date === null) return 1
      if (b.date === null) return -1
      return b.date.localeCompare(a.date)
    })
    .map((bucket) => ({
      ...bucket,
      label: bucket.date === null ? '金额基准待核' : `${bucket.date.slice(5)} 净值基准`,
    }))

  return {
    count: holdings.length,
    sumAmount,
    bookDiff,
    bookMatches: Math.abs(bookDiff) <= 0.01,
    pendingBasisCount: pending?.count ?? 0,
    pendingBasisAmount: pending?.amount ?? 0,
    basisDateBuckets: sortedBuckets,
  }
}

export function computeAllocationRows(report: DailyReport): ComputedAllocationRow[] {
  const bookTotal = report.account.bookTotal
  const holdingsByDir = new Map<string, DailyReportHolding[]>()

  for (const holding of report.account.holdings) {
    const list = holdingsByDir.get(holding.direction) ?? []
    list.push(holding)
    holdingsByDir.set(holding.direction, list)
  }

  return report.account.allocation.map((dir) => {
    const [targetMin, targetMax] = dir.targetPct
    const limitPct = dir.limitPct
    let status: AllocationStatus = 'in_range'
    let statusLabel = '在目标区间内'
    let deviationText = '符合策略'
    let excessAmount: number | null = null

    if (limitPct !== null && dir.weightPct > limitPct + 0.005) {
      const diff = dir.weightPct - limitPct
      status = 'exceeds_limit'
      statusLabel = '超过硬上限'
      deviationText = `超硬限 +${diff.toFixed(2)}pp`
      excessAmount = Math.max(0, dir.amount - (bookTotal * limitPct) / 100)
    } else if (dir.weightPct > targetMax + 0.005) {
      const diff = dir.weightPct - targetMax
      status = 'above_target'
      statusLabel = '高于策略目标'
      deviationText = `超目标 +${diff.toFixed(2)}pp`
    } else if (dir.weightPct < targetMin - 0.005) {
      const diff = targetMin - dir.weightPct
      status = 'below_target'
      statusLabel = '低于策略目标'
      deviationText = `低目标 −${diff.toFixed(2)}pp`
    }

    const dirHoldings = [...(holdingsByDir.get(dir.key) ?? [])].sort((a, b) => b.amount - a.amount)

    return {
      ...dir,
      status,
      statusLabel,
      deviationText,
      excessAmount,
      holdings: dirHoldings,
    }
  })
}

export function computePortfolioLimits(report: DailyReport): PortfolioLimitsCheck {
  const { holdings, bookTotal, limits } = report.account
  const safeTotal = bookTotal > 0 ? bookTotal : 1

  let largest: DailyReportHolding | null = null
  let qdiiAmount = 0
  let qdiiCount = 0

  for (const h of holdings) {
    if (!largest || h.amount > largest.amount) {
      largest = h
    }
    const isQdii =
      h.direction === 'overseas_tech_active_qdii'
      || h.direction === 'us_broad_equity'
      || /QDII/i.test(h.name)
    if (isQdii) {
      qdiiAmount += h.amount
      qdiiCount += 1
    }
  }

  const largestPct = largest ? (largest.amount / safeTotal) * 100 : 0
  const qdiiPct = (qdiiAmount / safeTotal) * 100

  return {
    largestHolding: largest
      ? {
          holding: largest,
          pct: largestPct,
          limitPct: limits.singlePct,
          exceeded: largestPct > limits.singlePct + 0.005,
        }
      : null,
    qdiiTotal: {
      amount: Math.round(qdiiAmount * 100) / 100,
      pct: qdiiPct,
      limitPct: limits.qdiiPct,
      exceeded: qdiiPct > limits.qdiiPct + 0.005,
      count: qdiiCount,
    },
  }
}

export function computeRulesHealth(report: DailyReport): RulesHealthView {
  const { rules } = report.account
  const snapTime = Date.parse(report.snapshotAt)
  const validTime = Date.parse(rules.validUntil)
  const expired = Number.isFinite(snapTime) && Number.isFinite(validTime) && validTime < snapTime

  // 只要覆盖未就绪、结果过期或状态为 unknown，均不得展示为正常或安全。
  const effectiveStatus: CoolingStatus =
    !rules.coverageReady || expired || rules.coolingStatus === 'unknown'
      ? 'unknown'
      : rules.coolingStatus

  if (effectiveStatus === 'unknown') {
    const reasons: string[] = []
    if (!rules.coverageReady) reasons.push('组合净值覆盖未就绪')
    if (expired) reasons.push('规则快照已过期')
    if (reasons.length === 0) reasons.push('状态待核')
    return {
      version: rules.version,
      status: 'unknown',
      expired,
      coverageReady: rules.coverageReady,
      label: '冷静期待核',
      detail: reasons.join(' · '),
      calculatedAt: rules.calculatedAt,
      validUntil: rules.validUntil,
    }
  }

  if (effectiveStatus === 'active') {
    return {
      version: rules.version,
      status: 'active',
      expired,
      coverageReady: rules.coverageReady,
      label: '规则冷静期生效中',
      detail: '组合触发 7 日规则修改冷静期（仅锁规则修改）',
      calculatedAt: rules.calculatedAt,
      validUntil: rules.validUntil,
    }
  }

  return {
    version: rules.version,
    status: 'inactive',
    expired,
    coverageReady: rules.coverageReady,
    label: '组合冷静期未触发',
    detail: '当前规则快照有效且覆盖就绪',
    calculatedAt: rules.calculatedAt,
    validUntil: rules.validUntil,
  }
}

export function computeContributionBatches(report: DailyReport): ContributionBatchView[] {
  const holdingMap = buildHoldingsMap(report.account.holdings)
  const dirMap = buildDirectionLabelMap(report.account.allocation)
  const bookTotal = report.account.bookTotal

  return report.account.contributions.map((batch) => {
    const coveredCodes = new Set(batch.items.map((item) => item.code))
    const kindLabel = batchKindLabel(batch.kind)

    const sortedItems = batch.items.filter(item => item.amount !== 0)
      .sort((a, b) => {
        const absDiff = Math.abs(b.amount) - Math.abs(a.amount)
        if (absDiff !== 0) return absDiff
        return b.amount - a.amount || a.code.localeCompare(b.code)
      })
      .map((item) => {
        const holding = holdingMap.get(item.code)
        const name = holding?.name ?? item.code
        return {
          code: item.code,
          name,
          shortName: shortFundName(name),
          directionLabel: holding ? (dirMap.get(holding.direction) ?? holding.direction) : '未知方向',
          bookAmount: holding?.amount ?? 0,
          amount: item.amount,
          returnPct: item.returnPct,
          observedAt: item.observedAt,
          source: item.source,
          status: item.status,
          returnDate: item.returnDate,
          basisPending: holding?.basisDate === null,
        }
      })

    const uncoveredHoldings = report.account.holdings
      .filter((holding) => !coveredCodes.has(holding.code))
      .sort((a, b) => b.amount - a.amount)
      .map((holding) => {
        const reasonTag = holding.basisDate === null ? '金额基准待核' : '未计入'
        return {
          holding,
          directionLabel: dirMap.get(holding.direction) ?? holding.direction,
          reasonTag,
        }
      })

    const uncoveredAmount = Math.max(0, Math.round((bookTotal - batch.coveredBookAmount) * 100) / 100)
    const uncoveredPct = Math.max(0, Math.round((100 - batch.coveragePct) * 100) / 100)

    return {
      batch,
      kindLabel,
      shortLabel: `${batch.date.slice(5)} ${kindLabel}`,
      coveredCount: batch.items.length,
      uncoveredCount: uncoveredHoldings.length,
      uncoveredAmount,
      uncoveredPct,
      sortedItems,
      uncoveredHoldings,
    }
  })
}

export function groupMarketQuotes(report: DailyReport): MarketGroup[] {
  const reportDate = report.reportDate
  const buckets: Record<string, { title: string; quotes: DailyReportQuote[] }> = {
    cn_equity_gold: { title: 'A 股与黄金', quotes: [] },
    hk: { title: '港股市场', quotes: [] },
    us: { title: '海外美股', quotes: [] },
    rates_bond: { title: '债券收益率与债指', quotes: [] },
    fx: { title: '人民币汇率', quotes: [] },
  }

  for (const quote of report.market.quotes) {
    if (quote.market === 'US') {
      buckets.us.quotes.push(quote)
    } else if (quote.market === 'HK') {
      buckets.hk.quotes.push(quote)
    } else if (quote.market === 'FX') {
      buckets.fx.quotes.push(quote)
    } else if (quote.changeUnit === 'bp' || /BOND|YIELD/i.test(quote.symbol)) {
      buckets.rates_bond.quotes.push(quote)
    } else {
      buckets.cn_equity_gold.quotes.push(quote)
    }
  }

  const order = ['us', 'cn_equity_gold', 'hk', 'rates_bond', 'fx'] as const
  const result: MarketGroup[] = []

  for (const id of order) {
    const group = buckets[id]
    if (!group.quotes.length) continue
    // 组内排序：最新交易日优先，同日期按常见阅读顺序保留原序
    const quotes = [...group.quotes].sort((a, b) => {
      if (a.tradeDate !== b.tradeDate) return b.tradeDate.localeCompare(a.tradeDate)
      return 0
    })
    const uniqueDates = [...new Set(quotes.map((q) => q.tradeDate))].sort((a, b) => b.localeCompare(a))
    const hasPriorDate = uniqueDates.some((d) => d !== reportDate)
    const dateSummary = uniqueDates.map((d) => d.slice(5)).join(' / ')
    result.push({
      id,
      title: group.title,
      dateSummary,
      hasPriorDate,
      quotes,
    })
  }

  return result
}

export function formatQuoteValue(quote: DailyReportQuote): string {
  if (quote.changeUnit === 'bp') {
    return `${quote.value.toFixed(4)}%`
  }
  if (quote.market === 'FX') {
    return quote.value.toFixed(4)
  }
  return quote.value.toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })
}

export function formatQuoteDelta(quote: DailyReportQuote): string {
  if (quote.changeUnit === 'bp') {
    const sign = quote.change > 0 ? '+' : quote.change < 0 ? '−' : ''
    return `${sign}${Math.abs(quote.change).toFixed(2)} bp`
  }
  const abs = Math.abs(quote.change)
  const digits = quote.market === 'FX' && abs > 0 && abs < 0.1 ? 4 : 2
  const sign = quote.change > 0 ? '+' : quote.change < 0 ? '−' : ''
  return `${sign}${abs.toFixed(digits)}%`
}

export function formatQuoteClock(quote: DailyReportQuote): string {
  if (!quote.quotedAt) return '收盘'
  const match = quote.quotedAt.match(/T(\d{2}:\d{2})(?::\d{2})?(Z|[+-]\d{2}:\d{2})$/)
  if (!match) return quote.quotedAt
  const [, hm, offset] = match
  if (offset === '+08:00') return `${hm} 北京`
  if (offset === '-05:00' || offset === '-04:00') return `${hm} 美东`
  return `${hm} ${offset}`
}

export function formatSourceDomain(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return '查看原文'
  }
}
