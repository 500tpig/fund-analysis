<script setup lang="ts">
import { computed, ref, shallowRef } from 'vue'
import { CheckCircle2, Clock, AlertTriangle, ChevronRight, RefreshCw, History } from '@lucide/vue'
import {
  fetchDecision,
  fetchDecisionRules,
  fetchDecisions,
  fetchPortfolioProfile,
  generateDecision,
  saveDecisionRules,
  savePortfolioProfile,
} from '@/api/client'
import type {
  DecisionCandidate,
  DecisionReport,
  DecisionReportSummary,
  DecisionRuleSettings,
  DecisionRuleState,
  PortfolioFundingProfile,
} from '@/api/types'
import AllocationHealthChart from '@/components/AllocationHealthChart.vue'
import Button from '@/components/ui/Button.vue'
import Drawer from '@/components/ui/Drawer.vue'
import { beijingDateISO, formatBeijingDateTimeWithYear, formatCompactMoney } from '@/shared/formatters'
import { useReportExpiry } from '@/shared/reportExpiry'
import { formatDecimal, newIdempotencyKey } from '@/shared/simulation'

const emit = defineEmits<{
  updated: []
}>()

const show = ref(false)
const busy = ref(false)
const savingSetup = ref(false)
const error = ref('')
const setupError = ref('')
const report = shallowRef<DecisionReport | null>(null)
const rulesState = shallowRef<DecisionRuleState | null>(null)
const profileState = shallowRef<PortfolioFundingProfile | null>(null)
const history = shallowRef<DecisionReportSummary[] | null>(null)
const question = ref<keyof DecisionReport['answers'] | null>(null)
let generationKey: string | null = null

// 第一步（确认首版规则）极简上手状态
const ruleDraft = ref<DecisionRuleSettings | null>(null)
const ruleReason = ref('确认启用首版个人配置规则')
const confirmDiscipline = ref(true)
const confirmReview = ref(true)

// 第二步（补齐现金起点）极简上手状态
const quickCash = ref('')
const quickVerifiedAt = ref('')
const quickFloor = ref('50000')
const quickSalary = ref('')
const quickSalaryDay = ref('15')
const quickLiving = ref('')

const questions: Record<keyof DecisionReport['answers'], string> = {
  salary: '工资晚到怎么办？',
  alternative: '为什么没选另一只？',
  partial: '只动一部分钱怎么分？',
}

const statusLabels: Record<DecisionReport['status'], string> = {
  action: '今天可以动',
  wait: '今天先等',
  missing_data: '需要补全信息',
}

const actionLabels: Record<string, string> = {
  pause: '暂停定投',
  buy: '小额买入',
  batch: '分批买入',
  sell: '零费减仓',
  monthly: '月度追加',
}

const cashLabels = {
  normal_min: '正常计划',
  salary_delayed_only_min: '工资晚到',
  redemption_delayed_min: '赎回晚到',
  min_balance_before_pending: '赎回未到',
  combined_stress_min: '工资晚到且赎回未到',
} as const

function previewFloorMoney(val: string | number | null | undefined): string {
  const num = Number(val)
  if (!Number.isFinite(num) || num < 0) return '待核对'
  return `¥${formatCompactMoney(num)}`
}

let requestSeq = 0

function money(value: string | number | null | undefined): string {
  if (value == null || value === '') return '待核对'
  return `${formatDecimal(String(value))} 元`
}

function headline(item: DecisionCandidate): string {
  if (item.status !== 'action') return statusLabels[item.status]
  if (item.kind === 'pause') return '先暂停超限方向的定投'
  return `${actionLabels[item.kind] ?? '今日建议'} · ${item.fund_name ?? item.fund_code}`
}

const expired = useReportExpiry(report)
const displayStatus = computed(() => expired.value ? 'expired' : report.value?.status)
const setupKind = computed(() => displayStatus.value === 'missing_data' ? report.value?.primary.kind : null)

const activeTargets = computed(() => (
  rulesState.value?.active?.settings.strategy.targets
  ?? rulesState.value?.defaults.strategy.targets
  ?? null
))

const activeQdiiLimit = computed(() => (
  rulesState.value?.active?.settings.discipline.qdii_pct
  ?? rulesState.value?.defaults.discipline.qdii_pct
  ?? 60
))

const showFollowUpQuestions = computed(() => (
  displayStatus.value === 'action' || displayStatus.value === 'wait'
))

const cashSafetySummary = computed(() => {
  const cash = report.value?.cash
  if (expired.value || !cash?.ready || cash.capacity_status !== 'ready') return null
  const investable = cash.max_investable_now?.amount
  const stressMin = cash.scenarios?.combined_stress?.min_balance
  const stressBreaches = Boolean(cash.scenarios?.combined_stress?.breaches_floor)
  return {
    investable,
    stressMin,
    stressBreaches,
  }
})

function syncOnboardingDrafts() {
  if (rulesState.value) {
    const source = rulesState.value.active?.settings ?? rulesState.value.defaults
    ruleDraft.value = JSON.parse(JSON.stringify(source)) as DecisionRuleSettings
    ruleReason.value = '确认启用首版个人配置规则'
    confirmDiscipline.value = true
    confirmReview.value = true
  }
  if (profileState.value) {
    quickCash.value = profileState.value.starting_cash ?? ''
    quickVerifiedAt.value = profileState.value.cash_verified_at?.slice(0, 10) || beijingDateISO()
    quickFloor.value = rulesState.value?.active?.settings.discipline.cash_floor
      ?? profileState.value.cash_floor
      ?? '50000'
  } else {
    quickVerifiedAt.value = beijingDateISO()
    quickFloor.value = rulesState.value?.active?.settings.discipline.cash_floor ?? '50000'
  }
}

async function prepareDecision(next: DecisionReport) {
  // 档案读取失败时保留错误状态，不能把缺失的档案当作首次建档。
  profileState.value = !next.expired && next.status === 'missing_data' && next.primary.kind === 'cash'
    ? await fetchPortfolioProfile()
    : null
  report.value = next
  syncOnboardingDrafts()
}

async function openDecision() {
  if (busy.value) return
  show.value = true
  busy.value = true
  error.value = ''
  setupError.value = ''
  history.value = null
  report.value = null
  profileState.value = null
  question.value = null
  generationKey ??= newIdempotencyKey()
  try {
    const [nextReport, nextRules] = await Promise.all([
      generateDecision(generationKey),
      fetchDecisionRules().catch(() => null),
    ])
    generationKey = null
    rulesState.value = nextRules
    await prepareDecision(nextReport)
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '生成今日决策失败'
  } finally {
    busy.value = false
  }
}

async function submitQuickRules() {
  if (savingSetup.value || !ruleDraft.value) return
  for (const [val, label] of [
    [ruleDraft.value.discipline.cash_floor, '现金保留线'],
    [ruleDraft.value.discipline.one_time_budget, '一次性总预算'],
    [ruleDraft.value.discipline.monthly_budget, '月度追加上限'],
  ] as const) {
    const parsed = Number(String(val).trim())
    if (!Number.isFinite(parsed) || parsed < 0) {
      setupError.value = `请输入有效的${label}（非负数字）`
      return
    }
  }
  const coolDays = Number(ruleDraft.value.cooling_days)
  if (!Number.isInteger(coolDays) || coolDays < 1 || coolDays > 30) {
    setupError.value = '大跌冷静期须为 1 至 30 之间的整数天数'
    return
  }
  if (!confirmDiscipline.value || !confirmReview.value) {
    setupError.value = '请先勾选确认纪律底线与配置策略'
    return
  }
  savingSetup.value = true
  setupError.value = ''
  try {
    await saveDecisionRules({
      settings: ruleDraft.value,
      reason: ruleReason.value.trim() || '确认启用首版个人配置规则',
      base_version_id: rulesState.value?.active?.id ?? null,
      confirm_discipline: confirmDiscipline.value,
      confirm_review: confirmReview.value,
    })
    emit('updated')
    savingSetup.value = false
    await openDecision()
  } catch (cause) {
    setupError.value = cause instanceof Error ? cause.message : '确认规则失败，请检查数值后重试'
    savingSetup.value = false
  }
}

async function submitQuickCash() {
  const existing = profileState.value
  if (savingSetup.value || !existing) return
  const cashVal = quickCash.value.trim()
  const floorVal = quickFloor.value.trim()
  const cashNum = Number(cashVal)
  if (!cashVal || !Number.isFinite(cashNum) || cashNum < 0) {
    setupError.value = '请输入有效的当前可用现金金额'
    return
  }
  const floorNum = floorVal ? Number(floorVal) : Number.NaN
  if (floorVal && (!Number.isFinite(floorNum) || floorNum < 0)) {
    setupError.value = '请输入有效的现金保留线金额'
    return
  }
  const salaryRaw = quickSalary.value.trim()
  const salaryNum = salaryRaw ? Number(salaryRaw) : Number.NaN
  if (salaryRaw && (!Number.isFinite(salaryNum) || salaryNum <= 0)) {
    setupError.value = '每月工资须为大于 0 的纯数字（或不填）'
    return
  }
  const livingRaw = quickLiving.value.trim()
  const livingNum = livingRaw ? Number(livingRaw) : Number.NaN
  if (livingRaw && (!Number.isFinite(livingNum) || livingNum <= 0)) {
    setupError.value = '每月生活费须为大于 0 的纯数字（或不填）'
    return
  }
  savingSetup.value = true
  setupError.value = ''
  try {
    const nextEvents = [...existing.cash_events]
    const today = quickVerifiedAt.value.trim() || beijingDateISO()

    if (salaryRaw && Number.isFinite(salaryNum) && salaryNum > 0) {
      const dayNum = Math.max(1, Math.min(28, Number(quickSalaryDay.value) || 15))
      nextEvents.push({
        id: `ev_salary_${Date.now().toString(36)}`,
        label: '月工资',
        direction: 'inflow',
        category: 'salary',
        amount: salaryNum.toFixed(2),
        event_date: today,
        recurrence: 'monthly',
        day_of_month: dayNum,
        end_date: null,
        status: 'planned',
        included_in_starting_cash: false,
        included_occurrence_date: null,
        fund_code: null,
        voucher_ref: null,
        note: null,
      })
    }

    if (livingRaw && Number.isFinite(livingNum) && livingNum > 0) {
      nextEvents.push({
        id: `ev_living_${Date.now().toString(36)}`,
        label: '每月生活费',
        direction: 'outflow',
        category: 'living_expense',
        amount: livingNum.toFixed(2),
        event_date: today,
        recurrence: 'monthly',
        day_of_month: 1,
        end_date: null,
        status: 'planned',
        included_in_starting_cash: false,
        included_occurrence_date: null,
        fund_code: null,
        voucher_ref: null,
        note: null,
      })
    }

    await savePortfolioProfile({
      starting_cash: cashNum.toFixed(2),
      cash_verified_at: today,
      cash_floor: floorVal ? floorNum.toFixed(2) : (existing.cash_floor ?? '50000.00'),
      one_time_budget: existing.one_time_budget ?? null,
      used_one_time_budget: existing.used_one_time_budget ?? '0.00',
      monthly_extra_budget: existing.monthly_extra_budget ?? null,
      used_monthly_budget: existing.used_monthly_budget ?? '0.00',
      horizon_end_date: existing.horizon_end_date ?? null,
      salary_delay_days: existing.salary_delay_days ?? 2,
      redemption_delay_days: existing.redemption_delay_days ?? 2,
      investment_horizon: existing.investment_horizon ?? null,
      risk_preference: existing.risk_preference ?? null,
      cash_events: nextEvents,
      recurring_plans: existing.recurring_plans,
      channel_conditions: existing.channel_conditions,
      action_intents: existing.action_intents,
      expected_updated_at: existing.updated_at,
    })
    quickSalary.value = ''
    quickLiving.value = ''
    emit('updated')
    savingSetup.value = false
    await openDecision()
  } catch (cause) {
    setupError.value = cause instanceof Error ? cause.message : '保存资金起点失败，请重试'
    savingSetup.value = false
  }
}

async function openHistory() {
  if (busy.value) return
  const seq = ++requestSeq
  busy.value = true
  error.value = ''
  try {
    const items = (await fetchDecisions()).items
    if (seq !== requestSeq) return
    history.value = items
  } catch (cause) {
    if (seq === requestSeq) {
      error.value = cause instanceof Error ? cause.message : '读取历史决策失败'
    }
  } finally {
    if (seq === requestSeq) busy.value = false
  }
}

async function showReport(item: DecisionReportSummary) {
  if (busy.value) return
  const seq = ++requestSeq
  busy.value = true
  error.value = ''
  try {
    const next = await fetchDecision(item.id)
    if (seq !== requestSeq) return
    await prepareDecision(next)
    history.value = null
    question.value = null
  } catch (cause) {
    if (seq === requestSeq) {
      error.value = cause instanceof Error ? cause.message : '读取历史决策失败'
    }
  } finally {
    if (seq === requestSeq) busy.value = false
  }
}

defineExpose({ openDecision })
</script>

<template>
  <Drawer
    v-model:show="show"
    title="今日决策"
  >
    <div class="decision-content">
      <div
        v-if="busy"
        role="status"
        class="decision-loading"
      >
        <div class="skeleton skeleton--block h-24 rounded-(--radius-panel)" />
        <p class="text-[13px] text-(--text-secondary)">
          正在核对当前持仓、资金安全线与行情…
        </p>
      </div>

      <div
        v-else-if="error"
        class="decision-error space-y-3"
      >
        <p role="alert">
          {{ error }}
        </p>
        <Button
          variant="secondary"
          size="sm"
          @click="openDecision"
        >
          重新计算
        </Button>
      </div>

      <!-- 历史列表视图 -->
      <template v-else-if="history">
        <div class="decision-toolbar">
          <h3 class="text-[15px] font-semibold text-(--text-primary)">
            历史记录
          </h3>
          <Button
            variant="secondary"
            size="compact"
            @click="openDecision"
          >
            回到今天
          </Button>
        </div>
        <p
          v-if="!history.length"
          class="text-[13px] text-(--text-secondary)"
        >
          暂无历史记录。
        </p>
        <ul
          v-else
          class="decision-history-list"
        >
          <li
            v-for="item in history"
            :key="item.id"
          >
            <button
              type="button"
              class="decision-history-row ui-press"
              @click="showReport(item)"
            >
              <span class="font-numeric text-(--text-primary)">
                {{ formatBeijingDateTimeWithYear(item.as_of) }}
              </span>
              <span class="decision-history-meta">
                {{ item.expired ? '已过期' : statusLabels[item.status] }}
                <ChevronRight
                  class="h-3.5 w-3.5"
                  :stroke-width="1.75"
                />
              </span>
            </button>
          </li>
        </ul>
      </template>

      <!-- 两步极简上手：Step 1 确认首版规则 -->
      <template v-else-if="report && setupKind === 'rule' && ruleDraft">
        <section class="setup-card">
          <div class="setup-card__step">
            第 1 / 2 步 · 确认投资底线
          </div>
          <h3 class="setup-card__title">
            先定下你的仓位与安全底线
          </h3>
          <p class="setup-card__desc">
            今日决策严格按你的底线算金额，不会乱给建议。下面是一套稳健默认规则，确认后立刻生效，之后随时可改。
          </p>

          <dl class="setup-preview">
            <div>
              <dt>现金保留底线</dt>
              <dd class="font-numeric">
                {{ previewFloorMoney(ruleDraft.discipline.cash_floor) }}
              </dd>
            </div>
            <div>
              <dt>单只基金上限</dt>
              <dd class="font-numeric">
                {{ ruleDraft.discipline.single_pct }}%
              </dd>
            </div>
            <div>
              <dt>海外 QDII 上限</dt>
              <dd class="font-numeric">
                {{ ruleDraft.discipline.qdii_pct }}%
              </dd>
            </div>
            <div>
              <dt>大跌冷静期</dt>
              <dd class="font-numeric">
                {{ ruleDraft.cooling_days }} 天
              </dd>
            </div>
          </dl>

          <div
            v-if="Number(report.allocation?.total ?? 0) > 0"
            class="setup-alloc-wrap"
          >
            <p class="setup-subhead">
              按这套参考目标看你当前仓位
            </p>
            <AllocationHealthChart
              :allocation="report.allocation"
              :targets="ruleDraft.strategy.targets"
              :qdii-limit-pct="ruleDraft.discipline.qdii_pct"
              is-reference-target
              compact
            />
          </div>

          <form
            class="setup-form"
            @submit.prevent="submitQuickRules"
          >
            <details class="setup-advanced">
              <summary>先微调核心底线数值（可选）</summary>
              <div class="setup-grid">
                <label>
                  <span>现金保留线（元）</span>
                  <input
                    v-model="ruleDraft.discipline.cash_floor"
                    inputmode="decimal"
                  >
                </label>
                <label>
                  <span>一次性总预算（元）</span>
                  <input
                    v-model="ruleDraft.discipline.one_time_budget"
                    inputmode="decimal"
                  >
                </label>
                <label>
                  <span>月度追加上限（元）</span>
                  <input
                    v-model="ruleDraft.discipline.monthly_budget"
                    inputmode="decimal"
                  >
                </label>
                <label>
                  <span>大跌冷静期（天）</span>
                  <input
                    v-model.number="ruleDraft.cooling_days"
                    type="number"
                    min="1"
                    max="30"
                  >
                </label>
              </div>
              <label class="setup-field">
                <span>启用说明</span>
                <input
                  v-model="ruleReason"
                  maxlength="300"
                >
              </label>
            </details>

            <div class="setup-checks">
              <label class="setup-check">
                <input
                  v-model="confirmDiscipline"
                  type="checkbox"
                >
                <span>确认以上现金保留线、仓位上限与冷静期底线</span>
              </label>
              <label class="setup-check">
                <input
                  v-model="confirmReview"
                  type="checkbox"
                >
                <span>确认采用这套配置目标作为首版策略</span>
              </label>
            </div>

            <p
              v-if="setupError"
              role="alert"
              class="setup-error"
            >
              {{ setupError }}
            </p>

            <Button
              type="submit"
              variant="primary"
              class="w-full"
              :loading="savingSetup"
            >
              确认底线并继续
            </Button>
          </form>
        </section>
      </template>

      <!-- 两步极简上手：Step 2 补齐资金起点 -->
      <template v-else-if="report && setupKind === 'cash'">
        <section class="setup-card">
          <template v-if="report.cash.capacity_status === 'needs_verification'">
            <div class="decision-toolbar">
              <span class="setup-card__step">复核日期 {{ report.primary.review_date }}</span>
              <Button
                variant="ghost"
                size="compact"
                :disabled="savingSetup"
                @click="openHistory"
              >
                历史记录
              </Button>
            </div>
            <h3 class="setup-card__title">
              今天先等，核对资金后再算
            </h3>
            <p class="setup-card__desc">
              {{ report.primary.reason }}
            </p>
          </template>
          <template v-else>
            <div class="setup-card__step">
              第 2 / 2 步 · 算清安全余钱
            </div>
            <h3 class="setup-card__title">
              填一下手头现金，马上出今日建议
            </h3>
            <p class="setup-card__desc">
              仅保存在你自己的私有库中，用来计算留足保留线后还能投多少，不会对外发送。
            </p>
          </template>

          <form
            class="setup-form"
            @submit.prevent="submitQuickCash"
          >
            <label class="setup-field">
              <span>{{ report.cash.capacity_status === 'needs_verification' ? '核对当天可用现金（元）' : '当前可用现金（元）' }}</span>
              <input
                v-model="quickCash"
                inputmode="decimal"
                placeholder="例如 65000"
                required
              >
            </label>

            <div class="setup-grid">
              <label>
                <span>现金保留线（元）</span>
                <input
                  v-model="quickFloor"
                  inputmode="decimal"
                  :disabled="Boolean(rulesState?.active)"
                  required
                >
              </label>
              <label>
                <span>核对日期</span>
                <input
                  v-model="quickVerifiedAt"
                  type="date"
                  :max="report.as_of.slice(0, 10)"
                  required
                >
              </label>
            </div>

            <details class="setup-advanced">
              <summary>新增每月工资与生活费（可选）</summary>
              <div class="setup-grid">
                <label>
                  <span>每月工资（元）</span>
                  <input
                    v-model="quickSalary"
                    inputmode="decimal"
                    placeholder="选填"
                  >
                </label>
                <label>
                  <span>每月发薪日（1–28）</span>
                  <input
                    v-model="quickSalaryDay"
                    type="number"
                    min="1"
                    max="28"
                  >
                </label>
                <label>
                  <span>每月固定生活费（元）</span>
                  <input
                    v-model="quickLiving"
                    inputmode="decimal"
                    placeholder="选填"
                  >
                </label>
              </div>
              <p class="setup-hint">
                更细的定投计划、在途赎回与支付宝限额，后续可在「持仓 → 组合分析」随时补充。
              </p>
            </details>

            <p
              v-if="setupError"
              role="alert"
              class="setup-error"
            >
              {{ setupError }}
            </p>

            <Button
              type="submit"
              variant="primary"
              class="w-full"
              :loading="savingSetup"
            >
              保存并计算今天
            </Button>
          </form>
        </section>
      </template>

      <!-- 缺持仓引导 -->
      <template v-else-if="report && setupKind === 'holdings'">
        <section class="setup-card">
          <div class="setup-card__step">
            先录入持仓
          </div>
          <h3 class="setup-card__title">
            还没有你的基金持仓记录
          </h3>
          <p class="setup-card__desc">
            {{ report.primary.reason }}
          </p>
          <RouterLink
            class="setup-link-btn"
            to="/import"
            @click="show = false"
          >
            前往录入持仓
          </RouterLink>
        </section>
      </template>

      <!-- 正常决策结果：清晰行动卡片 -->
      <template v-else-if="report">
        <section
          class="action-card"
          :class="`is-${displayStatus}`"
          aria-live="polite"
        >
          <div class="action-card__head">
            <span
              class="action-card__badge"
              :class="`is-${displayStatus}`"
            >
              <CheckCircle2
                v-if="displayStatus === 'action'"
                class="h-3.5 w-3.5"
                :stroke-width="2"
              />
              <Clock
                v-else-if="displayStatus === 'expired' || displayStatus === 'wait'"
                class="h-3.5 w-3.5"
                :stroke-width="2"
              />
              <AlertTriangle
                v-else
                class="h-3.5 w-3.5"
                :stroke-width="2"
              />
              {{ expired ? '已过期' : statusLabels[report.status] }}
            </span>
            <span class="action-card__time font-numeric">
              {{ formatBeijingDateTimeWithYear(report.as_of) }}
            </span>
          </div>

          <h3 class="action-card__title">
            {{ expired ? '历史决策 · ' : '' }}{{ headline(report.primary) }}
          </h3>

          <p
            v-if="expired"
            class="action-card__warn"
          >
            {{ report.expired_reason || '建议已过有效期' }}，如需操作请先重新计算。
          </p>

          <p class="action-card__reason">
            {{ report.primary.reason }}
          </p>

          <!-- 可执行动作要素卡 -->
          <dl
            v-if="report.status === 'action'"
            class="action-card__facts"
          >
            <div v-if="report.primary.fund_code">
              <dt>目标基金</dt>
              <dd class="font-numeric">
                {{ report.primary.fund_code }}
                <template v-if="report.primary.share_class">
                  · {{ report.primary.share_class }}
                </template>
              </dd>
            </div>
            <div v-if="report.primary.codes?.length">
              <dt>涉及基金</dt>
              <dd class="font-numeric">
                {{ report.primary.codes.join('、') }}
              </dd>
            </div>
            <div v-if="report.primary.amount">
              <dt>建议金额</dt>
              <dd class="font-numeric">
                {{ report.primary.shares ? `${report.primary.shares} 份（约 ` : '' }}{{ money(report.primary.amount) }}{{ report.primary.shares ? '）' : '' }}
              </dd>
            </div>
            <div v-if="report.primary.fee != null">
              <dt>预计费用</dt>
              <dd class="font-numeric">
                {{ money(report.primary.fee) }}
              </dd>
            </div>
            <div v-if="report.primary.timing?.submit_deadline">
              <dt>操作截止</dt>
              <dd>{{ report.primary.timing.submit_deadline }}前</dd>
            </div>
          </dl>

          <!-- 等待或补全要素 -->
          <div
            v-else
            class="action-card__wait-row font-numeric"
          >
            <span>下次复核日期</span>
            <strong>{{ report.primary.review_date }}</strong>
          </div>

          <p
            v-if="report.companion"
            class="action-card__companion font-numeric"
          >
            {{ expired ? '原配套方案' : '可同步配合' }} · 小额买入 {{ report.companion.fund_code }} {{ report.companion.share_class }}，
            {{ money(report.companion.amount) }}<template v-if="report.companion.timing?.submit_deadline">
              （{{ report.companion.timing.submit_deadline }}前核对）
            </template>。
          </p>

          <p
            v-if="report.primary.after_over_limit?.length"
            class="action-card__warn"
          >
            提示：减仓后因总仓位变小，以下方向将超上限：{{ report.primary.after_over_limit.join('、') }}
          </p>

          <p
            v-if="displayStatus === 'action'"
            class="action-card__foot"
          >
            请在支付宝下单页核对当日实际费率与限额后手动执行。
          </p>
          <!-- 跳转后由组件卸载释放抽屉，提前关闭会触发 history.back() 撤销跳转。 -->
          <div class="action-card__links">
            <RouterLink
              :to="{ name: 'holdings', query: { view: 'journal', decision: report.id, action: 'primary' } }"
              class="action-card__link action-card__link--primary"
            >
              {{ report.primary.status === 'action' && report.primary.fund_code ? '按凭证记录成交' : '记录实际操作' }}
            </RouterLink>
            <RouterLink
              :to="{ name: 'holdings', query: { view: 'journal', decision: report.id, action: 'primary', track: '1' } }"
              class="action-card__link"
            >
              查看对账与跟踪
            </RouterLink>
            <template v-if="report.companion">
              <RouterLink
                :to="{ name: 'holdings', query: { view: 'journal', decision: report.id, action: 'companion' } }"
                class="action-card__link"
              >
                记录配合方案成交
              </RouterLink>
              <RouterLink
                :to="{ name: 'holdings', query: { view: 'journal', decision: report.id, action: 'companion', track: '1' } }"
                class="action-card__link"
              >
                查看配合方案跟踪
              </RouterLink>
            </template>
          </div>
        </section>

        <!-- 现金安全一句速览 -->
        <div
          v-if="cashSafetySummary"
          class="decision-cash-strip font-numeric"
        >
          <span>
            规则内一次性上限 <strong>{{ money(cashSafetySummary.investable) }}</strong>
          </span>
          <span
            class="inline-flex items-center gap-1.5"
            :class="{ 'is-danger': cashSafetySummary.stressBreaches }"
          >
            压力最低余额 <strong>{{ money(cashSafetySummary.stressMin) }}</strong>
            <em
              v-if="cashSafetySummary.stressBreaches"
              class="decision-danger-tag"
            >低于保留线</em>
          </span>
        </div>

        <!-- 仓位健康度摘要 -->
        <section
          v-if="Number(report.allocation?.total ?? 0) > 0"
          class="decision-panel"
        >
          <h4 class="decision-panel__title">
            当前仓位健康度
          </h4>
          <AllocationHealthChart
            :allocation="report.allocation"
            :targets="activeTargets"
            :qdii-limit-pct="activeQdiiLimit"
            :is-reference-target="!rulesState?.active"
            compact
          />
        </section>

        <!-- 上下文追问：仅在有实际决策结果时展示 -->
        <section
          v-if="showFollowUpQuestions"
          class="decision-panel space-y-2.5"
          aria-label="常见追问"
        >
          <h4 class="decision-panel__title">
            想多问一句
          </h4>
          <div class="decision-chips">
            <button
              v-for="(label, key) in questions"
              :key="key"
              type="button"
              class="decision-chip ui-press"
              :class="{ 'is-active': question === key }"
              :aria-pressed="question === key"
              @click="question = question === key ? null : key"
            >
              {{ label }}
            </button>
          </div>
          <p
            v-if="question"
            class="decision-answer"
            aria-live="polite"
          >
            {{ report.answers[question] }}
          </p>
        </section>

        <div class="decision-toolbar">
          <Button
            variant="secondary"
            size="compact"
            @click="openDecision"
          >
            <template #icon>
              <RefreshCw
                class="h-3.5 w-3.5"
                :stroke-width="1.75"
              />
            </template>
            重新计算
          </Button>
          <Button
            variant="ghost"
            size="compact"
            @click="openHistory"
          >
            <template #icon>
              <History
                class="h-3.5 w-3.5"
                :stroke-width="1.75"
              />
            </template>
            历史记录
          </Button>
        </div>

        <!-- 第三层：查看依据（全部细节与出处默认折叠，随时可展开复算） -->
        <details class="decision-evidence">
          <summary>查看依据（规则、现金测算、行情与出处）</summary>
          <div class="decision-evidence__body">
            <p class="decision-meta font-numeric">
              生效规则 {{ report.rule_version_number ? `v${report.rule_version_number}` : '未确认' }} ·
              有效至 {{ formatBeijingDateTimeWithYear(report.valid_until) }}
            </p>

            <details
              v-if="report.primary.timing || report.primary.limits"
              class="decision-subdetails"
            >
              <summary>时间节点、费用与金额上限</summary>
              <dl v-if="report.primary.timing">
                <div><dt>扣款日</dt><dd>{{ report.primary.timing.payment_deduction_date ?? '不适用' }}</dd></div>
                <div><dt>有效交易日</dt><dd>{{ report.primary.timing.effective_trade_date ?? '待核对' }}</dd></div>
                <div><dt>预计确认日</dt><dd>{{ report.primary.timing.estimated_confirm_date ?? '待核对' }}</dd></div>
                <div><dt>预计到账</dt><dd>{{ report.primary.timing.estimated_arrival_note ?? '以渠道为准' }}</dd></div>
                <div v-if="report.primary.net != null">
                  <dt>预计净到账</dt><dd class="font-numeric">
                    {{ money(report.primary.net) }}
                  </dd>
                </div>
              </dl>
              <dl v-if="report.primary.limits">
                <div
                  v-for="(value, key) in report.primary.limits"
                  :key="key"
                >
                  <dt>{{ key }}</dt><dd class="font-numeric">
                    {{ money(value) }}
                  </dd>
                </div>
              </dl>
            </details>

            <details class="decision-subdetails">
              <summary>备选方案与五情景现金对比</summary>
              <p v-if="report.primary.recurring_note || report.companion?.recurring_note">
                {{ report.primary.recurring_note ?? report.companion?.recurring_note }}
              </p>
              <p
                v-for="(choice, index) in report.candidates"
                :key="index"
              >
                {{ actionLabels[choice.kind] ?? '维持现状' }} {{ choice.fund_code ?? '' }} · {{ choice.reason }}
              </p>
              <div
                v-for="(choice, key) in report.comparisons"
                :key="key"
                class="decision-comparison"
              >
                <h4>{{ choice.title }}</h4>
                <dl v-if="choice.cash">
                  <div
                    v-for="(label, field) in cashLabels"
                    :key="field"
                  >
                    <dt>{{ label }}最低余额</dt><dd class="font-numeric">
                      {{ money(choice.cash[field]) }}
                    </dd>
                  </div>
                </dl>
              </div>
            </details>

            <details
              v-if="report.primary.comparison"
              class="decision-subdetails"
            >
              <summary>同方向基金对比</summary>
              <p
                v-for="note in report.primary.comparison.takeaways"
                :key="note"
              >
                {{ note }}
              </p>
              <p
                v-for="item in report.primary.comparison.items"
                :key="item.code"
              >
                {{ item.code }} {{ item.name }} · 年化费用 {{ item.total_annual_fee_pct ?? '待核对' }}%
              </p>
            </details>

            <details class="decision-subdetails">
              <summary>持仓净值日、行情明细与出处</summary>
              <p
                v-for="item in report.holdings"
                :key="item.code"
              >
                {{ item.code }} {{ item.name }} · {{ item.direction }} · 净值 {{ item.nav_date ?? '待核对' }}
              </p>
              <template
                v-for="section in report.markets"
                :key="section.market_key"
              >
                <h4>{{ section.market_label }}</h4>
                <p
                  v-for="quote in section.indicators"
                  :key="quote.symbol"
                >
                  {{ quote.name }} · {{ quote.trade_date ?? '日期待核对' }}
                  · {{ quote.quoted_at ? formatBeijingDateTimeWithYear(quote.quoted_at) : '时间待核对' }}
                  <span v-if="section.related_holding_codes.length"> · 关联 {{ section.related_holding_codes.join('、') }}</span>
                </p>
              </template>
              <p
                v-for="item in report.evidence"
                :key="item.id"
              >
                {{ item.record }} · {{ item.details['资料日期'] ?? item.details['交易日'] ?? '日期待核对' }}
                <a
                  v-if="item.url"
                  :href="item.url"
                  class="decision-link"
                  target="_blank"
                  rel="noopener noreferrer"
                >{{ item.source }}</a>
                <span v-else-if="item.source"> · {{ item.source }}</span>
              </p>
            </details>
          </div>
        </details>
      </template>
    </div>
  </Drawer>
</template>

<style scoped>
.decision-content {
  display: grid;
  gap: 14px;
  padding-bottom: 20px;
  font-size: 14px;
}

.decision-loading {
  display: grid;
  gap: 10px;
}

.decision-error {
  padding: 14px;
  border-radius: var(--radius-panel);
  background: var(--status-error-bg);
  color: var(--status-error);
}

.decision-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

/* 两步上手卡片 */
.setup-card {
  display: grid;
  gap: 14px;
  padding: 16px;
  border-radius: var(--radius-panel);
  background: var(--bg-elevated);
  border: 1px solid var(--border-subtle);
}

.setup-card__step {
  font-size: 12px;
  font-weight: 500;
  color: var(--status-info);
}

.setup-card__title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
  line-height: 1.35;
  color: var(--text-primary);
}

.setup-card__desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.55;
  color: var(--text-secondary);
}

.setup-preview {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin: 0;
  padding: 12px;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
}

.setup-preview div {
  display: grid;
  gap: 2px;
}

.setup-preview dt {
  font-size: 12px;
  color: var(--text-tertiary);
}

.setup-preview dd {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
}

.setup-alloc-wrap {
  display: grid;
  gap: 8px;
  padding: 12px;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
}

.setup-subhead {
  margin: 0;
  font-size: 12px;
  font-weight: 500;
  color: var(--text-secondary);
}

.setup-form {
  display: grid;
  gap: 12px;
}

.setup-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.setup-field,
.setup-grid label {
  display: grid;
  gap: 4px;
  font-size: 12px;
  color: var(--text-secondary);
}

.setup-field input,
.setup-grid input {
  width: 100%;
  min-height: 44px;
  padding: 8px 10px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 16px;
}

@media (max-width: 520px) {
  .setup-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

.setup-field input:disabled,
.setup-grid input:disabled {
  opacity: 0.65;
}

.setup-advanced {
  border-top: 1px solid var(--border-subtle);
  padding-top: 4px;
}

.setup-advanced summary {
  min-height: 44px;
  display: flex;
  align-items: center;
  font-size: 13px;
  color: var(--text-secondary);
  cursor: pointer;
}

.setup-advanced > *:not(summary) {
  margin-top: 8px;
}

.setup-hint {
  margin: 8px 0 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--text-tertiary);
}

.setup-checks {
  display: grid;
  gap: 2px;
}

.setup-check {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 44px;
  font-size: 13px;
  color: var(--text-primary);
  cursor: pointer;
}

.setup-error {
  margin: 0;
  font-size: 13px;
  color: var(--status-error);
}

.setup-link-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 44px;
  padding: 0 16px;
  border-radius: var(--radius-control);
  background: var(--action-primary-bg);
  color: var(--action-primary-text);
  font-size: 14px;
  font-weight: 500;
  text-decoration: none;
}

/* 行动结果卡片 */
.action-card {
  display: grid;
  gap: 10px;
  padding: 16px;
  border-radius: var(--radius-panel);
  background: var(--bg-elevated);
  border-left: 3px solid var(--border-strong);
  line-height: 1.55;
}

.action-card.is-action {
  border-left-color: var(--status-info);
}

.action-card.is-missing_data {
  border-left-color: var(--status-warning);
}

.action-card__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.action-card__badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: var(--radius-control);
  font-size: 12px;
  font-weight: 500;
  background: var(--status-muted-bg);
  color: var(--text-secondary);
}

.action-card__badge.is-action {
  background: var(--status-info-bg);
  color: var(--status-info);
}

.action-card__badge.is-missing_data {
  background: var(--status-warning-bg);
  color: var(--status-warning);
}

.action-card__time {
  font-size: 12px;
  color: var(--text-tertiary);
}

.action-card__title {
  margin: 0;
  font-size: 19px;
  font-weight: 650;
  line-height: 1.35;
  color: var(--text-primary);
  overflow-wrap: anywhere;
}

.action-card__reason {
  margin: 0;
  font-size: 14px;
  color: var(--text-primary);
}

.action-card__warn {
  margin: 0;
  padding: 8px 10px;
  border-radius: var(--radius-control);
  background: var(--status-warning-bg);
  color: var(--status-warning);
  font-size: 12px;
}

.action-card__facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 14px;
  margin: 2px 0 0;
  padding: 12px;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
}

.action-card__facts div {
  display: grid;
  gap: 2px;
}

.action-card__facts dt {
  font-size: 12px;
  color: var(--text-tertiary);
}

.action-card__facts dd {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
  overflow-wrap: anywhere;
}

.action-card__wait-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  font-size: 13px;
  color: var(--text-secondary);
}

.action-card__wait-row strong {
  color: var(--text-primary);
}

.action-card__companion {
  margin: 0;
  padding: 8px 10px;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  font-size: 12px;
  color: var(--text-secondary);
}

.action-card__foot {
  margin: 0;
  font-size: 12px;
  color: var(--text-tertiary);
}

.action-card__links {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding-top: 2px;
}

.action-card__link {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 44px;
  padding: 0 12px;
  border-radius: var(--radius-control);
  border: 1px solid var(--border-default);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: 13px;
  font-weight: 500;
  text-decoration: none;
  touch-action: manipulation;
}

.action-card__link:hover {
  color: var(--text-primary);
  background: var(--bg-surface-hover);
}

.action-card__link--primary {
  background: var(--action-primary-bg);
  color: var(--action-primary-text);
  border-color: transparent;
}

.action-card__link--primary:hover {
  background: var(--action-primary-hover);
  color: var(--action-primary-text);
}

.decision-danger-tag {
  font-style: normal;
  font-weight: 500;
  padding: 1px 6px;
  border-radius: var(--radius-control);
  background: var(--status-error-bg);
  color: var(--status-error);
  font-size: 12px;
}

/* 现金安全速览条 */
.decision-cash-strip {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 14px;
  padding: 10px 14px;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  font-size: 12px;
  color: var(--text-secondary);
}

.decision-cash-strip strong {
  color: var(--text-primary);
  font-weight: 600;
}

.decision-cash-strip .is-danger strong {
  color: var(--status-error);
}

/* 次级面板与追问芯片 */
.decision-panel {
  display: grid;
  gap: 10px;
  padding: 14px;
  border-radius: var(--radius-panel);
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
}

.decision-panel__title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
}

.decision-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.decision-chip {
  position: relative;
  min-height: 36px;
  padding: 4px 12px;
  border-radius: 999px;
  border: 1px solid var(--border-default);
  background: transparent;
  color: var(--text-secondary);
  font-size: 12px;
  cursor: pointer;
  touch-action: manipulation;
}

.decision-chip::after {
  content: '';
  position: absolute;
  inset: -4px 0;
}

.decision-chip:hover {
  color: var(--text-primary);
  background: var(--bg-surface-hover);
}

.decision-chip.is-active {
  background: var(--bg-elevated);
  border-color: var(--border-strong);
  color: var(--text-primary);
  font-weight: 500;
}

.decision-answer {
  margin: 0;
  padding: 10px 12px;
  border-radius: var(--radius-control);
  background: var(--bg-elevated);
  font-size: 13px;
  line-height: 1.55;
  color: var(--text-primary);
}

/* 历史列表 */
.decision-history-list {
  list-style: none;
  margin: 0;
  padding: 0;
  border-top: 1px solid var(--border-subtle);
}

.decision-history-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  min-height: 48px;
  padding: 8px 4px;
  border: 0;
  border-bottom: 1px solid var(--border-subtle);
  background: transparent;
  text-align: left;
  font-size: 13px;
  cursor: pointer;
}

.decision-history-row:hover {
  background: var(--bg-surface-hover);
}

.decision-history-meta {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--text-secondary);
}

/* 第三层：查看依据 */
.decision-evidence {
  border-top: 1px solid var(--border-subtle);
  color: var(--text-secondary);
  font-size: 13px;
  overflow-wrap: anywhere;
}

.decision-evidence > summary {
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 44px;
  list-style: none;
  color: var(--text-secondary);
  font-weight: 500;
  cursor: pointer;
}

.decision-evidence > summary::-webkit-details-marker {
  display: none;
}

.decision-evidence > summary::before {
  content: '▸';
  display: inline-block;
  transition: transform var(--dur-ui) var(--ease-out);
}

.decision-evidence[open] > summary::before {
  transform: rotate(90deg);
}

.decision-evidence__body {
  display: grid;
  gap: 8px;
  padding-top: 4px;
}

.decision-meta {
  margin: 0;
  font-size: 12px;
  color: var(--text-tertiary);
}

.decision-subdetails {
  border-top: 1px solid var(--border-subtle);
  padding-top: 2px;
}

.decision-subdetails summary {
  min-height: 44px;
  display: flex;
  align-items: center;
  color: var(--text-primary);
  cursor: pointer;
}

.decision-subdetails p,
.decision-comparison {
  margin-block: 6px;
  font-size: 12px;
  line-height: 1.5;
}

.decision-subdetails h4 {
  margin: 10px 0 4px;
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
}

.decision-subdetails dl {
  margin: 4px 0 8px;
}

.decision-subdetails dl div {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding-block: 4px;
  font-size: 12px;
}

.decision-subdetails dd {
  margin: 0;
  text-align: right;
  color: var(--text-primary);
}

.decision-link {
  display: inline-flex;
  align-items: center;
  min-height: 44px;
  color: var(--text-primary);
  text-decoration: underline;
  text-underline-offset: 3px;
}
</style>
