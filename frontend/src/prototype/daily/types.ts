export type ContributionKind = 'today' | 'latest_official'
export type CoolingStatus = 'active' | 'inactive' | 'unknown'
export type QuoteMarket = 'US' | 'CN' | 'HK' | 'FX'
export type QuoteChangeUnit = '%' | 'bp'
export type MarketEventKind = 'effective' | 'published' | 'scheduled'
export type AnalysisChangeReason = 'divergence' | 'movement' | 'announcement' | 'thesis'

export interface DailyReportHolding {
  code: string
  name: string
  direction: string
  amount: number
  basisDate: string | null
}

export interface DailyReportContributionItem {
  code: string
  amount: number
  returnPct: number | null
  returnDate: string | null
  status: 'verified' | 'measured' | 'estimate'
  observedAt?: string
  source?: string
}

export interface DailyReportContributionBatch {
  kind: ContributionKind
  date: string
  coveredBookAmount: number
  coveragePct: number
  subtotal: number
  ratePct: number | null
  scope: string
  items: DailyReportContributionItem[]
}

export interface DailyReportAllocationDirection {
  key: string
  label: string
  amount: number
  weightPct: number
  targetPct: [number, number]
  limitPct: number | null
}

export interface DailyReportLimits {
  singlePct: number
  qdiiPct: number
}

export interface DailyReportRules {
  version: string
  calculatedAt: string
  validUntil: string
  coverageReady: boolean
  coolingStatus: CoolingStatus
}

export interface DailyReportTask {
  id: string
  text: string
}

export interface DailyReportAccount {
  bookTotal: number
  basis: string
  holdings: DailyReportHolding[]
  contributions: DailyReportContributionBatch[]
  allocation: DailyReportAllocationDirection[]
  limits: DailyReportLimits
  rules: DailyReportRules
  tasks: DailyReportTask[]
}

export interface DailyReportQuote {
  symbol: string
  name: string
  market: QuoteMarket
  tradeDate: string
  quotedAt: string | null
  source: string
  value: number
  change: number
  changeUnit: QuoteChangeUnit
  codes: string[]
}

export interface DailyReportEvent {
  date: string
  kind: MarketEventKind
  title: string
  codes: string[]
  source: string
}

export interface DailyReportMarket {
  quotes: DailyReportQuote[]
  events: DailyReportEvent[]
  eventBasis: string
}

export interface DailyReportAnalysisChange {
  codes: string[]
  reason: AnalysisChangeReason
  text: string
}

export interface DailyReportAnalysis {
  verdict: string
  changes: DailyReportAnalysisChange[]
}

export interface DailyReport {
  version: 'daily-report.v1'
  reportDate: string
  snapshotAt: string
  account: DailyReportAccount
  market: DailyReportMarket
  analysis: DailyReportAnalysis
}

export interface DevReportMeta {
  id: string
  reportDate: string
  updatedAt: string
}
