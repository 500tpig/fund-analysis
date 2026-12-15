export type ValueState = 'rise' | 'fall' | 'muted'

export type FreshnessStatus = 'fresh' | 'stale' | 'missing' | 'partial' | 'provider_failed'

export interface AccuracySample {
  observed_date: string
  target_nav_date: string | null
  estimated_return_pct: number | null
  official_return_pct: number | null
  error_pct_points: number | null
  attribution_reason: string | null
}

export interface NavDailyRecord {
  nav_date: string
  amount: string
  daily_profit: string
  holding_profit: string | null
  return_pct: string | null
  updated_at?: string | null
}

export interface NavTracking {
  id: number
  amount: string
  nav_date: string | null
  nav: string | null
  snapshot_date: string
  status: 'ready' | 'blocked'
  reason: string | null
  latest: NavDailyRecord | null
}

export interface EstimateAccuracy {
  recent_samples?: AccuracySample[]
  reason_counts?: Record<string, number>
  source: string
  sample_count: number
  pending_count?: number | null
  window: number
  mae_pct_points: number | null
  bias_pct_points: number | null
  max_abs_error_pct_points: number | null
}

export interface DataFreshnessSource {
  source_key: string
  job_type: string
  label: string
  freshness_status: FreshnessStatus
  run_status: string | null
  completed_at: string | null
  max_data_date: string | null
  row_count: number | null
  error_message: string | null
}

export interface DataFreshnessResponse {
  schema_version: 'data_freshness.v1'
  overall_status: FreshnessStatus
  sources: DataFreshnessSource[]
}

export type MarketQuoteStatus = 'fresh' | 'stale' | 'failed' | 'missing'
export type MarketSessionStatus = 'trading' | 'break' | 'closed' | 'unknown'
export type MarketQuoteCadence = 'intraday' | 'daily_fixing' | 'eod'
export type MarketQuoteSymbol =
  | 'CSI_ALL_SHARE'
  | 'CSI300'
  | 'AU9999'
  | 'NDX'
  | 'SPX'
  | 'CSI_HKC_INTERNET'
  | 'HSI'
  | 'CSI_DIGITAL_ECON'
  | 'CSI_DIV_LOW_VOL'
  | 'CSI_BANKS'
  | 'USDCNY_PARITY'
  | 'USDCNH'
  | 'HKDCNY_PARITY'
  | 'HKDCNH'
  | 'CSI_AGG_BOND'
  | 'CN10Y_YIELD'
  | 'CN10Y_CDB_YIELD'
  | string

export type MarketQuoteInstrumentType = 'index' | 'spot' | 'fx' | 'bond_eod' | 'bond_yield'

export interface MarketQuoteItem {
  symbol: MarketQuoteSymbol
  name: string
  short_name?: string
  instrument_type: MarketQuoteInstrumentType
  market: string
  currency: string
  quote_cadence?: MarketQuoteCadence
  in_intraday_strip?: boolean
  decimals?: number
  last_price: number | null
  previous_close: number | null
  change_value: number | null
  change_pct: number | null
  trade_date: string | null
  quoted_at: string | null
  source: string | null
  source_url: string | null
  fetched_at: string | null
  status: MarketQuoteStatus
  snapshot_status: Exclude<MarketQuoteStatus, 'failed'>
  session_status: MarketSessionStatus
  session_label: string
  warning: string | null
}

export interface MarketQuotesResponse {
  schema_version: 'market_quotes.v1'
  refresh_eligible: boolean
  strip_symbols?: string[]
  items: MarketQuoteItem[]
}

export interface MarketHistoryPoint {
  date: string
  raw_value: number
  return_pct: number
}

export interface MarketHistoryResponse {
  symbol: string
  name: string
  range: '1m' | '3m' | '6m' | '1y' | '3y'
  source: string
  start_date: string
  end_date: string
  latest_close: number
  period_return_pct: number | null
  period_high: number
  period_low: number
  max_drawdown_pct: number | null
  points: MarketHistoryPoint[]
  compare: {
    symbol: string
    name: string
    source: string
    latest_close: number
    period_return_pct: number | null
    points: MarketHistoryPoint[]
  } | null
  warnings: string[]
}

export const MARKET_TREND_OPTIONS: Array<{ symbol: MarketQuoteSymbol; label: string }> = [
  { symbol: 'AU9999', label: '黄金 9999' },
  { symbol: 'NDX', label: '纳指 100' },
  { symbol: 'SPX', label: '标普 500' },
  { symbol: 'CSI_HKC_INTERNET', label: '港股互联网' },
  { symbol: 'HSI', label: '恒生指数' },
  { symbol: 'CSI_ALL_SHARE', label: '中证全指' },
  { symbol: 'CSI300', label: '沪深 300' },
  { symbol: 'CSI_DIGITAL_ECON', label: '数字经济' },
  { symbol: 'CSI_DIV_LOW_VOL', label: '红利低波' },
  { symbol: 'CSI_BANKS', label: '中证银行' },
  { symbol: 'CSI_AGG_BOND', label: '中证综合债' },
]

export interface MarketLinkageQuoteSummary {
  symbol: MarketQuoteSymbol
  name: string
  short_name: string
  instrument_type: MarketQuoteInstrumentType
  market: string
  currency: string
  quote_cadence: MarketQuoteCadence
  in_intraday_strip: boolean
  decimals: number
  last_price: number | null
  change_pct: number | null
  trade_date: string | null
  quoted_at: string | null
  source: string | null
  status: MarketQuoteStatus
  snapshot_status: Exclude<MarketQuoteStatus, 'failed'>
  session_status: MarketSessionStatus
  session_label: string
  warning: string | null
}

export interface MarketDateAlignment {
  market_trade_date: string | null
  fund_nav_date: string | null
  relation: 'aligned' | 'market_ahead' | 'night_session_next_day' | 'nav_ahead' | 'unknown'
  label: string
}

export interface MarketLinkageComponent extends MarketLinkageQuoteSummary {
  weight_pct: number | null
  role: 'primary' | 'secondary' | 'eod_reference'
  tracking_kind: 'passive_track' | 'active_benchmark' | 'eod_benchmark'
  note: string
  date_alignment: MarketDateAlignment
}

export interface MarketLinkageFxReference {
  currency: 'USD' | 'HKD' | string
  pair: string
  role: 'primary' | 'secondary'
  note: string
  parity: MarketLinkageQuoteSummary
  spot: MarketLinkageQuoteSummary
}

export interface FundMarketLinkage {
  status: 'linked' | 'eod_only' | 'unknown'
  tracking_kind: 'passive_track' | 'active_benchmark' | 'eod_benchmark' | null
  unknown_category: string | null
  unknown_reason: string | null
  default_perf_benchmark: SelectedBenchmarkCode | null
  excess_return_eligible: boolean
  excess_return_note: string | null
  filter_symbols: string[]
  components: MarketLinkageComponent[]
  fx_references: MarketLinkageFxReference[]
}

export interface MarketLinkageStripItem extends MarketLinkageQuoteSummary {
  linked_count: number
  linked_amount: number
  linked_weight_pct: number | null
  linked_codes: string[]
  filterable: boolean
}

export interface MarketLinkageIndexGroup {
  symbol: MarketQuoteSymbol
  name: string
  short_name: string
  market: string
  currency: string
  quote: MarketLinkageQuoteSummary
  holding_count: number
  amount: number
  weight_pct: number | null
  codes: string[]
  primary_count: number
  secondary_count: number
  fx_currencies: string[]
  note: string
}

export interface MarketLinkageFxGroup {
  currency: string
  pair: string
  parity_symbol: string
  spot_symbol: string
  parity: MarketLinkageQuoteSummary
  spot: MarketLinkageQuoteSummary
  holding_count: number
  amount: number
  weight_pct: number | null
  codes: string[]
  primary_count: number
  secondary_count: number
  relevance_note: string
}

export interface MarketLinkageUnknownBucket {
  key: string
  label: string
  reason: string
  count: number
  amount: number
  weight_pct: number | null
  codes: string[]
}

export interface PortfolioMarketLinkage {
  schema_version: 'market_linkage.v1'
  basis_note: string
  fx_boundary_note: string
  strip_symbols: string[]
  strip_items: MarketLinkageStripItem[]
  coverage: {
    total_count: number
    total_amount: number
    linked_count: number
    linked_amount: number
    linked_weight_pct: number | null
    eod_only_count: number
    eod_only_amount: number
    eod_only_weight_pct: number | null
    unknown_count: number
    unknown_amount: number
    unknown_weight_pct: number | null
    unlinked_realtime_count: number
    unlinked_realtime_amount: number
    unlinked_realtime_weight_pct: number | null
  }
  index_groups: MarketLinkageIndexGroup[]
  fx_groups: MarketLinkageFxGroup[]
  unknown_breakdown: MarketLinkageUnknownBucket[]
}

export type TodayProfitKind = 'official_measurement' | 'estimate' | 'unknown'
export type AmountBasisStatus = 'confirmed' | 'unknown' | 'mismatch' | 'unverified_legacy'
export type TodayAccountStatus = 'complete' | 'partial' | 'unavailable'

export interface ProfitMeasurement {
  amount: number | null
  kind: TodayProfitKind
  return_date: string | null
  source: string | null
  basis_amount: number | null
  basis_status: AmountBasisStatus
  included: boolean
  reason_codes: string[]
  return_pct: number | null
}

export interface ImportedDailyProfit {
  amount: number
  dated: boolean
  return_date: string | null
  source: string | null
  label: string
}

export interface CoverageSlice {
  count: number
  total: number
  amount: number | null
  amount_pct: number | null
}

export interface ProfitBucket {
  profit: number | null
  rate_pct: number | null
  count: number
  amount: number | null
}

export interface MonitoringSummary extends ProfitBucket {
  return_date: string
  total: number
  official_count: number
  estimate_count: number
  official: ProfitBucket
  estimate: ProfitBucket
  updated_at: string | null
  excluded_codes: string[]
}

export interface DisplaySession {
  date: string | null
  is_today: boolean
  mode: 'today' | 'latest_official'
  profit: number | null
  rate_pct: number | null
  count: number
  total: number
  amount: number | null
  official_count: number
  estimate_count: number
  updated_at: string | null
}

export interface NavUpdateDateBucket {
  nav_date: string
  received_count: number
  verified_count: number
  pending_count: number
  profit: number | null
}

export interface NavUpdatesSummary {
  profit: number | null
  count: number
  received_count: number
  pending_count: number
  expected_count?: number
  awaiting_count?: number
  by_nav_date?: NavUpdateDateBucket[]
}

export interface RetroactiveVerification {
  code: string
  nav_date: string
  first_seen_date: string | null
  verified_at: string | null
  profit: number
}

export interface TodayNavUpdate {
  received_today: boolean
  nav_date: string | null
  first_seen_at: string | null
  update_count: number
  verification_status: 'verified' | 'pending_basis' | 'blocked'
  verification_reason: string | null
  verified_profit: number | null
  estimated_official_profit: number | null
  return_pct: number | null
}

export interface DisplayChange extends ProfitBucket {
  date: string | null
  mode: DisplaySession['mode']
  total: number
  items: {
    code: string
    amount: number
    return_pct: number | null
    return_date: string | null
    status: 'verified' | 'measured' | 'estimate'
    observed_at: string | null
    source: string | null
  }[]
}

export interface TodayProfitSummary {
  change: DisplayChange
  monitoring: MonitoringSummary
  display_session?: DisplaySession
  nav_updates?: NavUpdatesSummary
  basis_pending_count?: number
  retroactive_verifications?: RetroactiveVerification[]
  return_date: string
  account_status: TodayAccountStatus
  account_message: string
  verifiable: ProfitBucket & { amount_coverage_pct: number | null }
  official_measurement: ProfitBucket
  estimate: ProfitBucket
  // Summary scenarios exclude included measurements; row scenarios retain comparisons.
  official_scenario: ProfitBucket
  // Also excludes funds with an official NAV dated to the target day.
  estimate_scenario: ProfitBucket
  quote_coverage: CoverageSlice
  official_data_coverage: CoverageSlice
  amount_basis_coverage: CoverageSlice
  verifiable_coverage: CoverageSlice
  excluded: Array<{ code: string; amount: number | null; reason_codes: string[] }>
  imported_undated: { count: number; profit: number | null }
  imported_dated: Array<{ return_date: string; source: string; count: number; profit: number }>
  fund_count: number
  fund_amount: number | null
}

export interface SessionProfit {
  amount: number | null
  return_pct: number | null
  return_date: string | null
  kind: 'official_measurement' | 'estimate' | null
  in_session: boolean
}

export interface OverseasRecentEstimate {
  return_pct: number | null
  estimated_nav: number | null
  estimated_at: string | null
  source: string | null
  previous_nav: number | null
  /** 来源给出的涨跌基准净值日，不代表收益覆盖期间 */
  previous_nav_date: string | null
  basis_status: 'consistent' | 'conflict' | 'unknown' | null
  /** 来源估值点是否属于今天（北京时间） */
  is_current: boolean
}

export interface HoldingRow {
  nav_tracking?: NavTracking | null
  updated_nav_date_today?: string | null
  today_nav_update?: TodayNavUpdate | null
  holding_updated_at?: string | null
  daily_profit_date?: string | null
  session_profit?: SessionProfit | null
  monitoring_profit: ProfitMeasurement
  overseas_recent: OverseasRecentEstimate | null
  id: number
  code: string
  name: string
  amount: number | null
  shares: string | null
  weight_pct: number | null
  cost: number | null
  amount_nav_date: string | null
  amount_basis_status: AmountBasisStatus
  amount_basis_source: string | null
  daily_return_pct: number | null
  daily_return_state: ValueState
  daily_profit: number | null
  daily_profit_state: ValueState
  today_profit: ProfitMeasurement
  official_scenario: ProfitMeasurement | null
  estimate_scenario: ProfitMeasurement | null
  imported_daily_profit: ImportedDailyProfit | null
  estimated_nav: number | null
  estimated_return_pct: number | null
  estimated_return_state: ValueState
  estimated_daily_profit: number | null
  estimated_daily_profit_state: ValueState
  estimate_basis_status: 'consistent' | 'conflict' | 'unknown' | null
  estimate_basis_reason_codes: string[]
  estimated_at: string | null
  estimated_source: string | null
  estimated_status: string | null
  estimated_warning: string | null
  estimated_unavailable_reason: string | null
  holding_profit: number | null
  holding_profit_state: ValueState
  holding_profit_rate: number | null
  holding_profit_rate_state: ValueState
  holding_profit_amount_source: 'cost_measurement' | 'imported_rate' | 'imported_snapshot' | 'confirmed_nav_ratio' | null
  holding_profit_rate_source: 'cost_measurement' | 'imported_rate' | 'imported_snapshot' | null
  profit_snapshot_date: string | null
  profit_source: string | null
  holding_profit_conflict: boolean
  holding_profit_conflict_reason_codes: string[]
  cumulative_profit: number | null
  cumulative_profit_state: ValueState
  year_profit: number | null
  year_profit_state: ValueState
  asset_type: string | null
  is_cash_asset: boolean
  is_fund_asset: boolean
  asset_class: string | null
  theme: string | null
  latest_nav: number | null
  nav_date: string | null
  fetched_at: string | null
  market_status: 'fresh' | 'missing' | 'cash'
  accuracy: EstimateAccuracy | null
  nav_update_status?: 'updated' | 'pending' | 'overdue' | 'market_closed' | 'source_failed' | 'unknown_rule' | null
  nav_update_reason?: string | null
  target_nav_date?: string | null
  /** 下一次预计披露官方净值的国内日期（晚间）；逾期或日历未覆盖时为空 */
  next_disclosure_date?: string | null
  in_disclosure_window?: boolean
  auto_refresh_eligible?: boolean
  fund_type?: string | null
  fund_type_label?: string | null
  valuation_market?: string | null
  market_calendar?: string | null
  nav_disclosure_rule?: string | null
  benchmark_name?: string | null
  benchmark_code?: string | null
  source_url?: string | null
  verified_at?: string | null
  market_linkage?: FundMarketLinkage | null
  /** 仅前端估值页查全市场未持有基金时标记，不写入持仓。 */
  is_unheld_lookup?: boolean
}

export interface HoldingPayload {
  code: string
  name: string
  amount: number | null
  weight_pct: number | null
  cost: number | null
  asset_type: string | null
  asset_class: string | null
  theme: string | null
  amount_nav_date?: string | null
}

export type HoldingUpdatePayload = Partial<HoldingPayload> & {
  expected_updated_at?: string | null
}

export interface FundSearchHit {
  code: string
  name: string
}

export interface FundSearchResponse {
  query: string
  items: FundSearchHit[]
}

export interface HoldingsSummary {
  holding_count: number
  fund_holding_count: number
  cash_holding_count: number
  total_amount: number | null
  fund_amount: number | null
  cash_amount: number | null
  total_daily_profit: number | null
  total_daily_profit_state: ValueState
  total_estimated_daily_profit: number | null
  total_estimated_daily_profit_state: ValueState
  total_holding_profit: number | null
  total_holding_profit_state: ValueState
  total_cumulative_profit: number | null
  total_cumulative_profit_state: ValueState
  total_year_profit: number | null
  total_year_profit_state: ValueState
  latest_refresh: string | null
  latest_intraday_refresh: string | null
  return_date: string
  today: TodayProfitSummary
}

export interface PortfolioBreakdownItem {
  key: string
  label: string
  amount: number | null
  weight_pct: number | null
  holding_count: number
}

export interface PortfolioBreakdown {
  available: boolean
  source?: string
  scope?: string
  note?: string
  reason?: string
  items: PortfolioBreakdownItem[]
}

export interface PortfolioHoldingWeight {
  code: string
  name: string
  amount: number | null
  weight_pct: number | null
}

export interface PortfolioContributionItem {
  code: string
  name: string
  amount: number | null
  kind?: TodayProfitKind
  estimated_return_pct: number | null
  estimated_profit: number | null
  estimated_profit_state: ValueState
  share_pct: number | null
}

export interface PortfolioAnalysis {
  schema_version: 'portfolio_analysis.v1'
  basis: {
    holdings_scope: string
    weight_basis: string
    look_through: boolean
    has_quarterly_holdings: boolean
    has_transactions: boolean
    contribution_basis: string
  }
  distribution: {
    asset_class: PortfolioBreakdown
    region: PortfolioBreakdown
    currency: PortfolioBreakdown
    industry: PortfolioBreakdown
  }
  concentration: {
    source: string
    max_weight_pct: number | null
    top3_weight_pct: number | null
    top5_weight_pct: number | null
    holdings: PortfolioHoldingWeight[]
  }
  overlap: {
    available: boolean
    reason: string
  }
  contribution: {
    basis: string
    note: string
    total_estimated_profit: number | null
    total_estimated_profit_state: ValueState
    items: PortfolioContributionItem[]
  }
}

export interface PortfolioRiskFund {
  code: string
  name: string
  source: string | null
  start_date: string | null
  end_date: string | null
  sample_count: number
  nav_point_count: number
  volatility_pct: number | null
  max_drawdown_pct: number | null
}

export interface PortfolioRiskPair {
  code_a: string
  code_b: string
  name_a: string
  name_b: string
  overlap_count: number
  correlation: number | null
}

export interface PortfolioRiskResponse {
  schema_version: 'portfolio_risk.v1'
  range: '1m' | '3m' | '6m' | '1y' | '3y'
  basis: {
    series: string
    look_through: boolean
    personal_return: boolean
    advice: boolean
    note: string
  }
  funds: PortfolioRiskFund[]
  pairs: PortfolioRiskPair[]
  failures: Array<{ code: string; error: string }>
}

export interface HoldingsResponse {
  rows: HoldingRow[]
  summary: HoldingsSummary
  data_freshness: DataFreshnessResponse
  portfolio_analysis?: PortfolioAnalysis
  market_quotes: MarketQuotesResponse
  market_linkage?: PortfolioMarketLinkage | null
}

export type FundsResponse = HoldingsResponse

export interface FundsRefreshResponse {
  success: number
  failure: number
  failed_codes: string[]
  failures: Array<{ code: string; error: string }>
  holding_nav_failure: number
  holding_nav_failed_codes: string[]
  holding_nav_failures: Array<{ code: string; error: string }>
  estimate_success: number
  estimate_failure: number
  estimate_failed_codes: string[]
  estimate_failures: Array<{ code: string; error: string }>
  quote_success: number
  quote_failure: number
  quote_failures: Array<{ code: string; error: string }>
  has_failure: boolean
  message: string
  /** 请求到达时已有刷新在进行，本次复用了那次结果 */
  coalesced?: boolean
  monitor: FundsResponse
}

export interface PerformanceCurvePoint {
  date: string
  raw_value: number
  return_pct: number
}

export type PerformanceBenchmarkCode =
  | '000300'
  | '399006'
  | '000001'
  | '399001'
  | '000012'
  | '000827'
  | 'NDX'
  | 'HSI'
  | '931637'
  | '931582'
  | 'H30269'
  | '399986'
  | 'AU9999'

export type SelectedBenchmarkCode = PerformanceBenchmarkCode | ''

export interface PerformanceBenchmarkOption {
  code: SelectedBenchmarkCode
  name: string
}

export const PERFORMANCE_BENCHMARKS: PerformanceBenchmarkOption[] = [
  { code: 'NDX', name: '纳斯达克100' },
  { code: '931637', name: '港股通互联网' },
  { code: 'HSI', name: '恒生指数' },
  { code: '931582', name: '中证数字经济' },
  { code: 'AU9999', name: '黄金9999' },
  { code: 'H30269', name: '中证红利低波' },
  { code: '399986', name: '中证银行' },
  { code: '000300', name: '沪深300' },
  { code: '399006', name: '创业板指' },
  { code: '000001', name: '上证指数' },
  { code: '399001', name: '深证成指' },
  { code: '000012', name: '国债指数' },
  { code: '000827', name: '中证环保' },
]

export const NO_PERFORMANCE_BENCHMARK: PerformanceBenchmarkOption = {
  code: '',
  name: '暂无跟踪基准',
}

export const PERFORMANCE_BENCHMARK_OPTIONS: PerformanceBenchmarkOption[] = [
  NO_PERFORMANCE_BENCHMARK,
  ...PERFORMANCE_BENCHMARKS,
]

export const DEFAULT_PERFORMANCE_BENCHMARK: PerformanceBenchmarkCode = '000300'

export interface FundPerformanceResponse {
  code: string
  range: '1m' | '3m' | '6m' | '1y' | '3y'
  source: string
  nav_basis?: 'accumulated_nav' | 'unit_nav'
  start_date: string
  end_date: string
  points: PerformanceCurvePoint[]
  benchmark: {
    code: string
    name: string
    source: string
    points: PerformanceCurvePoint[]
  } | null
  warnings: string[]
}

export interface IntradayCurveResponse {
  code: string
  date: string
  source: string
  availability: 'available' | 'no_minute_data'
  time_ranges?: [string, string][]
  points: Array<{
    time: string
    datetime?: string
    date?: string
    estimated_nav: number
    estimated_return_pct: number
  }>
  warning: string
}

export interface OfficialDailyProfitItem {
  nav_date: string
  holding_amount: number
  official_nav: number | null
  official_return_pct: number
  profit_amount: number
  cumulative_profit: number
  source: string
  recorded_at: string | null
  basis_status: 'unverified_legacy'
}

export interface OfficialDailyProfitLatest {
  nav_date: string
  profit_amount: number
}

export interface OfficialDailyProfitResponse {
  confirmed_nav?: { baseline: NavTracking | null; items: NavDailyRecord[] }
  schema_version: 'fund_official_daily_profit.v1'
  code: string
  record_count: number
  start_date: string | null
  end_date: string | null
  latest: OfficialDailyProfitLatest | null
  cumulative_profit: number
  cumulative_kind: 'recorded_dates_sum'
  observed_dates: string[]
  completeness: 'recorded_dates_only' | 'gapped_recorded_dates'
  basis_note: string
  items: OfficialDailyProfitItem[]
}

export type HoldingsEntryMode = 'merge' | 'replace'
export type HoldingsEntryAction = 'skip' | 'add' | 'update' | 'keep' | 'remove'

export interface HoldingsEntryNameMatch {
  code: string
  name: string
}

export interface HoldingsEntryCandidate {
  imported_holding_profit?: string | null
  profit_snapshot_date?: string | null
  profit_source?: string | null
  daily_profit_date?: string | null
  source_image_index: number
  code: string | null
  ocr_name: string | null
  name: string | null
  share_class: string | null
  amount: string | null
  shares: string | null
  cost: string | null
  holding_profit_rate: string | null
  daily_profit: string | null
  cumulative_profit: string | null
  issues: string[]
  verification: 'matched' | 'inferred' | 'not_found' | 'unverified'
  confidence: 'high' | 'low'
  name_matches: HoldingsEntryNameMatch[]
}

export interface HoldingsEntryItem {
  intent: 'auto' | 'skip' | 'rebuild'
  imported_holding_profit?: string | null
  profit_snapshot_date?: string | null
  profit_source?: string | null
  daily_profit_date?: string | null
  code: string
  name: string
  amount: string
  shares?: string | null
  cost?: string | null
  holding_profit_rate?: string | null
  daily_profit?: string | null
  cumulative_profit?: string | null
}

export interface HoldingsEntryRecognizeResponse {
  schema_version: 'holdings_entry_recognize.v1'
  provider: string
  model: string
  image_count: number
  candidates: HoldingsEntryCandidate[]
  warnings: string[]
}

export interface HoldingsEntryPreviewRow extends Omit<HoldingsEntryItem, 'name' | 'amount' | 'intent'> {
  name: string | null
  amount: string | null
  intent?: HoldingsEntryItem['intent']
  previous?: Record<string, string | number | null> | null
  changes?: Record<string, string | null>
  baseline_status?: string | null
  shares: string | null
  cost: string | null
  holding_profit_rate: string | null
  daily_profit: string | null
  cumulative_profit: string | null
  action: HoldingsEntryAction
  invalidates_nav_baseline?: boolean
  error: string | null
}

export interface HoldingsEntryPreviewResponse {
  schema_version: 'holdings_entry_preview.v2'
  preview_version: string
  mode: HoldingsEntryMode
  rows: HoldingsEntryPreviewRow[]
  warnings: string[]
  valid_count: number
  error_count: number
  add_count: number
  update_count: number
  keep_count: number
  skip_count: number
  remove_count: number
}

export interface HoldingsEntryConfirmResponse {
  schema_version: 'holdings_entry_confirm.v2'
  mode: HoldingsEntryMode
  holdings_written: number
  add_count: number
  update_count: number
  keep_count: number
  skip_count: number
  remove_count: number
  message: string
  refresh: {
    attempted: boolean
    has_failure: boolean
    message: string
  }
}

// ---- 模拟账户（/api/simulation）：金额、份额、净值均为十进制字符串 ----

export type SimulationAccountStatus = 'active' | 'paused' | 'risk_paused' | 'archived'
export type SimulationOrderStatus =
  | 'rejected'
  | 'accepted'
  | 'awaiting_nav'
  | 'awaiting_confirmation'
  | 'awaiting_payment'
  | 'settled'
  | 'cancelled'
  | 'failed'

export interface SimulationMissingItem {
  code: string
  reason: string
  nav_date?: string
  expected_nav_date?: string
  detail?: string
}

export interface SimulationAccountSummary {
  id: string
  experiment_id: string
  status: SimulationAccountStatus
  created_at: string
  archived_at: string | null
}

export interface SimulationAccountsResponse {
  analysis_enabled?: boolean
  comparison_enabled?: boolean
  environment: 'fixture' | 'production'
  items: SimulationAccountSummary[]
}

export interface SimulationAccount {
  id: string
  experiment_id: string
  environment: 'fixture' | 'production'
  status: SimulationAccountStatus
  pause_reason: string | null
  version: number
  created_at: string
  archived_at: string | null
  initial_cash: string
  as_of: string
  balances: {
    available: string
    frozen: string
    receivable: string
    dividend_receivable: string
    holdings_value: string | null
    total: string | null
  }
  profit: string | null
  profit_rate: string | null
  peak: string
  drawdown: string | null
  quality: 'complete' | 'incomplete'
  missing: SimulationMissingItem[]
  nav_date_range: { min: string | null; max: string | null }
  pending_order_count: number
  latest_valuation: { observed_at: string; quality: string } | null
}

export interface SimulationPosition {
  code: string
  name: string
  shares: string
  frozen_shares: string
  available_shares: string
  net_cost: string
  lot_count: number
  nav: string | null
  nav_date: string | null
  value: string | null
  rule_id: string | null
  rule_status: string
  issues: SimulationMissingItem[]
}

export interface SimulationOrder {
  id: string
  account_id: string
  side: 'buy' | 'sell'
  code: string
  name: string | null
  status: SimulationOrderStatus
  reason_code: string | null
  reason_detail: string | null
  blocked_reason: string | null
  version: number
  requested_amount: string | null
  accepted_amount: string | null
  requested_shares: string | null
  confirmed_shares: string | null
  nav_date: string | null
  nav_value: string | null
  fee: string | null
  gross_amount: string | null
  net_amount: string | null
  rounding_delta: string | null
  submitted_at: string
  cancel_deadline_at: string | null
  confirmation_due_date: string | null
  confirmation_due_at: string | null
  confirmed_at: string | null
  payment_due_date: string | null
  payment_due_at: string | null
  paid_at: string | null
  nav_observed_at: string | null
  run_id: string | null
  rule_id: string | null
  created_at: string
  updated_at: string
}

export interface SimulationOrderDetail extends SimulationOrder {
  cancellable: boolean
  events: Array<{
    from_status: string | null
    to_status: string
    occurred_at: string
    effective_date: string | null
    reason: string | null
  }>
  allocations: Array<{ lot_id: string; shares: string; lot_confirmed_date: string }>
  ledger: Array<{
    event_type: string
    cash_available_delta: string
    cash_frozen_delta: string
    receivable_delta: string
    shares_delta: string
    fee: string
    effective_date: string
    recorded_at: string
  }>
  rule: {
    id: string
    environment: string
    status: string
    evidence: { source_url?: string | null; evidence_ref?: string | null; assumptions?: string[] } | null
  } | null
  snapshots: Array<{
    id: string
    kind: string
    code: string | null
    nav_date: string | null
    value: string | null
    source: string
    observed_at: string
  }>
}

export interface SimulationOrdersResponse {
  items: SimulationOrder[]
  next_cursor: string | null
}

// ---- 阶段 7：固定策略运行记录与费用后指标 ----

export type SimulationRunStatus = 'running' | 'completed' | 'partial' | 'failed' | 'missed'
export type SimulationRunItemStatus = 'accepted' | 'skipped' | 'failed'

export interface SimulationRun {
  id: string
  account_id: string
  cycle_date: string
  status: SimulationRunStatus
  strategy_version: string
  reason_code: string | null
  reason_detail: string | null
  started_at: string
  finished_at: string | null
  accepted_count: number
  skipped_count: number
  failed_count: number
  order_count: number
}

export interface SimulationRunsResponse {
  items: SimulationRun[]
  next_cursor: string | null
}

export interface SimulationRunItem {
  id: string
  code: string
  name: string | null
  status: SimulationRunItemStatus
  requested_amount: string | null
  accepted_amount: string | null
  skipped_amount: string | null
  reason_code: string | null
  reason_detail: string | null
  order_id: string | null
  rule_id: string | null
  error: string | null
}

export interface SimulationStrategy {
  id: string
  account_id: string
  effective_from: string
  timezone: string
  weekday: number
  time: string
  window_end: string
  amounts: Record<string, string>
  rule_set: string
  created_at: string
}

export interface SimulationRunDetail extends SimulationRun {
  evidence_cutoff: string
  snapshot_ids: string[]
  strategy: SimulationStrategy | null
  items: SimulationRunItem[]
}

export interface SimulationMetrics {
  account_id: string
  as_of: string
  cash_ratio: string | null
  receivable: string
  dividend_receivable: string
  max_drawdown: string | null
  valuation_range: { min: string | null; max: string | null }
  complete_snapshots: number
  incomplete_snapshots: number
  total_fees: string
  turnover: string | null
  turnover_inputs: {
    buy_net: string
    sell_gross: string
    avg_daily_close: string | null
    daily_close_samples: number
  }
  runs: { count: number; first_cycle: string | null; last_cycle: string | null }
}

export interface AnalysisCoverage {
  priced: number
  total: number
  amount_ratio: string | null
}

export interface AnalysisFact {
  metric: string
  label: string
  value: string | null
  unit: string
  basis: string
  date: string | null
  coverage: AnalysisCoverage | null
  evidence_ids: string[]
}

export interface AnalysisEvidence {
  source: string
  record: string
  obtained_at: string | null
  status: string
  url: string | null
  details: Record<string, string | number>
}

export interface AnalysisGap {
  reason: string
  label: string
  code: string | null
  detail: string | null
  evidence_ids: string[]
}

interface AnalysisRelation {
  text: string
  evidence_ids: string[]
  gap_ids: string[]
}

export type AnalysisTopic = 'pending' | 'coverage' | 'drawdown'

export interface AnalysisAnswer {
  status: string
  topic: AnalysisTopic | null
  generated_at: string | null
  selection: {
    fact_ids: string[]
    gap_ids: string[]
    explanations: AnalysisRelation[]
    hypotheses: AnalysisRelation[]
    learning: { title: string; text: string; example: string | null } | null
  } | null
}

export interface AnalysisCandidatePlan {
  events: { label: string; evidence_ids: string[] }[]
  personal_gaps: string[]
  funds: {
    code: string
    candidates: {
      label: string
      status: string
      basis: string
      counterargument: string
      fees: string
      constraints: string
      window: string | null
      invalidation: string
      evidence_ids: string[]
    }[]
  }[]
}

export interface AnalysisReport {
  id: string
  scope: { code: string | null; label: string }
  as_of: string
  valid_until: string
  server_time: string
  expired: boolean
  facts: Record<string, AnalysisFact>
  evidence: Record<string, AnalysisEvidence>
  candidate_plan?: AnalysisCandidatePlan
  gaps: Record<string, AnalysisGap>
  coverage: AnalysisCoverage
  analysis: AnalysisAnswer
  follow_up: AnalysisAnswer | null
  previous_answer: AnalysisAnswer | null
  topics: Record<AnalysisTopic, string>
}

export interface AnalysisReportSummary {
  id: string
  code: string | null
  started_at: string
}

export interface SimulationComparisonAccount {
  account: SimulationAccount
  total: string | null
  return_rate: string | null
  cash_ratio: string | null
  max_drawdown: string | null
  turnover: string | null
  fees: string
  run_count: number
  skip_count: number
  orders: number
  confirmed: number
}

export interface SimulationComparisonRun {
  day: string
  status: string
  disposition: string | null
  order_status: SimulationOrderStatus | null
  order_reason: string | null
  as_of: string | null
  valid_until: string | null
  evidence: Record<string, { source?: string; date?: string; value?: string; fact?: string; symbol?: string }>
  news: Record<string, { url: string | null }>
  proposal: {
    action: 'buy' | 'sell' | 'hold' | 'observe'
    amount_cny?: string
    shares?: string
    reason: string
    counter_reason: string
    evidence_ids: string[]
    counter_evidence_ids: string[]
  } | null
}

export interface SimulationComparison {
  fund_code: string
  started_at: string
  through: string | null
  close_nav_date: string | null
  paired_days: number
  expected_days: number
  fixed: SimulationComparisonAccount
  ai: SimulationComparisonAccount
  runs: SimulationComparisonRun[]
  budget: {
    attempts_today: number
    daily_limit: number
    settled_cents: number
    reserved_cents: number
    monthly_limit_cents: number
  }
}

export interface JournalFacts {
  code: string
  name: string
  side: 'buy' | 'sell'
  applied_on: string | null
  nav_date: string | null
  nav_date_evidence: string | null
  confirmed_on: string | null
  received_on: string | null
  paid_amount: string | null
  received_amount: string | null
  shares: string | null
  reason: string | null
  tags: string[]
  requested_amount?: string | null
  redemption_gross?: string | null
  fee?: string | null
  confirmed_nav?: string | null
  voucher_ref?: string | null
  decision_id?: string | null
  decision_action?: 'primary' | 'companion' | null
  execution?: 'as_suggested' | 'partial' | 'different' | null
  budget_source?: 'one_time' | 'monthly' | 'recurring' | null
  cash_event_id?: string | null
  cash_in_starting_balance?: boolean | null
  channel_pending_included?: boolean
  channel_usage_included?: boolean | null
  recurring_plan_id?: string | null
}

export interface JournalEntry extends JournalFacts {
  id: number
  created_at: string
  updated_at: string
}

export interface UnitNavPoint {
  nav_date: string
  unit_nav: string
}

export type PortfolioCashEventDirection = 'inflow' | 'outflow'
export type PortfolioCashEventCategory =
  | 'salary'
  | 'living_expense'
  | 'pending_redemption'
  | 'pending_purchase'
  | 'other'
export type PortfolioCashEventStatus =
  | 'planned'
  | 'pending_arrival'
  | 'pending_confirmation'
  | 'confirmed'

export type PortfolioCashEventRecurrence = 'once' | 'monthly'

export interface PortfolioCashEvent {
  id: string
  label: string
  direction: PortfolioCashEventDirection
  category: PortfolioCashEventCategory
  amount: string
  event_date: string | null
  recurrence?: PortfolioCashEventRecurrence
  day_of_month?: number | null
  end_date?: string | null
  status: PortfolioCashEventStatus
  included_in_starting_cash: boolean
  included_occurrence_date?: string | null
  fund_code: string | null
  voucher_ref: string | null
  note: string | null
}

export type PortfolioRecurringFrequency =
  | 'daily_trading'
  | 'daily_calendar'
  | 'weekly'
  | 'biweekly'
  | 'monthly'
  | 'period_remaining'

export interface PortfolioRecurringPlan {
  id: string
  fund_code: string
  fund_name: string
  amount: string
  frequency: PortfolioRecurringFrequency
  calendar: 'CN_STOCK' | 'US_STOCK' | 'HK_STOCK'
  weekday: number | null
  day_of_month: number | null
  start_date: string | null
  end_date: string | null
  status: 'active' | 'paused' | 'pending_confirmation'
  today_occupied_amount: string
  today_included_in_starting_cash: boolean
  suggested_action: 'keep' | 'pause' | 'switch_target'
  suggested_amount: string | null
  note: string | null
}

export interface PortfolioChannelCondition {
  fund_code: string
  share_class: string | null
  channel_name: string
  open_for_subscription: boolean
  daily_limit: string | null
  limit_verified_unlimited?: boolean
  today_used_amount: string
  today_used_included_in_starting_cash: boolean
  min_purchase_amount: string | null
  purchase_fee_rate: string | null
  redemption_fee_rate: string | null
  sellable_shares: string | null
  zero_fee_sellable_shares?: string | null
  shares_fee_age_status?: 'unknown' | 'verified_zero_fee' | 'holding_under_7d' | 'fee_tier_nonzero'
  earliest_zero_fee_date?: string | null
  in_transit_buy_amount?: string
  last_batch_status?: 'none' | 'in_transit' | 'confirmed'
  last_batch_confirmed_date?: string | null
  confirmed_batch_count?: number
  estimated_unit_nav: string | null
  redemption_settlement_note: string | null
  closed_dates: string[]
  verified_at: string | null
  note: string | null
}

export interface PortfolioActionIntent {
  id: string
  side: 'buy' | 'sell'
  fund_code: string
  fund_name: string | null
  planned_amount: string | null
  target_fraction: string | null
  subsequent_batch_dates: string[]
  subsequent_batch_amount: string | null
  budget_source: 'one_time' | 'monthly' | 'recurring_switch'
  require_zero_redemption_fee: boolean
  trigger_condition: string | null
  review_date: string | null
}

export interface PortfolioFundingProfile {
  cash_floor_locked?: boolean
  exists: boolean
  starting_cash: string | null
  cash_verified_at: string | null
  operations_start_on?: string | null
  cash_floor: string | null
  one_time_budget: string | null
  used_one_time_budget: string
  monthly_extra_budget: string | null
  used_monthly_budget: string
  horizon_end_date: string | null
  salary_delay_days: number
  redemption_delay_days?: number
  investment_horizon: string | null
  risk_preference: string | null
  cash_events: PortfolioCashEvent[]
  recurring_plans: PortfolioRecurringPlan[]
  channel_conditions: PortfolioChannelCondition[]
  action_intents: PortfolioActionIntent[]
  updated_at: string | null
}

export interface PortfolioReportSummary {
  id: string
  as_of: string
  valid_until: string
  created_at: string
  model_source: string
  model_name: string
  model_label: string
  model_status: string
  summary_headline: string
  expired: boolean
}

export interface PortfolioEvidenceItem {
  id: string
  kind: string
  source: string
  record: string
  obtained_at: string | null
  status: string
  url: string | null
  details: Record<string, string | number>
}

export interface PortfolioBuyActionResult {
  id: string
  side: 'buy'
  fund_code: string
  fund_name: string
  status: 'executable' | 'needs_review' | 'blocked'
  planned_amount: string
  first_amount_cap: string
  executable_amount: string | null
  cash_floor_allowable: string | null
  channel_daily_limit: string | null
  channel_occupied_today: string
  channel_remaining: string | null
  min_purchase_amount: string | null
  remaining_budget: string | null
  limiting_factors: string[]
  purchase_fee_rate: string | null
  estimated_fee: string | null
  subsequent_batch_dates: string[]
  subsequent_batch_amount: string | null
  timing?: {
    timing_status: string
    payment_deduction_date: string | null
    effective_trade_date: string | null
    submit_deadline: string | null
    estimated_confirm_date: string | null
    estimated_confirm_note: string
    estimated_arrival_date: string | null
    earliest_review_date: string | null
    future_cash_allowable: string | null
    channel_amount_pending_review: boolean
    note: string
  }
  reasons: string[]
  review_conditions: string[]
  review_date: string | null
  evidence_ids: string[]
}

export interface PortfolioSellActionResult {
  id: string
  side: 'sell'
  fund_code: string
  fund_name: string
  status: 'executable' | 'needs_review' | 'blocked'
  target_fraction: string | null
  estimated_gross_amount: string | null
  confirmed_sellable_shares: string | null
  sellable_cap_amount: string | null
  redemption_fee_rate: string | null
  estimated_fee: string | null
  estimated_net_proceeds: string | null
  zero_fee_reference_proceeds: string | null
  settlement_note: string | null
  timing?: {
    timing_status: string
    payment_deduction_date: string | null
    effective_trade_date: string | null
    submit_deadline: string | null
    estimated_confirm_date: string | null
    estimated_confirm_note: string
    estimated_arrival_date: string | null
    estimated_arrival_note: string
  }
  reasons: string[]
  review_conditions: string[]
  review_date: string | null
  evidence_ids: string[]
}

export interface PortfolioScenarioCash {
  min_balance_before_pending: string
  min_balance_date: string
  pre_salary_min: string
  pre_salary_same_day_min: string
  end_balance_before_pending: string
  end_balance_after_pending: string
  floor_buffer: string
  breaches_floor: boolean
  delayed_salary_min: string
  delayed_salary_min_date: string
  delayed_salary_breaches_floor: boolean
  delayed_salary_floor_gap: string
  has_salary: boolean
  normal_min?: string
  normal_min_date?: string
  normal_end?: string
  normal_breaches_floor?: boolean
  salary_delayed_only_min?: string
  salary_delayed_only_min_date?: string
  salary_delayed_only_breaches_floor?: boolean
  salary_delayed_only_floor_gap?: string
  redemption_delayed_min?: string
  redemption_delayed_min_date?: string
  redemption_delayed_breaches_floor?: boolean
  redemption_delayed_floor_gap?: string
  combined_stress_min?: string
  combined_stress_min_date?: string
  combined_stress_breaches_floor?: boolean
  combined_stress_floor_gap?: string
  deferred_after_horizon_total?: string
}

export interface PortfolioCashDailyEvent {
  direction: PortfolioCashEventDirection
  category: string
  label: string
  amount: string
  is_pending_arrival: boolean
}

export interface PortfolioCashDailyRow {
  date: string
  opening_balance: string
  outflow_total: string
  intraday_min_balance: string
  inflow_total: string
  closing_balance: string
  has_activity: boolean
  is_min_day: boolean
  breaches_floor: boolean
  touches_floor: boolean
  events: PortfolioCashDailyEvent[]
}

export interface PortfolioCashDeferredInflow {
  label: string
  category: string
  amount: string
  original_date: string
  shifted_date: string
}

export interface PortfolioCashLedgerScenario {
  key: 'normal' | 'salary_delayed' | 'redemption_delayed' | 'without_pending' | 'combined_stress'
  label: string
  min_balance: string
  min_date: string
  end_balance: string
  floor_buffer: string
  touches_floor: boolean
  breaches_floor: boolean
  floor_gap: string
  total_outflow: string
  total_inflow: string
  deferred_after_horizon_total: string
  deferred_after_horizon_inflows: PortfolioCashDeferredInflow[]
  daily: PortfolioCashDailyRow[]
}

export interface PortfolioRunwayHit {
  month_index: number
  month: string
  date: string
  min_balance: string
  floor_gap?: string
}

export interface PortfolioRunwayPath {
  min_balance: string
  min_date: string
  end_balance: string
  touches_floor: boolean
  breaches_floor: boolean
  floor_gap: string
  first_touch: PortfolioRunwayHit | null
  first_breach: PortfolioRunwayHit | null
  status_text: string
}

export interface PortfolioMonthlyRunway {
  horizon_months: number
  start_date: string
  end_date: string
  first_month_deduction_date: string
  first_month_rule: string
  subsequent_monthly_deduction_day: number
  configured_monthly_extra: string | null
  monthly_salary_configured: string
  monthly_living_configured: string
  estimated_avg_monthly_recurring: string
  baseline_zero_extra: PortfolioRunwayPath
  with_configured_extra: PortfolioRunwayPath | null
  after_one_time_and_monthly_extra: PortfolioRunwayPath | null
  max_sustainable_monthly_extra_36m: string
  max_sustainable_note: string
  assumptions: string[]
}

export interface PortfolioCashLedger {
  ready: boolean
  capacity_status: 'ready' | 'needs_verification' | 'incomplete'
  verification_warnings: string[]
  horizon_start: string
  horizon_end: string
  salary_delay_days: number
  redemption_delay_days: number
  shared_cash_pool: {
    stress_safe_cash_allowable: string
    binding_scenarios: string[]
    binding_scenario_labels: string[]
    combined_total_cap: string
    monthly_remaining_after_max_one_time: string
    one_time_remaining_after_max_monthly: string
    note: string
    breakdown: {
      normal_allowable: string
      salary_delayed_allowable: string
      redemption_delayed_allowable: string
      without_pending_allowable: string
      combined_stress_allowable: string
      pre_salary_allowable: string
      pre_salary_same_day_allowable: string
      remaining_one_time_budget: string | null
      remaining_monthly_budget: string | null
    }
  } | null
  max_investable_now: {
    amount: string
    status: string
    limiting_factors: string[]
  } | null
  monthly_additional_capacity: {
    amount: string
    status: string
    limiting_factors: string[]
    remaining_monthly_budget: string | null
  } | null
  earliest_action: {
    scope: string
    label: string
    status: string
    payment_deduction_date: string | null
    effective_trade_date: string | null
    submit_deadline: string | null
    estimated_confirm_date: string | null
    estimated_confirm_note: string
    qdii_confirm_date: string | null
    estimated_arrival_date: string | null
    reference_safe_amount: string | null
    calendar_status: string
    prior_breach_warning: string | null
    reason: string
  }
  scenarios: Record<string, PortfolioCashLedgerScenario>
  monthly_runway: PortfolioMonthlyRunway | null
  assumptions: string[]
}

export interface PortfolioScenarioItem {
  key: string
  title: string
  subtitle: string
  total_purchase_outflow: string
  estimated_fees: string | null
  fund_total_after: string
  top3_weight_pct_after: string | null
  cash: PortfolioScenarioCash | null
}

export interface PortfolioReconciliationItem {
  id: string
  label: string
  amount: string
  direction: PortfolioCashEventDirection
  category: string
  status: string
  event_date: string | null
  included_in_starting_cash: boolean
  treatment: string
  evidence_id: string
}

export interface PortfolioMarketIndicator {
  symbol: string
  market_key: string
  market_label: string
  instrument_type?: MarketQuoteInstrumentType | string | null
  name: string
  currency: string
  trade_date: string | null
  quoted_at: string | null
  last_price: string | number | null
  change_value?: number | null
  change_bp?: number | null
  change_pct: string | number | null
  status: string
  session_label: string
  warning: string | null
  evidence_id: string
}

export interface PortfolioMarketSection {
  market_key: string
  market_label: string
  indicators: PortfolioMarketIndicator[]
  related_holding_codes: string[]
  interpretation: string
  basis_distinction: string
  counterargument: string
  evidence_ids: string[]
  gaps: string[]
}

export interface PortfolioHoldingAdvice {
  code: string
  name: string
  share_class: string
  amount: string
  weight_pct: string | null
  holding_profit: string | null
  nav_date: string | null
  daily_return_pct: string | null
  tracking_status: string | null
  tracking_reason: string | null
  action: string
  action_status: 'executable' | 'needs_review' | 'blocked' | 'hold'
  reason: string
  counterargument: string
  review_conditions: string[]
  evidence_date: string
  evidence_ids: string[]
  in_public_catalog: boolean
}

export interface PortfolioComparisonItem {
  peer_group: string
  title: string
  candidate_codes: string[]
  summary: string
  supporting_evidence_ids: string[]
  tradeoff: string
}

export interface PortfolioGapItem {
  code: string
  fund_code: string | null
  severity: 'blocking' | 'warning'
  label: string
  evidence_ids?: string[]
}

export interface PortfolioAllocationSummary {
  total: string
  pending: string
  directions: Record<string, string>
}

export interface PortfolioAnalysisReport {
  schema_version: 'portfolio_analysis_report.v1'
  id: string
  as_of: string
  valid_until: string
  created_at: string
  server_time: string
  expired: boolean
  expired_reasons: string[]
  note: string | null
  data_scope: string
  model_source: string
  model_name: string
  model_label: string
  model_config: string
  model_status: string
  model_error: string | null
  model_validation: { passed: boolean; reason: string }
  catalog_version: string
  allocation?: PortfolioAllocationSummary
  horizon: {
    start_date: string
    end_date: string
    salary_delay_days: number
    redemption_delay_days?: number
  }
  plain_summary: string[]
  hero: {
    starting_cash: string | null
    cash_verified_at: string | null
    cash_floor: string | null
    capacity_status?: 'ready' | 'needs_verification' | 'incomplete'
    holdings_total: string
    holdings_count: number
    next_step_headline: string
    executable_action_count: number
    review_action_count: number
    first_amount: string | null
    first_amount_cap: string | null
    first_amount_status: string
    first_amount_fund_code: string | null
    cash_after_first: string | null
    max_investable_now?: string | null
    max_investable_limiting?: string[]
    monthly_additional_capacity?: string | null
    earliest_action_date?: string | null
    earliest_action_label?: string
    earliest_action_deadline?: string | null
    min_balance_before_pending: string | null
    min_balance_date: string | null
    end_balance_after_pending: string | null
    end_balance_before_pending: string | null
    breaches_floor: boolean
    combined_stress_min?: string | null
    combined_stress_breaches_floor?: boolean
    redemption_delayed_min?: string | null
    salary_delayed_only_min?: string | null
    pending_redemption_total: string
    hold_pre_salary_allowable: string | null
    runway_status_text?: string | null
  }
  cash_ledger?: PortfolioCashLedger
  actions: {
    buy: PortfolioBuyActionResult[]
    sell: PortfolioSellActionResult[]
    paused_recurring_codes: string[]
  }
  scenarios: PortfolioScenarioItem[]
  reconciliation_items: PortfolioReconciliationItem[]
  markets: PortfolioMarketSection[]
  holdings: PortfolioHoldingAdvice[]
  comparisons: PortfolioComparisonItem[]
  gaps: PortfolioGapItem[]
  evidence: Record<string, PortfolioEvidenceItem>
}

export interface DailyBriefSummary {
  id: string
  as_of: string
  scope: 'all' | 'selected'
  fund_count: number
}

export interface DailyBriefNavPeriod {
  status: 'pending' | 'overdue' | 'disclosed_at_report' | 'period_unknown'
  target_nav_date: string | null
  expected_previous_nav_date: string | null
  expected_disclosure_date: string | null
  snapshot_latest_nav_date: string | null
  covered_trading_dates: string[]
  missing_nav_dates: { nav_date: string; status: 'pending' | 'overdue' }[]
  missing_nav_total?: number
  missing_nav_truncated?: number
}

export interface DailyBriefOfficialNav {
  nav_date: string
  nav: number | string
  return_pct: number | string | null
  daily_profit?: string | null
}

export interface DailyBriefFund {
  code: string
  name: string
  amount: number | null
  nav_period: DailyBriefNavPeriod
  official_nav: DailyBriefOfficialNav | null
  target_official_nav: DailyBriefOfficialNav | null
  nav_update: TodayNavUpdate | null
  estimate: (ProfitMeasurement & { observed_at: string | null }) | null
  estimate_unavailable_reason: string | null
  market_linkage: FundMarketLinkage | null
}

export interface DailyBriefPostHoc {
  code: string
  status: 'awaiting_nav' | 'verified_single_day' | 'observed_single_day'
    | 'period_unknown' | 'rule_calendar_mismatch' | 'multi_day'
    | 'awaiting_verification' | 'basis_invalidated' | 'result_only'
  result: (DailyBriefOfficialNav & {
    previous_nav_date: string | null
    span_days: number | null
    source: 'holding_nav_daily' | 'fund_unit_nav_observations' | 'fund_market_snapshots'
  }) | null
}

export type DailyBriefQuote = MarketQuoteItem & {
  quality: MarketQuoteStatus | 'calendar_unknown' | 'close_time_unverified'
}

export interface DailyBriefReport extends Omit<DailyBriefSummary, 'fund_count'> {
  change?: DisplayChange
  today: string
  market_strip_symbols: string[]
  market_quotes: DailyBriefQuote[]
  funds: DailyBriefFund[]
  nav_updates: { code: string; nav_date: string; first_seen_at: string; profit: string | null }[]
  nav_update_summary: {
    received_count: number
    verified_count: number
    verified_profit: string | null
    verified_weight_pct: number | null
  }
  estimate_summary: { count: number; profit: string | null; weight_pct: number | null }
  retroactive_verifications: RetroactiveVerification[]
  post_hoc_check?: DailyBriefPostHoc[]
}

export interface DossierProvenance {
  source: string
  source_url: string | null
  data_date: string | null
  fetched_at: string
  note?: string | null
}

export interface DossierPurchaseTier {
  condition: string
  original_raw: string
  original_rate_pct: string | null
  original_fixed_yuan: string | null
  discount_ref_raw: string | null
  discount_ref_rate_pct: string | null
}

export interface DossierRedemptionTier {
  condition: string
  rate_raw: string
  rate_pct: string | null
  min_days: number | null
  max_days: number | null
}

export interface DossierShareClassHorizon {
  days: number
  label: string
  a_total_discount_pct: number
  a_total_original_pct: number
  c_total_pct: number
  a_redemption_pct: number
  c_redemption_pct: number
  favored_discount: 'A类' | 'C类' | 'tie'
}

export interface DossierShareClassComparison {
  status: 'ok' | 'not_applicable' | 'sibling_not_found' | 'fee_incomplete'
  reason: string | null
  summary?: string | null
  current_code: string
  current_share_class: string
  a_class?: {
    code: string
    name: string
    annual_fee_pct: number
    purchase_original_pct: number
    purchase_discount_ref_pct: number
  }
  c_class?: {
    code: string
    name: string
    annual_fee_pct: number
    sales_service_fee_pct: number | null
    purchase_original_pct: number
  }
  sibling: {
    code: string
    name: string
    share_class: string
  } | null
  horizons: DossierShareClassHorizon[]
  breakeven_days_discount: number | null
  breakeven_days_original: number | null
  notice: string
}

export interface DossierPeriodMetric {
  key: '1m' | '3m' | '6m' | '1y' | '3y'
  label: string
  status: 'ok' | 'insufficient_history' | 'unavailable'
  reason: string | null
  start_date: string | null
  end_date: string | null
  sample_count: number
  return_pct: number | null
  max_drawdown_pct: number | null
  peak_date: string | null
  trough_date: string | null
  recovered_date: string | null
  annualized_volatility_pct: number | null
}

export interface DossierTopStock {
  code: string
  name: string
  weight_pct: number | null
  market: string
  change_type: string | null
  change_pct: number | null
}

export interface DossierTopBond {
  code: string
  name: string
  weight_pct: number | null
  is_broken: string | null
}

export interface DossierOverlapMatch {
  code: string
  name: string
  level: 'high' | 'medium' | 'low'
  level_label: string
  same_index: boolean
  same_benchmark: boolean
  reasons: string[]
  shared_stock_count: number
  shared_stocks: {
    code: string
    name: string
    target_weight_pct: number | null
    holding_weight_pct: number | null
  }[]
  shared_stock_weight_est_pct: number | null
  shared_bonds: {
    code: string
    name: string
    target_weight_pct: number | null
    holding_weight_pct: number | null
  }[]
  target_report_period: string | null
  holding_report_period: string | null
  report_period_mismatch: boolean
}

export interface DossierPeerItem {
  code: string
  name: string
  share_class: string | null
  fund_category: string
  fund_category_label: string | null
  is_qdii: boolean
  is_held: boolean
  is_target: boolean
  direction_key: string | null
  direction_label: string | null
  benchmark_name: string | null
  fund_size_billion: number | null
  fund_size_date: string | null
  total_annual_fee_pct: number | null
  management_fee_pct: number | null
  custody_fee_pct: number | null
  sales_service_fee_pct: number | null
  tracking_error_pct: number | null
  purchase_status: string | null
  daily_limit_text: string | null
  return_1m_pct: number | null
  return_3m_pct: number | null
  return_1y_pct: number | null
  return_3y_pct: number | null
  max_drawdown_1y_pct: number | null
  max_drawdown_3y_pct: number | null
  manager_name: string | null
  manager_tenure_years: number | null
  duration_clue: string | null
  credit_risk_clue: string | null
  style_drift_label: string | null
  report_period: string | null
  fetched_at: string | null
}

export interface DossierPeerComparison {
  direction_key: string | null
  direction_label: string
  fund_category: string
  is_qdii: boolean
  metric_focus: string[]
  items: DossierPeerItem[]
  takeaways: string[]
  notice: string
}

export interface FundDossierResponse {
  schema_version: 'fund_dossier.v1'
  code: string
  fetched_at: string
  cache_status?: 'hit' | 'fetched' | 'refreshed' | 'stale_fallback'
  stale_fallback?: boolean
  holding_status: {
    is_held: boolean
    holding_id: number | null
  }
  basic: {
    code: string
    name: string
    full_name: string | null
    fund_type_raw: string | null
    fund_category: 'index' | 'active' | 'bond' | 'gold' | 'other'
    fund_category_label: string
    is_qdii: boolean
    is_index: boolean
    is_bond: boolean
    is_gold: boolean
    share_class: string
    currency: string
    direction_key: string
    direction_label: string
    company: string | null
    custodian: string | null
    estab_date: string | null
    risk_level: string | null
    fund_size_billion: number | null
    fund_size_date: string | null
    benchmark_name: string | null
    index_code: string | null
    index_name: string | null
    tracking_error_pct: number | null
    investment_target: string | null
    purchase_status: string | null
    redemption_status: string | null
    daily_limit_yuan: number | null
    daily_limit_text: string | null
    min_purchase_yuan: number | null
    buy_confirm: string | null
    sell_confirm: string | null
    latest_nav: number | null
    nav_date: string | null
    daily_return_pct: number | null
    nav_disclosure_rule: string | null
    provenance: DossierProvenance
  }
  fees: {
    management_fee_pct: number | null
    custody_fee_pct: number | null
    sales_service_fee_pct: number | null
    total_annual_fee_pct: number | null
    purchase_tiers: DossierPurchaseTier[]
    redemption_tiers: DossierRedemptionTier[]
    confirm_rules: Record<string, string>
    trade_amounts: Record<string, string>
    notice: string
    provenance: DossierProvenance
  }
  share_class_comparison: DossierShareClassComparison
  performance_metrics: DossierPeriodMetric[]
  performance_provenance: DossierProvenance
  holdings_disclosure: {
    report_period: string | null
    asset_allocation: {
      report_period: string | null
      stock_pct: number | null
      bond_pct: number | null
      cash_pct: number | null
      fund_pct: number | null
      other_pct: number | null
      net_asset_billion: number | null
    } | null
    top_stocks: DossierTopStock[]
    top_stocks_weight_sum_pct: number | null
    top_bonds: DossierTopBond[]
    etf_penetration: {
      code: string
      name: string
      report_period: string | null
      penetrated: boolean
    } | null
    top_industries: { name: string; weight_pct: number }[]
    industry_report_period: string | null
    region_allocation: {
      report_period: string | null
      scope: string
      note: string
      top10_market_breakdown: { region: string; top10_weight_pct: number }[]
    }
    provenance: DossierProvenance
  }
  managers: {
    name: string
    start_date: string | null
    tenure_days: number | null
    tenure_years: number | null
    tenure_return_pct: number | null
  }[]
  managers_provenance: DossierProvenance
  type_evaluation: {
    primary_category: string
    primary_category_label: string | null
    is_qdii: boolean
    index?: {
      total_annual_fee_pct: number | null
      tracking_error_pct: number | null
      tracking_error_note: string
      fund_size_billion: number | null
      fund_size_date: string | null
      index_code: string | null
      index_name: string | null
      target_etf: { code: string; name: string; report_period: string | null; penetrated: boolean } | null
    }
    active?: {
      lead_manager_name: string | null
      lead_manager_start_date: string | null
      lead_manager_tenure_years: number | null
      lead_manager_return_pct: number | null
      manager_count: number
      return_1y_pct: number | null
      return_3y_pct: number | null
      max_drawdown_1y_pct: number | null
      excess_return_note: string
      style_drift: {
        status: 'stable' | 'moderate_change' | 'shifted' | 'insufficient_data'
        label: string
        quarters_compared: number
        latest_period?: string
        oldest_period?: string
        details: string | null
      }
    }
    bond?: {
      duration_clue: string
      duration_boundary_note: string
      credit_risk_clue: string
      bond_leverage_pct: number | null
      top5_bond_weight_pct: number | null
      top5_rate_bond_weight_pct: number | null
      max_drawdown_1m_pct: number | null
      max_drawdown_1y_pct: number | null
      max_drawdown_3y_pct: number | null
      annualized_volatility_1y_pct: number | null
    }
    gold?: {
      spot_benchmark: string
      tracking_error_pct: number | null
      total_annual_fee_pct: number | null
      fund_size_billion: number | null
      target_etf: { code: string; name: string; report_period: string | null; penetrated: boolean } | null
      spot_tracking_note: string
    }
    qdii?: {
      fx_exposure: string[]
      fx_note: string
      purchase_status: string | null
      redemption_status: string | null
      daily_limit_text: string | null
      buy_confirm: string | null
      sell_confirm: string | null
      limit_notice: string
    }
  }
  market_linkage: FundMarketLinkage | null
  overlap: {
    overall_level: 'high' | 'medium' | 'low' | 'none' | 'unknown'
    overall_label: string
    checked_holding_count: number
    missing_dossier_count: number
    missing_dossier_codes: string[]
    matches: DossierOverlapMatch[]
    basis_note: string
  }
  peer_comparison: DossierPeerComparison
  notices: string[]
  warnings: string[]
}

export interface FundDossiersSyncResponse {
  total: number
  refreshed_count: number
  cached_count: number
  failed_count: number
  refreshed_codes: string[]
  cached_codes: string[]
  failures: { code: string; error: string }[]
}

export interface DecisionCoolingOff {
  active: boolean
  until: string | null
  first_confirmation_date: string | null
  coverage_ready: boolean
  has_holdings: boolean
}

export interface DecisionRuleSettings {
  discipline: Record<'cash_floor' | 'single_pct' | 'tech_qdii_pct' | 'qdii_pct' | 'cn_equity_pct' | 'hk_theme_pct' | 'one_time_budget' | 'monthly_budget', string>
  strategy: Record<'trial_budget' | 'batch_target' | 'batch_min' | 'monthly_recurring' | 'recurring_daily' | 'monthly_extra', string> & {
    batch_gap: number
    allow_cn_buy: boolean
    targets: Record<string, [string, string]>
  }
  drop_5d_pct: string
  drawdown_20d_pct: string
  cooling_days: number
}

export interface DecisionRuleHistory {
  id: number
  state: 'active' | 'pending_effective' | 'superseded'
  reason: string
  created_at: string
  effective_at: string | null
}

export interface DecisionRuleVersion extends DecisionRuleHistory {
  settings: DecisionRuleSettings
}

export interface DecisionRuleState {
  defaults: DecisionRuleSettings
  active: DecisionRuleVersion | null
  pending: DecisionRuleVersion | null
  history: DecisionRuleHistory[]
  cooling_off: DecisionCoolingOff
}

export interface DecisionRuleChange {
  settings: DecisionRuleSettings
  reason: string
  base_version_id: number | null
  confirm_discipline: boolean
  confirm_review: boolean
}

export interface DecisionCandidate {
  status: 'action' | 'wait' | 'missing_data'
  kind: string
  reason: string
  review_date: string
  fund_code: string | null
  fund_name: string | null
  share_class?: string | null
  codes?: string[]
  amount?: string
  shares?: string
  recurring_note?: string | null
  fee?: string | null
  net?: string | null
  limits?: Record<string, string | null>
  timing?: {
    payment_deduction_date?: string | null
    effective_trade_date?: string | null
    submit_deadline?: string | null
    estimated_confirm_date?: string | null
    estimated_confirm_note?: string | null
    estimated_arrival_note?: string | null
    estimated_arrival_date?: string | null
  }
  comparison?: DossierPeerComparison
  after_over_limit?: string[]
}

export interface DecisionReport {
  id: string
  as_of: string
  valid_until: string
  expired: boolean
  expired_reason: string | null
  rule_version_number: number | null
  cooling_off_state: DecisionCoolingOff
  status: DecisionCandidate['status']
  primary: DecisionCandidate
  companion: DecisionCandidate | null
  candidates: DecisionCandidate[]
  cash: PortfolioCashLedger
  comparisons: Record<string, PortfolioScenarioItem>
  holdings: { code: string; name: string; nav_date: string | null; amount: string | number | null; direction: string }[]
  allocation: PortfolioAllocationSummary
  markets: PortfolioMarketSection[]
  market_links: { code: string; symbol: string; name: string; trade_date: string; quoted_at: string; reason: string }[]
  evidence: Record<string, PortfolioEvidenceItem>
  answers: Record<'salary' | 'alternative' | 'partial', string>
}

export type DecisionReportSummary = Pick<DecisionReport, 'id' | 'as_of' | 'expired' | 'status'>

export interface DecisionTracking {
  report_id: string | null
  as_of: string | null
  scope: 'portfolio' | 'transaction'
  suggestion: DecisionCandidate | null
  operations: Omit<JournalEntry, 'created_at' | 'updated_at' | 'nav_date_evidence' | 'tags'>[]
  operation_count: number
  total_fees: string | null
  fee_difference: string | null
  amount_difference: string | null
  cash_minimum: Record<'hold' | 'suggested' | 'actual', string | null>
  from_date: string
  through_date: string | null
  valuation_points: number
  results: Partial<Record<'hold' | 'suggested' | 'actual', { profit: string; return_pct: string; drawdown_pct: string }>>
  gaps: string[]
}

export type ProfitCalendarCoverageStatus = 'complete' | 'partial' | 'none'
export type ProfitCalendarDateBasis = 'disclosure_date' | 'nav_date'

export interface ProfitCalendarUnconfirmedHolding {
  code: string
  name: string
  amount: string
  status: string
  reason: string
}

export interface ProfitCalendarAccountCoverage {
  total_holdings: number
  verified_holdings: number
  unconfirmed_count: number
  verified_amount: string
  total_amount: string
  verified_amount_pct: string
  unconfirmed_holdings: ProfitCalendarUnconfirmedHolding[]
  account_curve_ready: boolean
  account_curve_note: string
}

export interface ProfitCalendarFundItem {
  code: string
  name: string
  daily_profit: string
  return_pct: string | null
  nav_date: string
  previous_nav_date: string | null
  nav: string | null
  amount: string | null
  first_seen_date: string | null
  is_delayed_disclosure: boolean
}

export interface ProfitCalendarDay {
  date: string
  nav_date: string
  verified_profit: string
  verified_count: number
  total_holdings: number
  coverage_status: ProfitCalendarCoverageStatus
  has_delayed_disclosure: boolean
  items: ProfitCalendarFundItem[]
}

export interface ProfitCalendarMonthSummary {
  month: string
  verified_profit: string | null
  recorded_days: number
  positive_days: number
  negative_days: number
  flat_days: number
  min_covered_holdings: number
  max_covered_holdings: number
  total_holdings: number
  coverage_status: ProfitCalendarCoverageStatus
  return_rate: string | null
}

export interface ProfitCalendarResponse {
  as_of_date: string
  date_basis: ProfitCalendarDateBasis
  scope: 'fund_holdings_only'
  month: string
  year: number
  unattributed_records: number
  account_coverage: ProfitCalendarAccountCoverage
  month_summary: ProfitCalendarMonthSummary
  days: ProfitCalendarDay[]
  months: ProfitCalendarMonthSummary[]
  available_months: string[]
  available_years: number[]
}
