<script setup lang="ts">
import { ref } from 'vue'
import { fetchSimulationComparison, setComparisonPause } from '@/api/client'
import type { SimulationComparison, SimulationComparisonRun } from '@/api/types'
import Button from '@/components/ui/Button.vue'
import Drawer from '@/components/ui/Drawer.vue'
import {
  ACCOUNT_STATUS, ORDER_STATUS, formatBeijing, formatDecimal, formatRatio, newIdempotencyKey, reasonLabel,
} from '@/shared/simulation'

const sides = ['fixed', 'ai'] as const
const names = { fixed: '固定策略', ai: 'AI 策略' }
const actions = { buy: '申购', sell: '赎回', hold: '持有', observe: '观察' }
const outcomes: Record<string, string> = {
  pending: '评估中', ok: '校验通过', missed: '错过评估窗口', interrupted: '运行中断',
  accepted: '已受理', hold: '持有', observe: '观察', evidence_changed: '证据已变更',
  expired: '提案已过期', invalid_output: '模型返回未通过校验', model_failed: '模型响应失败',
  timeout: '模型响应超时', cost_unknown: '费用待核销', rate_unknown: '费率待确认',
  daily_limit: '达到当日上限', budget_exhausted: '月度预算用尽', not_accepted: '模型未受理',
  input_limit: '输入超限', account_paused: '账户已暂停',
}
const open = ref(false)
const busy = ref(false)
const comparison = ref<SimulationComparison | null>(null)
const error = ref('')
let retry: { operation: string; key: string } | undefined

async function refresh() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    comparison.value = await fetchSimulationComparison()
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : '读取策略对照失败'
  } finally {
    busy.value = false
  }
}

async function show() {
  open.value = true
  await refresh()
}

async function toggle(side: typeof sides[number], requested?: 'pause') {
  if (busy.value || !comparison.value) return
  const account = comparison.value[side].account
  const action = requested ?? (account.status === 'active' ? 'pause' : 'resume')
  const operation = `${side}:${action}:${account.version}`
  if (retry?.operation !== operation) retry = { operation, key: newIdempotencyKey() }
  busy.value = true
  error.value = ''
  try {
    comparison.value[side].account = await setComparisonPause(side, action, account.version, retry.key)
    retry = undefined
  } catch (caught) {
    error.value = caught instanceof Error ? caught.message : '操作失败'
  } finally {
    busy.value = false
  }
}

function status(run: SimulationComparisonRun) {
  const key = run.disposition ?? run.status
  return outcomes[key] ?? (reasonLabel(key) || key)
}

function evidenceText(run: SimulationComparisonRun, id: string) {
  const fact = run.evidence[id]
  return [fact?.source ?? fact?.symbol, fact?.date, fact?.value ?? fact?.fact].filter(Boolean).join(' · ')
}
</script>

<template>
  <section class="mb-4 flex flex-wrap items-center justify-between gap-2">
    <Button
      variant="secondary"
      size="sm"
      @click="show"
    >
      策略对照
    </Button>
  </section>
  <Drawer
    v-model:show="open"
    title="策略对照"
  >
    <p
      v-if="error"
      role="alert"
      class="text-sm"
    >
      {{ error }}
    </p>
    <p
      v-if="busy && !comparison"
      role="status"
      class="text-sm"
    >
      正在读取对照
    </p>
    <div
      v-if="comparison"
      class="comparison space-y-4"
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="meta">
          <p>{{ comparison.fund_code }} · {{ formatBeijing(comparison.started_at) }} 起</p>
          <p>
            日终配对 {{ comparison.paired_days }} / {{ comparison.expected_days }} 日
            <span v-if="comparison.through"> · 截至 {{ comparison.through }}</span>
          </p>
          <p v-if="comparison.close_nav_date">
            官方净值日 {{ comparison.close_nav_date }}
          </p>
        </div>
        <Button
          variant="ghost"
          size="sm"
          :aria-disabled="busy || undefined"
          @click="refresh"
        >
          刷新对照
        </Button>
      </div>
      <div class="grid gap-3 sm:grid-cols-2">
        <section
          v-for="side in sides"
          :key="side"
          class="panel space-y-3"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h3 class="font-medium">
              {{ names[side] }}
            </h3>
            <span class="meta">{{ ACCOUNT_STATUS[comparison[side].account.status].label }}</span>
          </div>
          <dl class="figures">
            <dt>期末资产</dt><dd>
              {{ formatDecimal(comparison[side].total) }}<template v-if="comparison[side].total">
                元
              </template>
            </dd>
            <dt>费用后收益</dt><dd>{{ formatRatio(comparison[side].return_rate) }}</dd>
            <dt>最大回撤</dt><dd>{{ formatRatio(comparison[side].max_drawdown) }}</dd>
            <dt>换手</dt><dd>{{ formatRatio(comparison[side].turnover) }}</dd>
            <dt>现金占比</dt><dd>{{ formatRatio(comparison[side].cash_ratio) }}</dd>
            <dt>交易费用</dt><dd>{{ formatDecimal(comparison[side].fees) }} 元</dd>
            <dt>运行／跳过</dt><dd>{{ comparison[side].run_count }} / {{ comparison[side].skip_count }}</dd>
            <dt>订单／确认</dt><dd>{{ comparison[side].orders }} / {{ comparison[side].confirmed }}</dd>
          </dl>
          <Button
            v-if="comparison[side].account.status !== 'archived'"
            variant="secondary"
            size="sm"
            class="min-h-[44px]"
            :aria-disabled="busy || undefined"
            @click="toggle(side)"
          >
            {{ comparison[side].account.status === 'active' ? '暂停' : '恢复' }}{{ side === 'ai' ? ' AI 策略' : names[side] }}
          </Button>
          <Button
            v-if="side === 'ai' && comparison.ai.account.status === 'risk_paused'"
            variant="secondary"
            size="sm"
            class="min-h-[44px]"
            :aria-disabled="busy || undefined"
            @click="toggle(side, 'pause')"
          >
            暂停 AI 策略
          </Button>
        </section>
      </div>
      <section class="panel space-y-1">
        <h3 class="font-medium">
          共用 AI 预算 · 模拟计费
        </h3>
        <p class="meta">
          已核销 {{ (comparison.budget.settled_cents / 100).toFixed(2) }} 元
          · 预留 {{ (comparison.budget.reserved_cents / 100).toFixed(2) }} 元
          · 月限 {{ comparison.budget.monthly_limit_cents / 100 }} 元
        </p>
        <p class="meta">
          今日尝试 {{ comparison.budget.attempts_today }} / {{ comparison.budget.daily_limit }}
        </p>
      </section>
      <section class="space-y-2">
        <h3 class="font-medium">
          AI 运行记录
        </h3>
        <p
          v-if="!comparison.runs.length"
          class="meta"
        >
          暂无评估记录
        </p>
        <details
          v-for="run in comparison.runs"
          :key="run.day"
          class="panel run"
        >
          <summary
            tabindex="0"
            class="flex min-h-[44px] cursor-pointer flex-wrap items-center justify-between gap-2 text-sm"
          >
            <span>{{ run.day }}</span>
            <span>{{ status(run) }}<template v-if="run.order_status"> · {{ ORDER_STATUS[run.order_status].label }}</template></span>
          </summary>
          <div class="space-y-2 pb-3 text-sm">
            <p
              v-if="run.as_of"
              class="meta"
            >
              证据截止 {{ formatBeijing(run.as_of) }}
            </p>
            <p
              v-if="run.valid_until"
              class="meta"
            >
              有效至 {{ formatBeijing(run.valid_until) }}
            </p>
            <template v-if="run.proposal">
              <p class="font-medium">
                {{ actions[run.proposal.action] }}
                {{ run.proposal.amount_cny ? `${run.proposal.amount_cny} 元` : '' }}
                {{ run.proposal.shares ? `${run.proposal.shares} 份` : '' }}
              </p>
              <p>{{ run.proposal.reason }}</p>
              <p><span class="font-medium">反对理由</span> {{ run.proposal.counter_reason }}</p>
              <ul class="meta space-y-1">
                <li
                  v-for="id in [...new Set([...run.proposal.evidence_ids, ...run.proposal.counter_evidence_ids])]"
                  :key="id"
                >
                  <a
                    v-if="run.news[id]?.url"
                    :href="run.news[id].url!"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="inline-flex min-h-[44px] items-center underline"
                  >{{ evidenceText(run, id) }}</a>
                  <span v-else>{{ evidenceText(run, id) }}</span>
                </li>
              </ul>
            </template>
            <p
              v-if="run.order_reason"
              class="meta"
            >
              {{ run.order_reason }}
            </p>
          </div>
        </details>
      </section>
    </div>
  </Drawer>
</template>

<style scoped>
.comparison { overflow-wrap: anywhere; }
.panel {
  border: 1px solid var(--border-subtle);
  border-radius: 0.75rem;
  padding: 0.75rem;
}
.meta { font-size: 0.8125rem; color: var(--text-secondary); }
.figures { display: grid; grid-template-columns: 1fr auto; gap: 0.25rem 0.75rem; font-size: 0.875rem; }
.figures dd { text-align: end; font-variant-numeric: tabular-nums; }
.run { padding-block: 0; }
</style>
