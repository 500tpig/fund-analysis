<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  fetchDecision, fetchDecisionTracking, fetchJournal, fetchOperationTracking, fetchPortfolioProfile,
  removeJournal, saveJournal, searchFunds,
} from '@/api/client'
import type { DecisionTracking, JournalEntry, JournalFacts, PortfolioFundingProfile } from '@/api/types'
import { formatBeijingDateTimeWithYear } from '@/shared/formatters'
import Button from './ui/Button.vue'
import Drawer from './ui/Drawer.vue'
import WorkbenchPageHeader from './WorkbenchPageHeader.vue'
import JournalHistory from './JournalHistory.vue'

const empty = (): JournalFacts => ({
  code: '', name: '', side: 'buy', applied_on: null, nav_date: null, nav_date_evidence: null,
  confirmed_on: null, received_on: null, paid_amount: null, received_amount: null, shares: null,
  reason: null, tags: [],
  requested_amount: null, redemption_gross: null, fee: null, confirmed_nav: null, voucher_ref: null,
  decision_id: null, decision_action: 'primary', execution: null, budget_source: null, cash_event_id: null,
  cash_in_starting_balance: null, channel_pending_included: false, channel_usage_included: null, recurring_plan_id: null,
})
const rows = ref<JournalEntry[]>([])
const query = ref('')
const visible = computed(() => rows.value.filter(row => (row.code + row.name).includes(query.value.trim())))
const screen = ref<'detail' | 'edit' | 'delete' | 'tracking' | null>(null)
const original = ref<JournalEntry | null>(null)
const form = ref(empty())
const tagText = ref('')
const checked = ref(false)
const busy = ref(false)
const listError = ref('')
const error = ref('')
const loading = ref(true)
const history = ref(false)
const route = useRoute()
const profile = ref<PortfolioFundingProfile | null>(null)
const tracking = ref<DecisionTracking | null>(null)
const trackingBusy = ref(false)
let trackingVersion = 0
const hits = ref<{code: string; name: string}[]>([])
let searchVersion = 0
const dateFields = [
  ['applied_on', '申请日'], ['nav_date', '净值归属日'], ['confirmed_on', '确认日'], ['received_on', '到账日'],
] as const
const direction = (side: string) => side === 'buy' ? '买入' : '卖出'
function cashText(entry: JournalEntry) {
  const amount = entry.side === 'buy' ? entry.paid_amount : entry.received_amount
  return amount === null ? '金额待补' : amount + ' 元'
}
const message = (e: unknown) => e instanceof Error ? e.message : '请求失败'
const money = (amount: string | undefined | null) => amount == null ? '待核对' : `${amount} 元`
const executionLabels = { as_suggested: '按建议', partial: '部分按建议', different: '未按建议' }
const scenarioLabels = { suggested: '按原建议', actual: '实际做法', hold: '维持现状' }
const scenarios = ['suggested', 'actual', 'hold'] as const
const cashEvents = computed(() => (profile.value?.cash_events ?? []).filter(event =>
  event.category === (form.value.side === 'buy' ? 'pending_purchase' : 'pending_redemption')
  && (!event.fund_code || event.fund_code === form.value.code) && event.recurrence !== 'monthly',
))
const recurringPlans = computed(() => (profile.value?.recurring_plans ?? []).filter(plan =>
  plan.fund_code === form.value.code && plan.status === 'active' && plan.frequency !== 'period_remaining',
))

async function load() {
  try {
    rows.value = (await fetchJournal()).items
    listError.value = ''
  } catch (e) { listError.value = message(e) }
  finally { loading.value = false }
}
onMounted(load)
const selectedNav = ref('')
function detail(row: JournalEntry, nav = '') {
  trackingVersion++
  tracking.value = null
  trackingBusy.value = false
  selectedNav.value = nav
  original.value = row
  history.value = false
  error.value = ''
  screen.value = 'detail'
}
function edit(row: JournalEntry | null) {
  searchVersion++
  trackingVersion++
  tracking.value = null
  trackingBusy.value = false
  original.value = row
  form.value = { ...empty(), ...row }
  form.value.decision_action ||= 'primary'
  tagText.value = row?.tags.join('，') ?? ''
  hits.value = []
  checked.value = false
  error.value = ''
  screen.value = 'edit'
  void fetchPortfolioProfile().then(value => { profile.value = value }).catch(cause => { error.value = message(cause) })
}

async function readTracking(pending: Promise<DecisionTracking>) {
  const version = ++trackingVersion
  trackingBusy.value = true
  tracking.value = null
  error.value = ''
  try {
    const value = await pending
    if (version === trackingVersion) tracking.value = value
  } catch (cause) {
    if (version === trackingVersion) error.value = message(cause)
  } finally {
    if (version === trackingVersion) trackingBusy.value = false
  }
}

watch(() => [route.query.decision, route.query.action, route.query.track], async ([id, action, track]) => {
  if (typeof id !== 'string' || (action !== 'primary' && action !== 'companion')) return
  if (track === '1') {
    screen.value = 'tracking'
    await readTracking(fetchDecisionTracking(id, action))
    return
  }
  edit(null)
  const version = trackingVersion
  try {
    const report = await fetchDecision(id)
    if (version !== trackingVersion) return
    const choice = report[action]
    if (!choice) return
    Object.assign(form.value, {
      code: choice.fund_code ?? '', name: choice.fund_name ?? '', side: choice.kind === 'sell' ? 'sell' : 'buy',
      decision_id: id, decision_action: action, execution: choice.status === 'action' && choice.fund_code ? 'as_suggested' : 'different',
      budget_source: ({ batch: 'one_time', monthly: 'monthly', buy: 'recurring' } as const)[choice.kind as 'batch' | 'monthly' | 'buy'] ?? null,
    })
  } catch (cause) {
    if (version === trackingVersion) error.value = message(cause)
  }
}, { immediate: true })
async function search() {
  const version = ++searchVersion
  const key = form.value.code.trim() || form.value.name.trim()
  hits.value = []
  if (!key) return
  try {
    const result = await searchFunds(key)
    if (version !== searchVersion) return
    hits.value = result.items
    error.value = result.items.length ? '' : '未查到基金，可按凭证填写代码和名称'
  } catch (e) { if (version === searchVersion) error.value = message(e) }
}
function selectFund(hit: { code: string; name: string }) {
  if (form.value.code !== hit.code) form.value.nav_date_evidence = null
  Object.assign(form.value, hit)
  hits.value = []
}
function close() {
  if (!busy.value) {
    screen.value = null
    searchVersion++
    trackingVersion++
    trackingBusy.value = false
  }
}
async function submit() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  let savedOperationId: number | null = null
  try {
    if (screen.value === 'delete' && original.value) await removeJournal(original.value)
    else {
      const f = form.value
      const saved = await saveJournal({
        code: f.code, name: f.name, side: f.side,
        applied_on: f.applied_on || null, confirmed_on: f.confirmed_on || null,
        nav_date: f.nav_date || null, nav_date_evidence: f.nav_date_evidence || null,
        paid_amount: f.side === 'buy' ? f.paid_amount : null,
        received_on: f.side === 'sell' ? f.received_on || null : null,
        received_amount: f.side === 'sell' ? f.received_amount || null : null,
        shares: f.shares || null, reason: f.reason || null,
        requested_amount: f.side === 'buy' ? f.requested_amount || null : null,
        redemption_gross: f.side === 'sell' ? f.redemption_gross || null : null,
        fee: f.fee || null, confirmed_nav: f.confirmed_nav || null, voucher_ref: f.voucher_ref || null,
        decision_id: f.decision_id || null, decision_action: f.decision_id ? (f.decision_action || 'primary') : null,
        execution: f.execution || null, budget_source: f.side === 'buy' ? f.budget_source || null : null,
        cash_event_id: f.cash_event_id || null, cash_in_starting_balance: f.cash_in_starting_balance ?? null,
        channel_pending_included: f.side === 'buy' && Boolean(f.cash_event_id && f.channel_pending_included),
        channel_usage_included: f.side === 'buy' ? f.channel_usage_included ?? null : null,
        recurring_plan_id: f.side === 'buy' && f.budget_source === 'recurring' ? f.recurring_plan_id || null : null,
        tags: tagText.value.split(/[,，]/).map(tag => tag.trim()).filter(Boolean),
      }, checked.value, original.value)
      savedOperationId = saved.id
    }
    const savedId = screen.value === 'edit' ? savedOperationId : null
    await load()
    const saved = savedId && rows.value.find(row => row.id === savedId)
    if (saved) detail(saved)
    else screen.value = null
  } catch (e) {
    error.value = message(e)
    await load()
  } finally { busy.value = false }
}
</script>
<template>
  <section class="journal workbench-container flex flex-col gap-4">
    <WorkbenchPageHeader
      title="操作日记"
      description="按交易凭证记录已确认的买入与卖出"
    />
    <slot />
    <div class="min-h-0 space-y-4 overflow-y-auto">
      <div class="flex items-center gap-2">
        <input
          v-model="query"
          type="search"
          aria-label="搜索日记"
          placeholder="搜索基金代码或名称"
          class="min-w-0 flex-1"
        >
        <Button
          variant="primary"
          @click="edit(null)"
        >
          新增日记
        </Button>
      </div>
      <p
        v-if="listError"
        role="alert"
      >
        {{ listError }} <button @click="load">
          重新读取
        </button>
      </p>
      <p v-else-if="loading">
        读取中…
      </p>
      <p v-else-if="!visible.length">
        {{ query ? '没有匹配的操作日记' : '暂无操作日记' }}
      </p>
      <button
        v-for="row in visible"
        :key="row.id"
        class="entry"
        @click="detail(row)"
      >
        <span><strong>{{ row.name }}</strong> · {{ row.code }}</span>
        <span>{{ direction(row.side) }} · {{ cashText(row) }}</span>
        <small>确认日 {{ row.confirmed_on || '待补' }} · {{ row.reason || '未填理由' }}</small>
      </button>
    </div>
    <Drawer
      :show="screen !== null"
      :title="screen === 'edit' ? (original ? '修正日记' : '新增日记') : screen === 'delete' ? '删除日记' : screen === 'tracking' ? '成交对账与跟踪' : '操作详情'"
      @close="close"
    >
      <div class="journal space-y-4">
        <p
          v-if="error"
          role="alert"
        >
          {{ error }}
        </p>
        <form
          v-if="screen === 'edit'"
          class="journal-form"
          @submit.prevent="submit"
        >
          <label>基金代码<input
            v-model="form.code"
            required
            pattern="[0-9]{6}"
            inputmode="numeric"
            maxlength="6"
            @input="form.nav_date_evidence = null; hits = []; searchVersion++"
          ></label>
          <label>基金名称（含份额类别）<input
            v-model.trim="form.name"
            required
            @input="hits = []; searchVersion++"
          ></label>
          <Button
            type="button"
            variant="ghost"
            @click="search"
          >
            查找基金
          </Button>
          <button
            v-for="hit in hits"
            :key="hit.code"
            type="button"
            @click="selectFund(hit)"
          >
            {{ hit.name }} · {{ hit.code }}
          </button>
          <label>操作方向<select v-model="form.side"><option value="buy">买入</option><option value="sell">卖出</option></select></label>
          <label v-if="form.side === 'buy'">含费实付额（元）<input
            v-model="form.paid_amount"
            required
            inputmode="decimal"
          ></label>
          <label v-else>实际净到账额（元）<input
            v-model="form.received_amount"
            inputmode="decimal"
          ></label>
          <label>确认份额<input
            v-model="form.shares"
            inputmode="decimal"
          ></label>
          <label v-if="form.side === 'buy'">申请金额（元）<input
            v-model="form.requested_amount"
            inputmode="decimal"
          ></label>
          <label v-else>赎回毛额（元）<input
            v-model="form.redemption_gross"
            inputmode="decimal"
          ></label>
          <label>实际费用（元）<input
            v-model="form.fee"
            inputmode="decimal"
          ></label>
          <label>确认净值<input
            v-model="form.confirmed_nav"
            inputmode="decimal"
          ></label>
          <label>凭证号<input
            v-model.trim="form.voucher_ref"
            maxlength="200"
          ></label>
          <template
            v-for="[key, label] in dateFields"
            :key="key"
          >
            <label v-if="key !== 'received_on' || form.side === 'sell'">{{ label }}
              <input
                v-model="form[key]"
                type="date"
                @input="key === 'nav_date' && (form.nav_date_evidence = null)"
              >
            </label>
            <label v-if="key === 'nav_date' && form.nav_date">净值归属日凭证摘录<input
              v-model.trim="form.nav_date_evidence"
              required
              placeholder="摘录注明归属日的文字，省略个人信息"
            ></label>
          </template>
          <label>关联建议编号<input
            v-model.trim="form.decision_id"
            placeholder="可从今日决策进入，自动关联"
          ></label>
          <label v-if="form.decision_id">关联操作<select v-model="form.decision_action">
            <option value="primary">首项建议</option>
            <option value="companion">配合方案</option>
          </select></label>
          <label>执行情况<select
            v-model="form.execution"
            :required="Boolean(form.decision_id)"
          >
            <option :value="null">未登记</option>
            <option
              v-if="form.decision_id"
              value="as_suggested"
            >按建议</option>
            <option
              v-if="form.decision_id"
              value="partial"
            >部分按建议</option>
            <option value="different">未按建议</option>
          </select></label>
          <label v-if="form.side === 'buy'">申购预算归属<select v-model="form.budget_source">
            <option :value="null">待核对</option>
            <option value="one_time">一次性新增</option>
            <option value="monthly">月度额外追加</option>
            <option value="recurring">正常定投</option>
          </select></label>
          <label v-if="form.side === 'buy' && form.budget_source === 'recurring' && recurringPlans.length">本次扣款对应的定投计划<select v-model="form.recurring_plan_id">
            <option :value="null">未关联</option>
            <option
              v-for="plan in recurringPlans"
              :key="plan.id"
              :value="plan.id"
            >{{ plan.fund_name }} · {{ plan.amount }} 元</option>
          </select></label>
          <label v-if="cashEvents.length || form.cash_event_id">原在途现金事件<select v-model="form.cash_event_id">
            <option :value="null">未关联</option>
            <option
              v-if="form.cash_event_id && !cashEvents.some(event => event.id === form.cash_event_id)"
              :value="form.cash_event_id"
            >原事件已移除</option>
            <option
              v-for="event in cashEvents"
              :key="event.id"
              :value="event.id"
            >{{ event.label }} · {{ event.amount }} 元</option>
          </select></label>
          <label
            v-if="form.side === 'buy' && form.cash_event_id"
            class="check"
          ><input
            v-model="form.channel_pending_included"
            type="checkbox"
          >原现金事件金额已计入渠道申购在途汇总</label>
          <label>现金核对日的起点余额<select v-model="form.cash_in_starting_balance">
            <option :value="null">待核对</option>
            <option :value="true">已包含这笔收付</option>
            <option :value="false">尚未包含这笔收付</option>
          </select></label>
          <label v-if="form.side === 'buy'">申请日的渠道已用额度<select v-model="form.channel_usage_included">
            <option :value="null">待核对</option>
            <option :value="true">已包含这笔扣款</option>
            <option :value="false">尚未包含这笔扣款</option>
          </select></label>
          <label>理由<textarea
            v-model="form.reason"
            rows="2"
          /></label>
          <label>标签<input
            v-model="tagText"
            placeholder="多个标签用逗号分隔"
          ></label>
          <label class="check"><input
            v-model="checked"
            type="checkbox"
            required
          >我已核对渠道确认成功的凭证</label>
          <Button
            type="submit"
            variant="primary"
            :disabled="busy"
          >
            保存日记
          </Button>
        </form>
        <template v-else-if="original && screen !== 'tracking'">
          <h3 class="font-medium">
            {{ original.name }} · {{ original.code }} · {{ direction(original.side) }}
          </h3>
          <p v-if="screen === 'delete'">
            永久删除这笔{{ direction(original.side) }}日记？确认日 {{ original.confirmed_on || '未知' }}，记录于 {{ new Date(original.created_at).toLocaleDateString('zh-CN', { timeZone: 'Asia/Shanghai' }) }}。
          </p>
          <template v-else>
            <dl>
              <template
                v-for="[key, label] in dateFields"
                :key="key"
              >
                <template v-if="key !== 'received_on' || original.side === 'sell'">
                  <dt>{{ label }}</dt><dd>{{ original[key] || '待补' }}</dd>
                </template>
              </template>
              <template v-if="selectedNav">
                <dt>官方单位净值</dt><dd>{{ selectedNav }}</dd>
              </template>
              <dt>凭证摘录</dt><dd>{{ original.nav_date_evidence || '—' }}</dd>
              <dt>{{ original.side === 'buy' ? '含费实付额' : '实际净到账额' }}</dt><dd>{{ cashText(original) }}</dd>
              <dt>确认份额</dt><dd>{{ original.shares || '待补' }}</dd>
              <template v-if="original.voucher_ref || original.decision_id || original.fee != null">
                <dt>凭证号</dt><dd>{{ original.voucher_ref || '待核对' }}</dd>
                <dt>实际费用</dt><dd>{{ money(original.fee) }}</dd>
                <dt>确认净值</dt><dd>{{ original.confirmed_nav || '待核对' }}</dd>
              </template>
              <dt>理由</dt><dd>{{ original.reason || '—' }}</dd>
              <dt>标签</dt><dd>{{ original.tags.join('、') || '—' }}</dd>
              <dt>创建 / 更新</dt><dd>{{ new Date(original.created_at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' }) }} / {{ new Date(original.updated_at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' }) }}</dd>
            </dl>
            <JournalHistory
              v-if="history"
              :entry="original"
              :entries="rows"
              @select="detail"
            />
            <Button
              v-else
              @click="history = true"
            >
              历史单位净值
            </Button>
            <Button
              :disabled="trackingBusy"
              @click="readTracking(fetchOperationTracking(original.id))"
            >
              {{ trackingBusy ? '读取对账中…' : '查看对账与跟踪' }}
            </Button>
          </template>
          <div class="flex flex-wrap gap-2">
            <template v-if="screen === 'delete'">
              <Button
                :disabled="busy"
                @click="screen = 'detail'"
              >
                取消
              </Button>
              <Button
                variant="danger"
                :disabled="busy"
                @click="submit"
              >
                确认删除
              </Button>
            </template>
            <template v-else>
              <Button @click="edit(original)">
                修正
              </Button>
              <Button
                variant="ghost"
                @click="screen = 'delete'"
              >
                删除日记
              </Button>
            </template>
          </div>
        </template>
        <p
          v-if="trackingBusy && screen === 'tracking'"
          role="status"
        >
          读取对账中…
        </p>
        <section
          v-if="tracking"
          class="space-y-3"
          aria-label="成交对账与跟踪"
        >
          <h3 class="font-medium">
            成交对账与跟踪
          </h3>
          <dl class="font-numeric">
            <template v-if="tracking.suggestion">
              <dt>原建议时间</dt><dd>{{ tracking.as_of ? formatBeijingDateTimeWithYear(tracking.as_of) : '待核对' }}</dd>
              <dt>原建议</dt><dd>{{ tracking.suggestion.fund_name || tracking.suggestion.fund_code || tracking.suggestion.reason }}</dd>
              <dt>建议金额</dt><dd>{{ money(tracking.suggestion.amount) }}</dd>
              <dt>预计费用</dt><dd>{{ money(tracking.suggestion.fee) }}</dd>
              <dt>预计确认日</dt><dd>{{ tracking.suggestion.timing?.estimated_confirm_date || '待核对' }}</dd>
              <dt>预计到账</dt><dd>{{ tracking.suggestion.timing?.estimated_arrival_date || tracking.suggestion.timing?.estimated_arrival_note || '待核对' }}</dd>
            </template>
            <dt>实际操作次数</dt><dd>{{ tracking.operation_count }}</dd>
            <dt>实际累计费用</dt><dd>{{ money(tracking.total_fees) }}</dd>
            <template v-if="tracking.amount_difference != null">
              <dt>实际金额差</dt><dd>{{ money(tracking.amount_difference) }}</dd>
            </template>
            <template v-if="tracking.fee_difference != null">
              <dt>实际费用差</dt><dd>{{ money(tracking.fee_difference) }}</dd>
            </template>
          </dl>
          <section
            v-for="row in tracking.operations"
            :key="row.id"
            class="entry font-numeric"
          >
            <h4>{{ row.name }} · {{ direction(row.side) }} · {{ row.execution ? executionLabels[row.execution] : '未登记执行情况' }}</h4>
            <dl>
              <dt>凭证号</dt><dd>{{ row.voucher_ref || '待核对' }}</dd>
              <dt>{{ row.side === 'buy' ? '申请金额' : '赎回毛额' }}</dt><dd>{{ money(row.requested_amount ?? row.redemption_gross) }}</dd>
              <dt>{{ row.side === 'buy' ? '实付金额' : '实际到账' }}</dt><dd>{{ money(row.paid_amount ?? row.received_amount) }}</dd>
              <dt>实际费用</dt><dd>{{ money(row.fee) }}</dd>
              <dt>确认净值</dt><dd>{{ row.confirmed_nav || '待核对' }}</dd>
              <dt>实际确认日</dt><dd>{{ row.confirmed_on || '待核对' }}</dd>
              <template v-if="row.side === 'sell'">
                <dt>实际到账日</dt><dd>{{ row.received_on || '待到账' }}</dd>
              </template>
              <template v-if="row.reason">
                <dt>理由</dt><dd>{{ row.reason }}</dd>
              </template>
            </dl>
          </section>
          <p v-if="tracking.through_date">
            {{ tracking.scope === 'transaction' ? '本笔成交' : '原建议持仓与现金快照' }} · {{ tracking.from_date }} 至 {{ tracking.through_date }} · {{ tracking.valuation_points }} 个净值观测日
          </p>
          <section
            v-for="key in scenarios.filter(item => item !== 'suggested' || tracking?.report_id)"
            :key="key"
            class="entry font-numeric"
          >
            <h4>{{ scenarioLabels[key] }}</h4>
            <dl>
              <dt>费用后收益</dt><dd>{{ money(tracking.results[key]?.profit) }}</dd>
              <dt>收益率</dt><dd>{{ tracking.results[key] ? `${tracking.results[key].return_pct}%` : '待核对' }}</dd>
              <dt>同期最大回撤</dt><dd>{{ tracking.results[key] ? `${tracking.results[key].drawdown_pct}%` : '待核对' }}</dd>
              <template v-if="tracking.report_id">
                <dt>正常情景最低现金</dt><dd>{{ money(tracking.cash_minimum[key]) }}</dd>
              </template>
            </dl>
          </section>
          <ul
            v-if="tracking.gaps.length"
            class="list-disc pl-5 text-(--text-secondary)"
          >
            <li
              v-for="gap in tracking.gaps"
              :key="gap"
            >
              {{ gap }}
            </li>
          </ul>
        </section>
      </div>
    </Drawer>
  </section>
</template>
<style scoped>
.journal-form { display: grid; gap: 14px; }
.journal-form label { display: grid; gap: 4px; font-size: 14px; }
.journal input:not([type=checkbox]), .journal textarea, .journal select {
  width: 100%; min-width: 0; min-height: 44px; padding: 8px 12px; border: 1px solid var(--border-subtle);
  border-radius: 8px; background: var(--bg-elevated); color: var(--text-primary); font-size: 16px;
}
.journal-form .check { display: flex; align-items: center; gap: 8px; min-height: 44px; }
.entry { display: grid; width: 100%; gap: 5px; text-align: left; padding: 14px; border: 1px solid var(--border-subtle); border-radius: 10px; background: var(--bg-elevated); }
.entry small, dt { color: var(--text-secondary); }
dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 7px 16px; font-size: 14px; }
dd, .entry { overflow-wrap: anywhere; }
</style>
