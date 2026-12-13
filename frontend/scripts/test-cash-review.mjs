import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createContext, runInContext } from 'node:vm'
import { setTimeout as wait } from 'node:timers/promises'
import { computed, effectScope, nextTick, ref, shallowRef } from 'vue'
import ts from 'typescript'
import { useReportExpiry } from '../src/shared/reportExpiry.ts'

const scope = effectScope()
const report = ref(null)
const expired = scope.run(() => useReportExpiry(report))
const snapshot = { expired: false, server_time: '2026-12-02T06:59:59.999Z', valid_until: '2026-12-02T07:00:00Z' }
report.value = snapshot
await nextTick()
assert.equal(expired.value, false)
await wait(10)
assert.equal(expired.value, true)
report.value = { ...snapshot, server_time: '2026-12-02T06:50:00Z' }
await nextTick()
assert.equal(expired.value, false)
report.value = { ...report.value, expired: true }
await nextTick()
assert.equal(expired.value, true)
report.value = { expired: false, server_time: '2026-12-02T07:00:00Z', valid_until: '2027-02-02T07:00:00Z' }
await nextTick()
await wait(10)
assert.equal(expired.value, false)
report.value = { expired: false, server_time: '2026-12-02T07:00:00Z', valid_until: 'invalid-date' }
await nextTick()
assert.equal(expired.value, false)

// 执行快捷现金表单的真实加载和提交逻辑，只截取待发送的请求。
const source = readFileSync(new URL('../src/components/TodayDecisionDrawer.vue', import.meta.url), 'utf8')
const setup = source.match(/<script setup lang="ts">([\s\S]*?)<\/script>/)[1]
const ast = ts.createSourceFile('drawer.ts', setup, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS)
const script = ts.transpile(ast.statements.filter(node => !ts.isImportDeclaration(node))
  .map(node => node.getFullText(ast)).join(''), { target: ts.ScriptTarget.ESNext })
const saved = []
let profile
const context = createContext({
  computed, ref, shallowRef, useReportExpiry, defineEmits: () => () => {}, defineExpose() {},
  beijingDateISO: () => '2026-12-02', newIdempotencyKey: () => 'test',
  fetchDecisionRules: async () => null,
  generateDecision: async () => ({
    status: 'missing_data', primary: { kind: 'cash' }, expired: false,
    valid_until: new Date(Date.now() + 60000).toISOString(),
  }),
  fetchPortfolioProfile: async () => {
    if (!profile) throw new Error('profile unavailable')
    return profile
  },
  savePortfolioProfile: async value => saved.push(value),
})
scope.run(() => runInContext(script, context))
const drawer = runInContext('({ openDecision, submitQuickCash, quickCash, error })', context)
await drawer.openDecision()
assert.ok(drawer.error.value)
drawer.quickCash.value = '100'
await drawer.submitQuickCash()
assert.equal(saved.length, 0)

profile = {
  starting_cash: '11000', cash_verified_at: '2026-12-01', cash_floor: '9000', updated_at: 'version-1',
  cash_events: [{ id: 'living' }], recurring_plans: [{ id: 'plan' }], channel_conditions: [], action_intents: [],
  one_time_budget: '3000', monthly_extra_budget: '1000', used_monthly_budget: '500',
}
await drawer.openDecision()
drawer.quickCash.value = '12000'
await drawer.submitQuickCash()
assert.equal(saved.length, 1)
assert.equal(saved[0].starting_cash, '12000.00')
assert.equal(saved[0].expected_updated_at, profile.updated_at)
for (const key of ['recurring_plans', 'cash_events', 'one_time_budget', 'monthly_extra_budget', 'used_monthly_budget']) {
  assert.equal(JSON.stringify(saved[0][key]), JSON.stringify(profile[key]))
}
scope.stop()
console.log('Cash review: report expiry, failed profile reads and budget preservation passed')
