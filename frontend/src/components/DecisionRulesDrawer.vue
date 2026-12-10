<script setup lang="ts">
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import { confirmDecisionRules, fetchDecisionRules, saveDecisionRules } from '@/api/client'
import type { DecisionRuleSettings, DecisionRuleState } from '@/api/types'
import Button from '@/components/ui/Button.vue'
import Drawer from '@/components/ui/Drawer.vue'

const show = defineModel<boolean>('show', { required: true })
const emit = defineEmits<{ updated: [] }>()
const state = shallowRef<DecisionRuleState | null>(null)
const draft = ref<DecisionRuleSettings | null>(null)
const busyMode = ref<'loading' | 'saving' | null>(null)
const busy = computed(() => busyMode.value !== null)
const error = ref('')
const notice = ref('')
const errorRef = ref<HTMLElement | null>(null)
const reason = ref('')
const confirmDiscipline = ref(false)
const confirmReview = ref(false)

const disciplineLabels: Record<keyof DecisionRuleSettings['discipline'], string> = {
  cash_floor: '现金保留线（元）',
  single_pct: '同基金合并上限（%）',
  tech_qdii_pct: '主动／主题科技 QDII 上限（%）',
  qdii_pct: 'QDII 整体上限（%）',
  cn_equity_pct: 'A 股权益上限（%）',
  hk_theme_pct: '港股单主题上限（%）',
  one_time_budget: '一次性总额度（元）',
  monthly_budget: '月度追加总额度（元）',
}
const strategyLabels = {
  trial_budget: '本阶段试行上限（元）',
  batch_min: '大额批次下限（元）',
  batch_target: '大额批次目标（元）',
  monthly_recurring: '常态定投月上限（元）',
  recurring_daily: '宽基小额目标（元）',
  monthly_extra: '实际月度追加上限（元）',
} as const
const targetLabels: Record<string, string> = {
  us_broad_equity: '美股宽基', overseas_tech_active_qdii: '主动／主题科技 QDII',
  cn_bond: '境内债券', gold: '黄金现货', cn_equity: 'A 股权益', hk_equity: '港股主题',
}
const previous = computed(() => state.value?.active?.settings ?? state.value?.defaults)
const cooldown = computed(() => state.value?.cooling_off)
function sameScalar(a: unknown, b: unknown): boolean {
  if (typeof a === 'boolean' || typeof b === 'boolean') return Boolean(a) === Boolean(b)
  const sa = String(a ?? '').trim()
  const sb = String(b ?? '').trim()
  if (sa === sb) return true
  const na = Number(sa)
  const nb = Number(sb)
  return sa !== '' && sb !== '' && Number.isFinite(na) && Number.isFinite(nb) && na === nb
}

function sameRange(a?: [string | number, string | number], b?: [string | number, string | number]): boolean {
  if (!a && !b) return true
  if (!a || !b) return false
  return sameScalar(a[0], b[0]) && sameScalar(a[1], b[1])
}

function compareSettings(before?: DecisionRuleSettings, after?: DecisionRuleSettings | null) {
  if (!before || !after) return []
  const diff: Array<[string, string | number | undefined, string | number | undefined, boolean]> = []
  for (const key of Object.keys(disciplineLabels) as (keyof typeof disciplineLabels)[]) {
    diff.push([disciplineLabels[key], before.discipline[key], after.discipline[key], sameScalar(before.discipline[key], after.discipline[key])])
  }
  for (const key of Object.keys(strategyLabels) as (keyof typeof strategyLabels)[]) {
    diff.push([strategyLabels[key], before.strategy[key], after.strategy[key], sameScalar(before.strategy[key], after.strategy[key])])
  }
  diff.push(
    ['批次间隔（开放日）', before.strategy.batch_gap, after.strategy.batch_gap, sameScalar(before.strategy.batch_gap, after.strategy.batch_gap)],
    ['A 股权益允许新增', before.strategy.allow_cn_buy ? '是' : '否', after.strategy.allow_cn_buy ? '是' : '否', Boolean(before.strategy.allow_cn_buy) === Boolean(after.strategy.allow_cn_buy)],
    ['5 日跌幅（%）', before.drop_5d_pct, after.drop_5d_pct, sameScalar(before.drop_5d_pct, after.drop_5d_pct)],
    ['20 日回撤（%）', before.drawdown_20d_pct, after.drawdown_20d_pct, sameScalar(before.drawdown_20d_pct, after.drawdown_20d_pct)],
    ['冷静期（天）', before.cooling_days, after.cooling_days, sameScalar(before.cooling_days, after.cooling_days)],
  )
  for (const key of Object.keys(targetLabels)) {
    diff.push([
      targetLabels[key],
      before.strategy.targets[key]?.join('–'),
      after.strategy.targets[key]?.join('–'),
      sameRange(before.strategy.targets[key], after.strategy.targets[key]),
    ])
  }
  return diff.filter(([, , , same]) => !same).map(([label, a, b]) => [label, a, b] as const)
}
const differences = computed(() => compareSettings(previous.value, draft.value))
const pendingDifferences = computed(() => compareSettings(previous.value, state.value?.pending?.settings))
const needsDisciplineConfirm = computed(() => {
  if (!state.value?.active) return true
  const before = previous.value
  const after = draft.value
  if (!before || !after) return false
  return (
    (Object.keys(disciplineLabels) as (keyof typeof disciplineLabels)[]).some(
      key => !sameScalar(before.discipline[key], after.discipline[key]),
    )
    || !sameScalar(before.drop_5d_pct, after.drop_5d_pct)
    || !sameScalar(before.drawdown_20d_pct, after.drawdown_20d_pct)
    || !sameScalar(before.cooling_days, after.cooling_days)
  )
})
const needsReviewConfirm = computed(() => {
  if (!state.value?.active) return true
  const before = previous.value
  const after = draft.value
  if (!before || !after) return false
  return (
    (Object.keys(strategyLabels) as (keyof typeof strategyLabels)[]).some(
      key => !sameScalar(before.strategy[key], after.strategy[key]),
    )
    || !sameScalar(before.strategy.batch_gap, after.strategy.batch_gap)
    || Boolean(before.strategy.allow_cn_buy) !== Boolean(after.strategy.allow_cn_buy)
    || Object.keys(targetLabels).some(
      key => !sameRange(before.strategy.targets[key], after.strategy.targets[key]),
    )
  )
})

async function load() {
  state.value = await fetchDecisionRules()
  draft.value = JSON.parse(JSON.stringify(state.value.active?.settings ?? state.value.defaults)) as DecisionRuleSettings
  reason.value = ''
  confirmDiscipline.value = false
  confirmReview.value = false
}

async function run(mode: 'loading' | 'saving', task: () => Promise<void>) {
  if (busy.value) return
  error.value = ''
  notice.value = ''
  busyMode.value = mode
  try {
    await task()
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '规则操作失败'
    void nextTick(() => {
      errorRef.value?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
    })
  } finally {
    busyMode.value = null
  }
}

function save() {
  if (!draft.value || !state.value) return
  const cleanReason = reason.value.trim()
  if (!cleanReason) {
    error.value = '请填写确认理由'
    void nextTick(() => { errorRef.value?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }) })
    return
  }
  const payload = {
    settings: draft.value,
    reason: cleanReason,
    base_version_id: state.value.active?.id ?? null,
    confirm_discipline: confirmDiscipline.value,
    confirm_review: confirmReview.value,
  }
  void run('saving', async () => {
    const saved = await saveDecisionRules(payload)
    await load()
    notice.value = state.value?.pending?.id === saved.id
      ? `规则 v${saved.id} 已保存为待生效，冷静期结束后需再次确认生效。`
      : `规则 v${saved.id} 已保存并生效。`
    emit('updated')
  })
}

function confirmPending(version: number) {
  void run('saving', async () => {
    await confirmDecisionRules(version)
    await load()
    notice.value = `规则 v${version} 已确认生效。`
    emit('updated')
  })
}

function handleClose() {
  if (!busy.value) show.value = false
}

watch(show, (open) => {
  if (open) {
    notice.value = ''
    void run('loading', load)
  }
})
</script>

<template>
  <Drawer
    :show="show"
    title="今日决策规则"
    @close="handleClose"
  >
    <div class="rule-content">
      <p
        v-if="busy"
        role="status"
        class="rule-banner rule-banner--info"
      >
        {{ busyMode === 'saving' ? '正在保存规则…' : '正在读取规则…' }}
      </p>
      <p
        v-if="notice"
        role="status"
        class="rule-banner rule-banner--info"
      >
        {{ notice }}
      </p>
      <p
        v-if="error"
        ref="errorRef"
        role="alert"
        class="rule-banner rule-banner--error"
      >
        {{ error }}
      </p>
      <Button
        v-if="error && !state"
        variant="outline"
        @click="run('loading', load)"
      >
        重试
      </Button>
      <template v-if="state && draft">
        <section class="rule-card">
          <h3>{{ state.active ? `生效规则 v${state.active.id}` : '首版规则待确认' }}</h3>
          <p v-if="cooldown?.active">
            冷静期至 {{ cooldown.until }}，最早 {{ cooldown.first_confirmation_date }} 再确认。
          </p>
          <p v-else-if="cooldown?.has_holdings && !cooldown.coverage_ready">
            官方净值观测不足，冷静期状态待核对。
          </p>
          <p>策略在月末对账或季报披露后的复查中修改。</p>
          <p>整体基金亏损约 50% 时由本人复评，计算口径待确认。</p>
          <div
            v-if="state.pending"
            class="space-y-2"
          >
            <p>v{{ state.pending.id }} 待生效 · {{ state.pending.reason }}</p>
            <p
              v-for="([label, before, after]) in pendingDifferences"
              :key="label"
            >
              {{ label }} · {{ before }} → {{ after }}
            </p>
            <Button
              variant="outline"
              :disabled="busy || cooldown?.active || !!(state.active && cooldown?.has_holdings && !cooldown.coverage_ready)"
              @click="confirmPending(state.pending.id)"
            >
              再次确认生效
            </Button>
          </div>
        </section>
        <form
          class="space-y-4"
          @submit.prevent="save"
        >
          <fieldset
            :disabled="busy"
            class="space-y-3"
          >
            <legend class="font-semibold">
              纪律
            </legend>
            <div class="rule-grid">
              <label
                v-for="(label, key) in disciplineLabels"
                :key="key"
              >
                {{ label }} <input
                  v-model="draft.discipline[key]"
                  inputmode="decimal"
                  required
                >
              </label>
              <label>5 日跌幅（%） <input
                v-model="draft.drop_5d_pct"
                inputmode="decimal"
                required
              ></label>
              <label>20 日回撤（%） <input
                v-model="draft.drawdown_20d_pct"
                inputmode="decimal"
                required
              ></label>
              <label>冷静期（自然日） <input
                v-model.number="draft.cooling_days"
                type="number"
                min="1"
                max="30"
                required
              ></label>
            </div>
          </fieldset>
          <fieldset
            :disabled="busy"
            class="space-y-3"
          >
            <legend class="font-semibold">
              策略
            </legend>
            <div class="rule-grid">
              <label
                v-for="(label, key) in strategyLabels"
                :key="key"
              >
                {{ label }} <input
                  v-model="draft.strategy[key]"
                  inputmode="decimal"
                  required
                >
              </label>
              <label>批次间隔（开放日） <input
                v-model.number="draft.strategy.batch_gap"
                type="number"
                min="1"
                max="30"
                required
              ></label>
              <label class="rule-check"><input
                v-model="draft.strategy.allow_cn_buy"
                type="checkbox"
              > 允许新增 A 股权益</label>
            </div>
            <details>
              <summary>方向目标区间（%）</summary>
              <div class="target-grid target-grid--head">
                <span>方向</span>
                <span>下限(%)</span>
                <span>上限(%)</span>
              </div>
              <div
                v-for="(range, key) in draft.strategy.targets"
                :key="key"
                class="target-grid"
              >
                <span>{{ targetLabels[key] }}</span>
                <input
                  v-model="range[0]"
                  class="font-numeric"
                  :aria-label="`${targetLabels[key]}下限`"
                  inputmode="decimal"
                  required
                >
                <input
                  v-model="range[1]"
                  class="font-numeric"
                  :aria-label="`${targetLabels[key]}上限`"
                  inputmode="decimal"
                  required
                >
              </div>
            </details>
          </fieldset>
          <section
            v-if="differences.length"
            class="rule-card"
          >
            <h3>新旧规则对比</h3>
            <p
              v-for="([label, before, after]) in differences"
              :key="label"
            >
              {{ label }} · {{ before }} → {{ after }}
            </p>
          </section>
          <label>确认理由 <textarea
            v-model="reason"
            required
            maxlength="300"
            rows="2"
          /></label>
          <label class="rule-check"><input
            v-model="confirmDiscipline"
            type="checkbox"
            :required="needsDisciplineConfirm"
          > 单独确认纪律与冷静期设置</label>
          <label class="rule-check"><input
            v-model="confirmReview"
            type="checkbox"
            :required="needsReviewConfirm"
          > 已复查并核对策略调整</label>
          <p
            v-if="error"
            role="alert"
            class="rule-banner rule-banner--error"
          >
            {{ error }}
          </p>
          <Button
            type="submit"
            variant="primary"
            :loading="busy"
            :disabled="!!state.active && !differences.length"
          >
            {{ state.active ? '提交规则修改' : '确认首版规则' }}
          </Button>
        </form>
        <details v-if="state.history.length">
          <summary>版本与修改理由</summary>
          <p
            v-for="version in state.history"
            :key="version.id"
          >
            v{{ version.id }} · {{ version.state === 'active' ? '已生效' : version.state === 'pending_effective' ? '待生效' : '已归档' }}
            · {{ version.reason }}
          </p>
        </details>
      </template>
    </div>
  </Drawer>
</template>

<style scoped>
.rule-content { display: grid; gap: 16px; padding-bottom: 16px; font-size: 14px; }
.rule-banner { padding: 10px 12px; border-radius: var(--radius-control); font-size: 13px; margin: 0; }
.rule-banner--info { background: var(--status-info-bg); color: var(--status-info); }
.rule-banner--error { background: var(--status-error-bg); color: var(--status-error); }
.rule-card { padding: 12px; border-radius: var(--radius-panel); background: var(--bg-elevated); border: 1px solid var(--border-subtle); }
.rule-card h3 { font-weight: 650; margin-bottom: 4px; }
.rule-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.target-grid { display: grid; grid-template-columns: minmax(0, 1fr) 72px 72px; gap: 8px; align-items: center; margin-top: 8px; }
.target-grid--head { font-size: 12px; color: var(--text-tertiary); margin-top: 4px; }
.rule-content label { display: grid; gap: 4px; align-content: start; }
.rule-content input:not([type='checkbox']), .rule-content textarea {
  width: 100%;
  min-height: 44px;
  padding: 6px 8px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 16px;
}
.rule-content .rule-check { display: flex; gap: 8px; align-items: center; min-height: 44px; }
.rule-content summary { min-height: 44px; align-content: center; cursor: pointer; }
.rule-content button { min-height: 44px; }
@media (max-width: 520px) {
  .rule-grid { grid-template-columns: minmax(0, 1fr); }
}
</style>
