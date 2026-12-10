<script setup lang="ts">
import { computed, ref, shallowRef } from 'vue'

import { fetchDailyBrief, fetchDailyBriefs, generateDailyBrief } from '@/api/client'
import type { DailyBriefReport, DailyBriefSummary, HoldingRow } from '@/api/types'
import DailyBriefContent from '@/components/DailyBriefContent.vue'
import Button from '@/components/ui/Button.vue'
import Drawer from '@/components/ui/Drawer.vue'
import { formatBeijingDateTimeWithYear } from '@/shared/formatters'
import { newIdempotencyKey } from '@/shared/simulation'

const props = defineProps<{ funds: HoldingRow[] }>()

const show = ref(false)
const view = ref<'report' | 'selection' | 'history' | 'check'>('report')
const report = shallowRef<DailyBriefReport | null>(null)
const history = shallowRef<DailyBriefSummary[]>([])
const selected = ref<string[]>([])
const busy = ref(false)
const busyText = ref('正在生成分析…')
const error = ref('')
const retry = shallowRef<(() => Promise<void>) | null>(null)
let requestSeq = 0
let pendingGeneration: { selection: string; key: string } | null = null

const eligible = computed(() => props.funds.filter(row => row.is_fund_asset))
const eligibleCodes = computed(() => eligible.value.map(row => row.code))
const selectedCodes = computed(() => selected.value.filter(code => eligibleCodes.value.includes(code)))

function showView(next: typeof view.value) {
  requestSeq += 1
  busy.value = false
  error.value = ''
  retry.value = null
  view.value = next
  show.value = true
}

async function perform<T>(
  label: string,
  task: () => Promise<T>,
  onSuccess: (result: T) => void,
) {
  const seq = ++requestSeq
  busy.value = true
  busyText.value = label
  error.value = ''
  retry.value = null
  try {
    const result = await task()
    if (seq !== requestSeq) return
    onSuccess(result)
  } catch (err) {
    if (seq !== requestSeq) return
    error.value = err instanceof Error ? err.message : '读取分析报告失败'
    retry.value = () => perform(label, task, onSuccess)
  } finally {
    if (seq === requestSeq) {
      busy.value = false
    }
  }
}

function analyze(codes: string[] | null) {
  if (!eligible.value.length) {
    openHistory()
    return
  }
  const normalized = codes && eligible.value.length > 0 && codes.length === eligible.value.length
    ? null
    : codes
  showView('report')
  const selection = JSON.stringify(normalized ? [...normalized].sort() : null)
  void perform(
    '正在生成分析…',
    async () => {
      if (pendingGeneration?.selection !== selection) {
        pendingGeneration = { selection, key: newIdempotencyKey() }
      }
      const next = await generateDailyBrief(pendingGeneration.key, normalized)
      if (pendingGeneration?.selection === selection) {
        pendingGeneration = null
      }
      return next
    },
    (next) => {
      report.value = next
    },
  )
}

function chooseFunds() {
  selected.value = report.value?.scope === 'selected'
    ? report.value.funds.map(fund => fund.code)
    : [...eligibleCodes.value]
  showView('selection')
}

function openHistory() {
  showView('history')
  void perform(
    '正在读取历史报告…',
    async () => (await fetchDailyBriefs()).items,
    (items) => {
      history.value = items
    },
  )
}

function openReport(id: string) {
  void perform(
    '正在读取历史报告…',
    () => fetchDailyBrief(id),
    (next) => {
      report.value = next
      showView('report')
    },
  )
}

defineExpose({ analyze, openHistory })
</script>

<template>
  <Drawer
    v-model:show="show"
    title="行情日报"
  >
    <div class="brief-workspace">
      <nav
        class="brief-nav"
        aria-label="行情日报视图"
      >
        <Button
          v-if="report"
          :variant="view === 'report' ? 'secondary' : 'ghost'"
          size="compact"
          :aria-pressed="view === 'report'"
          :disabled="busy"
          @click="showView('report')"
        >
          今日摘要
        </Button>
        <Button
          :variant="view === 'selection' ? 'secondary' : 'ghost'"
          size="compact"
          :aria-pressed="view === 'selection'"
          :disabled="busy || !eligible.length"
          @click="chooseFunds"
        >
          选基金
        </Button>
        <Button
          :variant="view === 'history' ? 'secondary' : 'ghost'"
          size="compact"
          :aria-pressed="view === 'history'"
          :disabled="busy"
          @click="openHistory"
        >
          历史日报
        </Button>
        <Button
          v-if="report?.post_hoc_check"
          :variant="view === 'check' ? 'secondary' : 'ghost'"
          size="compact"
          :aria-pressed="view === 'check'"
          :disabled="busy"
          @click="showView('check')"
        >
          事后核对
        </Button>
      </nav>

      <p
        v-if="busy"
        role="status"
        class="brief-state"
      >
        {{ busyText }}
      </p>
      <div
        v-else-if="error"
        class="brief-state"
      >
        <p role="alert">
          {{ error }}
        </p>
        <Button
          v-if="retry"
          variant="outline"
          @click="retry()"
        >
          重试
        </Button>
      </div>

      <template v-else-if="view === 'selection'">
        <div class="brief-selection-actions">
          <span>已选 {{ selectedCodes.length }} / {{ eligible.length }} 只</span>
          <Button
            variant="ghost"
            @click="selected = selectedCodes.length === eligible.length ? [] : [...eligibleCodes]"
          >
            {{ selectedCodes.length === eligible.length ? '取消全选' : '全选' }}
          </Button>
        </div>
        <fieldset class="brief-list">
          <legend class="sr-only">
            选择持仓基金
          </legend>
          <label
            v-for="fund in eligible"
            :key="fund.code"
            class="brief-choice"
          >
            <input
              v-model="selected"
              type="checkbox"
              :value="fund.code"
            >
            <span>{{ fund.name }}</span>
            <span class="font-numeric brief-code">{{ fund.code }}</span>
          </label>
        </fieldset>
        <Button
          variant="primary"
          class="brief-apply"
          :disabled="selectedCodes.length === 0"
          @click="analyze(selectedCodes)"
        >
          分析所选基金
        </Button>
      </template>

      <template v-else-if="view === 'history'">
        <ul
          v-if="history.length"
          class="brief-list"
        >
          <li
            v-for="item in history"
            :key="item.id"
          >
            <button
              type="button"
              class="brief-history-row ui-press"
              @click="openReport(item.id)"
            >
              <span class="font-numeric">{{ formatBeijingDateTimeWithYear(item.as_of) }}</span>
              <span>{{ item.scope === 'all' ? '全部持仓' : '所选基金' }} · {{ item.fund_count }} 只</span>
            </button>
          </li>
        </ul>
        <p
          v-else
          class="brief-state"
        >
          暂无历史报告
        </p>
      </template>

      <DailyBriefContent
        v-else-if="report"
        :report="report"
        :review="view === 'check'"
      />
    </div>
  </Drawer>
</template>

<style scoped>
.brief-workspace {
  display: grid;
  gap: 16px;
  min-width: 0;
}

.brief-nav {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 6px;
  border-bottom: 1px solid var(--border-subtle);
  padding-bottom: 8px;
}

.brief-apply {
  min-height: 44px;
}

.brief-state {
  display: grid;
  justify-items: start;
  gap: 8px;
  color: var(--text-secondary);
  font-size: 13px;
}

.brief-selection-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
  color: var(--text-secondary);
}

.brief-list {
  min-width: 0;
  padding: 0;
  margin: 0;
  list-style: none;
  border: 0;
  border-top: 1px solid var(--border-subtle);
}

.brief-choice,
.brief-history-row {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 48px;
  width: 100%;
  padding: 8px 4px;
  border-bottom: 1px solid var(--border-subtle);
  text-align: left;
  font-size: 14px;
  cursor: pointer;
}

.brief-choice:hover,
.brief-history-row:hover {
  background: var(--bg-surface-hover);
}

.brief-choice input {
  flex: none;
}

.brief-code,
.brief-history-row span:last-child {
  margin-left: auto;
  color: var(--text-secondary);
  font-size: 12px;
}

.brief-apply {
  justify-self: start;
}
</style>
