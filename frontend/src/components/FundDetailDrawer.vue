<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ChevronLeft, ChevronRight, Maximize, Minimize, Moon, Sun } from '@lucide/vue'

import type { DisplaySession, HoldingRow, MarketSessionStatus } from '@/api/types'
import Button from '@/components/ui/Button.vue'
import Drawer from '@/components/ui/Drawer.vue'
import Input from '@/components/ui/Input.vue'
import FundDetailPanel from '@/components/FundDetailPanel.vue'
import FundIdentityHeader from '@/components/FundIdentityHeader.vue'
import MarketValue from '@/components/MarketValue.vue'
import { formatMoney, signedCompactMoney, signedState, valueStateClass } from '@/shared/formatters'
import { isEditableTarget, useHotkeys } from '@/shared/hotkeys'
import { useTheme } from '@/shared/theme'
import type { RowValuationView, ValuationSummaryView } from '@/shared/todayProfit'

const props = defineProps<{
  show: boolean
  fund: HoldingRow | null
  displaySession?: DisplaySession | null
  todayDate?: string | null
  marketSessionStatus?: MarketSessionStatus | null
  rows: HoldingRow[]
  valuations: Map<number | string, RowValuationView>
  summary: ValuationSummaryView
  changeLabel: string
}>()

const emit = defineEmits<{
  close: []
  select: [row: HoldingRow]
  'copy-code': [code: string]
  'analyze-fund': [code: string]
  'open-fund': [payload: { code: string; name: string }]
}>()

const { theme, toggleTheme } = useTheme()
const drawerRef = ref<InstanceType<typeof Drawer> | null>(null)
const list = ref<HTMLElement | null>(null)
const expanded = ref(false)
const search = ref('')
const pendingOnly = ref(false)

// 只在原列表的排序和筛选结果中继续查找，不改动估值页的筛选条件。
const entries = computed(() => {
  const term = search.value.trim().toLowerCase()
  return props.rows.map(row => ({ row, view: props.valuations.get(row.id) }))
    .filter(({ row, view }) => (!pendingOnly.value || view?.isPendingVerify)
      && (!term || row.name.toLowerCase().includes(term) || row.code.includes(term)))
})
const index = computed(() => entries.value.findIndex(({ row }) => row.id === props.fund?.id))

watch(() => props.show, (show) => {
  if (show) {
    search.value = ''
    pendingOnly.value = false
    expanded.value = false
  }
})
watch(() => props.fund?.code, () => drawerRef.value?.scrollToTop())
watch([index, expanded, list], () => {
  list.value?.querySelector('[aria-current="true"]')?.scrollIntoView({ block: 'nearest' })
}, { flush: 'post' })

function step(delta: number) {
  const entry = entries.value[index.value + delta]
  if (index.value >= 0 && entry) emit('select', entry.row)
}

useHotkeys((event) => {
  if (!props.show || event.defaultPrevented || event.isComposing || isEditableTarget(event.target)) return
  if (event.metaKey || event.ctrlKey || event.altKey) return
  if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
    event.preventDefault()
    step(event.key === 'ArrowLeft' ? -1 : 1)
  }
})
</script>

<template>
  <Drawer
    ref="drawerRef"
    :show="show"
    :title="fund?.name ?? '基金明细'"
    width="100%"
    @close="emit('close')"
  >
    <template #sidebar>
      <div
        v-show="!expanded && rows.length > 0"
        class="reader-list"
      >
        <div class="reader-brand">
          <div
            class="brand-mark"
            aria-hidden="true"
          >
            <span /><span /><span />
          </div>
          FundPilot
          <Button
            class="ml-auto!"
            variant="ghost"
            size="icon"
            :aria-label="theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
            @click="toggleTheme"
          >
            <Sun
              v-if="theme === 'dark'"
              class="size-4"
            />
            <Moon
              v-else
              class="size-4"
            />
          </Button>
        </div>
        <div class="flex items-center justify-between gap-3 px-5 pt-4">
          <h2 class="text-[17px] font-medium">
            我的持仓 <span class="text-[13px] text-(--text-secondary)">{{ entries.length }}</span>
          </h2>
          <div class="text-right">
            <div
              class="font-numeric text-[19px] font-semibold"
              :class="valueStateClass(signedState(summary.amount), summary.valueToneLevel)"
            >
              {{ signedCompactMoney(summary.amount) }}
            </div>
            <div class="text-[12px] text-(--text-secondary)">
              {{ summary.title }}<template v-if="summary.badge">
                · {{ summary.badge }}
              </template>
            </div>
          </div>
        </div>
        <div class="flex items-center gap-2 px-5 py-3">
          <Input
            v-model="search"
            type="search"
            placeholder="搜索持仓名称或代码"
            aria-label="搜索持仓名称或代码"
            class="min-w-0 flex-1"
          />
          <Button
            :variant="pendingOnly ? 'secondary' : 'ghost'"
            :aria-pressed="pendingOnly"
            size="sm"
            class="shrink-0"
            @click="pendingOnly = !pendingOnly"
          >
            待核对
          </Button>
        </div>
        <div class="flex justify-between border-y border-(--border-subtle) px-5 py-2 text-[12px] text-(--text-secondary)">
          <span>基金 / 持仓金额</span>
          <span>{{ changeLabel }}</span>
        </div>
        <div
          ref="list"
          class="min-h-0 flex-1 overflow-y-auto overscroll-contain"
        >
          <button
            v-for="{ row, view } in entries"
            :key="row.id"
            type="button"
            class="reader-row"
            :aria-current="row.id === fund?.id"
            @click="emit('select', row)"
          >
            <span class="min-w-0">
              <span
                class="block truncate font-medium"
                :title="row.name"
              >{{ row.name }}</span>
              <span class="mt-1! block truncate text-[12px] text-(--text-secondary)">
                {{ row.is_cash_asset ? '现金' : row.code }} · ¥{{ formatMoney(row.amount) }}
              </span>
            </span>
            <span class="text-right">
              <MarketValue
                kind="signed-money"
                class="text-[15px] font-semibold"
                :value="view?.amount"
                :state="signedState(view?.amount)"
                :tone-level="view?.amountToneLevel"
              />
              <span class="mt-1! block text-[12px] text-(--text-secondary)">
                <template v-if="view?.isEstimatedAmount">测算 · </template>
                <MarketValue
                  v-if="view?.returnPct != null"
                  kind="percent"
                  :value="view.returnPct"
                  :preserve-small-changes="view.preserveSmallChanges"
                />
                <template v-else>{{ view?.mobileStatusLabel }}</template>
              </span>
            </span>
          </button>
          <p
            v-if="!entries.length"
            class="p-5 text-(--text-secondary)"
          >
            当前筛选下没有匹配的持仓
          </p>
        </div>
      </div>
    </template>

    <template #header>
      <div class="flex h-[44px] items-center">
        <Button
          variant="ghost"
          @click="emit('close')"
        >
          <ChevronLeft class="size-4" />返回估值
        </Button>
        <div
          v-if="index >= 0"
          class="ml-auto! flex items-center gap-1"
        >
          <!-- 切到首末行时保留焦点，Esc 和反向切换仍然可用。 -->
          <button
            type="button"
            class="reader-step"
            :aria-disabled="index === 0"
            aria-label="上一只基金"
            @click="step(-1)"
          >
            <ChevronLeft class="size-4" />
          </button>
          <span class="font-numeric min-w-12 text-center text-[13px] text-(--text-secondary)">{{ index + 1 }} / {{ entries.length }}</span>
          <button
            type="button"
            class="reader-step"
            :aria-disabled="index === entries.length - 1"
            aria-label="下一只基金"
            @click="step(1)"
          >
            <ChevronRight class="size-4" />
          </button>
        </div>
        <Button
          v-if="rows.length"
          variant="ghost"
          size="icon"
          class="reader-expand"
          :class="index < 0 ? 'ml-auto!' : 'ml-2!'"
          :aria-label="expanded ? '恢复双栏' : '放大详情'"
          @click="expanded = !expanded"
        >
          <Minimize
            v-if="expanded"
            class="size-4"
          />
          <Maximize
            v-else
            class="size-4"
          />
        </Button>
      </div>
    </template>

    <div
      v-if="fund"
      class="reader-content"
    >
      <FundIdentityHeader
        :fund="fund"
        @copy-code="emit('copy-code', $event)"
      />
      <FundDetailPanel
        :fund="fund"
        :display-session="displaySession"
        :today-date="todayDate"
        :market-session-status="marketSessionStatus"
        @show-check="drawerRef?.scrollToTop()"
        @analyze-fund="emit('analyze-fund', $event)"
        @open-fund="emit('open-fund', $event)"
      />
    </div>
  </Drawer>
</template>

<style scoped>
.reader-list {
  display: flex;
  flex-direction: column;
  width: clamp(350px, 34vw, 552px);
  height: 100%;
  background: var(--bg-sidebar);
  border-right: 1px solid var(--border-subtle);
}

.reader-brand, .reader-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0 20px;
  border-bottom: 1px solid var(--border-subtle);
}

.reader-brand {
  height: 65px;
  font-size: 17px;
  font-weight: 600;
}

.reader-row {
  justify-content: space-between;
  width: 100%;
  cursor: pointer;
  text-align: left;
  padding-block: 12px;
  font-size: 14px;
  line-height: 20px;
}

.reader-row > span:last-child {
  flex-shrink: 0;
}

.reader-row:hover, .reader-row[aria-current="true"] {
  background: var(--bg-surface);
}

.reader-row[aria-current="true"] {
  box-shadow: inset 3px 0 var(--brand-accent);
}

.reader-step {
  display: grid;
  place-items: center;
  width: 44px;
  height: 44px;
  border-radius: var(--radius-control);
  color: var(--text-secondary);
}

.reader-step[aria-disabled="true"] {
  opacity: 0.4;
}

.reader-step[aria-disabled="false"]:hover {
  background: var(--bg-surface-hover);
  cursor: pointer;
}

.reader-content {
  max-width: 1160px;
  margin: auto;
  padding: 24px clamp(24px, 3vw, 56px) 48px;
  overflow-wrap: anywhere;
}

@media (max-width: 959px) {
  .reader-expand {
    display: none;
  }
  .reader-content {
    padding: 16px 16px 32px;
  }
}
</style>
