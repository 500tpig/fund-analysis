// node --experimental-strip-types scripts/check-daily-report.mjs
import assert from 'node:assert/strict'
import { computeAllocationRows, computeContributionBatches, validateDailyReport } from '../src/prototype/daily/reportModel.ts'

const date = '2026-01-01'
const time = date + 'T10:00:00+08:00'
const codes = ['000001', '000002']
const report = {
  version: 'daily-report.v1', reportDate: date, snapshotAt: time,
  account: {
    bookTotal: 30, basis: '测试',
    holdings: codes.map((code, i) => ({ code, name: code, direction: code, amount: 10 + i * 10, basisDate: date })),
    allocation: codes.map((key, i) => ({
      key, label: key, amount: 10 + i * 10, weightPct: i ? 66.67 : 33.33, targetPct: [0, 100], limitPct: 30,
    })),
    contributions: [{
      kind: 'today', ratePct: -10, date, scope: '测试', coveredBookAmount: 10, coveragePct: 33.33, subtotal: -1,
      items: [{ code: codes[0], amount: -1, returnPct: null, status: 'estimate', returnDate: date, observedAt: time, source: '测试' }],
    }],
    limits: { singlePct: 100, qdiiPct: 100 }, tasks: [],
    rules: { version: 'v1', calculatedAt: time, validUntil: time, coverageReady: false, coolingStatus: 'unknown' },
  },
  market: { eventBasis: '测试', quotes: [], events: [] },
  analysis: { verdict: '测试', changes: [{ codes: [codes[0]], reason: 'movement', text: '测试' }] },
}

const original = validateDailyReport(report)
assert.deepEqual(original.errors, [])
assert.equal(computeAllocationRows(original.data)[0].status, 'exceeds_limit')
assert.equal(computeContributionBatches(original.data)[0].uncoveredAmount, 20)

function rejects(field, change) {
  const copy = structuredClone(report)
  change(copy.account, copy.account.contributions[0], copy)
  const result = validateDailyReport(copy)
  assert.equal(result.ok, false, field)
  assert.equal(result.data, undefined)
  assert.ok(result.errors.some(error => error.includes(field)), field)
}

rejects('contributions', (a, b) => a.contributions.push(b))
rejects('kind', (_, b) => b.kind = 'reference')
rejects('status', (_, b) => b.kind = 'latest_official')
rejects('observedAt', (_, b) => delete b.items[0].observedAt)
rejects('bookTotal', a => a.bookTotal += 0.01)
rejects('subtotal', (_, b) => b.subtotal = 9999)
rejects('coveredBookAmount', (_, b) => b.coveredBookAmount += 0.01)
rejects('coveragePct', (_, b) => b.coveragePct = 100)
rejects('allocation[0].amount', a => a.allocation[0].amount += 0.01)
rejects('weightPct', a => a.allocation[0].weightPct = 25)
rejects('重复基金代码', (_, b) => b.items.push(b.items[0]))
rejects('重复基金代码', a => a.holdings.push(a.holdings[0]))
rejects('缺少对应方向', a => a.allocation.pop())
rejects('items', (_, b) => b.items[0].code = '999999')
rejects('analysis.changes', (_, b, r) => r.analysis.changes[0].codes = ['999999'])

const batch = report.account.contributions[0]
batch.items.push({ code: codes[1], amount: 1.1, returnPct: null, status: 'measured', returnDate: date })
Object.assign(batch, { coveredBookAmount: 30, coveragePct: 100, subtotal: 0.1 })
const [full] = computeContributionBatches(validateDailyReport(report).data)
assert.equal(full.kindLabel, '今日变动')
assert.equal(full.uncoveredCount, 0)
