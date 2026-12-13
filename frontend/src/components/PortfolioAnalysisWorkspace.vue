<script setup lang="ts">
import { computed, onMounted, ref, shallowRef } from 'vue'
import {
  AlertTriangle,
  Compass,
  History,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
} from '@lucide/vue'
import {
  fetchDecisionRules,
  fetchPortfolioProfile,
  fetchPortfolioReport,
  fetchPortfolioReports,
  generatePortfolioReport,
} from '@/api/client'
import type {
  DecisionRuleState,
  PortfolioAnalysisReport,
  PortfolioCashLedgerScenario,
  PortfolioFundingProfile,
  PortfolioReportSummary,
} from '@/api/types'
import AllocationHealthChart from '@/components/AllocationHealthChart.vue'
import CashRunwayChart from '@/components/CashRunwayChart.vue'
import DecisionRulesDrawer from '@/components/DecisionRulesDrawer.vue'
import EmptyState from '@/components/EmptyState.vue'
import PortfolioProfileDrawer from '@/components/PortfolioProfileDrawer.vue'
import ProfitCalendarSection from '@/components/ProfitCalendarSection.vue'
import TodayDecisionDrawer from '@/components/TodayDecisionDrawer.vue'
import WorkbenchPageHeader from '@/components/WorkbenchPageHeader.vue'
import Button from '@/components/ui/Button.vue'
import { formatBeijingDateTime } from '@/shared/formatters'
import { useReportExpiry } from '@/shared/reportExpiry'
import { formatBeijing, formatDecimal, newIdempotencyKey } from '@/shared/simulation'

const loading = ref(true)
const generating = ref(false)
const loadingReport = ref(false)
const error = ref('')
const profile = ref<PortfolioFundingProfile | null>(null)
const rulesState = shallowRef<DecisionRuleState | null>(null)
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

const actionStatusLabel: Record<string, string> = {
  executable: '可执行',
  needs_review: '待核对',
  blocked: '暂不可做',
  hold: '继续持有',
}

const modelStatusLabel: Record<string, string> = {
  ok: '已核对',
  timeout: '解读超时（现金与方案计算仍完整）',
  model_failed: '解读暂不可用（现金与方案计算仍完整）',
  invalid_output: '解读未通过核验（现金与方案计算仍完整）',
}

const evidenceStatusLabel: Record<string, string> = {
  fresh: '最新',
  ok: '可用',
  recorded: '已记录',
  verified: '已核对',
  stale: '非最新',
  failed: '刷新失败',
  missing: '缺失',
  incomplete: '待补全',
  needs_channel_check: '待核对渠道',
  planned: '计划中',
  pending_arrival: '待到账',
  pending_confirmation: '待确认',
  confirmed: '已确认',
  calendar_or_session_unknown: '时段未知',
}

function moneyText(value: string | null | undefined): string {
  if (value === null || value === undefined || value === '') return '待补'
  const num = Number(value)
  if (!Number.isFinite(num)) return `¥${formatDecimal(value)}`
  if (num < 0) return `-¥${formatDecimal(String(Math.abs(num)))}`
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

function signedPercentText(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—'
  const num = Number(value)
  if (!Number.isFinite(num)) return String(value)
  const sign = num > 0 ? '+' : ''
  return `${sign}${num.toFixed(2)}%`
}

function marketToneClass(value: string | number | null | undefined): string {
  const num = Number(value)
  if (!Number.isFinite(num) || num === 0) return 'text-(--text-tertiary)'
  return num > 0 ? 'text-(--market-up-strong)' : 'text-(--market-down-strong)'
}

const isViewingHistory = computed(() => (
  Boolean(report.value && history.value.length > 0 && report.value.id !== history.value[0].id)
))

const expired = useReportExpiry(report)
const isSnapshot = computed(() => expired.value || isViewingHistory.value)
const cashStatus = computed(() => report.value?.cash_ledger?.capacity_status ?? report.value?.hero.capacity_status)
const capacityReady = computed(() => !isSnapshot.value && cashStatus.value === 'ready')
const cashIssues = computed(() => {
  const current = report.value
  if (!current) return []
  const issues = current.gaps
    .filter(gap => ['journal_reconciliation', 'starting_cash_missing', 'cash_floor_missing'].includes(gap.code))
    .map(gap => gap.label)
  if (current.gaps.some(gap => ['cash_verified_stale', 'cash_verified_at_missing'].includes(gap.code))) {
    issues.push(`请核对 ${current.horizon.start_date} 的可用余额。`)
  }
  for (const item of current.reconciliation_items) {
    if (item.status === 'overdue_unreconciled' || item.status === 'overdue_pending') {
      const treatment = item.direction === 'outflow' ? '核对是否已扣，测算已预留' : '核对是否到账，暂未计入'
      issues.push(`${item.label} ${moneyText(item.amount)}，${treatment}。`)
    }
  }
  return issues
})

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

const blockingGaps = computed(() => (
  (report.value?.gaps ?? []).filter(gap => gap.severity === 'blocking')
))

async function loadInitial() {
  loading.value = true
  error.value = ''
  try {
    const [loadedProfile, loadedHistory, loadedRules] = await Promise.all([
      fetchPortfolioProfile(),
      fetchPortfolioReports(),
      fetchDecisionRules().catch(() => null),
    ])
    profile.value = loadedProfile
    history.value = loadedHistory.items
    rulesState.value = loadedRules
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

async function selectReport(reportId: string, force = false) {
  if (loadingReport.value || (!force && report.value?.id === reportId)) return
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
    error.value = caught instanceof Error ? caught.message : '更新组合分析失败，可再次点击重试'
  } finally {
    generating.value = false
  }
}

function handleProfileSaved(saved: PortfolioFundingProfile) {
  profile.value = saved
  if (report.value) {
    void selectReport(report.value.id, true)
    void fetchPortfolioReports().then((res) => {
      history.value = res.items
    }).catch(() => {})
  }
}

onMounted(loadInitial)
</script>

<template>
  <section class="pa-workspace workbench-container flex flex-col gap-4">
    <WorkbenchPageHeader
      title="组合分析"
      description="一眼看清仓位偏不偏科、留足保留线还能投多少，以及下一步该动还是等"
    >
      <template #actions>
        <div class="header-actions flex flex-wrap items-center gap-2">
          <Button
            variant="accent"
            size="compact"
            @click="todayDecision?.openDecision()"
          >
            <template #icon>
              <Compass
                class="h-3.5 w-3.5 text-(--brand-accent)"
                :stroke-width="1.75"
              />
            </template>
            今日决策
          </Button>
          <Button
            variant="secondary"
            size="compact"
            :loading="generating"
            :disabled="generating"
            @click="runAnalysis"
          >
            <template #icon>
              <RefreshCw
                class="h-3.5 w-3.5"
                :stroke-width="1.75"
              />
            </template>
            {{ report ? '更新分析' : '生成分析' }}
          </Button>
          <Button
            variant="ghost"
            size="compact"
            :disabled="generating || loading || !profile"
            @click="drawerOpen = true"
          >
            <template #icon>
              <SlidersHorizontal
                class="h-3.5 w-3.5"
                :stroke-width="1.75"
              />
            </template>
            资金底账
          </Button>
          <Button
            variant="ghost"
            size="compact"
            @click="rulesOpen = true"
          >
            <template #icon>
              <ShieldCheck
                class="h-3.5 w-3.5"
                :stroke-width="1.75"
              />
            </template>
            规则
          </Button>
        </div>
      </template>
    </WorkbenchPageHeader>

    <slot />

    <div class="min-h-0 flex-1 space-y-4 overflow-y-auto pb-6">
      <ProfitCalendarSection />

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
        class="text-[13px] text-(--text-secondary)"
      >
        正在读取组合分析…
      </p>

      <EmptyState
        v-else-if="!report && !error"
        title="还没有组合分析"
        :description="profile?.exists
          ? '你的资金底账已填好，点击「生成分析」即可看到仓位健康度与未来 30 天现金水位。'
          : '先填一下手头现金与保留底线，或者直接点击「生成分析」看看当前仓位情况。'"
      >
        <template #actions>
          <div class="flex flex-wrap justify-center gap-2">
            <Button
              variant="secondary"
              size="sm"
              @click="drawerOpen = true"
            >
              填写资金底账
            </Button>
            <Button
              variant="primary"
              size="sm"
              :loading="generating"
              @click="runAnalysis"
            >
              生成分析
            </Button>
          </div>
        </template>
      </EmptyState>

      <article
        v-else-if="report"
        :key="report.id"
        class="space-y-4"
      >
        <!-- 仅在旧快照或降级时显示克制横幅，不把工程元信息摆在首屏 -->
        <div
          v-if="isSnapshot || report.model_status !== 'ok'"
          class="pa-notice"
          role="status"
        >
          <span v-if="isViewingHistory">
            正在查看历史快照（{{ formatBeijing(report.as_of) }}）。
          </span>
          <span v-else-if="expired">
            {{ formatBeijing(report.as_of) }} 的报告已过期。
          </span>
          <span v-if="report.model_status !== 'ok'">
            {{ modelStatusLabel[report.model_status] ?? report.model_status }}。
          </span>
          <button
            v-if="isSnapshot"
            type="button"
            class="pa-notice__btn ui-press"
            :disabled="generating"
            @click="runAnalysis"
          >
            按最新数据重算
          </button>
        </div>

        <!-- 第一层：首屏核心三卡（留足保留线还能投多少 / 最紧那天余钱 / 下一步动还是等） -->
        <section
          aria-label="核心结论"
          class="space-y-3"
        >
          <details
            v-if="isSnapshot"
            class="pa-panel pa-details"
          >
            <summary class="pa-summary">
              原报告摘要 · 持仓 {{ moneyText(report.hero.holdings_total) }}
            </summary>
            <p
              v-for="(line, idx) in report.plain_summary"
              :key="idx"
              class="text-[14px]"
            >
              {{ line }}
            </p>
          </details>
          <div
            v-else-if="!capacityReady"
            class="pa-panel flex flex-col items-start gap-2"
          >
            <div class="flex w-full flex-wrap items-center justify-between gap-2">
              <h2 class="pa-heading">
                {{ cashStatus === 'needs_verification' ? '现金待核对' : '资金底账待补全' }}
              </h2>
              <span class="text-[12px] text-(--text-secondary)">
                上次核对 {{ report.hero.cash_verified_at || '未记录' }}
              </span>
            </div>
            <p
              v-for="(issue, index) in cashIssues"
              :key="index"
              class="text-[13px] text-(--text-secondary)"
            >
              {{ issue }}
            </p>
            <p class="text-[13px] font-numeric">
              起点现金 {{ moneyText(report.hero.starting_cash) }} · 保留线 {{ moneyText(report.hero.cash_floor) }}
            </p>
            <p
              v-if="report.cash_ledger?.shared_cash_pool"
              class="text-[13px] text-(--text-secondary) font-numeric"
            >
              仅供参考 · 一次性上限 {{ moneyText(report.hero.max_investable_now) }}，本月追加上限 {{ moneyText(report.hero.monthly_additional_capacity) }}。两者共用现金，合计不超过 {{ moneyText(report.cash_ledger.shared_cash_pool.combined_total_cap) }}。
            </p>
            <Button
              size="compact"
              variant="secondary"
              :disabled="!profile || generating"
              @click="drawerOpen = true"
            >
              核对资金底账
            </Button>
          </div>
          <div
            v-else
            class="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:gap-3"
          >
            <div class="pa-metric">
              <span class="pa-metric__label">
                {{ report.hero.first_amount_fund_code ? '方案首笔金额' : '底账一次性上限' }}
              </span>
              <strong class="pa-metric__value font-numeric">
                <template v-if="report.hero.first_amount_fund_code">
                  {{ report.hero.first_amount !== null ? moneyText(report.hero.first_amount) : '先核对条件' }}
                </template>
                <template v-else-if="report.hero.max_investable_now !== undefined && report.hero.max_investable_now !== null">
                  {{ moneyText(report.hero.max_investable_now) }}
                </template>
                <template v-else>
                  先补现金起点
                </template>
              </strong>
              <span class="pa-metric__sub">
                <template v-if="report.hero.first_amount_fund_code">
                  {{ report.hero.first_amount_fund_code }}
                  <template v-if="report.hero.first_amount_status === 'executable'">
                    · 投完余 {{ moneyText(report.hero.cash_after_first) }}
                  </template>
                </template>
                <template v-else-if="report.hero.monthly_additional_capacity !== undefined && report.hero.monthly_additional_capacity !== null">
                  本月追加上限 {{ moneyText(report.hero.monthly_additional_capacity) }}（共用额度）
                </template>
                <template v-else>
                  核对资金底账后更新分析
                </template>
              </span>
            </div>

            <div class="pa-metric">
              <span class="pa-metric__label">
                {{ report.hero.first_amount_fund_code ? '方案后最紧余钱（压力下）' : '最紧那天余钱（压力下）' }}
              </span>
              <div class="flex flex-wrap items-center gap-1.5">
                <strong
                  class="pa-metric__value font-numeric"
                  :class="(report.hero.combined_stress_breaches_floor ?? report.hero.breaches_floor) ? 'text-(--status-error)' : ''"
                >
                  {{ moneyText(report.hero.combined_stress_min ?? report.hero.min_balance_before_pending) }}
                </strong>
                <span
                  v-if="report.hero.combined_stress_breaches_floor ?? report.hero.breaches_floor"
                  class="pa-badge pa-badge--error"
                >
                  低于保留线
                </span>
              </div>
              <span class="pa-metric__sub font-numeric">
                保留线 {{ moneyText(report.hero.cash_floor) }}
                <template v-if="report.hero.first_amount_fund_code">
                  · 含分批方案扣款
                </template>
                <template v-if="report.hero.earliest_action_date">
                  · 最早 {{ report.hero.earliest_action_date }} 15:00 前
                </template>
              </span>
            </div>

            <div class="pa-metric col-span-2 sm:col-span-1">
              <span class="pa-metric__label">下一步建议</span>
              <strong class="pa-metric__value">
                {{ report.hero.next_step_headline }}
              </strong>
              <span class="pa-metric__sub font-numeric">
                起点现金 {{ moneyText(report.hero.starting_cash) }} · 核对于 {{ report.hero.cash_verified_at }}
                <template v-if="report.hero.executable_action_count > 0">
                  · 可做 {{ report.hero.executable_action_count }} 项
                </template>
                <template v-else-if="report.hero.review_action_count > 0">
                  · {{ report.hero.review_action_count }} 项待核对
                </template>
              </span>
            </div>
          </div>

          <div
            v-if="capacityReady"
            class="pa-panel space-y-2"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h2 class="pa-heading">
                资金与方案摘要
              </h2>
              <span class="text-[12px] text-(--text-tertiary) font-numeric">
                更新于 {{ formatBeijing(report.as_of) }}
              </span>
            </div>
            <ul class="space-y-1.5 text-[14px] leading-relaxed text-(--text-primary)">
              <li
                v-for="(line, idx) in report.plain_summary"
                :key="idx"
              >
                {{ line }}
              </li>
            </ul>
          </div>
        </section>

        <!-- 第一层可视化 ①：仓位偏不偏科（各方向当前占比 vs 目标区间） -->
        <section
          aria-label="仓位健康度"
          class="pa-panel space-y-3"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 class="pa-heading">
                仓位健康度
              </h2>
              <p class="mt-0.5 text-[12px] text-(--text-secondary)">
                各方向当前占比与你的目标区间对比，一眼看哪块偏重、哪块还能补
              </p>
            </div>
            <Button
              variant="ghost"
              size="compact"
              @click="rulesOpen = true"
            >
              调整目标区间
            </Button>
          </div>

          <AllocationHealthChart
            v-if="report.allocation && Number(report.allocation.total) > 0"
            :allocation="report.allocation"
            :targets="activeTargets"
            :qdii-limit-pct="activeQdiiLimit"
            :is-reference-target="!rulesState?.active"
          />
          <div
            v-else-if="report.allocation"
            class="pa-subcard text-[13px] text-(--text-secondary)"
          >
            当前暂无基金持仓，录入持仓后自动展示各方向占比与目标区间。
          </div>
          <div
            v-else
            class="pa-subcard flex flex-wrap items-center justify-between gap-2 text-[13px] text-(--text-secondary)"
          >
            <span>当前快照缺少方向占比图，按最新数据重算即可生成。</span>
            <Button
              variant="secondary"
              size="compact"
              :loading="generating"
              @click="runAnalysis"
            >
              更新分析
            </Button>
          </div>
        </section>

        <!-- 第一层可视化 ②：未来 30 天现金安全水位折线图 -->
        <section
          v-if="report.cash_ledger?.ready"
          aria-label="未来现金安全水位"
          class="pa-panel space-y-3"
        >
          <div class="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 class="pa-heading">
                {{ isSnapshot ? '原报告现金测算' : '未来现金安全水位' }}
              </h2>
              <p class="mt-0.5 text-[12px] text-(--text-secondary) font-numeric">
                {{ report.cash_ledger.horizon_start }} 至 {{ report.cash_ledger.horizon_end }} ·
                基于报告生成时的底账（不含本次新买扣款），模拟工资晚到 {{ report.cash_ledger.salary_delay_days }} 天或赎回未到账
              </p>
            </div>
            <span
              class="pa-badge"
              :class="isSnapshot ? 'pa-badge--muted' : capacityReady ? 'pa-badge--info' : 'pa-badge--warn'"
            >
              {{ isSnapshot ? '历史快照' : capacityReady ? '底账已核对' : '现金待核对' }}
            </span>
          </div>

          <div
            v-if="!isSnapshot && report.cash_ledger.verification_warnings.length"
            role="status"
            class="rounded-(--radius-control) bg-(--status-warning-bg) px-3 py-2 text-[12px] text-(--status-warning) space-y-1"
          >
            <p
              v-for="(warn, idx) in report.cash_ledger.verification_warnings"
              :key="idx"
            >
              {{ warn }}
            </p>
          </div>

          <CashRunwayChart
            :ledger="report.cash_ledger"
            :cash-floor="report.hero.cash_floor"
          />

          <div class="pa-cash-footnotes font-numeric">
            <span v-if="capacityReady && report.cash_ledger.earliest_action.effective_trade_date">
              最早交易日参考 <strong>{{ report.cash_ledger.earliest_action.submit_deadline || report.cash_ledger.earliest_action.effective_trade_date }}</strong>
            </span>
            <span v-if="report.cash_ledger.monthly_runway">
              长期月投承受力：<strong>{{ moneyText(report.cash_ledger.monthly_runway.max_sustainable_monthly_extra_36m) }}/月</strong>
            </span>
          </div>
        </section>

        <!-- 第二层：需要动手或核对的操作卡片（有动作才显示） -->
        <section
          v-if="hasActions"
          aria-label="本次操作建议"
          class="pa-panel space-y-3"
        >
          <h2 class="pa-heading">
            {{ isSnapshot ? '历史方案' : capacityReady ? '本次操作建议' : '原方案待核对' }}
          </h2>

          <div
            v-if="report.actions.paused_recurring_codes.length"
            class="pa-subcard space-y-1 text-[13px]"
          >
            <p class="font-medium text-(--text-primary)">
              方案拟暂停定投：{{ report.actions.paused_recurring_codes.join('、') }}
            </p>
            <p class="text-(--text-secondary)">
              暂停生效日与已受理扣款以支付宝记录为准。
            </p>
          </div>

          <div
            v-for="item in report.actions.buy"
            :key="item.id"
            class="pa-subcard space-y-2"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <strong class="text-[14px] text-(--text-primary)">
                买入 · {{ item.fund_code }} {{ item.fund_name }}
              </strong>
              <span
                class="pa-badge"
                :class="item.status === 'executable' ? 'pa-badge--info' : item.status === 'blocked' ? 'pa-badge--error' : 'pa-badge--warn'"
              >
                {{ isSnapshot ? '当时' : '' }}{{ actionStatusLabel[item.status] ?? item.status }}
              </span>
            </div>
            <dl class="pa-kv">
              <div>
                <dt>{{ capacityReady ? '首笔可执行' : '原方案首笔' }}</dt>
                <dd class="font-numeric font-medium">
                  {{ item.executable_amount !== null ? moneyText(item.executable_amount) : '暂不可下单' }}
                </dd>
              </div>
              <div v-if="item.timing">
                <dt>{{ item.timing.earliest_review_date ? '最早复核日' : '有效交易日' }}</dt>
                <dd class="font-numeric">
                  <template v-if="item.timing.earliest_review_date">
                    {{ item.timing.earliest_review_date }} 15:00 前
                  </template>
                  <template v-else-if="item.timing.effective_trade_date">
                    {{ item.timing.effective_trade_date }} 15:00 前
                  </template>
                  <template v-else>
                    {{ item.timing.timing_status === 'suspended_recovery_unknown' ? '暂停申购' : '待核对' }}
                  </template>
                </dd>
              </div>
              <div>
                <dt>预计申购费</dt>
                <dd class="font-numeric">
                  {{ item.estimated_fee !== null ? moneyText(item.estimated_fee) : '费率待核' }}
                </dd>
              </div>
              <div v-if="item.timing?.estimated_confirm_date">
                <dt>预计确认日</dt>
                <dd class="font-numeric">
                  {{ item.timing.estimated_confirm_date }}
                </dd>
              </div>
            </dl>
            <p class="text-[13px] text-(--text-secondary)">
              {{ item.reasons.join('；') }}
            </p>
            <p
              v-if="!isSnapshot"
              class="text-[12px] text-(--text-tertiary)"
            >
              下单前核对：{{ item.review_conditions.join('；') }}
            </p>
          </div>

          <div
            v-for="item in report.actions.sell"
            :key="item.id"
            class="pa-subcard space-y-2"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <strong class="text-[14px] text-(--text-primary)">
                减仓 · {{ item.fund_code }} {{ item.fund_name }}
              </strong>
              <span
                class="pa-badge"
                :class="item.status === 'executable' ? 'pa-badge--info' : item.status === 'blocked' ? 'pa-badge--error' : 'pa-badge--warn'"
              >
                {{ isSnapshot ? '当时' : '' }}{{ actionStatusLabel[item.status] ?? item.status }}
              </span>
            </div>
            <dl class="pa-kv">
              <div>
                <dt>预估减仓金额</dt>
                <dd class="font-numeric font-medium">
                  {{ moneyText(item.estimated_gross_amount) }}
                </dd>
              </div>
              <div>
                <dt>可卖份额</dt>
                <dd class="font-numeric">
                  {{ item.confirmed_sellable_shares !== null ? `${item.confirmed_sellable_shares} 份` : '待核对' }}
                </dd>
              </div>
              <div>
                <dt>预计净到账</dt>
                <dd class="font-numeric">
                  {{ item.estimated_net_proceeds !== null ? moneyText(item.estimated_net_proceeds) : '待核对费率与份额' }}
                </dd>
              </div>
              <div>
                <dt>到账参考</dt>
                <dd>{{ item.settlement_note || '以支付宝为准' }}</dd>
              </div>
            </dl>
            <p class="text-[13px] text-(--text-secondary)">
              {{ item.reasons.join('；') }}
            </p>
            <p
              v-if="!isSnapshot"
              class="text-[12px] text-(--text-tertiary)"
            >
              操作前核对：{{ item.review_conditions.join('；') }}
            </p>
          </div>
        </section>

        <!-- 阻断型缺口提醒（精简展示，一键补充） -->
        <section
          v-if="blockingGaps.length && !isSnapshot"
          aria-label="需要补充的信息"
          class="pa-panel space-y-2"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h2 class="pa-heading">
              还有 {{ blockingGaps.length }} 项待补充
            </h2>
            <Button
              variant="ghost"
              size="compact"
              @click="drawerOpen = true"
            >
              去补齐
            </Button>
          </div>
          <ul class="space-y-1.5 text-[13px] text-(--text-secondary)">
            <li
              v-for="(gap, idx) in blockingGaps"
              :key="`${gap.code}-${idx}`"
            >
              · {{ gap.label }}
            </li>
          </ul>
        </section>

        <!-- 第三层：查看依据（明细表、17 项行情、逐只持仓、淘汰候选、冻结证据全部默认折叠） -->
        <section
          aria-label="查看依据与完整明细"
          class="pa-panel space-y-1"
        >
          <div class="flex flex-wrap items-center justify-between gap-2 pb-1">
            <h2 class="pa-heading">
              查看依据与完整明细
            </h2>
            <span class="text-[12px] text-(--text-tertiary)">
              每笔金额均可展开复算与核对出处
            </span>
          </div>

          <!-- 1. 五情景与逐日现金流水 -->
          <details
            v-if="report.cash_ledger?.ready"
            class="pa-details"
          >
            <summary class="pa-summary">
              五情景压力表与逐日资金流水
            </summary>
            <div class="space-y-4 pb-3 pt-1">
              <div
                v-if="report.cash_ledger.shared_cash_pool"
                class="grid gap-2.5 md:grid-cols-2"
              >
                <div class="pa-subcard space-y-1 text-[12px]">
                  <div class="flex items-baseline justify-between gap-2">
                    <span class="text-(--text-secondary)">{{ capacityReady ? '一次性上限' : '一次性参考上限' }}</span>
                    <strong class="font-numeric text-[15px] text-(--text-primary)">
                      {{ moneyText(report.cash_ledger.max_investable_now?.amount) }}
                    </strong>
                  </div>
                  <p class="text-(--text-secondary)">
                    限制项：{{ report.cash_ledger.max_investable_now?.limiting_factors.join('、') || '无' }}
                  </p>
                  <p class="text-(--text-secondary)">
                    用足一次性额度后，月度剩余 {{ moneyText(report.cash_ledger.shared_cash_pool.monthly_remaining_after_max_one_time) }}
                  </p>
                </div>
                <div class="pa-subcard space-y-1 text-[12px]">
                  <div class="flex items-baseline justify-between gap-2">
                    <span class="text-(--text-secondary)">{{ capacityReady ? '本月追加上限' : '月度追加参考上限' }}</span>
                    <strong class="font-numeric text-[15px] text-(--text-primary)">
                      {{ moneyText(report.cash_ledger.monthly_additional_capacity?.amount) }}
                    </strong>
                  </div>
                  <p class="text-(--text-secondary)">
                    与一次性共用总上限 {{ moneyText(report.cash_ledger.shared_cash_pool.combined_total_cap) }}
                  </p>
                  <p class="text-(--text-secondary)">
                    用足月度额度后，一次性剩余 {{ moneyText(report.cash_ledger.shared_cash_pool.one_time_remaining_after_max_monthly) }}
                  </p>
                </div>
              </div>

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
                        最低余额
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
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="sc in ledgerScenariosList"
                      :key="sc.key"
                    >
                      <th scope="row">
                        <span class="font-medium text-(--text-primary)">{{ sc.label }}</span>
                      </th>
                      <td
                        data-label="最低余额"
                        class="font-numeric text-right"
                        :class="sc.breaches_floor ? 'text-(--status-error) font-medium' : ''"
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
                        :class="sc.breaches_floor ? 'text-(--status-error)' : ''"
                      >
                        <template v-if="sc.breaches_floor">
                          低于 {{ moneyText(sc.floor_gap) }}
                        </template>
                        <template v-else-if="sc.touches_floor">
                          刚好触线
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
                    </tr>
                  </tbody>
                </table>
              </div>

              <div class="space-y-2.5">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div
                    role="tablist"
                    aria-label="切换逐日压力情景"
                    class="flex flex-wrap gap-1.5"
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
                  <button
                    type="button"
                    class="text-filter min-h-[44px]"
                    :class="{ 'is-active': dailyShowAll }"
                    @click="dailyShowAll = !dailyShowAll"
                  >
                    {{ dailyShowAll ? '只看变动日' : '展开全部逐日' }}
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
                          期初
                        </th>
                        <th
                          scope="col"
                          class="text-right"
                        >
                          支出
                        </th>
                        <th
                          scope="col"
                          class="text-right"
                        >
                          盘中最低
                        </th>
                        <th
                          scope="col"
                          class="text-right"
                        >
                          入账
                        </th>
                        <th
                          scope="col"
                          class="text-right"
                        >
                          日终
                        </th>
                        <th scope="col">
                          当日明细
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr
                        v-for="row in visibleDailyRows"
                        :key="row.date"
                        :class="row.breaches_floor ? 'bg-(--status-error-bg)' : row.is_min_day ? 'bg-(--bg-surface-hover)' : ''"
                      >
                        <th scope="row">
                          <span class="font-numeric font-medium text-(--text-primary)">{{ row.date }}</span>
                          <span
                            v-if="row.is_min_day"
                            class="ml-1.5 pa-badge pa-badge--warn"
                          >
                            最低日
                          </span>
                        </th>
                        <td
                          data-label="期初"
                          class="font-numeric text-right"
                        >
                          {{ moneyText(row.opening_balance) }}
                        </td>
                        <td
                          data-label="支出"
                          class="font-numeric text-right"
                        >
                          {{ row.outflow_total !== '0.00' ? `-${moneyText(row.outflow_total)}` : '—' }}
                        </td>
                        <td
                          data-label="盘中最低"
                          class="font-numeric text-right"
                          :class="row.breaches_floor ? 'text-(--status-error) font-medium' : ''"
                        >
                          {{ moneyText(row.intraday_min_balance) }}
                        </td>
                        <td
                          data-label="入账"
                          class="font-numeric text-right"
                        >
                          {{ row.inflow_total !== '0.00' ? `+${moneyText(row.inflow_total)}` : '—' }}
                        </td>
                        <td
                          data-label="日终"
                          class="font-numeric text-right"
                        >
                          {{ moneyText(row.closing_balance) }}
                        </td>
                        <td data-label="当日明细">
                          <template v-if="row.events.length">
                            <span
                              v-for="(ev, idx) in row.events"
                              :key="idx"
                              class="block text-[12px] text-(--text-secondary)"
                            >
                              {{ ev.direction === 'inflow' ? '+' : '-' }}{{ moneyText(ev.amount) }} {{ ev.label }}
                            </span>
                          </template>
                          <span
                            v-else
                            class="text-[12px] text-(--text-tertiary)"
                          >
                            无变动
                          </span>
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>

              <div
                v-if="report.cash_ledger.monthly_runway"
                class="pa-subcard space-y-1 text-[12px] text-(--text-secondary)"
              >
                <p class="font-medium text-(--text-primary)">
                  36 个月长期月投测算：最高可持续 {{ moneyText(report.cash_ledger.monthly_runway.max_sustainable_monthly_extra_36m) }}/月
                </p>
                <p>{{ report.cash_ledger.monthly_runway.max_sustainable_note }}</p>
                <p>不追加基线：{{ report.cash_ledger.monthly_runway.baseline_zero_extra.status_text }}</p>
              </div>

              <ul
                v-if="report.cash_ledger.assumptions.length"
                class="list-disc pl-4 space-y-0.5 text-[12px] text-(--text-tertiary)"
              >
                <li
                  v-for="(note, idx) in report.cash_ledger.assumptions"
                  :key="idx"
                >
                  {{ note }}
                </li>
              </ul>
            </div>
          </details>

          <!-- 2. 不同做法对比 -->
          <details class="pa-details">
            <summary class="pa-summary">
              不同做法对比（维持现状 / 分批买入 / 调整旧仓）
            </summary>
            <div class="space-y-3 pb-3 pt-1">
              <div
                tabindex="0"
                role="region"
                aria-label="不同做法对比表"
                class="pa-table-wrap"
              >
                <table class="pa-table">
                  <thead>
                    <tr>
                      <th scope="col">
                        做法
                      </th>
                      <th
                        scope="col"
                        class="text-right"
                      >
                        本期投入
                      </th>
                      <th
                        scope="col"
                        class="text-right"
                      >
                        最低余额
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
                        工资晚到最低
                      </th>
                      <th
                        scope="col"
                        class="text-right"
                      >
                        前 3 集中度
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="sc in report.scenarios"
                      :key="sc.key"
                    >
                      <th scope="row">
                        <span class="font-medium text-(--text-primary)">{{ sc.title }}</span>
                        <span class="mt-0.5 block text-[12px] font-normal text-(--text-secondary)">
                          {{ sc.subtitle }}
                        </span>
                      </th>
                      <td
                        data-label="本期投入"
                        class="font-numeric text-right"
                      >
                        {{ moneyText(sc.total_purchase_outflow) }}
                      </td>
                      <td
                        data-label="最低余额"
                        class="font-numeric text-right"
                        :class="sc.cash?.breaches_floor ? 'text-(--status-error)' : ''"
                      >
                        <template v-if="sc.cash">
                          {{ moneyText(sc.cash.min_balance_before_pending) }}
                          <span class="block text-[12px] text-(--text-tertiary)">{{ sc.cash.min_balance_date }}</span>
                        </template>
                        <template v-else>
                          待补底账
                        </template>
                      </td>
                      <td
                        data-label="期末余额"
                        class="font-numeric text-right"
                      >
                        {{ sc.cash ? moneyText(sc.cash.end_balance_after_pending) : '待补底账' }}
                      </td>
                      <td
                        data-label="工资晚到最低"
                        class="font-numeric text-right"
                        :class="sc.cash?.delayed_salary_breaches_floor ? 'text-(--status-error)' : ''"
                      >
                        {{ sc.cash ? moneyText(sc.cash.delayed_salary_min) : '—' }}
                      </td>
                      <td
                        data-label="前 3 集中度"
                        class="font-numeric text-right"
                      >
                        {{ percentText(sc.top3_weight_pct_after) }}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <ul
                v-if="report.reconciliation_items.length"
                class="space-y-2 text-[12px]"
              >
                <li
                  v-for="item in report.reconciliation_items"
                  :key="item.id"
                  class="pa-subcard"
                >
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <span class="font-medium text-(--text-primary)">{{ item.label }}</span>
                    <span class="font-numeric text-(--text-primary)">{{ moneyText(item.amount) }}</span>
                  </div>
                  <p class="mt-0.5 text-(--text-secondary)">
                    {{ item.treatment }}
                  </p>
                </li>
              </ul>
            </div>
          </details>

          <!-- 3. 市场行情明细 -->
          <details
            v-if="report.markets.length"
            class="pa-details"
          >
            <summary class="pa-summary">
              市场行情与持仓关联明细（{{ report.markets.length }} 个市场）
            </summary>
            <div class="grid gap-2.5 pb-3 pt-1 md:grid-cols-2">
              <div
                v-for="mkt in report.markets"
                :key="mkt.market_key"
                class="pa-subcard space-y-1.5"
              >
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <strong class="text-[13px] text-(--text-primary)">{{ mkt.market_label }}</strong>
                  <span class="text-[12px] text-(--text-tertiary)">
                    {{ mkt.related_holding_codes.length ? `关联 ${mkt.related_holding_codes.join('、')}` : '无直接关联' }}
                  </span>
                </div>
                <ul class="space-y-1 text-[12px] text-(--text-secondary)">
                  <li
                    v-for="ind in mkt.indicators"
                    :key="ind.symbol"
                    class="flex flex-wrap items-baseline justify-between gap-2"
                  >
                    <span>
                      {{ ind.name }}（{{ ind.trade_date || '日期待补' }}<template v-if="ind.quoted_at && ind.quoted_at.length > 10"> · {{ formatBeijingDateTime(ind.quoted_at, '—') }}</template> · {{ evidenceStatusLabel[ind.status] ?? ind.status }}）
                    </span>
                    <span class="font-numeric text-(--text-primary)">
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
                <p class="text-[12px] text-(--text-primary)">
                  {{ mkt.interpretation }}
                </p>
                <p class="text-[12px] text-(--text-tertiary)">
                  风险与边界：{{ mkt.counterargument }}
                </p>
              </div>
            </div>
          </details>

          <!-- 4. 逐只持仓判断 -->
          <details class="pa-details">
            <summary class="pa-summary">
              逐只持仓分析（{{ report.holdings.length }} 只）
            </summary>
            <div class="space-y-2.5 pb-3 pt-1">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <span class="text-[12px] text-(--text-secondary) font-numeric">
                  持仓合计 {{ moneyText(report.hero.holdings_total) }}
                </span>
                <div class="flex gap-1.5">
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
                    需关注
                  </button>
                </div>
              </div>

              <div class="space-y-2">
                <details
                  v-for="item in filteredHoldings"
                  :key="item.code"
                  class="pa-subcard"
                >
                  <summary class="pa-holding-summary">
                    <div class="min-w-0 flex-1">
                      <div class="flex flex-wrap items-center gap-1.5">
                        <span class="text-[13px] font-medium text-(--text-primary)">
                          {{ item.name }}
                        </span>
                        <span class="text-[12px] font-numeric text-(--text-tertiary)">{{ item.code }}</span>
                        <span
                          class="pa-badge"
                          :class="item.action_status === 'executable' ? 'pa-badge--info' : item.action_status === 'blocked' ? 'pa-badge--error' : item.action_status === 'needs_review' ? 'pa-badge--warn' : 'pa-badge--muted'"
                        >
                          {{ item.action }}
                        </span>
                      </div>
                      <p class="mt-0.5 text-[12px] text-(--text-tertiary) font-numeric">
                        净值日 {{ item.evidence_date }} · 涨跌
                        <span :class="marketToneClass(item.daily_return_pct)">{{ signedPercentText(item.daily_return_pct) }}</span>
                      </p>
                    </div>
                    <div class="shrink-0 text-right font-numeric">
                      <span class="block text-[13px] text-(--text-primary)">{{ moneyText(item.amount) }}</span>
                      <span class="block text-[12px] text-(--text-secondary)">
                        {{ percentText(item.weight_pct) }} · {{ signedMoneyText(item.holding_profit) }}
                      </span>
                    </div>
                  </summary>
                  <div class="mt-2.5 space-y-1.5 border-t border-(--border-subtle) pt-2.5 text-[12px]">
                    <p class="text-(--text-primary)">
                      <strong>判断依据：</strong>{{ item.reason }}
                    </p>
                    <p class="text-(--text-secondary)">
                      <strong>反面提醒：</strong>{{ item.counterargument }}
                    </p>
                    <p class="text-(--text-tertiary)">
                      <strong>复核点：</strong>{{ item.review_conditions.join('；') }}
                    </p>
                  </div>
                </details>
              </div>
            </div>
          </details>

          <!-- 5. 同类基金对比 -->
          <details
            v-if="report.comparisons.length"
            class="pa-details"
          >
            <summary class="pa-summary">
              同类候选基金对比（{{ report.comparisons.length }} 组）
            </summary>
            <div class="space-y-2 pb-3 pt-1">
              <div
                v-for="comp in report.comparisons"
                :key="comp.peer_group"
                class="pa-subcard space-y-1 text-[12px]"
              >
                <strong class="text-[13px] text-(--text-primary)">{{ comp.title }}</strong>
                <p class="text-(--text-secondary)">
                  {{ comp.summary }}
                </p>
                <p class="text-(--text-tertiary)">
                  取舍提示：{{ comp.tradeoff }}
                </p>
              </div>
            </div>
          </details>

          <!-- 6. 快照口径、历史版本与完整出处 -->
          <details class="pa-details">
            <summary class="pa-summary">
              快照口径、历史版本与原始出处（{{ Object.keys(report.evidence).length }} 条）
            </summary>
            <div class="space-y-3 pb-3 pt-1 text-[12px] text-(--text-secondary)">
              <p class="font-numeric">
                生成时点 {{ formatBeijing(report.as_of) }}（北京时间） ·
                解释方式 {{ report.model_label }} ·
                有效至 {{ formatBeijing(report.valid_until) }} ·
                真实持仓与资金仅在本地私有后端计算
              </p>

              <div
                v-if="history.length > 1"
                class="flex flex-wrap items-center gap-2"
              >
                <span class="inline-flex items-center gap-1 text-(--text-secondary)">
                  <History
                    class="h-3.5 w-3.5"
                    :stroke-width="1.75"
                  />
                  切换历史版本（{{ history.length }}）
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

              <div
                v-if="report.gaps.length"
                class="space-y-1"
              >
                <p class="font-medium text-(--text-primary)">
                  待核对事项（{{ report.gaps.length }}）
                </p>
                <ul class="space-y-1">
                  <li
                    v-for="(gap, idx) in report.gaps"
                    :key="`${gap.code}-${idx}`"
                  >
                    · [{{ gap.severity === 'blocking' ? '阻断' : '核对' }}] {{ gap.label }}
                  </li>
                </ul>
              </div>

              <ul class="space-y-2.5">
                <li
                  v-for="(ev, eid) in report.evidence"
                  :key="eid"
                  class="border-l-2 border-(--border-default) pl-3 [overflow-wrap:anywhere]"
                >
                  <p class="font-medium text-(--text-primary)">
                    {{ eid.toUpperCase() }} · {{ ev.source }} · {{ evidenceStatusLabel[ev.status] ?? ev.status }}
                  </p>
                  <p class="mt-0.5">
                    {{ ev.record }}
                  </p>
                  <p
                    v-if="ev.obtained_at"
                    class="text-(--text-tertiary)"
                  >
                    取得时间 {{ formatBeijing(ev.obtained_at) }}
                  </p>
                  <a
                    v-if="ev.url"
                    :href="ev.url"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="inline-flex min-h-[44px] items-center underline underline-offset-2 text-(--text-primary)"
                  >
                    打开公开原文
                  </a>
                </li>
              </ul>
            </div>
          </details>
        </section>
      </article>
    </div>

    <TodayDecisionDrawer
      ref="todayDecision"
      @updated="loadInitial"
    />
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

@media (max-width: 768px) {
  .pa-workspace :deep(.page-header) {
    grid-template-columns: minmax(0, 1fr);
    gap: 10px;
  }

  .pa-workspace :deep(.page-header__heading) {
    grid-column: 1 / -1;
    grid-row: 1;
  }

  .pa-workspace :deep(.page-header__tools > .header-actions) {
    grid-column: 1 / -1;
    grid-row: 2;
    justify-self: start;
    width: 100%;
    flex-wrap: wrap;
  }
}

.pa-subcard {
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-control);
  background: var(--bg-elevated);
  padding: 12px;
}

.pa-notice {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 12px;
  padding: 10px 14px;
  border-radius: var(--radius-control);
  background: var(--status-warning-bg);
  color: var(--status-warning);
  font-size: 12px;
}

.pa-notice__btn {
  margin-left: auto;
  min-height: 44px;
  padding: 0 8px;
  border-radius: var(--radius-control);
  color: var(--text-primary);
  text-decoration: underline;
  text-underline-offset: 3px;
  cursor: pointer;
  touch-action: manipulation;
}

.pa-metric {
  display: flex;
  flex-direction: column;
  gap: 5px;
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
  font-size: 20px;
  font-weight: 600;
  line-height: 1.3;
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

.pa-cash-footnotes {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 18px;
  padding-top: 8px;
  border-top: 1px solid var(--border-subtle);
  font-size: 12px;
  color: var(--text-secondary);
}

.pa-cash-footnotes strong {
  color: var(--text-primary);
  font-weight: 600;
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
  font-size: 16px;
}

.pa-kv {
  display: grid;
  gap: 8px 16px;
  grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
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

.pa-details:first-of-type {
  border-top: 0;
}

.pa-summary {
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 44px;
  padding-block: 8px;
  list-style: none;
  cursor: pointer;
  font-size: 13px;
  font-weight: 500;
  color: var(--text-primary);
}

.pa-summary::-webkit-details-marker {
  display: none;
}

.pa-summary::before {
  content: '▸';
  display: inline-block;
  color: var(--text-tertiary);
  transition: transform var(--dur-ui) var(--ease-out);
}

.pa-details[open] > .pa-summary::before {
  transform: rotate(90deg);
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

/* 响应式表格：窄容器自动转为卡片 */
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
  padding: 10px 12px;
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
