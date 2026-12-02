<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { fetchAnalysisReport, fetchAnalysisReports, submitAnalysis } from '@/api/client'
import type { AnalysisFact, AnalysisReport, AnalysisReportSummary, AnalysisTopic, SimulationPosition } from '@/api/types'
import SimulationAnalysisEvidence from '@/components/SimulationAnalysisEvidence.vue'
import SimulationCandidatePlan from '@/components/SimulationCandidatePlan.vue'
import Button from '@/components/ui/Button.vue'
import Drawer from '@/components/ui/Drawer.vue'
import { formatBeijing, formatDecimal, formatRatio, newIdempotencyKey } from '@/shared/simulation'

const props = defineProps<{ accountId: string; positions: SimulationPosition[] }>()
type Input = { code: string | null } | { reportId: string; topic: AnalysisTopic }

const open = ref(false)
const busy = ref(false)
const code = ref('')
const error = ref('')
const report = ref<AnalysisReport | null>(null)
const history = ref<AnalysisReportSummary[]>([])
const expired = ref(false)
let expiryTimer: ReturnType<typeof setTimeout> | undefined
let retry: { payload: string; id: string } | undefined

const statuses: Record<string, string> = {
  pending: '解释生成中，可刷新报告。',
  model_failed: '模型响应失败，仍可查看快照事实。',
  invalid_output: '模型解释未通过证据校验，仍可查看快照事实。',
  timeout: '模型响应超时，仍可查看快照事实。',
  interrupted: '解释生成已中断，仍可查看快照事实。',
  not_accepted: '模型未受理，仍可查看快照事实。',
  cost_unknown: '本次费用待核销，仍可查看快照事实。',
  rate_unknown: '费率待确认，本次仅生成快照。',
  daily_limit: '已达今日调用上限，本次仅使用快照。',
  budget_exhausted: '已达月度预算上限，本次仅使用快照。',
  input_limit: '证据超出单次输入上限，可改为分析单只基金。',
  expired: '快照已到期，重新分析后可继续追问。',
}
const answers = computed(() => report.value
  ? [report.value.analysis, report.value.previous_answer, report.value.follow_up].filter(answer => answer?.selection)
  : [])
const factGroups = computed(() => {
  if (!report.value) return []
  const current = report.value
  const facts = Object.entries(current.facts)
  const core = current.scope.code
    ? ['market_value', 'simulation_nav', 'pending_confirmation']
    : ['assets', 'priced_subtotal', 'profit', 'drawdown', 'available_cash']
  const featured = new Set([
    ...core.flatMap(metric => facts.filter(([, fact]) => fact.metric === metric).map(([id]) => id)),
    ...(current.analysis.selection?.fact_ids ?? []),
  ])
  return [[...featured].map(id => [id, current.facts[id]] as const),
    facts.filter(([id]) => !featured.has(id))]
})
const gapEntries = computed(() => {
  const highlighted = new Set(report.value?.analysis.selection?.gap_ids ?? [])
  return Object.entries(report.value?.gaps ?? {}).sort(([a], [b]) => Number(highlighted.has(b)) - Number(highlighted.has(a)))
})

function displayFact(fact: AnalysisFact): string {
  if (fact.value === null) return '未知'
  if (fact.unit === '比例') return formatRatio(fact.value)
  if (fact.unit === '时间') return formatBeijing(fact.value)
  return [formatDecimal(fact.value), fact.unit].filter(Boolean).join(' ')
}

function showReport(next: AnalysisReport, changeScope = false) {
  report.value = next
  if (changeScope) code.value = next.scope.code ?? ''
  expired.value = next.expired
  clearTimeout(expiryTimer)
  if (!expired.value) {
    expiryTimer = setTimeout(() => { expired.value = true },
      Math.max(0, Date.parse(next.valid_until) - Date.parse(next.server_time)))
  }
}

async function restore(reportId?: string) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    history.value = (await fetchAnalysisReports(props.accountId)).items
    const id = reportId ?? report.value?.id ?? history.value[0]?.id
    if (id) showReport(await fetchAnalysisReport(props.accountId, id), true)
  } catch {
    error.value = '读取分析报告失败，可重新打开分析面板。'
  } finally {
    busy.value = false
  }
}

function openDrawer() {
  open.value = true
  void restore()
}

async function send(input: Input) {
  if (busy.value) return
  const trigger = document.activeElement instanceof HTMLElement ? document.activeElement : null
  busy.value = true
  error.value = ''
  const payload = JSON.stringify(input)
  if (!retry || retry.payload !== payload) retry = { payload, id: newIdempotencyKey() }
  try {
    const next = await submitAnalysis(props.accountId, retry.id, input)
    showReport(next)
    if (!('reportId' in input)) {
      history.value = [{ id: next.id, code: next.scope.code, started_at: next.as_of },
        ...history.value.filter(item => item.id !== next.id)].slice(0, 20)
    }
    retry = undefined
  } catch {
    error.value = '本次请求未能读取结果，可再次点击重试。'
  } finally {
    busy.value = false
    await nextTick()
    if (open.value && document.activeElement === document.body) trigger?.focus({ preventScroll: true })
  }
}

onBeforeUnmount(() => clearTimeout(expiryTimer))
</script>

<template>
  <Button
    variant="secondary"
    size="sm"
    class="min-h-11"
    @click="openDrawer"
  >
    分析状态
  </Button>

  <Drawer
    v-model:show="open"
    title="基金状态分析"
  >
    <div class="analysis-body space-y-5 text-[13px] text-[var(--text-secondary)]">
      <form
        class="flex flex-wrap items-end gap-2"
        @submit.prevent="send({ code: code || null })"
      >
        <label class="min-w-0 flex-1">
          <span class="mb-1 block">分析范围</span>
          <select
            v-model="code"
            class="min-h-11 w-full rounded-(--radius-control) border border-[var(--border-default)] bg-[var(--bg-surface)] px-2 text-[var(--text-primary)]"
            :disabled="busy"
          >
            <option value="">模拟账户</option>
            <option
              v-for="position in positions"
              :key="position.code"
              :value="position.code"
            >{{ position.code }} {{ position.name }}</option>
            <option
              v-if="code && !positions.some(position => position.code === code)"
              :value="code"
              disabled
            >{{ code }}（历史持仓）</option>
          </select>
        </label>
        <Button
          type="submit"
          variant="primary"
          class="min-h-11"
          :loading="busy && !report"
          :disabled="busy || (!!code && !positions.some(position => position.code === code))"
        >
          {{ report ? '重新分析' : '开始分析' }}
        </Button>
      </form>
      <p
        v-if="busy"
        role="status"
      >
        正在处理分析请求…
      </p>
      <p
        v-if="error"
        role="alert"
        class="text-[var(--status-error)]"
      >
        {{ error }}
      </p>

      <article
        v-if="report"
        :key="report.id"
        class="mt-4 space-y-5"
      >
        <div class="border-b border-[var(--border-subtle)] pb-4">
          <h2 class="text-[16px] font-semibold text-[var(--text-primary)]">
            {{ report.scope.code }} {{ report.scope.label }}
          </h2>
          <p>证据截止 {{ formatBeijing(report.as_of) }} · 北京时间</p>
          <p>{{ expired ? '已到期 · 保留原快照' : `有效至 ${formatBeijing(report.valid_until)}` }}</p>
          <p v-if="report.coverage.total">
            估值覆盖 {{ report.coverage.priced }}/{{ report.coverage.total }} 只 ·
            金额覆盖 {{ report.coverage.amount_ratio === null ? '未知' : formatRatio(report.coverage.amount_ratio) }}
          </p>
        </div>

        <SimulationCandidatePlan
          v-if="report.candidate_plan"
          :plan="report.candidate_plan"
          :evidence="report.evidence"
          :valid-until="report.valid_until"
          :expired="expired"
        />

        <section aria-label="快照事实">
          <h3 class="analysis-heading">
            快照事实
          </h3>
          <component
            :is="index ? 'details' : 'div'"
            v-for="(facts, index) in factGroups"
            v-show="facts.length"
            :key="index"
          >
            <summary
              v-if="index"
              tabindex="0"
              class="analysis-disclosure"
            >
              更多指标（{{ facts.length }}）
            </summary>
            <details
              v-for="[id, fact] in facts"
              :key="id"
              class="border-b border-[var(--border-subtle)]"
            >
              <summary
                tabindex="0"
                class="analysis-disclosure flex items-center gap-3"
              >
                <span class="min-w-0 text-[var(--text-primary)]">{{ fact.label }}</span>
                <span class="ml-auto shrink-0 text-right font-numeric text-[var(--text-primary)]">{{ displayFact(fact) }}</span>
              </summary>
              <div class="space-y-2 pb-3">
                <p>{{ fact.basis }}<span v-if="fact.date"> · {{ fact.date }}</span></p>
                <p v-if="fact.coverage">
                  覆盖 {{ fact.coverage.priced }}/{{ fact.coverage.total }} 只
                </p>
                <SimulationAnalysisEvidence
                  :ids="fact.evidence_ids"
                  :evidence="report.evidence"
                />
              </div>
            </details>
          </component>
        </section>

        <section
          v-if="report.analysis.status !== 'ok'"
          aria-label="解释状态"
          class="space-y-2"
        >
          <p role="status">
            {{ statuses[report.analysis.status] }}
          </p>
          <Button
            v-if="report.analysis.status === 'pending'"
            :disabled="busy"
            class="min-h-11"
            @click="restore(report.id)"
          >
            刷新报告
          </Button>
        </section>

        <section
          v-for="(answer, index) in answers"
          :key="index"
          :aria-label="answer?.topic ? report.topics[answer.topic] : '状态解释'"
          class="space-y-2"
        >
          <h3 class="analysis-heading">
            {{ answer?.topic ? report.topics[answer.topic] : '状态解释' }}
          </h3>
          <p v-if="answer?.topic && answer.generated_at">
            回答生成于 {{ formatBeijing(answer.generated_at) }} · 北京时间
          </p>
          <details
            v-for="relation in answer?.selection?.explanations"
            :key="relation.text"
          >
            <summary
              tabindex="0"
              class="analysis-disclosure"
            >
              {{ relation.text }}
            </summary>
            <SimulationAnalysisEvidence
              :ids="relation.evidence_ids"
              :evidence="report.evidence"
            />
          </details>
          <details
            v-for="hypothesis in answer?.selection?.hypotheses"
            :key="hypothesis.text"
          >
            <summary
              tabindex="0"
              class="analysis-disclosure"
            >
              待核对 · {{ hypothesis.text }}
            </summary>
            <SimulationAnalysisEvidence
              :ids="hypothesis.evidence_ids"
              :evidence="report.evidence"
            />
          </details>
          <div
            v-if="answer?.selection?.learning"
            class="space-y-1 border-l-2 border-[var(--border-default)] pl-3"
          >
            <p class="font-medium text-[var(--text-primary)]">
              {{ answer.selection.learning.title }}
            </p>
            <p>{{ answer.selection.learning.text }}</p>
            <p>{{ answer.selection.learning.example }}</p>
          </div>
          <details v-if="answer?.topic && answer.selection?.fact_ids.length">
            <summary
              tabindex="0"
              class="analysis-disclosure"
            >
              追问所用指标
            </summary>
            <ul class="space-y-2">
              <li
                v-for="id in answer.selection.fact_ids"
                :key="id"
              >
                <p>{{ report.facts[id].label }} · {{ displayFact(report.facts[id]) }}</p>
                <SimulationAnalysisEvidence
                  :ids="report.facts[id].evidence_ids"
                  :evidence="report.evidence"
                />
              </li>
            </ul>
          </details>
        </section>

        <details
          v-if="gapEntries.length"
          class="border-y border-[var(--border-subtle)]"
        >
          <summary
            tabindex="0"
            class="analysis-disclosure"
          >
            证据缺口（{{ gapEntries.length }}）
          </summary>
          <ul class="space-y-2 pb-2">
            <li
              v-for="[id, gap] in gapEntries"
              :key="id"
            >
              <details v-if="gap.evidence_ids.length">
                <summary
                  tabindex="0"
                  class="analysis-disclosure"
                >
                  {{ gap.code }} {{ gap.label }} {{ gap.detail }}
                </summary>
                <SimulationAnalysisEvidence
                  :ids="gap.evidence_ids"
                  :evidence="report.evidence"
                />
              </details>
              <p v-else>
                {{ gap.code }} {{ gap.label }}
              </p>
            </li>
          </ul>
        </details>

        <section
          aria-label="追问"
          class="space-y-2"
        >
          <h3 class="analysis-heading">
            追问
          </h3>
          <p
            v-if="report.follow_up && report.follow_up.status !== 'ok'"
            role="status"
          >
            {{ report.topics[report.follow_up.topic!] }} · {{ statuses[report.follow_up.status] }}
          </p>
          <div class="flex flex-wrap gap-2">
            <Button
              v-for="(label, topic) in report.topics"
              :key="topic"
              variant="outline"
              class="min-h-11"
              :disabled="busy || expired"
              @click="send({ reportId: report.id, topic })"
            >
              {{ label }}
            </Button>
          </div>
          <p v-if="expired">
            重新分析后可继续追问。
          </p>
        </section>
      </article>

      <details
        v-if="history.length > 1"
        class="border-t border-[var(--border-subtle)]"
      >
        <summary
          tabindex="0"
          class="analysis-disclosure"
        >
          历史报告
        </summary>
        <ul class="space-y-1">
          <li
            v-for="item in history"
            :key="item.id"
          >
            <Button
              variant="ghost"
              class="min-h-11"
              :disabled="busy || item.id === report?.id"
              @click="restore(item.id)"
            >
              {{ formatBeijing(item.started_at) }} · {{ item.code ?? '模拟账户' }}
            </Button>
          </li>
        </ul>
      </details>
    </div>
  </Drawer>
</template>

<style scoped>
.analysis-heading {
  color: var(--text-primary);
  font-size: 14px;
  font-weight: 600;
}

.analysis-disclosure {
  min-height: 44px;
  padding-block: 12px;
  cursor: pointer;
}

details > summary.flex::after {
  color: var(--text-tertiary);
  content: '+';
}

details[open] > summary.flex::after {
  content: '−';
}
</style>
