<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { savePortfolioProfile } from '@/api/client'
import type {
  PortfolioActionIntent,
  PortfolioCashEvent,
  PortfolioChannelCondition,
  PortfolioFundingProfile,
  PortfolioRecurringPlan,
} from '@/api/types'
import Button from '@/components/ui/Button.vue'
import Drawer from '@/components/ui/Drawer.vue'

const props = defineProps<{
  show: boolean
  profile: PortfolioFundingProfile | null
}>()

const emit = defineEmits<{
  'update:show': [value: boolean]
  saved: [profile: PortfolioFundingProfile]
}>()

interface EditableProfile {
  starting_cash: string
  cash_verified_at: string
  operations_start_on: string
  cash_floor: string
  one_time_budget: string
  used_one_time_budget: string
  monthly_extra_budget: string
  used_monthly_budget: string
  horizon_end_date: string
  salary_delay_days: number
  redemption_delay_days: number
  investment_horizon: string
  risk_preference: string
  cash_events: PortfolioCashEvent[]
  recurring_plans: PortfolioRecurringPlan[]
  channel_conditions: PortfolioChannelCondition[]
  action_intents: PortfolioActionIntent[]
}

const saving = ref(false)
const error = ref('')
const form = ref<EditableProfile>(blankForm())
const activeSection = ref<'base' | 'events' | 'recurring' | 'channels' | 'intents'>('base')

function uid(prefix: string): string {
  return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`
}

function blankForm(): EditableProfile {
  return {
    starting_cash: '',
    cash_verified_at: '',
    operations_start_on: '',
    cash_floor: '',
    one_time_budget: '',
    used_one_time_budget: '0.00',
    monthly_extra_budget: '',
    used_monthly_budget: '0.00',
    horizon_end_date: '',
    salary_delay_days: 2,
    redemption_delay_days: 2,
    investment_horizon: '',
    risk_preference: '',
    cash_events: [],
    recurring_plans: [],
    channel_conditions: [],
    action_intents: [],
  }
}

function hydrate(source: PortfolioFundingProfile | null) {
  if (!source) {
    form.value = blankForm()
    return
  }
  form.value = {
    starting_cash: source.starting_cash ?? '',
    cash_verified_at: source.cash_verified_at ?? '',
    operations_start_on: source.operations_start_on ?? '',
    cash_floor: source.cash_floor ?? '',
    one_time_budget: source.one_time_budget ?? '',
    used_one_time_budget: source.used_one_time_budget ?? '0.00',
    monthly_extra_budget: source.monthly_extra_budget ?? '',
    used_monthly_budget: source.used_monthly_budget ?? '0.00',
    horizon_end_date: source.horizon_end_date ?? '',
    salary_delay_days: source.salary_delay_days ?? 2,
    redemption_delay_days: source.redemption_delay_days ?? 2,
    investment_horizon: source.investment_horizon ?? '',
    risk_preference: source.risk_preference ?? '',
    cash_events: source.cash_events.map(item => ({
      recurrence: 'once',
      day_of_month: null,
      end_date: null,
      included_occurrence_date: null,
      ...item,
    })),
    recurring_plans: source.recurring_plans.map(item => ({ ...item })),
    channel_conditions: source.channel_conditions.map(item => ({
      limit_verified_unlimited: false,
      zero_fee_sellable_shares: null,
      shares_fee_age_status: 'unknown' as const,
      earliest_zero_fee_date: null,
      in_transit_buy_amount: '0.00',
      last_batch_status: 'none' as const,
      last_batch_confirmed_date: null,
      confirmed_batch_count: 0,
      ...item,
      closed_dates: [...item.closed_dates],
    })),
    action_intents: source.action_intents.map(item => ({
      ...item,
      subsequent_batch_dates: [...item.subsequent_batch_dates],
    })),
  }
}

const errorRef = ref<HTMLElement | null>(null)
const channelKeys = new WeakMap<PortfolioChannelCondition, string>()
let channelKeySeq = 0

function channelKey(item: PortfolioChannelCondition): string {
  let key = channelKeys.get(item)
  if (!key) {
    key = `ch_${++channelKeySeq}`
    channelKeys.set(item, key)
  }
  return key
}

watch(
  () => props.show,
  (shown, prev) => {
    if (shown && !prev) {
      error.value = ''
      hydrate(props.profile)
    }
  },
  { immediate: true },
)

function close() {
  if (!saving.value) emit('update:show', false)
}

function addCashEvent() {
  form.value.cash_events.push({
    id: uid('ev'),
    label: '',
    direction: 'outflow',
    category: 'living_expense',
    amount: '',
    event_date: null,
    recurrence: 'once',
    day_of_month: null,
    end_date: null,
    status: 'planned',
    included_in_starting_cash: false,
    included_occurrence_date: null,
    fund_code: null,
    voucher_ref: null,
    note: null,
  })
}

function handleEventRecurrenceChange(item: PortfolioCashEvent) {
  if (item.recurrence === 'monthly') {
    if (!item.event_date) {
      const now = new Date()
      const yyyy = now.getFullYear()
      const mm = String(now.getMonth() + 1).padStart(2, '0')
      const dd = String(now.getDate()).padStart(2, '0')
      item.event_date = `${yyyy}-${mm}-${dd}`
    }
    if (!item.day_of_month && item.event_date) {
      const parsedDay = Number(item.event_date.slice(8, 10))
      if (Number.isInteger(parsedDay) && parsedDay >= 1 && parsedDay <= 31) {
        item.day_of_month = parsedDay
      }
    }
  } else {
    item.day_of_month = null
    item.end_date = null
    item.included_occurrence_date = null
  }
}

function removeCashEvent(index: number) {
  form.value.cash_events.splice(index, 1)
}

function addRecurringPlan() {
  form.value.recurring_plans.push({
    id: uid('rec'),
    fund_code: '',
    fund_name: '',
    amount: '',
    frequency: 'daily_trading',
    calendar: 'CN_STOCK',
    weekday: null,
    day_of_month: null,
    start_date: null,
    end_date: null,
    status: 'active',
    today_occupied_amount: '0.00',
    today_included_in_starting_cash: true,
    suggested_action: 'keep',
    suggested_amount: null,
    note: null,
  })
}

function removeRecurringPlan(index: number) {
  form.value.recurring_plans.splice(index, 1)
}

function addChannelCondition() {
  form.value.channel_conditions.push({
    fund_code: '',
    share_class: null,
    channel_name: '支付宝',
    open_for_subscription: true,
    daily_limit: null,
    limit_verified_unlimited: false,
    today_used_amount: '0.00',
    today_used_included_in_starting_cash: true,
    min_purchase_amount: null,
    purchase_fee_rate: null,
    redemption_fee_rate: null,
    sellable_shares: null,
    zero_fee_sellable_shares: null,
    shares_fee_age_status: 'unknown',
    earliest_zero_fee_date: null,
    in_transit_buy_amount: '0.00',
    last_batch_status: 'none',
    last_batch_confirmed_date: null,
    confirmed_batch_count: 0,
    estimated_unit_nav: null,
    redemption_settlement_note: null,
    closed_dates: [],
    verified_at: null,
    note: null,
  })
}

function handleUnlimitedToggle(item: PortfolioChannelCondition) {
  if (item.limit_verified_unlimited) {
    item.daily_limit = null
  }
}

function removeChannelCondition(index: number) {
  form.value.channel_conditions.splice(index, 1)
}

function addActionIntent(side: 'buy' | 'sell') {
  form.value.action_intents.push({
    id: uid('act'),
    side,
    fund_code: '',
    fund_name: null,
    planned_amount: side === 'buy' ? '' : null,
    target_fraction: side === 'sell' ? '0.3333' : null,
    subsequent_batch_dates: [],
    subsequent_batch_amount: null,
    budget_source: 'one_time',
    require_zero_redemption_fee: true,
    trigger_condition: null,
    review_date: null,
  })
}

function removeActionIntent(index: number) {
  form.value.action_intents.splice(index, 1)
}

function opt(text: string | null | undefined): string | null {
  const trimmed = (text ?? '').trim()
  return trimmed ? trimmed : null
}

function isMoneyText(value: string | null | undefined, required = false): boolean {
  const text = (value ?? '').trim()
  if (!text) return !required
  return /^[0-9]+(\.[0-9]{1,2})?$/.test(text)
}

function isFundCode(value: string | null | undefined): boolean {
  return /^[0-9]{6}$/.test((value ?? '').trim())
}

function validateForm(): { section: typeof activeSection.value; message: string } | null {
  const f = form.value
  for (const [val, label] of [
    [f.starting_cash, '可用现金起点'],
    [f.cash_floor, '现金底线'],
    [f.one_time_budget, '一次性新增预算'],
    [f.used_one_time_budget, '已用一次性预算'],
    [f.monthly_extra_budget, '月度额外追加预算'],
    [f.used_monthly_budget, '本月已用额外预算'],
  ] as const) {
    if (!isMoneyText(val)) {
      return { section: 'base', message: `「资金底线」中的${label}须为非负金额（最多两位小数）` }
    }
  }
  for (let i = 0; i < f.cash_events.length; i++) {
    const item = f.cash_events[i]
    if (!item.label.trim()) {
      return { section: 'events', message: `「收付/在途」第 ${i + 1} 项须填写名称` }
    }
    if (!isMoneyText(item.amount, true)) {
      return { section: 'events', message: `「收付/在途」第 ${i + 1} 项金额须为非负数字（最多两位小数）` }
    }
    if (item.recurrence === 'monthly' && (!item.event_date || !item.day_of_month)) {
      return { section: 'events', message: `「收付/在途」第 ${i + 1} 项按月重复须填写生效日和每月日期` }
    }
    if (item.fund_code?.trim() && !isFundCode(item.fund_code)) {
      return { section: 'events', message: `「收付/在途」第 ${i + 1} 项基金代码须为 6 位数字` }
    }
  }
  for (let i = 0; i < f.recurring_plans.length; i++) {
    const item = f.recurring_plans[i]
    if (!isFundCode(item.fund_code)) {
      return { section: 'recurring', message: `「现有定投」第 ${i + 1} 项基金代码须为 6 位数字` }
    }
    if (!item.fund_name.trim()) {
      return { section: 'recurring', message: `「现有定投」第 ${i + 1} 项须填写基金名称` }
    }
    if (!isMoneyText(item.amount, true)) {
      return { section: 'recurring', message: `「现有定投」第 ${i + 1} 项定投金额须为非负数字（最多两位小数）` }
    }
  }
  for (let i = 0; i < f.channel_conditions.length; i++) {
    const item = f.channel_conditions[i]
    if (!isFundCode(item.fund_code)) {
      return { section: 'channels', message: `「渠道核对」第 ${i + 1} 项基金代码须为 6 位数字` }
    }
  }
  for (let i = 0; i < f.action_intents.length; i++) {
    const item = f.action_intents[i]
    if (!isFundCode(item.fund_code)) {
      return { section: 'intents', message: `「买卖计划」第 ${i + 1} 项基金代码须为 6 位数字` }
    }
  }
  return null
}

function showValidationError(message: string) {
  error.value = message
  void nextTick(() => {
    errorRef.value?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  })
}

async function submit() {
  if (saving.value) return
  const invalid = validateForm()
  if (invalid) {
    activeSection.value = invalid.section
    showValidationError(invalid.message)
    return
  }
  saving.value = true
  error.value = ''
  try {
    const f = form.value
    const saved = await savePortfolioProfile({
      starting_cash: opt(f.starting_cash),
      cash_verified_at: opt(f.cash_verified_at),
      operations_start_on: opt(f.operations_start_on),
      cash_floor: opt(f.cash_floor),
      one_time_budget: opt(f.one_time_budget),
      used_one_time_budget: opt(f.used_one_time_budget) ?? '0.00',
      monthly_extra_budget: opt(f.monthly_extra_budget),
      used_monthly_budget: opt(f.used_monthly_budget) ?? '0.00',
      horizon_end_date: opt(f.horizon_end_date),
      salary_delay_days: Number(f.salary_delay_days) || 2,
      redemption_delay_days: Number(f.redemption_delay_days) || 2,
      investment_horizon: opt(f.investment_horizon),
      risk_preference: opt(f.risk_preference),
      cash_events: f.cash_events.map(item => ({
        ...item,
        label: item.label.trim(),
        amount: item.amount.trim(),
        event_date: opt(item.event_date),
        recurrence: item.recurrence ?? 'once',
        day_of_month: item.recurrence === 'monthly' && item.day_of_month ? Number(item.day_of_month) : null,
        end_date: item.recurrence === 'monthly' ? opt(item.end_date) : null,
        included_occurrence_date:
          item.recurrence === 'monthly' && item.included_in_starting_cash
            ? opt(item.included_occurrence_date)
            : null,
        fund_code: opt(item.fund_code),
        voucher_ref: opt(item.voucher_ref),
        note: opt(item.note),
      })),
      recurring_plans: f.recurring_plans.map(item => ({
        ...item,
        fund_code: item.fund_code.trim(),
        fund_name: item.fund_name.trim(),
        amount: item.amount.trim(),
        start_date: opt(item.start_date),
        end_date: opt(item.end_date),
        today_occupied_amount: opt(item.today_occupied_amount) ?? '0.00',
        suggested_amount: opt(item.suggested_amount),
        note: opt(item.note),
      })),
      channel_conditions: f.channel_conditions.map(item => ({
        ...item,
        fund_code: item.fund_code.trim(),
        share_class: opt(item.share_class),
        channel_name: item.channel_name.trim() || '支付宝',
        limit_verified_unlimited: Boolean(item.limit_verified_unlimited),
        daily_limit: item.limit_verified_unlimited ? null : opt(item.daily_limit),
        today_used_amount: opt(item.today_used_amount) ?? '0.00',
        in_transit_buy_amount: opt(item.in_transit_buy_amount) ?? '0.00',
        min_purchase_amount: opt(item.min_purchase_amount),
        purchase_fee_rate: opt(item.purchase_fee_rate),
        redemption_fee_rate: opt(item.redemption_fee_rate),
        sellable_shares: opt(item.sellable_shares),
        zero_fee_sellable_shares: opt(item.zero_fee_sellable_shares),
        shares_fee_age_status: item.shares_fee_age_status ?? 'unknown',
        earliest_zero_fee_date: opt(item.earliest_zero_fee_date),
        last_batch_status: item.last_batch_status ?? 'none',
        last_batch_confirmed_date: opt(item.last_batch_confirmed_date),
        confirmed_batch_count: Math.max(0, Math.trunc(Number(item.confirmed_batch_count) || 0)),
        estimated_unit_nav: opt(item.estimated_unit_nav),
        redemption_settlement_note: opt(item.redemption_settlement_note),
        verified_at: opt(item.verified_at),
        note: opt(item.note),
      })),
      action_intents: f.action_intents.map(item => ({
        ...item,
        fund_code: item.fund_code.trim(),
        fund_name: opt(item.fund_name),
        planned_amount: opt(item.planned_amount),
        target_fraction: opt(item.target_fraction),
        subsequent_batch_amount: opt(item.subsequent_batch_amount),
        trigger_condition: opt(item.trigger_condition),
        review_date: opt(item.review_date),
      })),
      expected_updated_at: props.profile?.updated_at ?? null,
    })
    emit('saved', saved)
    emit('update:show', false)
  } catch (caught) {
    showValidationError(caught instanceof Error ? caught.message : '保存资金档案失败')
  } finally {
    saving.value = false
  }
}

const sectionTabs = [
  { key: 'base', label: '资金底线' },
  { key: 'events', label: '收付/在途' },
  { key: 'recurring', label: '现有定投' },
  { key: 'channels', label: '渠道核对' },
  { key: 'intents', label: '买卖计划' },
] as const
</script>

<template>
  <Drawer
    :show="show"
    title="编辑资金与核对条件"
    @close="close"
  >
    <form
      id="portfolio-profile-form"
      novalidate
      class="profile-form space-y-5"
      @submit.prevent="submit"
    >
      <p class="text-[13px] text-[var(--text-secondary)]">
        所有资金、在途收付及支付宝核对条件仅保存在本地独立私有库，不写入真实持仓与模拟库，也不会发给模型。
      </p>

      <div
        v-if="error"
        ref="errorRef"
        role="alert"
        class="rounded-(--radius-control) bg-[var(--status-error-bg)] px-3 py-2.5 text-[13px] text-[var(--status-error)]"
      >
        {{ error }}
      </div>

      <div
        role="tablist"
        aria-label="档案分段"
        class="flex flex-wrap gap-2"
      >
        <button
          v-for="tab in sectionTabs"
          :key="tab.key"
          type="button"
          role="tab"
          :aria-selected="activeSection === tab.key"
          class="text-filter min-h-[44px]"
          :class="{ 'is-active': activeSection === tab.key }"
          @click="activeSection = tab.key"
        >
          {{ tab.label }}
        </button>
      </div>

      <section
        v-show="activeSection === 'base'"
        class="space-y-4"
      >
        <div class="grid gap-3 sm:grid-cols-2">
          <label class="pf-field">
            <span>可用现金起点（元）</span>
            <small>支付宝及银行核对后的当前可用总额</small>
            <input
              v-model="form.starting_cash"
              inputmode="decimal"
              pattern="^[0-9]+(\.[0-9]{1,2})?$"
              placeholder="例如 12000.00"
            >
          </label>
          <label class="pf-field">
            <span>现金底线（元）</span>
            <small>{{ profile?.cash_floor_locked ? '已由生效规则锁定，如需修改请前往「交易规则」' : '任何时点不可跌破的安全保留线' }}</small>
            <input
              v-model="form.cash_floor"
              :disabled="!!profile?.cash_floor_locked"
              inputmode="decimal"
              pattern="^[0-9]+(\.[0-9]{1,2})?$"
              placeholder="例如 10000.00"
            >
          </label>
          <label class="pf-field">
            <span>现金核对时间</span>
            <small>日期或日期时间，用于区分在途收付</small>
            <input
              v-model="form.cash_verified_at"
              type="text"
              placeholder="例如 2026-12-02 14:20"
            >
          </label>
          <label class="pf-field">
            <span>测算区间截止日</span>
            <small>留空默认测算至当月月底</small>
            <input
              v-model="form.horizon_end_date"
              type="date"
            >
          </label>
          <label class="pf-field">
            <span>操作日记接账日</span>
            <small>当日及以后确认的申购按凭证计入预算，手填已用额度只填接账日前的金额</small>
            <input
              v-model="form.operations_start_on"
              type="date"
            >
          </label>
          <label class="pf-field">
            <span>一次性新增预算上限（元）</span>
            <small>允许为 0，留空表示未设上限</small>
            <input
              v-model="form.one_time_budget"
              inputmode="decimal"
              pattern="^[0-9]+(\.[0-9]{1,2})?$"
              placeholder="例如 2000.00"
            >
          </label>
          <label class="pf-field">
            <span>本期已用一次性预算（元）</span>
            <small>扣减剩余可用一次性预算</small>
            <input
              v-model="form.used_one_time_budget"
              inputmode="decimal"
              pattern="^[0-9]+(\.[0-9]{1,2})?$"
            >
          </label>
          <label class="pf-field">
            <span>月度额外追加上限（元）</span>
            <small>原有定投之外的每月追加上限</small>
            <input
              v-model="form.monthly_extra_budget"
              inputmode="decimal"
              pattern="^[0-9]+(\.[0-9]{1,2})?$"
              placeholder="例如 5000.00"
            >
          </label>
          <label class="pf-field">
            <span>本月已用额外追加（元）</span>
            <small>{{ form.operations_start_on ? '仅填接账日所在月、接账日前的已用额' : '扣减本月剩余额外追加额度' }}</small>
            <input
              v-model="form.used_monthly_budget"
              inputmode="decimal"
              pattern="^[0-9]+(\.[0-9]{1,2})?$"
            >
          </label>
          <label class="pf-field">
            <span>工资晚到压力测试（自然日）</span>
            <small>检验工资顺延晚到时是否守住保留线</small>
            <input
              v-model.number="form.salary_delay_days"
              type="number"
              min="1"
              max="15"
            >
          </label>
          <label class="pf-field">
            <span>赎回款晚到压力测试（自然日）</span>
            <small>默认 2 个自然日；同时校验赎回全程未到与组合压力</small>
            <input
              v-model.number="form.redemption_delay_days"
              type="number"
              min="1"
              max="15"
            >
          </label>
        </div>

        <label class="pf-field">
          <span>投资期限说明</span>
          <input
            v-model="form.investment_horizon"
            type="text"
            placeholder="例如 未来一年不用回新增资金"
          >
        </label>
        <label class="pf-field">
          <span>风险偏好说明</span>
          <textarea
            v-model="form.risk_preference"
            rows="2"
            placeholder="例如 偏增长、重视费后收益、新增下跌 10% 倾向继续持有"
          />
        </label>
      </section>

      <section
        v-show="activeSection === 'events'"
        class="space-y-3"
      >
        <div class="flex items-center justify-between gap-2">
          <p class="text-[13px] text-[var(--text-secondary)]">
            已包含在起点现金中的收付只计一次；待到账赎回在到账前不增加可用现金。
          </p>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            class="min-h-[44px] shrink-0"
            @click="addCashEvent"
          >
            新增事件
          </Button>
        </div>

        <p
          v-if="!form.cash_events.length"
          class="text-[13px] text-[var(--text-tertiary)]"
        >
          暂无现金或待到账事件。
        </p>

        <div
          v-for="(item, index) in form.cash_events"
          :key="item.id"
          class="pf-card space-y-3"
        >
          <div class="flex items-center justify-between gap-2">
            <strong class="text-[13px] text-[var(--text-primary)]">事件 #{{ index + 1 }}</strong>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              class="min-h-[44px]"
              @click="removeCashEvent(index)"
            >
              删除
            </Button>
          </div>
          <div class="grid gap-3 sm:grid-cols-2">
            <label class="pf-field">
              <span>名称</span>
              <input
                v-model="item.label"
                required
                placeholder="例如 计划支出 / 月底工资 / 赎回待到账"
              >
            </label>
            <label class="pf-field">
              <span>金额（元）</span>
              <input
                v-model="item.amount"
                required
                inputmode="decimal"
                pattern="^[0-9]+(\.[0-9]{1,2})?$"
              >
            </label>
            <label class="pf-field">
              <span>方向</span>
              <select v-model="item.direction">
                <option value="outflow">支出 / 扣款</option>
                <option value="inflow">入账 / 工资 / 赎回到账</option>
              </select>
            </label>
            <label class="pf-field">
              <span>类别</span>
              <select v-model="item.category">
                <option value="living_expense">生活开支</option>
                <option value="salary">工资入账</option>
                <option value="pending_redemption">赎回待到账</option>
                <option value="pending_purchase">在途申购</option>
                <option value="other">其他</option>
              </select>
            </label>
            <label class="pf-field">
              <span>重复方式</span>
              <select
                v-model="item.recurrence"
                @change="handleEventRecurrenceChange(item)"
              >
                <option value="once">单次</option>
                <option value="monthly">按月重复（工资 / 生活费）</option>
              </select>
            </label>
            <label class="pf-field">
              <span>{{ item.recurrence === 'monthly' ? '规则生效日（必填）' : '预计 / 实扣日期' }}</span>
              <input
                :value="item.event_date ?? ''"
                :required="item.recurrence === 'monthly'"
                type="date"
                @input="item.event_date = ($event.target as HTMLInputElement).value || null"
              >
            </label>
            <label
              v-if="item.recurrence === 'monthly'"
              class="pf-field"
            >
              <span>每月发生日（1–31，必填）</span>
              <small>月末不足日自动取当月最后一天</small>
              <input
                v-model.number="item.day_of_month"
                required
                type="number"
                min="1"
                max="31"
              >
            </label>
            <label
              v-if="item.recurrence === 'monthly'"
              class="pf-field"
            >
              <span>重复结束日（选填）</span>
              <input
                :value="item.end_date ?? ''"
                type="date"
                @input="item.end_date = ($event.target as HTMLInputElement).value || null"
              >
            </label>
            <label class="pf-field">
              <span>状态</span>
              <select v-model="item.status">
                <option value="planned">计划中</option>
                <option value="pending_arrival">待到账</option>
                <option value="pending_confirmation">待确认</option>
                <option value="confirmed">已确认</option>
              </select>
            </label>
          </div>
          <label class="pf-check">
            <input
              v-model="item.included_in_starting_cash"
              type="checkbox"
            >
            <span>{{ item.recurrence === 'monthly' ? '已结清的期次已反映在起点现金中' : '该笔金额已反映在「可用现金起点」中（避免重复计算）' }}</span>
          </label>
          <label
            v-if="item.recurrence === 'monthly' && item.included_in_starting_cash"
            class="pf-field"
          >
            <span>最近一次已结清的发生日（必填）</span>
            <small>从下一期开始计算。仍未结清的旧款项按单次事件登记。</small>
            <input
              :value="item.included_occurrence_date ?? ''"
              required
              type="date"
              @input="item.included_occurrence_date = ($event.target as HTMLInputElement).value || null"
            >
          </label>
        </div>
      </section>

      <section
        v-show="activeSection === 'recurring'"
        class="space-y-3"
      >
        <div class="flex items-center justify-between gap-2">
          <p class="text-[13px] text-[var(--text-secondary)]">
            现有定投用于测算「维持现状」和「调整定投」两种现金路径，并合并占用当日渠道额度。
          </p>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            class="min-h-[44px] shrink-0"
            @click="addRecurringPlan"
          >
            新增定投
          </Button>
        </div>

        <p
          v-if="!form.recurring_plans.length"
          class="text-[13px] text-[var(--text-tertiary)]"
        >
          暂无定投计划。
        </p>

        <div
          v-for="(item, index) in form.recurring_plans"
          :key="item.id"
          class="pf-card space-y-3"
        >
          <div class="flex items-center justify-between gap-2">
            <strong class="text-[13px] text-[var(--text-primary)]">定投 #{{ index + 1 }}</strong>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              class="min-h-[44px]"
              @click="removeRecurringPlan(index)"
            >
              删除
            </Button>
          </div>
          <div class="grid gap-3 sm:grid-cols-2">
            <label class="pf-field">
              <span>基金代码（6 位）</span>
              <input
                v-model="item.fund_code"
                required
                pattern="^[0-9]{6}$"
                maxlength="6"
                inputmode="numeric"
              >
            </label>
            <label class="pf-field">
              <span>基金名称</span>
              <input
                v-model="item.fund_name"
                required
              >
            </label>
            <label class="pf-field">
              <span>每期 / 本期剩余金额（元）</span>
              <input
                v-model="item.amount"
                required
                inputmode="decimal"
                pattern="^[0-9]+(\.[0-9]{1,2})?$"
              >
            </label>
            <label class="pf-field">
              <span>扣款频率</span>
              <select v-model="item.frequency">
                <option value="daily_trading">每个交易日</option>
                <option value="period_remaining">本期其余定投汇总</option>
                <option value="daily_calendar">每自然日</option>
                <option value="weekly">每周</option>
                <option value="biweekly">每两周</option>
                <option value="monthly">每月</option>
              </select>
            </label>
            <label class="pf-field">
              <span>定投状态</span>
              <select v-model="item.status">
                <option value="active">正常进行中</option>
                <option value="pending_confirmation">扣款待确认</option>
                <option value="paused">已暂停</option>
              </select>
            </label>
            <label class="pf-field">
              <span>方案建议动作</span>
              <select v-model="item.suggested_action">
                <option value="keep">维持定投</option>
                <option value="pause">建议暂停</option>
                <option value="switch_target">转向目标定投</option>
              </select>
            </label>
            <label class="pf-field">
              <span>今日已占额度（元）</span>
              <input
                v-model="item.today_occupied_amount"
                inputmode="decimal"
                pattern="^[0-9]+(\.[0-9]{1,2})?$"
              >
            </label>
            <label class="pf-field">
              <span>交易日历</span>
              <select v-model="item.calendar">
                <option value="CN_STOCK">A 股交易日</option>
                <option value="US_STOCK">美股开放日</option>
                <option value="HK_STOCK">港股交易日</option>
              </select>
            </label>
            <label
              v-if="item.frequency === 'weekly' || item.frequency === 'biweekly'"
              class="pf-field"
            >
              <span>扣款星期（1=周一 … 5=周五）</span>
              <input
                v-model.number="item.weekday"
                type="number"
                min="1"
                max="5"
              >
            </label>
            <label
              v-if="item.frequency === 'monthly'"
              class="pf-field"
            >
              <span>每月扣款日（1–31）</span>
              <input
                v-model.number="item.day_of_month"
                type="number"
                min="1"
                max="31"
              >
            </label>
            <label class="pf-field">
              <span>开始日期（选填）</span>
              <input
                :value="item.start_date ?? ''"
                type="date"
                @input="item.start_date = ($event.target as HTMLInputElement).value || null"
              >
            </label>
            <label class="pf-field">
              <span>结束日期（选填）</span>
              <input
                :value="item.end_date ?? ''"
                type="date"
                @input="item.end_date = ($event.target as HTMLInputElement).value || null"
              >
            </label>
          </div>
          <label class="pf-check">
            <input
              v-model="item.today_included_in_starting_cash"
              type="checkbox"
            >
            <span>今日已占定投额已包含在起点现金中</span>
          </label>
        </div>
      </section>

      <section
        v-show="activeSection === 'channels'"
        class="space-y-3"
      >
        <div class="flex items-center justify-between gap-2">
          <p class="text-[13px] text-[var(--text-secondary)]">
            按支付宝下单页与赎回预览填写入参；缺费率或无可卖份额时报告将自动降级为复核提示。
          </p>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            class="min-h-[44px] shrink-0"
            @click="addChannelCondition"
          >
            新增核对
          </Button>
        </div>

        <p
          v-if="!form.channel_conditions.length"
          class="text-[13px] text-[var(--text-tertiary)]"
        >
          暂无单只基金的支付宝渠道核对记录。
        </p>

        <div
          v-for="(item, index) in form.channel_conditions"
          :key="channelKey(item)"
          class="pf-card space-y-3"
        >
          <div class="flex items-center justify-between gap-2">
            <strong class="text-[13px] text-[var(--text-primary)]">渠道核对 #{{ index + 1 }}</strong>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              class="min-h-[44px]"
              @click="removeChannelCondition(index)"
            >
              删除
            </Button>
          </div>
          <div class="grid gap-3 sm:grid-cols-2">
            <label class="pf-field">
              <span>基金代码（6 位）</span>
              <input
                v-model="item.fund_code"
                required
                pattern="^[0-9]{6}$"
                maxlength="6"
                inputmode="numeric"
              >
            </label>
            <label class="pf-field">
              <span>当日限额（元）</span>
              <input
                :value="item.daily_limit ?? ''"
                :disabled="Boolean(item.limit_verified_unlimited)"
                inputmode="decimal"
                :placeholder="item.limit_verified_unlimited ? '已勾选不限购' : '例如 100.00'"
                @input="item.daily_limit = ($event.target as HTMLInputElement).value || null"
              >
            </label>
            <label class="pf-field">
              <span>当日已占额度（元）</span>
              <small>含当日定投与手动买入占用</small>
              <input
                v-model="item.today_used_amount"
                inputmode="decimal"
              >
            </label>
            <label class="pf-field">
              <span>最小起购额（元）</span>
              <input
                :value="item.min_purchase_amount ?? ''"
                inputmode="decimal"
                placeholder="例如 10.00"
                @input="item.min_purchase_amount = ($event.target as HTMLInputElement).value || null"
              >
            </label>
            <label class="pf-field">
              <span>申购费率（小数，0 表示零费）</span>
              <input
                :value="item.purchase_fee_rate ?? ''"
                inputmode="decimal"
                placeholder="例如 0 或 0.0015"
                @input="item.purchase_fee_rate = ($event.target as HTMLInputElement).value || null"
              >
            </label>
            <label class="pf-field">
              <span>适用批次赎回费率（小数）</span>
              <input
                :value="item.redemption_fee_rate ?? ''"
                inputmode="decimal"
                placeholder="例如 0 或 0.005"
                @input="item.redemption_fee_rate = ($event.target as HTMLInputElement).value || null"
              >
            </label>
            <label class="pf-field">
              <span>已确认可卖份额</span>
              <input
                :value="item.sellable_shares ?? ''"
                inputmode="decimal"
                placeholder="留空表示未知，0 表示无可卖"
                @input="item.sellable_shares = ($event.target as HTMLInputElement).value || null"
              >
            </label>
            <label class="pf-field">
              <span>赎回到账说明</span>
              <input
                :value="item.redemption_settlement_note ?? ''"
                placeholder="例如 T+2 确认，预计 T+4 到账"
                @input="item.redemption_settlement_note = ($event.target as HTMLInputElement).value || null"
              >
            </label>
          </div>
          <label class="pf-check">
            <input
              v-model="item.today_used_included_in_starting_cash"
              type="checkbox"
            >
            <span>当日已占额度已反映在起点现金中</span>
          </label>
          <details class="space-y-3">
            <summary class="min-h-[44px] content-center cursor-pointer">
              今日决策核对条件
            </summary>
            <div class="grid gap-3 sm:grid-cols-2">
              <label class="pf-field">
                <span>支付宝核对日期</span>
                <input
                  v-model="item.verified_at"
                  placeholder="YYYY-MM-DD"
                >
              </label>
              <label class="pf-field">
                <span>份额类别</span>
                <input
                  v-model="item.share_class"
                  placeholder="例如人民币 C"
                >
              </label>
              <label class="pf-check"><input
                v-model="item.open_for_subscription"
                type="checkbox"
              >当前可申购</label>
              <label class="pf-check"><input
                v-model="item.limit_verified_unlimited"
                type="checkbox"
                @change="handleUnlimitedToggle(item)"
              >已核对不限购</label>
              <label class="pf-field">
                <span>已核对零费且满 7 天的可卖份额</span>
                <input
                  v-model="item.zero_fee_sellable_shares"
                  inputmode="decimal"
                >
              </label>
              <label class="pf-field">
                <span>批次费龄</span>
                <select v-model="item.shares_fee_age_status">
                  <option value="unknown">待核对</option>
                  <option value="verified_zero_fee">满 7 天且零费</option>
                  <option value="holding_under_7d">未满 7 天</option>
                  <option value="fee_tier_nonzero">仍在收费期</option>
                </select>
              </label>
              <label class="pf-field">
                <span>最早零费复核日</span>
                <input
                  v-model="item.earliest_zero_fee_date"
                  type="date"
                >
              </label>
              <label class="pf-field">
                <span>已受理且尚未计入持仓的申购额（元）</span>
                <small>在途金额与一次性已用预算分开填，确认后更新两处。</small>
                <input
                  v-model="item.in_transit_buy_amount"
                  inputmode="decimal"
                >
              </label>
              <label class="pf-field">
                <span>最近大额批状态</span>
                <select v-model="item.last_batch_status">
                  <option value="none">暂无</option>
                  <option value="in_transit">受理待确认</option>
                  <option value="confirmed">已确认</option>
                </select>
              </label>
              <label class="pf-field">
                <span>最近大额批确认日</span>
                <input
                  v-model="item.last_batch_confirmed_date"
                  type="date"
                >
              </label>
              <label class="pf-field">
                <span>在本阶段已确认的大额批数</span>
                <input
                  v-model.number="item.confirmed_batch_count"
                  type="number"
                  min="0"
                  step="1"
                >
              </label>
            </div>
          </details>
        </div>
      </section>

      <section
        v-show="activeSection === 'intents'"
        class="space-y-3"
      >
        <div class="flex flex-wrap items-center justify-between gap-2">
          <p class="text-[13px] text-[var(--text-secondary)]">
            配置拟评估的新增买入或旧仓减仓候选，后端按现金底线与渠道条件复算首笔与对比方案。
          </p>
          <div class="flex gap-2">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              class="min-h-[44px]"
              @click="addActionIntent('buy')"
            >
              新增买入候选
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              class="min-h-[44px]"
              @click="addActionIntent('sell')"
            >
              新增减仓候选
            </Button>
          </div>
        </div>

        <p
          v-if="!form.action_intents.length"
          class="text-[13px] text-[var(--text-tertiary)]"
        >
          暂无买卖候选计划。
        </p>

        <div
          v-for="(item, index) in form.action_intents"
          :key="item.id"
          class="pf-card space-y-3"
        >
          <div class="flex items-center justify-between gap-2">
            <strong class="text-[13px] text-[var(--text-primary)]">
              {{ item.side === 'buy' ? '买入候选' : '减仓候选' }} #{{ index + 1 }}
            </strong>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              class="min-h-[44px]"
              @click="removeActionIntent(index)"
            >
              删除
            </Button>
          </div>
          <div class="grid gap-3 sm:grid-cols-2">
            <label class="pf-field">
              <span>基金代码（6 位）</span>
              <input
                v-model="item.fund_code"
                required
                pattern="^[0-9]{6}$"
                maxlength="6"
                inputmode="numeric"
              >
            </label>
            <label
              v-if="item.side === 'buy'"
              class="pf-field"
            >
              <span>计划首笔金额（元）</span>
              <input
                :value="item.planned_amount ?? ''"
                required
                inputmode="decimal"
                placeholder="例如 500.00"
                @input="item.planned_amount = ($event.target as HTMLInputElement).value || null"
              >
            </label>
            <label
              v-else
              class="pf-field"
            >
              <span>拟减仓比例（小数，如 0.3333）</span>
              <input
                :value="item.target_fraction ?? ''"
                inputmode="decimal"
                placeholder="例如 0.3333"
                @input="item.target_fraction = ($event.target as HTMLInputElement).value || null"
              >
            </label>
            <label
              v-if="item.side === 'buy'"
              class="pf-field"
            >
              <span>预算来源</span>
              <select v-model="item.budget_source">
                <option value="one_time">一次性新增预算</option>
                <option value="monthly">月度额外预算</option>
                <option value="recurring_switch">定投转换（取代今日同基金定投）</option>
              </select>
            </label>
            <label class="pf-field">
              <span>触发 / 复核条件</span>
              <input
                :value="item.trigger_condition ?? ''"
                placeholder="例如 确认零费老份额后执行"
                @input="item.trigger_condition = ($event.target as HTMLInputElement).value || null"
              >
            </label>
          </div>
        </div>
      </section>
    </form>

    <template #footer>
      <Button
        type="button"
        variant="ghost"
        class="min-h-[44px]"
        :disabled="saving"
        @click="close"
      >
        取消
      </Button>
      <Button
        type="submit"
        form="portfolio-profile-form"
        variant="primary"
        class="min-h-[44px]"
        :loading="saving"
        :disabled="saving"
      >
        保存资金条件
      </Button>
    </template>
  </Drawer>
</template>

<style scoped>
.pf-card {
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-container);
  background: var(--bg-elevated);
  padding: 12px;
}

.pf-field {
  display: grid;
  gap: 4px;
  font-size: 13px;
  color: var(--text-primary);
}

.pf-field small {
  font-size: 12px;
  color: var(--text-secondary);
}

.pf-field input,
.pf-field select,
.pf-field textarea {
  width: 100%;
  min-width: 0;
  min-height: 44px;
  padding: 8px 12px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 16px;
}

.pf-field input:disabled {
  background: var(--bg-surface-hover);
  color: var(--text-tertiary);
  cursor: not-allowed;
}

.pf-field input:user-invalid,
.pf-field select:user-invalid,
.pf-field textarea:user-invalid {
  border-color: var(--status-error);
}

.pf-check {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 44px;
  font-size: 13px;
  color: var(--text-secondary);
}
</style>
