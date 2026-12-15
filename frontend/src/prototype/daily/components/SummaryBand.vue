<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  AlertTriangle,
  ArrowDownRight,
  ArrowRight,
  ArrowUpRight,
  CheckCircle2,
  ChevronDown,
  Clock,
  HelpCircle,
  ListChecks,
  ShieldAlert,
} from '@lucide/vue'
import { formatBeijingDateTime, formatMoney, formatPercent, signedMoney } from '@/shared/formatters'
import type {
  ComputedAllocationRow,
  ContributionBatchView,
  HoldingsSummary,
  RulesHealthView,
} from '../reportModel'
import { shortFundName } from '../reportModel'
import type { DailyReport } from '../types'

interface Props {
  report: DailyReport
  holdingsSummary: HoldingsSummary
  contributionBatches: ContributionBatchView[]
  allocationRows: ComputedAllocationRow[]
  rulesHealth: RulesHealthView
  completedTaskCount: number
}

const props = defineProps<Props>()

const emit = defineEmits<{
  jumpTasks: []
  jumpContribution: []
  jumpAllocation: []
  selectFund: [code: string]
}>()

const holdingsExpanded = ref(false)

const change = computed(() => props.contributionBatches[0])

const exceededLimitRows = computed(() =>
  props.allocationRows.filter((row) => row.status === 'exceeds_limit'),
)

const aboveTargetRows = computed(() =>
  props.allocationRows.filter((row) => row.status === 'above_target'),
)

const totalTasks = computed(() => props.report.account.tasks.length)
const remainingTasks = computed(() => Math.max(0, totalTasks.value - props.completedTaskCount))

const sortedHoldings = computed(() =>
  [...props.report.account.holdings].sort((a, b) => b.amount - a.amount),
)

const directionLabelMap = computed(() =>
  new Map(props.report.account.allocation.map((dir) => [dir.key, dir.label])),
)

</script>

<template>
  <section
    class="summary-band"
    aria-label="今日摘要与待办"
  >
    <!-- AI 一句话结论：第一视觉焦点 -->
    <div class="verdict-banner">
      <div class="verdict-banner__meta">
        <span class="verdict-tag">AI 今日结论</span>
        <span class="verdict-meta-time font-numeric">
          <Clock
            class="h-3.5 w-3.5 shrink-0"
            :stroke-width="1.8"
            aria-hidden="true"
          />
          报告日 {{ report.reportDate }} · 快照 {{ formatBeijingDateTime(report.snapshotAt) }} 北京时间
        </span>
      </div>
      <p class="verdict-banner__text">
        {{ report.analysis.verdict }}
      </p>
    </div>

    <!-- 关键确定性事实指标条（严禁混加不同口径） -->
    <div class="kpi-grid">
      <!-- 1. 基金账面资产 -->
      <div class="kpi-cell kpi-cell--primary">
        <div class="kpi-cell__head">
          <span class="kpi-cell__label">基金账面资产</span>
          <span class="inline-badge is-warning">跨日账面</span>
        </div>
        <div class="kpi-cell__value font-numeric">
          <span class="currency-symbol">¥</span>{{ formatMoney(report.account.bookTotal) }}
        </div>
        <div class="kpi-cell__sub">
          <span>{{ report.account.basis }}</span>
        </div>
        <div class="kpi-cell__foot">
          <span
            class="kpi-check font-numeric"
            :class="holdingsSummary.bookMatches ? 'is-ok' : 'is-error'"
          >
            <CheckCircle2
              v-if="holdingsSummary.bookMatches"
              class="h-3.5 w-3.5 shrink-0"
              :stroke-width="1.8"
              aria-hidden="true"
            />
            <AlertTriangle
              v-else
              class="h-3.5 w-3.5 shrink-0"
              :stroke-width="1.8"
              aria-hidden="true"
            />
            {{ holdingsSummary.count }} 只合计 ¥{{ formatMoney(holdingsSummary.sumAmount) }}
            <template v-if="holdingsSummary.pendingBasisCount > 0">
              · {{ holdingsSummary.pendingBasisCount }} 只基准待核
            </template>
          </span>
          <button
            type="button"
            class="kpi-inline-btn"
            :aria-expanded="holdingsExpanded"
            @click="holdingsExpanded = !holdingsExpanded"
          >
            {{ holdingsExpanded ? '收起持仓核对' : '核对明细' }}
            <ChevronDown
              class="h-3.5 w-3.5 transition-transform"
              :class="{ 'rotate-180': holdingsExpanded }"
              :stroke-width="1.8"
              aria-hidden="true"
            />
          </button>
        </div>
      </div>

      <button
        v-if="change"
        type="button"
        class="kpi-cell kpi-cell--interactive"
        @click="emit('jumpContribution')"
      >
        <div class="kpi-cell__head">
          <span class="kpi-cell__label font-numeric">{{ change.shortLabel }}</span>
          <span
            v-if="change.batch.ratePct != null"
            class="inline-badge is-info"
          >{{ formatPercent(change.batch.ratePct) }}</span>
        </div>
        <div
          class="kpi-cell__value font-numeric"
          :class="change.batch.subtotal > 0 ? 'value-rise-muted' : change.batch.subtotal < 0 ? 'value-fall-muted' : 'value-muted'"
        >
          <ArrowUpRight
            v-if="change.batch.subtotal > 0"
            class="kpi-dir-icon"
            aria-hidden="true"
          />
          <ArrowDownRight
            v-else-if="change.batch.subtotal < 0"
            class="kpi-dir-icon"
            aria-hidden="true"
          />
          <span>{{ signedMoney(change.batch.subtotal) }}</span>
          <span class="kpi-unit">元</span>
        </div>
        <div class="kpi-coverage font-numeric">
          覆盖 <strong>{{ change.coveredCount }}/{{ holdingsSummary.count }}</strong> 只 ·
          <strong>{{ change.batch.coveragePct.toFixed(2) }}%</strong> 账面
        </div>
        <div
          v-if="change.batch.kind === 'today'"
          class="kpi-cell__hint font-numeric"
        >
          已核对 {{ change.batch.items.filter(item => item.status === 'verified').length }} ·
          测算 {{ change.batch.items.filter(item => item.status === 'measured').length }} ·
          预估 {{ change.batch.items.filter(item => item.status === 'estimate').length }}
        </div>
      </button>

      <!-- 4. 待核事项计数（点击定位同一清单） -->
      <button
        type="button"
        class="kpi-cell kpi-cell--interactive kpi-cell--tasks"
        @click="emit('jumpTasks')"
      >
        <div class="kpi-cell__head">
          <span class="kpi-cell__label">待核事项</span>
          <span
            class="inline-badge"
            :class="remainingTasks > 0 ? 'is-warning' : 'is-info'"
          >
            {{ remainingTasks > 0 ? '需优先核实' : '本轮已勾选' }}
          </span>
        </div>
        <div class="kpi-cell__value font-numeric">
          <ListChecks
            class="kpi-dir-icon text-[var(--status-warning)]"
            :stroke-width="1.9"
            aria-hidden="true"
          />
          <span>{{ totalTasks }}</span>
          <span class="kpi-unit">项</span>
        </div>
        <div class="kpi-coverage font-numeric">
          <template v-if="completedTaskCount > 0">
            本次已勾 {{ completedTaskCount }} 项 · 剩余 {{ remainingTasks }} 项
          </template>
          <template v-else>
            来自账本待办清单（点击定位）
          </template>
        </div>
        <div class="kpi-cell__action">
          查看待核清单
          <ArrowRight
            class="h-3.5 w-3.5"
            :stroke-width="1.8"
            aria-hidden="true"
          />
        </div>
      </button>
    </div>

    <!-- 规则状态与风险提示带：区分硬限超标、策略超标、组合冷静期待核 -->
    <div class="status-strip">
      <button
        v-for="row in exceededLimitRows"
        :key="`limit-${row.key}`"
        type="button"
        class="status-pill is-error"
        @click="emit('jumpAllocation')"
      >
        <ShieldAlert
          class="h-3.5 w-3.5 shrink-0"
          :stroke-width="1.9"
          aria-hidden="true"
        />
        <span>{{ row.label }} {{ row.weightPct.toFixed(2) }}%（超硬限 {{ row.limitPct }}%）</span>
      </button>

      <button
        v-for="row in aboveTargetRows"
        :key="`target-${row.key}`"
        type="button"
        class="status-pill is-warning"
        @click="emit('jumpAllocation')"
      >
        <AlertTriangle
          class="h-3.5 w-3.5 shrink-0"
          :stroke-width="1.9"
          aria-hidden="true"
        />
        <span>{{ row.label }} {{ row.weightPct.toFixed(2) }}%（超策略目标上限 {{ row.targetPct[1] }}%）</span>
      </button>

      <button
        type="button"
        class="status-pill"
        :class="rulesHealth.status === 'unknown' ? 'is-warning' : rulesHealth.status === 'active' ? 'is-error' : 'is-info'"
        @click="emit('jumpAllocation')"
      >
        <HelpCircle
          v-if="rulesHealth.status === 'unknown'"
          class="h-3.5 w-3.5 shrink-0"
          :stroke-width="1.9"
          aria-hidden="true"
        />
        <ShieldAlert
          v-else
          class="h-3.5 w-3.5 shrink-0"
          :stroke-width="1.9"
          aria-hidden="true"
        />
        <span>规则 {{ rulesHealth.version }} · {{ rulesHealth.label }}（{{ rulesHealth.detail }}）</span>
      </button>

      <span class="status-note">
        组合冷静期仅限制规则修改；单基金波动另行观察，不混同。
      </span>
    </div>

    <!-- 按需展开的 19 只持仓账面核对明细 -->
    <div
      v-if="holdingsExpanded"
      class="holdings-drawer"
    >
      <div class="holdings-drawer__head">
        <div class="holdings-drawer__title">
          全部 {{ holdingsSummary.count }} 只持仓账面核对
        </div>
        <div class="holdings-drawer__buckets font-numeric">
          <span
            v-for="bucket in holdingsSummary.basisDateBuckets"
            :key="bucket.label"
            class="bucket-chip"
            :class="{ 'is-pending': bucket.date === null }"
          >
            {{ bucket.label }}：{{ bucket.count }} 只 · ¥{{ formatMoney(bucket.amount) }}
          </span>
        </div>
      </div>

      <div
        class="holdings-table-wrap"
        tabindex="0"
        role="region"
        aria-label="全部持仓账面核对表"
      >
        <table class="holdings-table">
          <thead>
            <tr>
              <th>基金</th>
              <th>方向</th>
              <th class="text-right">
                账面金额
              </th>
              <th class="text-right">
                占比
              </th>
              <th class="text-right">
                金额基准日
              </th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="holding in sortedHoldings"
              :key="holding.code"
            >
              <td>
                <button
                  type="button"
                  class="fund-link"
                  @click="emit('selectFund', holding.code)"
                >
                  <span class="fund-link__name">{{ shortFundName(holding.name) }}</span>
                  <span class="fund-link__code font-mono">{{ holding.code }}</span>
                </button>
              </td>
              <td class="text-[var(--text-secondary)]">
                {{ directionLabelMap.get(holding.direction) ?? holding.direction }}
              </td>
              <td class="text-right font-numeric">
                ¥{{ formatMoney(holding.amount) }}
              </td>
              <td class="text-right font-numeric text-[var(--text-secondary)]">
                {{ report.account.bookTotal > 0 ? ((holding.amount / report.account.bookTotal) * 100).toFixed(2) : '0.00' }}%
              </td>
              <td class="text-right font-numeric">
                <span
                  v-if="holding.basisDate"
                  class="text-[var(--text-secondary)]"
                >{{ holding.basisDate }}</span>
                <span
                  v-else
                  class="inline-badge is-warning"
                >基准待核</span>
              </td>
            </tr>
          </tbody>
          <tfoot>
            <tr>
              <td colspan="2">
                合计（{{ holdingsSummary.count }} 只）
              </td>
              <td class="text-right font-numeric">
                ¥{{ formatMoney(holdingsSummary.sumAmount) }}
              </td>
              <td class="text-right font-numeric">
                100.00%
              </td>
              <td class="text-right font-numeric">
                <span :class="holdingsSummary.bookMatches ? 'status-info' : 'status-error'">
                  {{ holdingsSummary.bookMatches ? '与账面总额一致' : `差额 ${signedMoney(holdingsSummary.bookDiff)}` }}
                </span>
              </td>
            </tr>
          </tfoot>
        </table>
      </div>
    </div>
  </section>
</template>

<style scoped>
.summary-band {
  display: grid;
  gap: 16px;
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-panel);
  padding: 20px 22px;
}

.verdict-banner {
  display: grid;
  gap: 8px;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--border-subtle);
}

.verdict-banner__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 16px;
}

.verdict-tag {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: var(--radius-control);
  background: var(--status-info-bg);
  color: var(--status-info);
  font-size: 12px;
  font-weight: 560;
  letter-spacing: 0.01em;
}

.verdict-meta-time {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-secondary);
}

.verdict-banner__text {
  margin: 0;
  font-size: 17px;
  font-weight: 560;
  line-height: 1.5;
  color: var(--text-primary);
  letter-spacing: -0.01em;
}

.kpi-grid {
  display: grid;
  grid-template-columns: 1.35fr 1fr 0.9fr;
  gap: 0;
}

.kpi-cell {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  padding: 4px 20px 4px 0;
  text-align: left;
  background: transparent;
  border: 0;
}

.kpi-cell + .kpi-cell {
  padding-left: 20px;
  border-left: 1px solid var(--border-subtle);
}

.kpi-cell:last-child {
  padding-right: 0;
}

.kpi-cell--interactive {
  cursor: pointer;
  border-radius: var(--radius-control);
  touch-action: manipulation;
  transition: background-color var(--dur-micro) var(--ease-out);
}

.kpi-cell--interactive:hover {
  background: var(--bg-surface-hover);
}

.kpi-cell--interactive:focus-visible {
  outline: var(--focus-ring);
  outline-offset: var(--focus-offset-inset);
}

.kpi-cell__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.kpi-cell__label {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-secondary);
}

.kpi-cell__value {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
  font-size: 26px;
  font-weight: 600;
  line-height: 32px;
  letter-spacing: -0.03em;
}

.kpi-cell--primary .kpi-cell__value,
.kpi-cell--tasks .kpi-cell__value {
  color: var(--text-primary);
}

.kpi-cell--primary .kpi-cell__value {
  font-size: 32px;
  line-height: 36px;
}

.kpi-dir-icon {
  width: 18px;
  height: 18px;
  flex-shrink: 0;
  align-self: center;
}

.kpi-unit {
  font-size: 13px;
  font-weight: 500;
  color: var(--text-secondary);
  margin-left: 1px;
}

.kpi-cell__sub {
  font-size: 12px;
  color: var(--text-secondary);
}

.kpi-coverage {
  font-size: 12px;
  color: var(--text-primary);
  line-height: 1.45;
}

.kpi-coverage strong {
  font-weight: 600;
}

.kpi-cell__hint {
  font-size: 12px;
  color: var(--text-tertiary);
  line-height: 1.4;
}

.kpi-cell__foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 10px;
  margin-top: 2px;
}

.kpi-check {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--text-secondary);
}

.kpi-check.is-ok {
  color: var(--text-secondary);
}

.kpi-check.is-error {
  color: var(--status-error);
}

.kpi-inline-btn {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  min-height: 32px;
  padding: 0 6px;
  border: 0;
  border-radius: var(--radius-control);
  background: transparent;
  color: var(--status-info);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  touch-action: manipulation;
}

.kpi-inline-btn:hover {
  background: var(--bg-surface-hover);
}

.kpi-cell__action {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-top: auto;
  padding-top: 2px;
  font-size: 12px;
  font-weight: 500;
  color: var(--brand-accent);
}

.status-strip {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding-top: 14px;
  border-top: 1px solid var(--border-subtle);
}

.status-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 32px;
  padding: 4px 10px;
  border: 1px solid transparent;
  border-radius: var(--radius-control);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  touch-action: manipulation;
  text-align: left;
  transition: opacity var(--dur-micro) var(--ease-out);
}

.status-pill:hover {
  opacity: 0.88;
}

.status-pill.is-error {
  background: var(--status-error-bg);
  border-color: var(--status-error-border);
  color: var(--status-error);
}

.status-pill.is-warning {
  background: var(--status-warning-bg);
  border-color: var(--status-warning-border);
  color: var(--status-warning);
}

.status-pill.is-info {
  background: var(--status-info-bg);
  border-color: var(--status-info-border);
  color: var(--status-info);
}

.status-note {
  margin-left: auto;
  font-size: 12px;
  color: var(--text-tertiary);
}

.holdings-drawer {
  display: grid;
  gap: 12px;
  padding-top: 14px;
  border-top: 1px solid var(--border-subtle);
}

.holdings-drawer__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
}

.holdings-drawer__title {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
}

.holdings-drawer__buckets {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.bucket-chip {
  padding: 2px 8px;
  border-radius: var(--radius-control);
  background: var(--status-muted-bg);
  color: var(--text-secondary);
  font-size: 12px;
}

.bucket-chip.is-pending {
  background: var(--status-warning-bg);
  color: var(--status-warning);
}

.holdings-table-wrap {
  width: 100%;
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
}

.holdings-table {
  width: 100%;
  min-width: 560px;
  border-collapse: collapse;
  font-size: 13px;
}

.holdings-table th {
  padding: 8px 10px;
  text-align: left;
  font-size: 12px;
  font-weight: 500;
  color: var(--text-secondary);
  border-bottom: 1px solid var(--border-subtle);
  white-space: nowrap;
}

.holdings-table td {
  padding: 8px 10px;
  border-bottom: 1px solid var(--border-subtle);
  color: var(--text-primary);
}

.holdings-table tfoot td {
  padding-top: 10px;
  font-weight: 600;
  border-bottom: 0;
}

.fund-link {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  padding: 2px 0;
  border: 0;
  background: transparent;
  color: var(--text-primary);
  text-align: left;
  cursor: pointer;
}

.fund-link:hover .fund-link__name {
  color: var(--brand-accent);
  text-decoration: underline;
  text-underline-offset: 3px;
}

.fund-link__code {
  font-size: 12px;
  color: var(--text-tertiary);
}

@media (max-width: 1080px) {
  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 16px;
  }

  .kpi-cell,
  .kpi-cell + .kpi-cell {
    padding: 0;
    border-left: 0;
  }

  .kpi-cell--primary {
    grid-column: 1 / -1;
    padding-bottom: 12px;
    border-bottom: 1px solid var(--border-subtle);
  }

  .status-note {
    margin-left: 0;
    width: 100%;
  }
}

@media (max-width: 640px) {
  .summary-band {
    padding: 16px;
  }

  .verdict-banner__text {
    font-size: 16px;
  }

  .kpi-grid {
    grid-template-columns: minmax(0, 1fr);
    gap: 12px;
  }

  .kpi-cell {
    padding: 10px 0 0;
    border-top: 1px solid var(--border-subtle);
  }

  .kpi-cell--primary {
    padding-top: 0;
    padding-bottom: 4px;
    border-top: 0;
    border-bottom: 0;
  }

  .kpi-cell--interactive {
    min-height: 44px;
  }

  .kpi-inline-btn,
  .status-pill {
    min-height: 44px;
  }
}
</style>
