<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  fetchDecision, fetchDecisionTracking, fetchJournal, fetchOperationTracking, fetchPortfolioProfile,
  removeJournal, saveJournal, searchFunds,
} from '@/api/client'
import type { DecisionTracking, JournalEntry, JournalFacts, PortfolioFundingProfile } from '@/api/types'
import { executionLabel, trackingScenarios } from '@/shared/journalTracking'
import { DRAWER_HISTORY_MARKER } from '@/shared/drawerHistory'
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
const visible = computed(() => {
  const kw = query.value.trim().toLowerCase()
  if (!kw) return rows.value
  return rows.value.filter(row => (row.code + row.name).toLowerCase().includes(kw))
})
const screen = ref<'detail' | 'edit' | 'delete' | 'tracking' | null>(null)
const original = ref<JournalEntry | null>(null)
const form = ref(empty())
const tagText = ref('')
const checked = ref(false)
const busy = ref(false)
const decisionLoading = ref(false)
const listError = ref('')
const error = ref('')
const errorRef = ref<HTMLElement | null>(null)
const loading = ref(true)
const history = ref(false)
const route = useRoute()
const router = useRouter()
const profile = ref<PortfolioFundingProfile | null>(null)
let profileVersion = 0
const tracking = ref<DecisionTracking | null>(null)
const trackingBusy = ref(false)
let trackingVersion = 0
const hits = ref<{code: string; name: string}[]>([])
let searchVersion = 0
const advancedOpen = ref(false)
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
function signedMoney(amount: string | undefined | null) {
  if (amount == null) return '待核对'
  const num = Number(amount)
  if (!Number.isFinite(num)) return `${amount} 元`
  return `${num > 0 ? '+' : ''}${amount} 元`
}
function signedPct(pct: string | undefined | null) {
  if (pct == null) return '待核对'
  const num = Number(pct)
  if (!Number.isFinite(num)) return `${pct}%`
  return `${num > 0 ? '+' : ''}${pct}%`
}
function profitTone(val: string | undefined | null) {
  const num = Number(val)
  if (!Number.isFinite(num) || num === 0) return ''
  return num > 0 ? 'text-(--market-up-strong)' : 'text-(--market-down-strong)'
}
const trimOrNull = (val: string | null | undefined) => {
  const text = (val ?? '').trim()
  return text ? text : null
}
function showError(msg: string) {
  error.value = msg
  void nextTick(() => {
    errorRef.value?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  })
}
const reasonRequired = computed(() => form.value.execution === 'partial' || form.value.execution === 'different')
const executionRequired = computed(() => Boolean(form.value.decision_id?.trim() || form.value.voucher_ref?.trim()))
const scenarioLabels = { suggested: '按原建议', actual: '实际做法', hold: '维持现状' }
const visibleScenarios = computed(() => trackingScenarios(tracking.value))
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
  profileVersion++
  const pVersion = profileVersion
  tracking.value = null
  trackingBusy.value = false
  decisionLoading.value = false
  original.value = row
  form.value = { ...empty(), ...row }
  form.value.decision_action ||= 'primary'
  tagText.value = row?.tags.join('，') ?? ''
  hits.value = []
  checked.value = false
  error.value = ''
  advancedOpen.value = Boolean(
    row?.decision_id || row?.voucher_ref || row?.execution || row?.budget_source
    || row?.cash_event_id || row?.recurring_plan_id
    || row?.cash_in_starting_balance != null || row?.channel_usage_included != null,
  )
  screen.value = 'edit'
  void fetchPortfolioProfile()
    .then((value) => { if (pVersion === profileVersion) profile.value = value })
    .catch((cause) => { if (pVersion === profileVersion && screen.value === 'edit') showError(message(cause)) })
}

watch(() => [form.value.side, form.value.code] as const, () => {
  if (form.value.cash_event_id && profile.value && !cashEvents.value.some(ev => ev.id === form.value.cash_event_id)) {
    form.value.cash_event_id = null
    form.value.channel_pending_included = false
  }
  if (form.value.recurring_plan_id && profile.value && !recurringPlans.value.some(p => p.id === form.value.recurring_plan_id)) {
    form.value.recurring_plan_id = null
  }
})

watch(() => form.value.budget_source, (source) => {
  if (source !== 'recurring') form.value.recurring_plan_id = null
})

watch(() => form.value.voucher_ref, (refText) => {
  if (refText?.trim()) advancedOpen.value = true
})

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
  advancedOpen.value = true
  decisionLoading.value = true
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
    if (version === trackingVersion) showError(message(cause))
  } finally {
    if (version === trackingVersion) decisionLoading.value = false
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
function clearDecisionQuery() {
  if (route.query.decision || route.query.action || route.query.track) {
    const nextQuery = { ...route.query }
    delete nextQuery.decision
    delete nextQuery.action
    delete nextQuery.track
    void router.replace({ name: route.name ?? 'holdings', query: nextQuery })
  }
}

function close() {
  if (!busy.value) {
    // 先消费抽屉的保护记录。返回事件会再次调用 close，在日记页清除建议参数。
    if (route.query.decision && window.history.state?.[DRAWER_HISTORY_MARKER]) {
      window.history.back()
      return
    }
    screen.value = null
    searchVersion++
    trackingVersion++
    profileVersion++
    trackingBusy.value = false
    decisionLoading.value = false
    clearDecisionQuery()
  }
}
async function submit() {
  if (busy.value || decisionLoading.value) return
  const f = form.value
  if (screen.value === 'edit') {
    const cleanDecisionId = trimOrNull(f.decision_id)
    const cleanVoucher = trimOrNull(f.voucher_ref)
    if (cleanDecisionId && !f.execution) {
      advancedOpen.value = true
      showError('关联建议时须选择执行情况')
      return
    }
    if (cleanVoucher && !f.execution) {
      advancedOpen.value = true
      showError('填写凭证号时须选择执行情况')
      return
    }
    if ((f.execution === 'partial' || f.execution === 'different') && !trimOrNull(f.reason)) {
      showError(cleanDecisionId ? '请填写与建议不同的执行理由' : '请填写独立操作的理由')
      return
    }
  }
  busy.value = true
  error.value = ''
  let savedOperationId: number | null = null
  try {
    if (screen.value === 'delete' && original.value) await removeJournal(original.value)
    else {
      const cleanDecisionId = trimOrNull(f.decision_id)
      const saved = await saveJournal({
        code: f.code.trim(), name: f.name.trim(), side: f.side,
        applied_on: trimOrNull(f.applied_on), confirmed_on: trimOrNull(f.confirmed_on),
        nav_date: trimOrNull(f.nav_date), nav_date_evidence: trimOrNull(f.nav_date_evidence),
        paid_amount: f.side === 'buy' ? trimOrNull(f.paid_amount) : null,
        received_on: f.side === 'sell' ? trimOrNull(f.received_on) : null,
        received_amount: f.side === 'sell' ? trimOrNull(f.received_amount) : null,
        shares: trimOrNull(f.shares), reason: trimOrNull(f.reason),
        requested_amount: f.side === 'buy' ? trimOrNull(f.requested_amount) : null,
        redemption_gross: f.side === 'sell' ? trimOrNull(f.redemption_gross) : null,
        fee: trimOrNull(f.fee), confirmed_nav: trimOrNull(f.confirmed_nav), voucher_ref: trimOrNull(f.voucher_ref),
        decision_id: cleanDecisionId, decision_action: cleanDecisionId ? (f.decision_action || 'primary') : null,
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
    clearDecisionQuery()
    await load()
    const saved = savedId && rows.value.find(row => row.id === savedId)
    if (saved) detail(saved)
    else screen.value = null
  } catch (e) {
    showError(message(e))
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
      <div
        v-if="listError"
        role="alert"
        class="journal-error flex flex-wrap items-center justify-between gap-2"
      >
        <span>{{ listError }}</span>
        <Button
          size="compact"
          variant="outline"
          @click="load"
        >
          重新读取
        </Button>
      </div>
      <p v-else-if="loading">
        读取中…
      </p>
      <p v-else-if="!visible.length">
        {{ query ? '没有匹配的操作日记' : '暂无操作日记' }}
      </p>
      <button
        v-for="row in visible"
        :key="row.id"
        class="entry font-numeric"
        @click="detail(row)"
      >
        <span><strong>{{ row.name }}</strong> · {{ row.code }}</span>
        <span>{{ direction(row.side) }} · {{ cashText(row) }}<template v-if="row.execution"> · {{ executionLabel(row.execution, row.decision_id) }}</template></span>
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
          v-if="decisionLoading"
          role="status"
          class="journal-status"
        >
          正在带入今日决策建议信息…
        </p>
        <p
          v-if="error"
          ref="errorRef"
          role="alert"
          class="journal-error"
        >
          {{ error }}
        </p>
        <form
          v-if="screen === 'edit'"
          class="journal-form"
          @submit.prevent="submit"
        >
          <fieldset
            :disabled="busy || decisionLoading"
            class="journal-form"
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
              variant="outline"
              @click="search"
            >
              查找基金
            </Button>
            <div
              v-if="hits.length"
              class="grid gap-2"
            >
              <button
                v-for="hit in hits"
                :key="hit.code"
                type="button"
                class="hit-option font-numeric"
                @click="selectFund(hit)"
              >
                {{ hit.name }} · {{ hit.code }}
              </button>
            </div>
            <label>操作方向<select v-model="form.side"><option value="buy">买入</option><option value="sell">卖出</option></select></label>
            <label v-if="form.side === 'buy'">含费实付额（元）<input
              v-model.trim="form.paid_amount"
              required
              inputmode="decimal"
            ></label>
            <label v-else>实际净到账额（元）<input
              v-model.trim="form.received_amount"
              inputmode="decimal"
            ></label>
            <label>确认份额<input
              v-model.trim="form.shares"
              inputmode="decimal"
            ></label>
            <label v-if="form.side === 'buy'">申请金额（元）<input
              v-model.trim="form.requested_amount"
              inputmode="decimal"
            ></label>
            <label v-else>赎回毛额（元）<input
              v-model.trim="form.redemption_gross"
              inputmode="decimal"
            ></label>
            <label>实际费用（元）<input
              v-model.trim="form.fee"
              inputmode="decimal"
            ></label>
            <label>确认净值<input
              v-model.trim="form.confirmed_nav"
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

            <details
              class="journal-advanced"
              :open="advancedOpen"
              @toggle="advancedOpen = ($event.target as HTMLDetailsElement).open"
            >
              <summary>资金对账与建议关联{{ executionRequired ? '（须确认执行情况）' : '（可选）' }}</summary>
              <div class="journal-form pt-2">
                <label>关联建议编号<input
                  v-model.trim="form.decision_id"
                  placeholder="可从今日决策进入，自动关联"
                  @input="form.execution = null"
                ></label>
                <label v-if="form.decision_id">关联操作<select v-model="form.decision_action">
                  <option value="primary">首项建议</option>
                  <option value="companion">配合方案</option>
                </select></label>
                <label>执行情况{{ executionRequired ? '（必填）' : '' }}<select
                  v-model="form.execution"
                  :required="executionRequired"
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
                  <option value="different">{{ executionLabel('different', form.decision_id) }}</option>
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
              </div>
            </details>

            <label>理由{{ reasonRequired ? '（必填）' : '' }}<textarea
              v-model="form.reason"
              :required="reasonRequired"
              rows="2"
              :placeholder="reasonRequired ? (form.decision_id ? '请说明与原建议不同的执行理由' : '请说明本次独立操作的理由') : '选填'"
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
            <p
              v-if="error"
              role="alert"
              class="journal-error"
            >
              {{ error }}
            </p>
            <Button
              type="submit"
              variant="primary"
              :loading="busy"
              :disabled="busy || decisionLoading"
            >
              保存日记
            </Button>
          </fieldset>
        </form>
        <template v-else-if="original && screen !== 'tracking'">
          <h3 class="font-medium">
            {{ original.name }} · {{ original.code }} · {{ direction(original.side) }}
          </h3>
          <p v-if="screen === 'delete'">
            永久删除这笔{{ direction(original.side) }}日记？确认日 {{ original.confirmed_on || '未知' }}，记录于 {{ new Date(original.created_at).toLocaleDateString('zh-CN', { timeZone: 'Asia/Shanghai' }) }}。
          </p>
          <template v-else>
            <dl class="font-numeric">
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
              <template v-if="original.execution">
                <dt>执行情况</dt><dd>{{ executionLabel(original.execution, original.decision_id) }}</dd>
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
          v-if="tracking && (screen === 'detail' || screen === 'tracking')"
          class="grid gap-3"
          aria-label="成交对账与跟踪"
        >
          <h3
            v-if="screen === 'detail'"
            class="font-medium"
          >
            成交对账与跟踪
          </h3>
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
            <h4>{{ row.name }} · {{ direction(row.side) }} · {{ executionLabel(row.execution, tracking.report_id) }}</h4>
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
            v-for="key in visibleScenarios"
            :key="key"
            class="entry font-numeric"
          >
            <h4>{{ scenarioLabels[key] }}</h4>
            <dl>
              <template v-if="tracking.valuation_points && tracking.results[key]">
                <dt>费用后收益</dt>
                <dd :class="profitTone(tracking.results[key].profit)">
                  {{ signedMoney(tracking.results[key].profit) }}
                </dd>
                <dt>收益率</dt>
                <dd :class="profitTone(tracking.results[key].return_pct)">
                  {{ signedPct(tracking.results[key].return_pct) }}
                </dd>
                <dt>同期最大回撤</dt><dd>{{ tracking.results[key].drawdown_pct }}%</dd>
              </template>
              <template v-else-if="tracking.valuation_points">
                <dt>费用后收益</dt><dd>待核对</dd>
              </template>
              <template v-if="tracking.report_id">
                <dt>正常情景最低现金</dt><dd>{{ money(tracking.cash_minimum[key]) }}</dd>
              </template>
            </dl>
          </section>
        </section>
      </div>
    </Drawer>
  </section>
</template>
<style scoped>
.journal-form { display: grid; gap: 14px; border: 0; padding: 0; margin: 0; }
.journal-form label { display: grid; gap: 4px; font-size: 14px; }
.journal input:not([type=checkbox]), .journal textarea, .journal select {
  width: 100%; min-width: 0; min-height: 44px; padding: 8px 12px; border: 1px solid var(--border-default);
  border-radius: 8px; background: var(--bg-elevated); color: var(--text-primary); font-size: 16px;
}
.journal-form .check { display: flex; align-items: center; gap: 8px; min-height: 44px; }
.journal-error {
  padding: 10px 12px; border-radius: var(--radius-control);
  background: var(--status-error-bg); color: var(--status-error); font-size: 13px;
}
.journal-status {
  padding: 10px 12px; border-radius: var(--radius-control);
  background: var(--status-info-bg); color: var(--status-info); font-size: 13px;
}
.journal-advanced {
  border-top: 1px solid var(--border-subtle); border-bottom: 1px solid var(--border-subtle); padding: 4px 0 8px;
}
.journal-advanced summary {
  min-height: 44px; display: flex; align-items: center; font-size: 13px;
  color: var(--text-secondary); cursor: pointer;
}
.hit-option {
  display: flex; align-items: center; min-height: 44px; padding: 8px 12px; text-align: left;
  border: 1px solid var(--border-default); border-radius: var(--radius-control);
  background: var(--bg-surface); color: var(--text-primary); font-size: 14px; cursor: pointer;
  touch-action: manipulation;
}
.hit-option:hover { background: var(--bg-surface-hover); }
.entry { display: grid; width: 100%; gap: 5px; text-align: left; padding: 14px; border: 1px solid var(--border-subtle); border-radius: 10px; background: var(--bg-elevated); }
.entry small, dt { color: var(--text-secondary); }
dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 7px 16px; font-size: 14px; }
dd, .entry { overflow-wrap: anywhere; }
</style>
