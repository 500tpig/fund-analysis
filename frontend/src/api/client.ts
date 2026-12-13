import type {
  DailyBriefReport,
  DailyBriefSummary,
  DecisionReport,
  DecisionReportSummary,
  DecisionRuleChange,
  DecisionRuleState,
  DecisionTracking,
  DossierPeerComparison,
  FundDossierResponse,
  FundDossiersSyncResponse,
  JournalEntry,
  JournalFacts,
  UnitNavPoint,
  PortfolioAnalysisReport,
  PortfolioFundingProfile,
  PortfolioReportSummary,
  ProfitCalendarDateBasis,
  ProfitCalendarResponse,
  AnalysisReport,
  AnalysisReportSummary,
  AnalysisTopic,
  FundsRefreshResponse,
  FundsResponse,
  FundPerformanceResponse,
  FundSearchResponse,
  HoldingPayload,
  HoldingUpdatePayload,
  HoldingsResponse,
  HoldingsEntryConfirmResponse,
  HoldingsEntryItem,
  HoldingsEntryMode,
  HoldingsEntryPreviewResponse,
  HoldingsEntryRecognizeResponse,
  IntradayCurveResponse,
  MarketHistoryResponse,
  OfficialDailyProfitResponse,
  PortfolioRiskResponse,
  SimulationAccount,
  SimulationAccountsResponse,
  SimulationComparison,
  SimulationMetrics,
  SimulationOrderDetail,
  SimulationOrdersResponse,
  SimulationPosition,
  SimulationRunDetail,
  SimulationRunsResponse,
} from './types'

async function requestJson<T>(input: RequestInfo | URL, init?: RequestInit): Promise<T> {
  const response = await fetch(input, init)
  const payload = await response.json().catch(() => null) as unknown
  if (!response.ok) {
    throw new Error(errorDetail(payload) ?? `请求失败（${response.status}）`)
  }
  return payload as T
}

function translateValidationIssue(issue: { msg?: unknown; loc?: unknown }): string {
  const raw = typeof issue.msg === 'string' ? issue.msg.trim() : ''
  if (!raw) return '输入格式有误，请检查后重试'
  const cleaned = raw.replace(/^Value error,\s*/i, '')
  if (/[\u4e00-\u9fff]/.test(cleaned)) return cleaned
  if (/valid decimal|valid number/i.test(cleaned)) return '请输入合法数字'
  if (/match pattern.*decision_/i.test(cleaned)) return '关联建议编号格式有误（需以 decision_ 开头）'
  if (/match pattern/i.test(cleaned)) return '输入格式不符合要求，请检查位数或格式'
  if (/field required/i.test(cleaned)) return '请填写必填项'
  if (/greater than or equal|greater than/i.test(cleaned)) return '输入数值过小，请检查范围'
  if (/less than or equal|less than/i.test(cleaned)) return '输入数值超出上限，请检查范围'
  if (/valid date|date_from_datetime/i.test(cleaned)) return '日期格式须为 YYYY-MM-DD'
  return cleaned
}

function errorDetail(payload: unknown): string | null {
  if (!payload || typeof payload !== 'object' || !('detail' in payload)) return null
  const detail = (payload as { detail: unknown }).detail
  // 模拟接口返回 {code, message, fields}；其余接口仍是字符串。
  if (detail && typeof detail === 'object' && 'message' in detail) {
    return String((detail as { message: unknown }).message)
  }
  if (Array.isArray(detail)) {
    return detail.map(issue => translateValidationIssue(issue as { msg?: unknown; loc?: unknown })).join('；')
  }
  return String(detail).replace(/^Value error,\s*/i, '')
}

export function fetchHoldings(): Promise<HoldingsResponse> {
  return requestJson('/api/holdings')
}

export function createHolding(payload: HoldingPayload): Promise<{ id: number }> {
  return requestJson('/api/holdings', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function updateHolding(id: number, payload: HoldingUpdatePayload): Promise<{ id: number }> {
  return requestJson(`/api/holdings/${id}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function deleteHolding(id: number): Promise<{ id: number; deleted: boolean }> {
  return requestJson(`/api/holdings/${id}`, { method: 'DELETE' })
}

export function fetchFunds(): Promise<FundsResponse> {
  return requestJson('/api/funds')
}

export function refreshFunds(): Promise<FundsRefreshResponse> {
  return requestJson('/api/funds/refresh', { method: 'POST' })
}

export function fetchFundPerformance(
  code: string,
  range: FundPerformanceResponse['range'],
  benchmark: string = '',
): Promise<FundPerformanceResponse> {
  const params = new URLSearchParams({ range })
  if (benchmark) params.set('benchmark', benchmark)
  return requestJson(
    `/api/funds/${encodeURIComponent(code)}/performance?${params.toString()}`,
  )
}

export function fetchMarketHistory(
  symbol: string,
  range: MarketHistoryResponse['range'],
  compare: string = '',
): Promise<MarketHistoryResponse> {
  const params = new URLSearchParams({ range })
  if (compare && compare !== symbol) params.set('compare', compare)
  return requestJson(
    `/api/market-quotes/${encodeURIComponent(symbol)}/history?${params.toString()}`,
  )
}

export function fetchFundIntradayCurve(code: string): Promise<IntradayCurveResponse> {
  return requestJson(`/api/funds/${encodeURIComponent(code)}/intraday-curve`)
}

export function fetchFundOfficialProfit(code: string): Promise<OfficialDailyProfitResponse> {
  return requestJson(`/api/funds/${encodeURIComponent(code)}/official-profit`)
}

export function fetchPortfolioRisk(
  range: FundPerformanceResponse['range'] = '1y',
): Promise<PortfolioRiskResponse> {
  const params = new URLSearchParams({ range })
  return requestJson(`/api/funds/portfolio-risk?${params.toString()}`)
}

export function searchFunds(query: string, limit = 8): Promise<FundSearchResponse> {
  const params = new URLSearchParams({ q: query, limit: String(limit) })
  return requestJson(`/api/funds/search?${params.toString()}`)
}

export function fetchFundDossier(
  code: string,
  compareCodes: string[] = [],
): Promise<FundDossierResponse> {
  const params = new URLSearchParams()
  if (compareCodes.length) params.set('compare', compareCodes.join(','))
  const qs = params.toString()
  return requestJson(`/api/funds/${encodeURIComponent(code)}/dossier${qs ? `?${qs}` : ''}`)
}

export function refreshFundDossier(
  code: string,
  compareCodes: string[] = [],
): Promise<FundDossierResponse> {
  const params = new URLSearchParams()
  if (compareCodes.length) params.set('compare', compareCodes.join(','))
  const qs = params.toString()
  return requestJson(`/api/funds/${encodeURIComponent(code)}/dossier/refresh${qs ? `?${qs}` : ''}`, {
    method: 'POST',
  })
}

export function syncFundDossiers(
  options: { codes?: string[]; force?: boolean } = {},
): Promise<FundDossiersSyncResponse> {
  return requestJson('/api/funds/dossiers/sync', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(options),
  })
}

export function compareFunds(codes: string[]): Promise<{
  codes: string[]
  comparison: DossierPeerComparison
  failures: { code: string; error: string }[]
}> {
  const params = new URLSearchParams({ codes: codes.join(',') })
  return requestJson(`/api/funds/compare?${params.toString()}`)
}

export function recognizeHoldings(
  images: File[],
  signal?: AbortSignal,
): Promise<HoldingsEntryRecognizeResponse> {
  const form = new FormData()
  for (const image of images) form.append('images', image)
  return requestJson('/api/holdings/entry/recognize', { method: 'POST', body: form, signal })
}

export function previewHoldingsEntry(
  mode: HoldingsEntryMode,
  items: HoldingsEntryItem[],
): Promise<HoldingsEntryPreviewResponse> {
  return requestJson('/api/holdings/entry/preview', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mode, items }),
  })
}

export function confirmHoldingsEntry(payload: {
  preview_version: string
  mode: HoldingsEntryMode
  items: HoldingsEntryItem[]
  confirm_remove: boolean
  remove_codes: string[]
}): Promise<HoldingsEntryConfirmResponse> {
  return requestJson('/api/holdings/entry/confirm', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function fetchSimulationAccounts(): Promise<SimulationAccountsResponse> {
  return requestJson('/api/simulation/accounts')
}

export function createSimulationAccount(idempotencyKey: string): Promise<SimulationAccount> {
  return requestJson('/api/simulation/accounts', {
    method: 'POST',
    headers: { 'Idempotency-Key': idempotencyKey },
  })
}

export function fetchSimulationAccount(id: string): Promise<SimulationAccount> {
  return requestJson(`/api/simulation/accounts/${encodeURIComponent(id)}`)
}

export function fetchSimulationPositions(id: string): Promise<{ items: SimulationPosition[] }> {
  return requestJson(`/api/simulation/accounts/${encodeURIComponent(id)}/positions`)
}

export function fetchSimulationOrders(
  id: string,
  options: { cursor?: string | null; limit?: number; status?: string[] } = {},
): Promise<SimulationOrdersResponse> {
  const params = new URLSearchParams({ limit: String(options.limit ?? 20) })
  if (options.cursor) params.set('cursor', options.cursor)
  if (options.status?.length) params.set('status', options.status.join(','))
  return requestJson(`/api/simulation/accounts/${encodeURIComponent(id)}/orders?${params.toString()}`)
}

export function fetchSimulationOrder(id: string): Promise<SimulationOrderDetail> {
  return requestJson(`/api/simulation/orders/${encodeURIComponent(id)}`)
}

export function fetchSimulationRuns(
  id: string,
  options: { cursor?: string | null; limit?: number } = {},
): Promise<SimulationRunsResponse> {
  const params = new URLSearchParams({ limit: String(options.limit ?? 20) })
  if (options.cursor) params.set('cursor', options.cursor)
  return requestJson(`/api/simulation/accounts/${encodeURIComponent(id)}/runs?${params.toString()}`)
}

export function fetchSimulationRun(runId: string): Promise<SimulationRunDetail> {
  return requestJson(`/api/simulation/runs/${encodeURIComponent(runId)}`)
}

export function fetchSimulationMetrics(id: string): Promise<SimulationMetrics> {
  return requestJson(`/api/simulation/accounts/${encodeURIComponent(id)}/metrics`)
}

/** 暂停/恢复只改本账户状态，不触发下单；服务端按 expected_version 校验并发。 */
export function setSimulationPause(
  id: string,
  action: 'pause' | 'resume',
  expectedVersion: number,
  idempotencyKey: string,
): Promise<SimulationAccount> {
  return requestJson(`/api/simulation/accounts/${encodeURIComponent(id)}/${action}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Idempotency-Key': idempotencyKey },
    body: JSON.stringify({ expected_version: expectedVersion }),
  })
}

const analysisPath = (id: string) => `/api/simulation/analysis/${encodeURIComponent(id)}`

export function fetchAnalysisReports(id: string): Promise<{ items: AnalysisReportSummary[] }> {
  return requestJson(analysisPath(id))
}

export function fetchAnalysisReport(id: string, reportId: string): Promise<AnalysisReport> {
  return requestJson(`${analysisPath(id)}/${encodeURIComponent(reportId)}`)
}

export function submitAnalysis(id: string, key: string, input: { code: string | null } |
  { reportId: string; topic: AnalysisTopic }): Promise<AnalysisReport> {
  const path = analysisPath(id)
  const followUp = 'reportId' in input
  return requestJson(followUp ? `${path}/${encodeURIComponent(input.reportId)}/follow-up` : path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key },
    body: JSON.stringify(followUp ? { topic: input.topic } : input),
  })
}

const comparisonPath = '/api/simulation/comparison'

export function fetchSimulationComparison(): Promise<SimulationComparison> {
  return requestJson(comparisonPath)
}

export function setComparisonPause(
  side: 'fixed' | 'ai',
  action: 'pause' | 'resume',
  expectedVersion: number,
  idempotencyKey: string,
): Promise<SimulationAccount> {
  return requestJson(`${comparisonPath}/${side}/${action}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Idempotency-Key': idempotencyKey },
    body: JSON.stringify({ expected_version: expectedVersion }),
  })
}

export function fetchJournal() {
  return requestJson<{ items: JournalEntry[] }>('/api/personal-operations')
}

export function saveJournal(data: JournalFacts, confirmed: boolean, original: JournalEntry | null) {
  const url = '/api/personal-operations' + (original ? `/${original.id}` : '')
  return requestJson<{ id: number }>(url, {
    method: original ? 'PUT' : 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...data, confirmed, expected_updated_at: original?.updated_at }),
  })
}

export function removeJournal(entry: JournalEntry) {
  const query = new URLSearchParams({ expected_updated_at: entry.updated_at })
  return requestJson<{ id: number }>(`/api/personal-operations/${entry.id}?${query}`, { method: 'DELETE' })
}

export function fetchUnitNavHistory(code: string, start: string, end: string) {
  const query = new URLSearchParams({ start, end })
  return requestJson<{ code: string; points: UnitNavPoint[] }>(`/api/funds/${code}/unit-nav-history?${query}`)
}

const portfolioAnalysisPath = '/api/portfolio-analysis'

export function fetchPortfolioProfile(): Promise<PortfolioFundingProfile> {
  return requestJson(`${portfolioAnalysisPath}/profile`)
}

export function fetchProfitCalendar(params?: {
  month?: string
  year?: number
  date_basis?: ProfitCalendarDateBasis
}): Promise<ProfitCalendarResponse> {
  const query = new URLSearchParams()
  if (params?.month) query.set('month', params.month)
  if (params?.year !== undefined) query.set('year', String(params.year))
  if (params?.date_basis) query.set('date_basis', params.date_basis)
  const qs = query.toString()
  return requestJson(`${portfolioAnalysisPath}/profit-calendar${qs ? `?${qs}` : ''}`)
}

export function savePortfolioProfile(
  payload: Omit<PortfolioFundingProfile, 'exists' | 'updated_at'> & { expected_updated_at: string | null },
): Promise<PortfolioFundingProfile> {
  return requestJson(`${portfolioAnalysisPath}/profile`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function fetchPortfolioReports(): Promise<{ items: PortfolioReportSummary[] }> {
  return requestJson(`${portfolioAnalysisPath}/reports`)
}

export function generatePortfolioReport(
  idempotencyKey: string,
  note?: string | null,
): Promise<PortfolioAnalysisReport> {
  return requestJson(`${portfolioAnalysisPath}/reports`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Idempotency-Key': idempotencyKey,
    },
    body: JSON.stringify(note ? { note } : {}),
  })
}

export function fetchPortfolioReport(reportId: string): Promise<PortfolioAnalysisReport> {
  return requestJson(`${portfolioAnalysisPath}/reports/${encodeURIComponent(reportId)}`)
}

const dailyBriefReportsPath = `${portfolioAnalysisPath}/daily-brief/reports`

export function fetchDailyBriefs(): Promise<{ items: DailyBriefSummary[] }> {
  return requestJson(dailyBriefReportsPath)
}

export function generateDailyBrief(
  key: string,
  codes: string[] | null,
): Promise<DailyBriefReport> {
  return requestJson(dailyBriefReportsPath, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key },
    body: JSON.stringify({ fund_codes: codes }),
  })
}

export function fetchDailyBrief(id: string): Promise<DailyBriefReport> {
  return requestJson(`${dailyBriefReportsPath}/${encodeURIComponent(id)}`)
}

const decisionPath = `${portfolioAnalysisPath}/decision`

export function generateDecision(key: string): Promise<DecisionReport> {
  return requestJson(`${decisionPath}/reports`, {
    method: 'POST',
    headers: { 'Idempotency-Key': key },
  })
}

export function fetchDecisions(): Promise<{ items: DecisionReportSummary[] }> {
  return requestJson(`${decisionPath}/reports`)
}

export function fetchDecision(id: string): Promise<DecisionReport> {
  return requestJson(`${decisionPath}/reports/${encodeURIComponent(id)}`)
}

export function fetchDecisionTracking(id: string, action: 'primary' | 'companion'): Promise<DecisionTracking> {
  return requestJson(`${decisionPath}/reports/${encodeURIComponent(id)}/tracking?action=${action}`)
}

export function fetchOperationTracking(id: number): Promise<DecisionTracking> {
  return requestJson(`${decisionPath}/operations/${id}/tracking`)
}

export function fetchDecisionRules(): Promise<DecisionRuleState> {
  return requestJson(`${decisionPath}/rules`)
}

export function saveDecisionRules(payload: DecisionRuleChange): Promise<{ id: number }> {
  return requestJson(`${decisionPath}/rules`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function confirmDecisionRules(version: number): Promise<{ id: number }> {
  return requestJson(`${decisionPath}/rules/${version}/confirm`, { method: 'POST' })
}
