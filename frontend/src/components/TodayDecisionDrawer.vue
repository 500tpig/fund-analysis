<script setup lang="ts">
import { ref, shallowRef } from 'vue'
import { fetchDecision, fetchDecisions, generateDecision } from '@/api/client'
import type { DecisionCandidate, DecisionReport, DecisionReportSummary } from '@/api/types'
import Button from '@/components/ui/Button.vue'
import Drawer from '@/components/ui/Drawer.vue'
import { formatBeijingDateTimeWithYear } from '@/shared/formatters'
import { formatDecimal, newIdempotencyKey } from '@/shared/simulation'

const show = ref(false)
const busy = ref(false)
const error = ref('')
const report = shallowRef<DecisionReport | null>(null)
const history = shallowRef<DecisionReportSummary[] | null>(null)
const question = ref<keyof DecisionReport['answers'] | null>(null)
let generationKey: string | null = null

const questions = {
  salary: '工资晚到怎么办？',
  alternative: '为什么没选另一只？',
  partial: '只动一部分钱怎么分？',
}

const statusLabels = { action: '今天可以动', wait: '今天先等', missing_data: '先核对数据' }
const actionLabels: Record<string, string> = {
  pause: '暂停定投', buy: '小额买入', batch: '分批买入', sell: '零费减仓', monthly: '月度追加',
}
const cashLabels = {
  normal_min: '正常',
  salary_delayed_only_min: '工资晚到',
  redemption_delayed_min: '赎回晚到',
  min_balance_before_pending: '赎回未到',
  combined_stress_min: '工资晚到且赎回未到',
} as const

function money(value: string | number | null | undefined) {
  return value == null ? '待核对' : `${formatDecimal(String(value))} 元`
}

function headline(item: DecisionCandidate) {
  if (item.status !== 'action') return statusLabels[item.status]
  if (item.kind === 'pause') return '先暂停超限方向的定投'
  return `${actionLabels[item.kind] ?? '今日动作'} ${item.fund_name ?? item.fund_code}`
}

async function openDecision() {
  if (busy.value) return
  show.value = true
  busy.value = true
  error.value = ''
  history.value = null
  report.value = null
  question.value = null
  generationKey ??= newIdempotencyKey()
  try {
    report.value = await generateDecision(generationKey)
    generationKey = null
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '生成今日决策失败'
  } finally {
    busy.value = false
  }
}

async function openHistory() {
  busy.value = true
  error.value = ''
  try {
    history.value = (await fetchDecisions()).items
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '读取历史决策失败'
  } finally {
    busy.value = false
  }
}

async function showReport(item: DecisionReportSummary) {
  busy.value = true
  error.value = ''
  try {
    report.value = await fetchDecision(item.id)
    history.value = null
    question.value = null
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '读取历史决策失败'
  } finally {
    busy.value = false
  }
}

defineExpose({ openDecision })
</script>

<template>
  <Drawer
    v-model:show="show"
    title="今天该不该动？"
  >
    <div class="decision-content">
      <p
        v-if="busy"
        role="status"
      >
        正在核对持仓、规则与资金条件…
      </p>
      <div
        v-else-if="error"
        class="space-y-3"
      >
        <p role="alert">
          {{ error }}
        </p>
        <Button
          variant="secondary"
          @click="openDecision"
        >
          重新计算
        </Button>
      </div>
      <template v-else-if="history">
        <div class="decision-toolbar">
          <h3>历史决策</h3>
          <Button
            variant="secondary"
            @click="openDecision"
          >
            计算今天
          </Button>
        </div>
        <p v-if="!history.length">
          暂无历史决策。
        </p>
        <Button
          v-for="item in history"
          :key="item.id"
          variant="outline"
          class="justify-start"
          @click="showReport(item)"
        >
          {{ formatBeijingDateTimeWithYear(item.as_of) }} · {{ statusLabels[item.status] }}
          <span v-if="item.expired"> · 已失效</span>
        </Button>
      </template>
      <template v-else-if="report">
        <section
          class="decision-result"
          aria-live="polite"
        >
          <p class="decision-meta">
            {{ formatBeijingDateTimeWithYear(report.as_of) }}
            <span v-if="report.rule_version_number"> · 规则 v{{ report.rule_version_number }}</span>
          </p>
          <h3>{{ headline(report.primary) }}</h3>
          <p v-if="report.expired">
            {{ report.expired_reason }}，如需行动请重新计算。
          </p>
          <p>{{ report.primary.reason }}</p>
          <p v-if="report.primary.fund_code">
            {{ report.primary.fund_code }} {{ report.primary.share_class }}
          </p>
          <p
            v-if="report.primary.codes?.length"
            class="font-numeric"
          >
            {{ report.primary.codes.join('、') }}
          </p>
          <p
            v-if="report.primary.amount"
            class="font-numeric"
          >
            {{ report.primary.shares ? `${report.primary.shares} 份，预估 ` : '' }}{{ money(report.primary.amount) }}
            <span v-if="report.primary.fee != null"> · 费用 {{ money(report.primary.fee) }}</span>
          </p>
          <p v-if="report.primary.timing?.submit_deadline">
            {{ report.primary.timing.submit_deadline }}前提交，操作前核对支付宝实际条件。
          </p>
          <p v-if="report.status !== 'action'">
            复核日期 {{ report.primary.review_date }}
          </p>
          <p v-if="report.companion">
            可配合小额买入 {{ report.companion.fund_code }} {{ report.companion.share_class }}，
            {{ money(report.companion.amount) }}，{{ report.companion.timing?.submit_deadline }}前核对。
          </p>
          <p v-if="report.primary.after_over_limit?.length">
            减仓后因分母缩小而超限的方向或基金 · {{ report.primary.after_over_limit.join('、') }}
          </p>
          <RouterLink
            v-if="['rule', 'cash'].includes(report.primary.kind)"
            class="decision-link"
            to="/holdings?view=analysis"
            @click="show = false"
          >
            打开组合分析
          </RouterLink>
          <RouterLink
            v-else-if="report.primary.kind === 'holdings'"
            class="decision-link"
            to="/holdings"
            @click="show = false"
          >
            打开当前持仓
          </RouterLink>
        </section>
        <div class="decision-toolbar">
          <Button
            variant="secondary"
            @click="openDecision"
          >
            重新计算
          </Button>
          <Button
            variant="ghost"
            @click="openHistory"
          >
            历史决策
          </Button>
        </div>
        <section
          class="space-y-2"
          aria-label="预设追问"
        >
          <div class="flex flex-wrap gap-2">
            <Button
              v-for="(label, key) in questions"
              :key="key"
              variant="outline"
              :aria-pressed="question === key"
              @click="question = key"
            >
              {{ label }}
            </Button>
          </div>
          <p
            v-if="question"
            class="decision-note"
            aria-live="polite"
          >
            {{ report.answers[question] }}
          </p>
        </section>
        <details
          v-if="report.primary.timing || report.primary.limits"
          class="decision-details"
        >
          <summary>时间、费用与金额依据</summary>
          <p>建议有效至 {{ formatBeijingDateTimeWithYear(report.valid_until) }}。持仓、渠道或规则变化后重新计算。</p>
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
        <details class="decision-details">
          <summary>方案对照与五情景现金</summary>
          <p v-if="report.primary.recurring_note || report.companion?.recurring_note">
            {{ report.primary.recurring_note ?? report.companion?.recurring_note }}
          </p>
          <p
            v-for="(choice, index) in report.candidates"
            :key="index"
          >
            {{ actionLabels[choice.kind] ?? '等待或维持' }} {{ choice.fund_code ?? '' }} · {{ choice.reason }}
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
          <p v-if="report.cash.monthly_runway">
            36 个月测算按资金底账的保守频率估扣。
          </p>
        </details>
        <details
          v-if="report.primary.comparison"
          class="decision-details"
        >
          <summary>同方向基金比较</summary>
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
        <details class="decision-details">
          <summary>持仓净值日、行情及出处</summary>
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
              {{ quote.name }} · {{ quote.trade_date ?? '交易日待核对' }}
              · {{ quote.quoted_at ? formatBeijingDateTimeWithYear(quote.quoted_at) : '报价时间待核对' }}
              <span v-if="section.related_holding_codes.length"> · 相关持仓 {{ section.related_holding_codes.join('、') }}</span>
            </p>
          </template>
          <p
            v-for="item in report.market_links"
            :key="`${item.code}-${item.symbol}`"
          >
            {{ item.code }} · {{ item.name }} · {{ item.trade_date }} · {{ formatBeijingDateTimeWithYear(item.quoted_at) }}
            · {{ item.reason }}
          </p>
          <p
            v-for="item in report.evidence"
            :key="item.id"
          >
            {{ item.record }} · {{ item.details['资料日期'] ?? item.details['交易日'] ?? '资料日期待核对' }}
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
      </template>
    </div>
  </Drawer>
</template>

<style scoped>
.decision-content { display: grid; gap: 16px; padding-bottom: 16px; font-size: 14px; }
.decision-content button, .decision-link { min-height: 44px; }
.decision-result {
  display: grid;
  gap: 8px;
  padding: 16px;
  background: var(--bg-elevated);
  border-radius: var(--radius-panel);
  line-height: 1.55;
}
.decision-result h3 { font-size: 20px; font-weight: 650; overflow-wrap: anywhere; }
.decision-meta, .decision-note, .decision-details { color: var(--text-secondary); }
.decision-meta { font-size: 13px; }
.decision-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.decision-link { display: inline-flex; align-items: center; text-decoration: underline; }
.decision-details { border-top: 1px solid var(--border-subtle); overflow-wrap: anywhere; }
.decision-details summary { align-content: center; min-height: 44px; color: var(--text-primary); cursor: pointer; }
.decision-details p, .decision-comparison { margin-block: 8px; }
.decision-details dl div { display: flex; justify-content: space-between; gap: 12px; padding-block: 4px; }
.decision-details dd { text-align: right; }
</style>
