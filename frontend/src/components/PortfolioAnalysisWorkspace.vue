<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { AlertTriangle, History, RefreshCw, SlidersHorizontal } from '@lucide/vue'
import {
  fetchPortfolioProfile,
  fetchPortfolioReport,
  fetchPortfolioReports,
  generatePortfolioReport,
} from '@/api/client'
import type {
  PortfolioAnalysisReport,
  PortfolioCashLedgerScenario,
  PortfolioFundingProfile,
  PortfolioReportSummary,
} from '@/api/types'
import EmptyState from '@/components/EmptyState.vue'
import DecisionRulesDrawer from '@/components/DecisionRulesDrawer.vue'
import PortfolioProfileDrawer from '@/components/PortfolioProfileDrawer.vue'
import TodayDecisionDrawer from '@/components/TodayDecisionDrawer.vue'
import WorkbenchPageHeader from '@/components/WorkbenchPageHeader.vue'
import Button from '@/components/ui/Button.vue'
import { formatBeijingDateTime } from '@/shared/formatters'
import { formatBeijing, formatDecimal, newIdempotencyKey } from '@/shared/simulation'

const loading = ref(true)
const generating = ref(false)
const loadingReport = ref(false)
const error = ref('')
const profile = ref<PortfolioFundingProfile | null>(null)
const history = ref<PortfolioReportSummary[]>([])
const report = ref<PortfolioAnalysisReport | null>(null)
const drawerOpen = ref(false)
const rulesOpen = ref(false)
const todayDecision = ref<InstanceType<typeof TodayDecisionDrawer> | null>(null)
const holdingFilter = ref<'actionable' | 'all'>('all')
const activeLedgerScenario = ref<'normal' | 'salary_delayed' | 'redemption_delayed' | 'without_pending' | 'combined_stress'>('normal')
const dailyShowAll = ref(false)
let pendingKey: string | null = null

const ledgerScenarioOrder: Array<'normal' | 'salary_delayed' | 'redemption_delayed' | 'without_pending' | 'combined_stress'> = [
  'normal',
  'salary_delayed',
  'redemption_delayed',
  'without_pending',
  'combined_stress',
]

const ledgerScenariosList = computed<PortfolioCashLedgerScenario[]>(() => {
  const map = report.value?.cash_ledger?.scenarios
  if (!map) return []
  return ledgerScenarioOrder
    .map(key => map[key])
    .filter((item): item is PortfolioCashLedgerScenario => Boolean(item))
})

const selectedLedgerScenario = computed<PortfolioCashLedgerScenario | null>(() => {
  const map = report.value?.cash_ledger?.scenarios
  if (!map) return null
  return map[activeLedgerScenario.value] ?? map.normal ?? null
})

const visibleDailyRows = computed(() => {
  const rows = selectedLedgerScenario.value?.daily ?? []
  if (dailyShowAll.value) return rows
  const filtered = rows.filter(
    (row, idx) => idx === 0 || idx === rows.length - 1 || row.has_activity || row.is_min_day || row.breaches_floor,
  )
  return filtered.length > 0 ? filtered : rows
})

const actionStatusLabel: Record<string, string> = {
  executable: '可执行',
  needs_review: '待核对',
  blocked: '已阻断',
  hold: '维持持有',
}

const modelStatusLabel: Record<string, string> = {
  ok: '校验通过',
  timeout: '解读超时（保留后端现金与方案测算）',
  model_failed: '解读调用失败（保留后端现金与方案测算）',
  invalid_output: '解读未通过证据校验（保留后端现金与方案测算）',
}

const evidenceStatusLabel: Record<string, string> = {
  fresh: '可用',
  ok: '可用',
  recorded: '已记录',
  verified: '已核对',
  stale: '陈旧',
  failed: '采集失败',
  missing: '缺失',
  incomplete: '待补全',
  needs_channel_check: '待渠道核对',
  planned: '计划中',
  pending_arrival: '待到账',
  pending_confirmation: '待确认',
  confirmed: '已确认',
  calendar_or_session_unknown: '交易时段未知',
}

function moneyText(value: string | null | undefined): string {
  if (value === null || value === undefined || value === '') return '待补'
  return `¥${formatDecimal(value)}`
}

function signedMoneyText(value: string | null | undefined): string {
  if (value === null || value === undefined || value === '') return '待确认'
  const num = Number(value)
  if (!Number.isFinite(num)) return value
  const sign = num > 0 ? '+' : ''
  return `${sign}${formatDecimal(value)}`
}

function percentText(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—'
  const num = Number(value)
  if (!Number.isFinite(num)) return String(value)
  return `${num.toFixed(2)}%`
}

const isViewingOldestOrHistory = computed(() => (
  Boolean(report.value && history.value.length > 0 && report.value.id !== history.value[0].id)
))

const filteredHoldings = computed(() => {
  const items = report.value?.holdings ?? []
  if (holdingFilter.value === 'all') return items
  return items.filter(item => item.action_status !== 'hold')
})

const hasActions = computed(() => {
  if (!report.value) return false
  return (
    report.value.actions.buy.length > 0
    || report.value.actions.sell.length > 0
    || report.value.actions.paused_recurring_codes.length > 0
  )
})

async function loadInitial() {
  loading.value = true
  error.value = ''
  try {
    const [loadedProfile, loadedHistory] = await Promise.all([
      fetchPortfolioProfile(),
      fetchPortfolioReports(),
    ])
    profile.value = loadedProfile
    history.value = loadedHistory.items
    if (loadedHistory.items.length > 0) {
      report.value = await fetchPortfolioReport(loadedHistory.items[0].id)
    } else {
      report.value = null
    }
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : '读取组合分析失败'
  } finally {
    loading.value = false
  }
}

async function selectReport(reportId: string) {
  if (loadingReport.value || report.value?.id === reportId) return
  loadingReport.value = true
  error.value = ''
  try {
    report.value = await fetchPortfolioReport(reportId)
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : '读取历史报告失败'
  } finally {
    loadingReport.value = false
  }
}

async function runAnalysis() {
  if (generating.value) return
  generating.value = true
  error.value = ''
  if (!pendingKey) pendingKey = newIdempotencyKey()
  try {
    const next = await generatePortfolioReport(pendingKey)
    pendingKey = null
    report.value = next
    const updatedList = await fetchPortfolioReports()
    history.value = updatedList.items
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : '生成组合分析失败，可再次点击重试'
  } finally {
    generating.value = false
  }
}

function handleProfileSaved(saved: PortfolioFundingProfile) {
  profile.value = saved
  if (report.value) {
    // 档案更新后原报告自动提示已过期，保持原证据不变，等待用户点击重新分析
    void selectReport(report.value.id)
  }
}

onMounted(loadInitial)
</script>

<template>
  <section class="pa-workspace workbench-container flex flex-col gap-4">
    <WorkbenchPageHeader
      title="组合分析"
      description="结合真实持仓、个人资金底线与公开市场证据复算现金与行动方案"
    >
      <template #actions>
        <div class="header-actions flex flex-wrap items-center gap-2">
          <Button
            variant="primary"
            size="sm"
            class="min-h-[44px]"
            @click="todayDecision?.openDecision()"
          >
            今天该不该动？
          </Button>
          <Button
            variant="secondary"
            size="sm"
            class="min-h-[44px]"
            @click="rulesOpen = true"
          >
            规则管理
          </Button>
          <Button
            variant="secondary"
            size="sm"
            class="min-h-[44px]"
            :disabled="generating"
            @click="drawerOpen = true"
          >
            <SlidersHorizontal
              class="h-4 w-4"
              :stroke-width="1.75"
            />
            <span>资金与条件</span>
          </Button>
          <Button
            variant="secondary"
            size="sm"
            class="min-h-[44px]"
            :loading="generating"
            :disabled="generating"
            @click="runAnalysis"
          >
            <RefreshCw
              class="h-4 w-4"
              :stroke-width="1.75"
            />
            <span>{{ report ? '重新分析' : '生成分析' }}</span>
          </Button>
        </div>
      </template>
    </WorkbenchPageHeader>

    <slot />

    <div class="min-h-0 flex-1 space-y-5 overflow-y-auto pb-6">
      <div
        v-if="error"
        role="alert"
        class="alert-banner alert-banner--error"
      >
        <AlertTriangle
          class="h-4 w-4 shrink-0"
          :stroke-width="1.75"
        />
        <span class="flex-1">{{ error }}</span>
        <button
          type="button"
          class="min-h-[44px] min-w-11 cursor-pointer text-[13px] underline"
          @click="loadInitial"
        >
          重试
        </button>
      </div>

      <p
        v-if="loading"
        role="status"
        class="text-[13px] text-[var(--text-secondary)]"
      >
        正在读取组合分析记录…
      </p>

      <EmptyState
        v-else-if="!report"
        title="尚未生成组合分析报告"
        :description="profile?.exists
          ? '已保存个人资金档案，点击「生成分析」基于当前只读持仓与公开证据生成冻结报告。'
          : '先点击「资金与条件」填写可用现金起点与保留底线，或直接点击「生成分析」查看当前缺口提示。'"
      >
        <template #actions>
          <div class="flex flex-wrap justify-center gap-2">
            <Button
              variant="secondary"
              class="min-h-[44px]"
              @click="drawerOpen = true"
            >
              填写资金与条件
            </Button>
            <Button
              variant="primary"
              class="min-h-[44px]"
              :loading="generating"
              @click="runAnalysis"
            >
              生成分析
            </Button>
          </div>
        </template>
      </EmptyState>

      <article
        v-else
        :key="report.id"
        class="space-y-5"
      >
        <!-- 来源、时点与历史切换栏 -->
        <section
          aria-label="报告元信息与历史版本"
          class="pa-panel space-y-3"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="space-y-1">
              <p class="text-[13px] font-medium text-[var(--text-primary)]">
                解释来源：{{ report.model_label }}
              </p>
              <p class="text-[12px] text-[var(--text-secondary)]">
                证据截止 {{ formatBeijing(report.as_of) }}（北京时间） ·
                测算区间 {{ report.horizon.start_date }} 至 {{ report.horizon.end_date }} ·
                真实持仓与资金仅在私有后端计算
              </p>
            </div>
            <div class="flex flex-wrap items-center gap-2">
              <span
                class="pa-badge"
                :class="report.expired ? 'pa-badge--warn' : 'pa-badge--info'"
              >
                {{ report.expired ? '旧快照 · 保留原证据' : `有效至 ${formatBeijing(report.valid_until)}` }}
              </span>
              <span
                v-if="isViewingOldestOrHistory"
                class="pa-badge pa-badge--muted"
              >
                历史版本
              </span>
            </div>
          </div>

          <p
            v-if="report.expired && report.expired_reasons.length"
            class="text-[12px] text-[var(--status-warning)]"
          >
            快照状态变化：{{ report.expired_reasons.join('；') }}。当前页面保持原证据不变，点击「重新分析」可按最新数据生成新快照。
          </p>

          <div
            v-if="report.model_status !== 'ok'"
            role="status"
            class="rounded-(--radius-control) bg-[var(--status-warning-bg)] px-3 py-2.5 text-[13px] text-[var(--status-warning)]"
          >
            {{ modelStatusLabel[report.model_status] ?? report.model_status }}：{{ report.model_error }}
          </div>

          <div
            v-if="history.length > 1"
            class="flex flex-wrap items-center gap-2 border-t border-[var(--border-subtle)] pt-3"
          >
            <span class="inline-flex items-center gap-1.5 text-[12px] text-[var(--text-secondary)]">
              <History
                class="h-3.5 w-3.5"
                :stroke-width="1.75"
              />
              历史报告（{{ history.length }}）
            </span>
            <label class="min-w-0 flex-1 sm:max-w-xs">
              <span class="sr-only">选择历史报告</span>
              <select
                :value="report.id"
                :disabled="loadingReport || generating"
                class="pa-select"
                @change="selectReport(($event.target as HTMLSelectElement).value)"
              >
                <option
                  v-for="(item, idx) in history"
                  :key="item.id"
                  :value="item.id"
                >
                  {{ idx === 0 ? '最新 · ' : '' }}{{ formatBeijing(item.as_of) }} · {{ item.summary_headline }}
                </option>
              </select>
            </label>
          </div>
        </section>

        <!-- 首屏 4 问核心卡 + 大白话结论 -->
        <section
          aria-label="首屏核心结论"
          class="space-y-3"
        >
          <div class="grid grid-cols-2 gap-2.5 lg:grid-cols-4 lg:gap-3">
            <div class="pa-metric">
              <span class="pa-metric__label">当前可用现金</span>
              <strong class="pa-metric__value font-numeric">
                {{ moneyText(report.hero.starting_cash) }}
              </strong>
              <span class="pa-metric__sub">
                保留底线 {{ moneyText(report.hero.cash_floor) }}
                <template v-if="report.hero.cash_verified_at">
                  · 核对 {{ report.hero.cash_verified_at }}
                </template>
              </span>
            </div>

            <div class="pa-metric">
              <span class="pa-metric__label">下一步动作</span>
              <strong class="pa-metric__value">
                {{ report.hero.next_step_headline }}
              </strong>
              <span class="pa-metric__sub">
                可执行 {{ report.hero.executable_action_count }} 项 · 待核对/阻断 {{ report.hero.review_action_count }} 项
              </span>
            </div>

            <div class="pa-metric">
              <span class="pa-metric__label">
                {{ report.hero.first_amount_fund_code ? '建议首笔金额' : '当前最多可投（五情景上限）' }}
              </span>
              <strong class="pa-metric__value font-numeric">
                <template v-if="report.hero.first_amount_fund_code">
                  {{ report.hero.first_amount !== null ? moneyText(report.hero.first_amount) : '先核对条件' }}
                </template>
                <template v-else-if="report.hero.max_investable_now !== undefined && report.hero.max_investable_now !== null">
                  {{ moneyText(report.hero.max_investable_now) }}
                </template>
                <template v-else>
                  先补资金底线
                </template>
              </strong>
              <span class="pa-metric__sub">
                <template v-if="report.hero.first_amount_fund_code">
                  {{ report.hero.first_amount_fund_code }}
                  <template v-if="report.hero.first_amount_status === 'executable'">
                    · 首笔后余 {{ moneyText(report.hero.cash_after_first) }}
                  </template>
                </template>
                <template v-else-if="report.hero.monthly_additional_capacity !== undefined && report.hero.monthly_additional_capacity !== null">
                  本月可追加 {{ moneyText(report.hero.monthly_additional_capacity) }}（共用余量）
                  <template v-if="report.hero.capacity_status === 'needs_verification'">
                    · 起点待核对
                  </template>
                </template>
                <template v-else>
                  尚未配置新增买入候选
                </template>
              </span>
            </div>

            <div class="pa-metric">
              <span class="pa-metric__label">最低余额 / 最早可动参考</span>
              <strong
                class="pa-metric__value font-numeric"
                :class="(report.hero.combined_stress_breaches_floor ?? report.hero.breaches_floor) ? 'text-[var(--status-error)]' : ''"
              >
                {{ moneyText(report.hero.combined_stress_min ?? report.hero.min_balance_before_pending) }}
              </strong>
              <span class="pa-metric__sub">
                <template v-if="report.hero.earliest_action_date">
                  {{ report.hero.earliest_action_date }} 15:00 前 · 期末 {{ moneyText(report.hero.end_balance_after_pending) }}
                </template>
                <template v-else>
                  组合压力最低 · 期末 {{ moneyText(report.hero.end_balance_after_pending) }}
                </template>
              </span>
            </div>
          </div>

          <div class="pa-panel space-y-2">
            <h2 class="pa-heading">
              大白话结论
            </h2>
            <ul class="space-y-1.5 text-[14px] leading-relaxed text-[var(--text-primary)]">
              <li
                v-for="(line, idx) in report.plain_summary"
                :key="idx"
              >
                {{ line }}
              </li>
            </ul>
            <p class="text-[12px] text-[var(--text-tertiary)]">
              所有真实申购、赎回与定投调整均由本人在支付宝核对当次费率、限额与到账日后手动执行。
            </p>
          </div>
        </section>

        <!-- 资金底账与五情景压力测试（无买入候选也完整输出） -->
        <section
          v-if="report.cash_ledger"
          aria-label="资金底账与压力测试"
          class="pa-panel space-y-4"
        >
          <div class="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 class="pa-heading">
                资金底账与压力测试
              </h2>
              <p class="mt-1 text-[12px] text-[var(--text-secondary)]">
                即使不填买入候选，也按五情景统一硬上限（工资晚到 {{ report.cash_ledger.salary_delay_days }} 天、赎回晚到 {{ report.cash_ledger.redemption_delay_days }} 天及组合压力）复算可投额度、最早可动日与逐日最低余额。
              </p>
            </div>
            <span
              class="pa-badge"
              :class="report.cash_ledger.capacity_status === 'ready'
                ? 'pa-badge--info'
                : report.cash_ledger.capacity_status === 'needs_verification'
                  ? 'pa-badge--warn'
                  : 'pa-badge--muted'"
            >
              {{ report.cash_ledger.capacity_status === 'ready'
                ? '底账已核对'
                : report.cash_ledger.capacity_status === 'needs_verification'
                  ? '参考额度 · 起点或旧流水待核对'
                  : '待补现金底线' }}
            </span>
          </div>

          <div
            v-if="report.cash_ledger.verification_warnings.length"
            role="status"
            class="rounded-(--radius-control) bg-[var(--status-warning-bg)] px-3 py-2.5 text-[13px] text-[var(--status-warning)] space-y-1"
          >
            <p
              v-for="(warn, idx) in report.cash_ledger.verification_warnings"
              :key="idx"
            >
              {{ warn }}
            </p>
          </div>

          <template v-if="report.cash_ledger.ready && report.cash_ledger.shared_cash_pool">
            <div class="grid gap-3 md:grid-cols-2">
              <div class="pa-subcard space-y-1.5">
                <div class="flex items-baseline justify-between gap-2">
                  <span class="text-[12px] text-[var(--text-secondary)]">当前最多可投（择一一次性）</span>
                  <strong class="text-[18px] font-semibold font-numeric text-[var(--text-primary)]">
                    {{ moneyText(report.cash_ledger.max_investable_now?.amount) }}
                  </strong>
                </div>
                <p class="text-[12px] text-[var(--text-secondary)]">
                  受限条件：{{ report.cash_ledger.max_investable_now?.limiting_factors.join('、') || '无' }}
                </p>
                <p class="text-[12px] text-[var(--text-tertiary)]">
                  若先用满本月额外追加，剩余可用于一次性投入 {{ moneyText(report.cash_ledger.shared_cash_pool.one_time_remaining_after_max_monthly) }}
                </p>
              </div>

              <div class="pa-subcard space-y-1.5">
                <div class="flex items-baseline justify-between gap-2">
                  <span class="text-[12px] text-[var(--text-secondary)]">本月还能追加（与左侧共用现金余量）</span>
                  <strong class="text-[18px] font-semibold font-numeric text-[var(--text-primary)]">
                    {{ moneyText(report.cash_ledger.monthly_additional_capacity?.amount) }}
                  </strong>
                </div>
                <p class="text-[12px] text-[var(--text-secondary)]">
                  两者合计总上限 {{ moneyText(report.cash_ledger.shared_cash_pool.combined_total_cap) }}；先用满一次性后，本月还可追加 {{ moneyText(report.cash_ledger.shared_cash_pool.monthly_remaining_after_max_one_time) }}
                </p>
                <p class="text-[12px] text-[var(--text-tertiary)]">
                  {{ report.cash_ledger.shared_cash_pool.note }}
                </p>
              </div>

              <div class="pa-subcard space-y-1.5">
                <div class="flex items-baseline justify-between gap-2">
                  <span class="text-[12px] text-[var(--text-secondary)]">{{ report.cash_ledger.earliest_action.label }}</span>
                  <strong class="text-[16px] font-semibold font-numeric text-[var(--text-primary)]">
                    {{ report.cash_ledger.earliest_action.effective_trade_date || '待核对 / 暂不动' }}
                  </strong>
                </div>
                <p class="text-[12px] text-[var(--text-secondary)]">
                  {{ report.cash_ledger.earliest_action.reason }}
                </p>
                <dl
                  v-if="report.cash_ledger.earliest_action.effective_trade_date"
                  class="pa-kv pt-1"
                >
                  <div>
                    <dt>支付扣款 / 有效交易日</dt>
                    <dd class="font-numeric">
                      {{ report.cash_ledger.earliest_action.payment_deduction_date }} / {{ report.cash_ledger.earliest_action.effective_trade_date }}
                    </dd>
                  </div>
                  <div>
                    <dt>申购截止时间</dt>
                    <dd>{{ report.cash_ledger.earliest_action.submit_deadline }}</dd>
                  </div>
                  <div>
                    <dt>预计确认日参考（境内 / QDII）</dt>
                    <dd class="font-numeric">
                      {{ report.cash_ledger.earliest_action.estimated_confirm_date || '待核对' }} / {{ report.cash_ledger.earliest_action.qdii_confirm_date || '待核对' }}
                    </dd>
                  </div>
                </dl>
                <p
                  v-if="report.cash_ledger.earliest_action.prior_breach_warning"
                  class="text-[12px] text-[var(--status-error)]"
                >
                  {{ report.cash_ledger.earliest_action.prior_breach_warning }}
                </p>
              </div>

              <div
                v-if="report.cash_ledger.monthly_runway"
                class="pa-subcard space-y-1.5"
              >
                <div class="flex items-baseline justify-between gap-2">
                  <span class="text-[12px] text-[var(--text-secondary)]">36 个月月度跑道（发薪前 1 日扣款）</span>
                  <strong class="text-[16px] font-semibold font-numeric text-[var(--text-primary)]">
                    {{ moneyText(report.cash_ledger.monthly_runway.max_sustainable_monthly_extra_36m) }}/月
                  </strong>
                </div>
                <p class="text-[12px] text-[var(--text-primary)]">
                  {{ report.cash_ledger.monthly_runway.max_sustainable_note }}
                </p>
                <p class="text-[12px] text-[var(--text-secondary)]">
                  零追加基线：{{ report.cash_ledger.monthly_runway.baseline_zero_extra.status_text }}
                </p>
                <p
                  v-if="report.cash_ledger.monthly_runway.with_configured_extra"
                  class="text-[12px] text-[var(--text-secondary)]"
                >
                  按月追加 {{ moneyText(report.cash_ledger.monthly_runway.configured_monthly_extra) }}：{{ report.cash_ledger.monthly_runway.with_configured_extra.status_text }}
                </p>
                <p
                  v-if="report.cash_ledger.monthly_runway.after_one_time_and_monthly_extra"
                  class="text-[12px] text-[var(--text-tertiary)]"
                >
                  先用完一次性预算后再按月追加：{{ report.cash_ledger.monthly_runway.after_one_time_and_monthly_extra.status_text }}
                </p>
              </div>
            </div>

            <!-- 五情景压力对照表 -->
            <div class="space-y-2">
              <h3 class="text-[14px] font-medium text-[var(--text-primary)]">
                五情景压力对照（{{ report.cash_ledger.horizon_start }} 至 {{ report.cash_ledger.horizon_end }}）
              </h3>
              <div
                tabindex="0"
                role="region"
                aria-label="五情景压力对照表"
                class="pa-table-wrap"
              >
                <table class="pa-table">
                  <thead>
                    <tr>
                      <th scope="col">
                        情景
                      </th>
                      <th
                        scope="col"
                        class="text-right"
                      >
                        最低余额（同日先扣）
                      </th>
                      <th
                        scope="col"
                        class="text-right"
                      >
                        最低日期
                      </th>
                      <th
                        scope="col"
                        class="text-right"
                      >
                        相对保留线
                      </th>
                      <th
                        scope="col"
                        class="text-right"
                      >
                        期末余额
                      </th>
                      <th
                        scope="col"
                        class="text-right"
                      >
                        超期末顺延在途
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="sc in ledgerScenariosList"
                      :key="sc.key"
                    >
                      <th scope="row">
                        <span class="font-medium text-[var(--text-primary)]">{{ sc.label }}</span>
                      </th>
                      <td
                        data-label="最低余额"
                        class="font-numeric text-right"
                        :class="sc.breaches_floor ? 'text-[var(--status-error)] font-medium' : ''"
                      >
                        {{ moneyText(sc.min_balance) }}
                      </td>
                      <td
                        data-label="最低日期"
                        class="font-numeric text-right"
                      >
                        {{ sc.min_date }}
                      </td>
                      <td
                        data-label="相对保留线"
                        class="font-numeric text-right"
                        :class="sc.breaches_floor ? 'text-[var(--status-error)]' : ''"
                      >
                        <template v-if="sc.breaches_floor">
                          跌破 {{ moneyText(sc.floor_gap) }}
                        </template>
                        <template v-else-if="sc.touches_floor">
                          刚好触线（¥0.00）
                        </template>
                        <template v-else>
                          余量 +{{ moneyText(sc.floor_buffer) }}
                        </template>
                      </td>
                      <td
                        data-label="期末余额"
                        class="font-numeric text-right"
                      >
                        {{ moneyText(sc.end_balance) }}
                      </td>
                      <td
                        data-label="超期末顺延在途"
                        class="font-numeric text-right"
                      >
                        {{ sc.deferred_after_horizon_total !== '0.00' ? moneyText(sc.deferred_after_horizon_total) : '—' }}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>

            <!-- 逐日余额与最低点明细 -->
            <div class="space-y-3 border-t border-[var(--border-subtle)] pt-3">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <h3 class="text-[14px] font-medium text-[var(--text-primary)]">
                  逐日余额与最低点明细
                </h3>
                <button
                  type="button"
                  class="text-filter min-h-[44px]"
                  :class="{ 'is-active': dailyShowAll }"
                  @click="dailyShowAll = !dailyShowAll"
                >
                  {{ dailyShowAll ? '仅看变动日与最低日' : '展开全部逐日' }}
                </button>
              </div>

              <div
                role="tablist"
                aria-label="切换逐日压力情景"
                class="flex flex-wrap gap-2"
              >
                <button
                  v-for="sc in ledgerScenariosList"
                  :key="sc.key"
                  type="button"
                  role="tab"
                  :aria-selected="activeLedgerScenario === sc.key"
                  class="text-filter min-h-[44px]"
                  :class="{ 'is-active': activeLedgerScenario === sc.key }"
                  @click="activeLedgerScenario = sc.key"
                >
                  {{ sc.label }}
                </button>
              </div>

              <div
                v-if="selectedLedgerScenario"
                tabindex="0"
                role="region"
                aria-label="逐日现金余额表"
                class="pa-table-wrap"
              >
                <table class="pa-table">
                  <thead>
                    <tr>
                      <th scope="col">
                        日期
                      </th>
                      <th
                        scope="col"
                        class="text-right"
                      >
                        期初余额
                      </th>
                      <th
                        scope="col"
                        class="text-right"
                      >
                        当日支出
                      </th>
                      <th
                        scope="col"
                        class="text-right"
                      >
                        先扣盘中最低
                      </th>
                      <th
                        scope="col"
                        class="text-right"
                      >
                        当日入账
                      </th>
                      <th
                        scope="col"
                        class="text-right"
                      >
                        日终余额
                      </th>
                      <th scope="col">
                        当日收付明细
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="row in visibleDailyRows"
                      :key="row.date"
                      :class="row.breaches_floor ? 'bg-[var(--status-error-bg)]' : row.is_min_day ? 'bg-[var(--bg-elevated)]' : ''"
                    >
                      <th scope="row">
                        <span class="font-numeric font-medium text-[var(--text-primary)]">{{ row.date }}</span>
                        <span
                          v-if="row.is_min_day"
                          class="ml-1.5 pa-badge pa-badge--warn"
                        >
                          最低日
                        </span>
                        <span
                          v-if="row.breaches_floor"
                          class="ml-1 pa-badge pa-badge--error"
                        >
                          破底线
                        </span>
                      </th>
                      <td
                        data-label="期初余额"
                        class="font-numeric text-right"
                      >
                        {{ moneyText(row.opening_balance) }}
                      </td>
                      <td
                        data-label="当日支出"
                        class="font-numeric text-right"
                      >
                        {{ row.outflow_total !== '0.00' ? `-${moneyText(row.outflow_total)}` : '—' }}
                      </td>
                      <td
                        data-label="先扣盘中最低"
                        class="font-numeric text-right"
                        :class="row.breaches_floor ? 'text-[var(--status-error)] font-medium' : ''"
                      >
                        {{ moneyText(row.intraday_min_balance) }}
                      </td>
                      <td
                        data-label="当日入账"
                        class="font-numeric text-right"
                      >
                        {{ row.inflow_total !== '0.00' ? `+${moneyText(row.inflow_total)}` : '—' }}
                      </td>
                      <td
                        data-label="日终余额"
                        class="font-numeric text-right"
                      >
                        {{ moneyText(row.closing_balance) }}
                      </td>
                      <td data-label="当日收付明细">
                        <template v-if="row.events.length">
                          <span
                            v-for="(ev, idx) in row.events"
                            :key="idx"
                            class="block text-[12px] text-[var(--text-secondary)]"
                          >
                            {{ ev.direction === 'inflow' ? '+' : '-' }}{{ moneyText(ev.amount) }} {{ ev.label }}
                          </span>
                        </template>
                        <span
                          v-else
                          class="text-[12px] text-[var(--text-tertiary)]"
                        >
                          无变动
                        </span>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <div
                v-if="selectedLedgerScenario?.deferred_after_horizon_inflows.length"
                class="rounded-(--radius-control) border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 text-[12px] text-[var(--text-secondary)]"
              >
                <p class="font-medium text-[var(--text-primary)]">
                  本情景顺延超期末在途（不计入期末余额，合计 {{ moneyText(selectedLedgerScenario.deferred_after_horizon_total) }}）：
                </p>
                <ul class="mt-1 space-y-0.5">
                  <li
                    v-for="(item, idx) in selectedLedgerScenario.deferred_after_horizon_inflows"
                    :key="idx"
                  >
                    {{ item.label }} {{ moneyText(item.amount) }}（原 {{ item.original_date }} → 顺延至 {{ item.shifted_date }}）
                  </li>
                </ul>
              </div>
            </div>

            <div
              v-if="report.cash_ledger.assumptions.length || report.cash_ledger.monthly_runway?.assumptions.length"
              class="border-t border-[var(--border-subtle)] pt-3 text-[12px] text-[var(--text-tertiary)] space-y-1"
            >
              <p class="font-medium text-[var(--text-secondary)]">
                计算假设与口径说明
              </p>
              <ul class="list-disc pl-4 space-y-0.5">
                <li
                  v-for="(note, idx) in [...report.cash_ledger.assumptions, ...(report.cash_ledger.monthly_runway?.assumptions ?? [])]"
                  :key="idx"
                >
                  {{ note }}
                </li>
              </ul>
            </div>
          </template>
        </section>

        <!-- 行动步骤与核对条件 -->
        <section
          v-if="hasActions"
          aria-label="行动步骤与核对条件"
          class="pa-panel space-y-4"
        >
          <h2 class="pa-heading">
            可执行与待核对动作
          </h2>

          <div
            v-if="report.actions.paused_recurring_codes.length"
            class="rounded-(--radius-control) border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-3 text-[13px]"
          >
            <p class="font-medium text-[var(--text-primary)]">
              建议先停定投：{{ report.actions.paused_recurring_codes.join('、') }}
            </p>
            <p class="mt-1 text-[var(--text-secondary)]">
              在支付宝核对暂停生效日与近期已受理扣款，减少重复扣款占用可用现金。
            </p>
          </div>

          <div
            v-for="item in report.actions.buy"
            :key="item.id"
            class="pa-subcard space-y-2"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <strong class="text-[14px] text-[var(--text-primary)]">
                买入 · {{ item.fund_code }} {{ item.fund_name }}
              </strong>
              <span
                class="pa-badge"
                :class="item.status === 'executable' ? 'pa-badge--info' : item.status === 'blocked' ? 'pa-badge--error' : 'pa-badge--warn'"
              >
                {{ actionStatusLabel[item.status] ?? item.status }}
              </span>
            </div>
            <dl class="pa-kv">
              <div>
                <dt>首笔可执行额</dt>
                <dd class="font-numeric">
                  {{ item.executable_amount !== null ? moneyText(item.executable_amount) : '不可下单' }}
                </dd>
              </div>
              <div>
                <dt>复算上限</dt>
                <dd class="font-numeric">
                  {{ moneyText(item.first_amount_cap) }}（{{ item.limiting_factors.join(' / ') }}）
                </dd>
              </div>
              <div>
                <dt>渠道当日限额 / 剩余</dt>
                <dd class="font-numeric">
                  {{ moneyText(item.channel_daily_limit) }} / {{ moneyText(item.channel_remaining) }}（已占 {{ moneyText(item.channel_occupied_today) }}）
                </dd>
              </div>
              <div>
                <dt>最小起购 / 预计申购费</dt>
                <dd class="font-numeric">
                  {{ moneyText(item.min_purchase_amount) }} / {{ item.estimated_fee !== null ? moneyText(item.estimated_fee) : '费率待核' }}
                </dd>
              </div>
              <div v-if="item.timing">
                <dt>{{ item.timing.earliest_review_date ? '最早复核日（额度待核）' : '扣款 / 有效交易日' }}</dt>
                <dd class="font-numeric">
                  <template v-if="item.timing.earliest_review_date">
                    {{ item.timing.earliest_review_date }} 15:00 前（参考余量 {{ moneyText(item.timing.future_cash_allowable) }}）
                  </template>
                  <template v-else-if="item.timing.effective_trade_date">
                    {{ item.timing.payment_deduction_date }} / {{ item.timing.effective_trade_date }}（15:00 前）
                  </template>
                  <template v-else>
                    {{ item.timing.timing_status === 'suspended_recovery_unknown' ? '暂停申购（恢复日未知）' : '待核对' }}
                  </template>
                </dd>
              </div>
              <div v-if="item.timing">
                <dt>预计确认日（参考）</dt>
                <dd class="font-numeric">
                  {{ item.timing.estimated_confirm_date || '待核对' }}
                </dd>
              </div>
              <div v-if="item.subsequent_batch_dates.length">
                <dt>后续批次</dt>
                <dd>
                  {{ item.subsequent_batch_dates.join('、') }} · 每批 {{ moneyText(item.subsequent_batch_amount) }}
                </dd>
              </div>
            </dl>
            <p class="text-[13px] text-[var(--text-secondary)]">
              {{ item.reasons.join('；') }}
            </p>
            <p class="text-[12px] text-[var(--text-tertiary)]">
              当次复核：{{ item.review_conditions.join('；') }}
            </p>
          </div>

          <div
            v-for="item in report.actions.sell"
            :key="item.id"
            class="pa-subcard space-y-2"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <strong class="text-[14px] text-[var(--text-primary)]">
                减仓 · {{ item.fund_code }} {{ item.fund_name }}
              </strong>
              <span
                class="pa-badge"
                :class="item.status === 'executable' ? 'pa-badge--info' : item.status === 'blocked' ? 'pa-badge--error' : 'pa-badge--warn'"
              >
                {{ actionStatusLabel[item.status] ?? item.status }}
              </span>
            </div>
            <dl class="pa-kv">
              <div>
                <dt>预估减仓市值</dt>
                <dd class="font-numeric">
                  {{ moneyText(item.estimated_gross_amount) }}
                </dd>
              </div>
              <div>
                <dt>已确认可卖份额</dt>
                <dd class="font-numeric">
                  {{ item.confirmed_sellable_shares !== null ? `${item.confirmed_sellable_shares} 份` : '缺失待核' }}
                </dd>
              </div>
              <div>
                <dt>预计净到账</dt>
                <dd class="font-numeric">
                  {{ item.estimated_net_proceeds !== null ? moneyText(item.estimated_net_proceeds) : '待核费率与份额' }}
                </dd>
              </div>
              <div>
                <dt>预计到账依据</dt>
                <dd>{{ item.settlement_note || '缺失待核' }}</dd>
              </div>
              <div v-if="item.timing">
                <dt>有效申请日 / 预计确认日（参考）</dt>
                <dd class="font-numeric">
                  {{ item.timing.effective_trade_date || '待核对' }} / {{ item.timing.estimated_confirm_date || '待核对' }}
                </dd>
              </div>
            </dl>
            <p class="text-[13px] text-[var(--text-secondary)]">
              {{ item.reasons.join('；') }}
            </p>
            <p class="text-[12px] text-[var(--text-tertiary)]">
              当次复核：{{ item.review_conditions.join('；') }}
            </p>
          </div>
        </section>

        <!-- 同快照方案与现金对照表（Responsive Table） -->
        <section
          aria-label="现金与方案对照"
          class="pa-panel space-y-4"
        >
          <div>
            <h2
              id="scenario-table-title"
              class="pa-heading"
            >
              同一快照方案对照（维持现状 / 分批买入 / 调整旧仓）
            </h2>
            <p class="mt-1 text-[12px] text-[var(--text-secondary)]">
              静态固定当前净值复算；同日支出按先扣后入检查保留线；待到账赎回在到账前不增加可用现金。
            </p>
          </div>

          <div
            tabindex="0"
            role="region"
            aria-labelledby="scenario-table-title"
            class="pa-table-wrap"
          >
            <table class="pa-table">
              <caption class="sr-only">
                维持现状、分批买入与调整旧仓现金及配置对照
              </caption>
              <thead>
                <tr>
                  <th scope="col">
                    方案
                  </th>
                  <th
                    scope="col"
                    class="text-right"
                  >
                    本期申购扣款
                  </th>
                  <th
                    scope="col"
                    class="text-right"
                  >
                    最低余额（未到账前）
                  </th>
                  <th
                    scope="col"
                    class="text-right"
                  >
                    期末余额（到账后）
                  </th>
                  <th
                    scope="col"
                    class="text-right"
                  >
                    工资延迟 {{ report.horizon.salary_delay_days }} 天最低
                  </th>
                  <th
                    scope="col"
                    class="text-right"
                  >
                    基金账面 / 前3占比
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="sc in report.scenarios"
                  :key="sc.key"
                >
                  <th scope="row">
                    <span class="font-medium text-[var(--text-primary)]">{{ sc.title }}</span>
                    <span class="mt-0.5 block text-[12px] font-normal text-[var(--text-secondary)]">
                      {{ sc.subtitle }}
                    </span>
                  </th>
                  <td
                    data-label="本期申购扣款"
                    class="font-numeric text-right"
                  >
                    {{ moneyText(sc.total_purchase_outflow) }}
                  </td>
                  <td
                    data-label="最低余额（未到账前）"
                    class="font-numeric text-right"
                    :class="sc.cash?.breaches_floor ? 'text-[var(--status-error)]' : ''"
                  >
                    <template v-if="sc.cash">
                      {{ moneyText(sc.cash.min_balance_before_pending) }}
                      <span class="block text-[12px] text-[var(--text-tertiary)]">
                        {{ sc.cash.min_balance_date }}
                        <template v-if="sc.cash.has_salary && sc.cash.pre_salary_min !== sc.cash.pre_salary_same_day_min">
                          · 同日先扣 {{ moneyText(sc.cash.pre_salary_same_day_min) }}
                        </template>
                      </span>
                    </template>
                    <template v-else>
                      待补现金档案
                    </template>
                  </td>
                  <td
                    data-label="期末余额（到账后）"
                    class="font-numeric text-right"
                  >
                    <template v-if="sc.cash">
                      {{ moneyText(sc.cash.end_balance_after_pending) }}
                      <span
                        v-if="sc.cash.end_balance_after_pending !== sc.cash.end_balance_before_pending"
                        class="block text-[12px] text-[var(--text-tertiary)]"
                      >
                        未到账 {{ moneyText(sc.cash.end_balance_before_pending) }}
                      </span>
                    </template>
                    <template v-else>
                      待补现金档案
                    </template>
                  </td>
                  <td
                    data-label="工资延迟最低"
                    class="font-numeric text-right"
                    :class="sc.cash?.delayed_salary_breaches_floor ? 'text-[var(--status-error)]' : ''"
                  >
                    <template v-if="sc.cash">
                      {{ moneyText(sc.cash.delayed_salary_min) }}
                      <span
                        v-if="sc.cash.delayed_salary_breaches_floor"
                        class="block text-[12px] text-[var(--status-error)]"
                      >
                        低于底线 {{ moneyText(sc.cash.delayed_salary_floor_gap) }}
                      </span>
                    </template>
                    <template v-else>
                      —
                    </template>
                  </td>
                  <td
                    data-label="基金账面 / 前3占比"
                    class="font-numeric text-right"
                  >
                    {{ moneyText(sc.fund_total_after) }}
                    <span class="block text-[12px] text-[var(--text-tertiary)]">
                      前 3 合计 {{ percentText(sc.top3_weight_pct_after) }}
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <details
            v-if="report.reconciliation_items.length"
            class="pa-details"
          >
            <summary
              tabindex="0"
              class="pa-summary"
            >
              在途与已含期初现金核对（{{ report.reconciliation_items.length }} 项）
            </summary>
            <ul class="space-y-2 pb-2 text-[13px]">
              <li
                v-for="item in report.reconciliation_items"
                :key="item.id"
                class="pa-subcard"
              >
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <span class="font-medium text-[var(--text-primary)]">{{ item.label }}</span>
                  <span class="font-numeric text-[var(--text-primary)]">{{ moneyText(item.amount) }}</span>
                </div>
                <p class="mt-1 text-[12px] text-[var(--text-secondary)]">
                  {{ item.treatment }}
                </p>
              </li>
            </ul>
          </details>
        </section>

        <!-- 市场与组合关系 -->
        <section
          v-if="report.markets.length"
          aria-label="市场与组合关系"
          class="pa-panel space-y-3"
        >
          <h2 class="pa-heading">
            市场变化与当前组合的关系
          </h2>
          <div class="grid gap-3 md:grid-cols-2">
            <div
              v-for="mkt in report.markets"
              :key="mkt.market_key"
              class="pa-subcard space-y-2"
            >
              <div class="flex flex-wrap items-center justify-between gap-2">
                <strong class="text-[14px] text-[var(--text-primary)]">{{ mkt.market_label }}</strong>
                <span class="text-[12px] text-[var(--text-tertiary)]">
                  关联持仓：{{ mkt.related_holding_codes.length ? mkt.related_holding_codes.join('、') : '当前无直接关联' }}
                </span>
              </div>
              <ul class="space-y-1 text-[12px] text-[var(--text-secondary)]">
                <li
                  v-for="ind in mkt.indicators"
                  :key="ind.symbol"
                  class="flex flex-wrap items-baseline justify-between gap-2"
                >
                  <span>
                    {{ ind.name }}（{{ ind.currency }} · {{ ind.trade_date || '日期待补' }}<template v-if="ind.quoted_at && ind.quoted_at.length > 10"> · 报价 {{ formatBeijingDateTime(ind.quoted_at, '—') }} 北京时间</template> · {{ evidenceStatusLabel[ind.status] ?? ind.status }}）
                  </span>
                  <span class="font-numeric text-[var(--text-primary)]">
                    <template v-if="ind.instrument_type === 'bond_yield'">
                      {{ typeof ind.last_price === 'number' ? `${ind.last_price.toFixed(4)}%` : (ind.last_price ?? '—') }}
                      <template v-if="typeof ind.change_bp === 'number'">
                        / {{ `${ind.change_bp > 0 ? '+' : ''}${ind.change_bp.toFixed(2)} bp` }}
                      </template>
                    </template>
                    <template v-else>
                      {{ ind.last_price ?? '—' }}
                      <template v-if="ind.change_pct !== null && ind.change_pct !== undefined">
                        / {{ typeof ind.change_pct === 'number' ? `${ind.change_pct > 0 ? '+' : ''}${ind.change_pct.toFixed(2)}%` : ind.change_pct }}
                      </template>
                    </template>
                  </span>
                </li>
              </ul>
              <p class="text-[13px] text-[var(--text-primary)]">
                {{ mkt.interpretation }}
              </p>
              <p class="text-[12px] text-[var(--text-secondary)]">
                反面与边界：{{ mkt.counterargument }}
              </p>
              <p class="text-[12px] text-[var(--text-tertiary)]">
                口径：{{ mkt.basis_distinction }} · 证据 {{ mkt.evidence_ids.map(id => id.toUpperCase()).join('、') }}
              </p>
            </div>
          </div>
        </section>

        <!-- 逐只持仓判断 -->
        <section
          aria-label="逐只持仓处理建议"
          class="pa-panel space-y-3"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 class="pa-heading">
                逐只持仓判断（{{ report.holdings.length }} 只）
              </h2>
              <p class="text-[12px] text-[var(--text-secondary)]">
                账面合计 {{ moneyText(report.hero.holdings_total) }}，按当前金额降序；每只附反对理由、证据日期与复核条件。
              </p>
            </div>
            <div class="flex gap-2">
              <button
                type="button"
                class="text-filter min-h-[44px]"
                :class="{ 'is-active': holdingFilter === 'all' }"
                @click="holdingFilter = 'all'"
              >
                全部（{{ report.holdings.length }}）
              </button>
              <button
                type="button"
                class="text-filter min-h-[44px]"
                :class="{ 'is-active': holdingFilter === 'actionable' }"
                @click="holdingFilter = 'actionable'"
              >
                需处理
              </button>
            </div>
          </div>

          <p
            v-if="!filteredHoldings.length"
            class="text-[13px] text-[var(--text-secondary)]"
          >
            {{ report.holdings.length ? '当前没有需要特别操作的持仓。' : '真实持仓为空。' }}
          </p>

          <div class="space-y-2.5">
            <details
              v-for="item in filteredHoldings"
              :key="item.code"
              class="pa-subcard"
            >
              <summary
                tabindex="0"
                class="pa-holding-summary"
              >
                <div class="min-w-0 flex-1">
                  <div class="flex flex-wrap items-center gap-2">
                    <span class="text-[14px] font-medium text-[var(--text-primary)]">
                      {{ item.code }} {{ item.name }}
                    </span>
                    <span class="pa-badge pa-badge--muted">{{ item.share_class }}</span>
                    <span
                      class="pa-badge"
                      :class="item.action_status === 'executable' ? 'pa-badge--info' : item.action_status === 'blocked' ? 'pa-badge--error' : item.action_status === 'needs_review' ? 'pa-badge--warn' : 'pa-badge--muted'"
                    >
                      {{ item.action }}
                    </span>
                  </div>
                  <p class="mt-1 text-[12px] text-[var(--text-secondary)]">
                    证据日 {{ item.evidence_date }} · 净值涨跌 {{ percentText(item.daily_return_pct) }}
                    <template v-if="item.tracking_status === 'blocked'">
                      · 净值基准待确认
                    </template>
                  </p>
                </div>
                <div class="shrink-0 text-right font-numeric">
                  <span class="block text-[14px] text-[var(--text-primary)]">{{ moneyText(item.amount) }}</span>
                  <span class="block text-[12px] text-[var(--text-secondary)]">
                    占比 {{ percentText(item.weight_pct) }} · 盈亏 {{ signedMoneyText(item.holding_profit) }}
                  </span>
                </div>
              </summary>
              <div class="mt-3 space-y-2 border-t border-[var(--border-subtle)] pt-3 text-[13px]">
                <p class="text-[var(--text-primary)]">
                  <strong>判断依据：</strong>{{ item.reason }}
                </p>
                <p class="text-[var(--text-secondary)]">
                  <strong>反对理由与风险：</strong>{{ item.counterargument }}
                </p>
                <p class="text-[var(--text-secondary)]">
                  <strong>复核条件：</strong>{{ item.review_conditions.join('；') }}
                </p>
                <p class="text-[12px] text-[var(--text-tertiary)]">
                  引用证据：{{ item.evidence_ids.map(id => id.toUpperCase()).join('、') }}
                </p>
              </div>
            </details>
          </div>
        </section>

        <!-- 同类基金公开对比 -->
        <section
          v-if="report.comparisons.length"
          aria-label="同类候选公开对比"
          class="pa-panel space-y-3"
        >
          <h2 class="pa-heading">
            同类候选公开对比（独立公开目录）
          </h2>
          <div class="space-y-2.5">
            <div
              v-for="comp in report.comparisons"
              :key="comp.peer_group"
              class="pa-subcard space-y-1.5 text-[13px]"
            >
              <strong class="text-[var(--text-primary)]">{{ comp.title }}</strong>
              <p class="text-[var(--text-secondary)]">
                {{ comp.summary }}
              </p>
              <p class="text-[12px] text-[var(--text-tertiary)]">
                取舍提示：{{ comp.tradeoff }} · 证据 {{ comp.supporting_evidence_ids.map(id => id.toUpperCase()).join('、') }}
              </p>
            </div>
          </div>
        </section>

        <!-- 证据缺口与原始证据明细 -->
        <section
          aria-label="证据缺口与原始来源"
          class="pa-panel space-y-2"
        >
          <details
            v-if="report.gaps.length"
            open
            class="pa-details"
          >
            <summary
              tabindex="0"
              class="pa-summary"
            >
              待核对与证据缺口（{{ report.gaps.length }}）
            </summary>
            <ul class="space-y-2 pb-2 text-[13px]">
              <li
                v-for="(gap, idx) in report.gaps"
                :key="`${gap.code}-${idx}`"
                class="flex items-start gap-2 text-[var(--text-secondary)]"
              >
                <span
                  class="pa-badge shrink-0"
                  :class="gap.severity === 'blocking' ? 'pa-badge--error' : 'pa-badge--warn'"
                >
                  {{ gap.severity === 'blocking' ? '阻断' : '核对' }}
                </span>
                <span>{{ gap.label }}</span>
              </li>
            </ul>
          </details>

          <details class="pa-details">
            <summary
              tabindex="0"
              class="pa-summary"
            >
              完整冻结证据清单（{{ Object.keys(report.evidence).length }} 条）
            </summary>
            <ul class="space-y-3 pb-2 text-[13px] text-[var(--text-secondary)]">
              <li
                v-for="(ev, eid) in report.evidence"
                :key="eid"
                class="border-l-2 border-[var(--border-default)] pl-3 [overflow-wrap:anywhere]"
              >
                <p class="font-medium text-[var(--text-primary)]">
                  {{ eid.toUpperCase() }} · {{ ev.source }} · {{ evidenceStatusLabel[ev.status] ?? ev.status }}
                </p>
                <p class="mt-0.5">
                  {{ ev.record }}
                </p>
                <p
                  v-if="ev.obtained_at"
                  class="text-[12px] text-[var(--text-tertiary)]"
                >
                  取得时间 {{ formatBeijing(ev.obtained_at) }}（北京时间）
                </p>
                <dl
                  v-if="Object.keys(ev.details).length"
                  class="mt-1 space-y-0.5 text-[12px]"
                >
                  <div
                    v-for="(val, key) in ev.details"
                    :key="key"
                    class="flex flex-wrap gap-x-2"
                  >
                    <dt class="text-[var(--text-tertiary)]">
                      {{ key }}：
                    </dt>
                    <dd>{{ val }}</dd>
                  </div>
                </dl>
                <a
                  v-if="ev.url"
                  :href="ev.url"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="inline-flex min-h-[44px] items-center underline underline-offset-2"
                >
                  打开公开原文
                </a>
              </li>
            </ul>
          </details>
        </section>
      </article>
    </div>

    <TodayDecisionDrawer ref="todayDecision" />
    <DecisionRulesDrawer
      v-model:show="rulesOpen"
      @updated="loadInitial"
    />
    <PortfolioProfileDrawer
      v-model:show="drawerOpen"
      :profile="profile"
      @saved="handleProfileSaved"
    />
  </section>
</template>

<style scoped>
.pa-panel {
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-container);
  background: var(--bg-surface);
  padding: 16px;
}

.pa-subcard {
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-control);
  background: var(--bg-elevated);
  padding: 12px;
}

.pa-metric {
  display: flex;
  flex-direction: column;
  gap: 6px;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-container);
  background: var(--bg-surface);
  padding: 14px;
  min-width: 0;
}

.pa-metric__label {
  font-size: 12px;
  color: var(--text-secondary);
}

.pa-metric__value {
  font-size: 18px;
  font-weight: 600;
  color: var(--text-primary);
  overflow-wrap: anywhere;
}

.pa-metric__sub {
  font-size: 12px;
  color: var(--text-tertiary);
  overflow-wrap: anywhere;
}

.pa-heading {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
}

.pa-badge {
  display: inline-flex;
  align-items: center;
  border-radius: var(--radius-control);
  padding: 2px 8px;
  font-size: 12px;
  font-weight: 500;
}

.pa-badge--info {
  background: var(--status-info-bg);
  color: var(--status-info);
}

.pa-badge--warn {
  background: var(--status-warning-bg);
  color: var(--status-warning);
}

.pa-badge--error {
  background: var(--status-error-bg);
  color: var(--status-error);
}

.pa-badge--muted {
  background: var(--status-muted-bg);
  color: var(--text-tertiary);
}

.pa-select {
  width: 100%;
  min-height: 44px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-control);
  background: var(--bg-elevated);
  color: var(--text-primary);
  padding: 8px 10px;
  font-size: 14px;
}

.pa-kv {
  display: grid;
  gap: 8px 16px;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  font-size: 13px;
}

.pa-kv dt {
  font-size: 12px;
  color: var(--text-tertiary);
}

.pa-kv dd {
  color: var(--text-primary);
  overflow-wrap: anywhere;
}

.pa-details {
  border-top: 1px solid var(--border-subtle);
}

.pa-details:first-child {
  border-top: 0;
}

.pa-summary {
  min-height: 44px;
  padding-block: 10px;
  cursor: pointer;
  font-size: 14px;
  font-weight: 500;
  color: var(--text-primary);
}

.pa-holding-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px 12px;
  min-height: 44px;
  cursor: pointer;
  list-style: none;
}

.pa-holding-summary::-webkit-details-marker {
  display: none;
}

/* 响应式表格：使用 @container 在窄容器自动堆叠成卡片，杜绝手机端横向溢出 */
.pa-table-wrap {
  max-inline-size: 100%;
  overflow-x: auto;
  container-type: inline-size;
}

.pa-table {
  width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 13px;
}

.pa-table thead th {
  border-bottom: 1px solid var(--border-default);
  padding: 10px 12px;
  font-size: 12px;
  font-weight: 500;
  color: var(--text-secondary);
  text-align: left;
  white-space: nowrap;
}

.pa-table thead th.text-right {
  text-align: right;
}

.pa-table tbody th,
.pa-table tbody td {
  border-bottom: 1px solid var(--border-subtle);
  padding: 12px;
  vertical-align: top;
  color: var(--text-primary);
}

.pa-table tbody th {
  text-align: left;
}

@container (width < 600px) {
  .pa-table,
  .pa-table thead,
  .pa-table tbody,
  .pa-table tr,
  .pa-table th,
  .pa-table td {
    display: block;
  }

  .pa-table thead {
    display: none;
  }

  .pa-table tbody tr {
    margin-block-end: 12px;
    border: 1px solid var(--border-subtle);
    border-radius: var(--radius-control);
    background: var(--bg-elevated);
    overflow: hidden;
  }

  .pa-table tbody tr:last-child {
    margin-block-end: 0;
  }

  .pa-table tbody th {
    border-bottom: 1px solid var(--border-subtle);
    background: var(--bg-surface);
    padding: 10px 12px;
  }

  .pa-table tbody td {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 12px;
    border-bottom: 1px solid var(--border-subtle);
    padding: 8px 12px;
    text-align: right;
  }

  .pa-table tbody td:last-child {
    border-bottom: 0;
  }

  .pa-table tbody td::before {
    content: attr(data-label);
    flex-shrink: 0;
    font-family: var(--font-ui);
    font-size: 12px;
    color: var(--text-secondary);
    text-align: left;
  }
}
</style>
