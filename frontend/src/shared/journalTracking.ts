import type { DecisionTracking, JournalFacts } from '@/api/types'

const executionLabels = { as_suggested: '按建议', partial: '部分按建议', different: '未按建议' }
// 日记沿用 different 编码。跟踪明细不带 decision_id，由整份回放的 report_id 区分。
export function executionLabel(execution: JournalFacts['execution'], decisionId: JournalFacts['decision_id']) {
  if (!execution) return '未登记执行情况'
  if (execution === 'different' && !decisionId) return '独立操作'
  return executionLabels[execution]
}

const scenarios = ['suggested', 'actual', 'hold'] as const
export function trackingScenarios(result: DecisionTracking | null) {
  if (!result) return []
  return scenarios.filter(key => (key !== 'suggested' || result.report_id)
    && (result.valuation_points > 0 || (result.report_id && result.cash_minimum[key] != null)))
}
