import assert from 'node:assert/strict'
import { holdingProfitSource, holdingProfitSummary } from '../src/shared/holdingProfit.ts'
import { executionLabel, trackingScenarios } from '../src/shared/journalTracking.ts'
import { signedCompactMoney } from '../src/shared/formatters.ts'

const unknown = { holding_profit: null }
const zero = { holding_profit: 0, cost: 100, holding_profit_amount_source: 'cost_measurement' }
const cash = { is_cash_asset: true, holding_profit: null }
const empty = holdingProfitSummary([unknown, cash], null)
assert.equal(signedCompactMoney(empty.amount), '—')
assert.equal(empty.coverage, '已知 0/1 只')
assert.equal(signedCompactMoney(holdingProfitSummary([cash], null).amount), '—')
const flat = holdingProfitSummary([zero, cash], 0)
assert.equal(signedCompactMoney(flat.amount), '0.00')
assert.equal(flat.rate, 0)
assert.equal(flat.coverage, undefined)
const snapshot = Object.freeze({
  holding_profit: -25.37, holding_profit_amount_source: 'imported_snapshot',
  profit_snapshot_date: '2026-12-10', profit_source: '支付宝持有截图 2026-12-10', cost: 1200.72,
})
assert.deepEqual(holdingProfitSummary([snapshot, zero, unknown, cash], -25.37),
  { amount: -25.37, coverage: '已知 2/3 只', rate: null })
assert.equal(holdingProfitSource(snapshot), '支付宝持有截图 2026-12-10\n登记成本 ¥1,200.72（来源未记录）')
assert.match(holdingProfitSource({ ...snapshot, profit_source: null }), /导入快照 2026-12-10/)
assert.equal(holdingProfitSource(unknown), '')

assert.equal(executionLabel('different', null), '独立操作')
assert.equal(executionLabel('different', 'linked'), '未按建议')
assert.equal(executionLabel('partial', 'linked'), '部分按建议')
assert.equal(executionLabel(null, null), '未登记执行情况')
const missing = { report_id: 'linked', valuation_points: 0, cash_minimum: { hold: '0.00' } }
assert.deepEqual(trackingScenarios(missing), ['hold'])
assert.deepEqual(trackingScenarios({ ...missing, report_id: null }), [])
assert.deepEqual(trackingScenarios({ ...missing, valuation_points: 2 }), ['suggested', 'actual', 'hold'])
assert.deepEqual(trackingScenarios({ ...missing, valuation_points: 2, report_id: null }), ['actual', 'hold'])
