<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ExternalLink, X } from '@lucide/vue'
import { formatMoney, formatPercent, signedMoney } from '@/shared/formatters'
import {
  batchKindLabel,
  eventKindMeta,
  formatQuoteDelta,
  formatQuoteValue,
  formatSourceDomain,
  reasonLabel,
} from '../reportModel'
import type { DailyReport } from '../types'

interface Props {
  code: string | null
  report: DailyReport | null
}

const props = defineProps<Props>()

const emit = defineEmits<{
  close: []
}>()

const closeBtnRef = ref<HTMLButtonElement | null>(null)
let previousFocus: HTMLElement | null = null

const holding = computed(() => {
  if (!props.code || !props.report) return null
  return props.report.account.holdings.find((item) => item.code === props.code) ?? null
})

const direction = computed(() => {
  if (!holding.value || !props.report) return null
  return props.report.account.allocation.find((item) => item.key === holding.value?.direction) ?? null
})

const weightPct = computed(() => {
  if (!holding.value || !props.report || props.report.account.bookTotal <= 0) return 0
  return (holding.value.amount / props.report.account.bookTotal) * 100
})

const contributions = computed(() => {
  if (!props.code || !props.report) return []
  return props.report.account.contributions.map((batch) => {
    const found = batch.items.find((item) => item.code === props.code) ?? null
    return {
      date: batch.date,
      kindLabel: batchKindLabel(batch.kind),
      kind: batch.kind,
      item: found,
    }
  })
})

const relatedQuotes = computed(() => {
  if (!props.code || !props.report) return []
  return props.report.market.quotes.filter((quote) => quote.codes.includes(props.code!))
})

const relatedChanges = computed(() => {
  if (!props.code || !props.report) return []
  return props.report.analysis.changes.filter((change) => change.codes.includes(props.code!))
})

const relatedEvents = computed(() => {
  if (!props.code || !props.report) return []
  return props.report.market.events.filter((event) => event.codes.includes(props.code!))
})

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && props.code) {
    emit('close')
  }
}

watch(
  () => props.code,
  async (nextCode, prevCode) => {
    if (nextCode && !prevCode) {
      previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
      window.addEventListener('keydown', onKeydown)
      await nextTick()
      closeBtnRef.value?.focus()
    } else if (!nextCode && prevCode) {
      window.removeEventListener('keydown', onKeydown)
      previousFocus?.focus()
      previousFocus = null
    }
  },
)

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <Teleport to="body">
    <div
      v-if="code && holding"
      class="sheet-backdrop"
      role="dialog"
      aria-modal="true"
      :aria-labelledby="`sheet-title-${holding.code}`"
      @click.self="emit('close')"
    >
      <div class="sheet-panel">
        <header class="sheet-head">
          <div class="sheet-head__title-wrap">
            <h2
              :id="`sheet-title-${holding.code}`"
              class="sheet-title"
            >
              {{ holding.name }}
            </h2>
            <div class="sheet-sub font-mono">
              <span>{{ holding.code }}</span>
              <span v-if="direction">· {{ direction.label }}</span>
            </div>
          </div>

          <button
            ref="closeBtnRef"
            type="button"
            class="sheet-close"
            aria-label="关闭基金快照"
            @click="emit('close')"
          >
            <X
              class="h-4 w-4"
              :stroke-width="2"
            />
          </button>
        </header>

        <div class="sheet-body">
          <!-- 账户事实 -->
          <div class="sheet-metrics font-numeric">
            <div class="sheet-metric">
              <span class="sheet-metric__label">账面金额</span>
              <strong class="sheet-metric__val">¥{{ formatMoney(holding.amount) }}</strong>
            </div>
            <div class="sheet-metric">
              <span class="sheet-metric__label">占基金资产</span>
              <strong class="sheet-metric__val">{{ weightPct.toFixed(2) }}%</strong>
            </div>
            <div class="sheet-metric">
              <span class="sheet-metric__label">金额基准日</span>
              <strong
                class="sheet-metric__val"
                :class="holding.basisDate ? '' : 'status-warning'"
              >
                {{ holding.basisDate ?? '待核' }}
              </strong>
            </div>
          </div>

          <!-- 收益批次 -->
          <section class="sheet-section">
            <h3 class="sheet-section__title">
              收益贡献
            </h3>
            <ul class="sheet-list">
              <li
                v-for="entry in contributions"
                :key="`${entry.date}-${entry.kind}`"
                class="sheet-row"
              >
                <span class="font-numeric text-[var(--text-secondary)]">
                  {{ entry.date }} · {{ entry.kindLabel }}
                  <template v-if="entry.item">
                    · {{ entry.item.status === 'verified' ? '已核对' : entry.item.status === 'measured' ? '官方测算' : '预估' }}
                    · {{ entry.item.returnDate ?? '多日' }}
                  </template>
                </span>
                <span
                  v-if="entry.item"
                  class="font-numeric font-medium"
                  :class="entry.item.amount > 0 ? 'value-rise' : entry.item.amount < 0 ? 'value-fall' : 'value-muted'"
                >
                  {{ signedMoney(entry.item.amount) }} 元
                  <template v-if="entry.item.returnPct !== null">
                    （{{ formatPercent(entry.item.returnPct) }}）
                  </template>
                </span>
                <span
                  v-else
                  class="inline-badge"
                >未计入</span>
              </li>
            </ul>
          </section>

          <!-- 关联行情 -->
          <section
            v-if="relatedQuotes.length > 0"
            class="sheet-section"
          >
            <h3 class="sheet-section__title">
              关联市场行情（{{ relatedQuotes.length }}）
            </h3>
            <ul class="sheet-list">
              <li
                v-for="quote in relatedQuotes"
                :key="quote.symbol"
                class="sheet-row"
              >
                <span class="sheet-row__name">
                  {{ quote.name }}
                  <span class="font-numeric text-[12px] text-[var(--text-tertiary)]">{{ quote.tradeDate.slice(5) }}</span>
                </span>
                <span class="font-numeric sheet-row__vals">
                  <span>{{ formatQuoteValue(quote) }}</span>
                  <strong
                    :class="
                      quote.changeUnit === 'bp'
                        ? 'status-info'
                        : quote.market === 'FX'
                          ? 'text-[var(--text-secondary)]'
                          : quote.change > 0
                            ? 'value-rise'
                            : quote.change < 0
                              ? 'value-fall'
                              : 'value-muted'
                    "
                  >{{ formatQuoteDelta(quote) }}</strong>
                </span>
              </li>
            </ul>
          </section>

          <!-- AI 解读 -->
          <section
            v-if="relatedChanges.length > 0"
            class="sheet-section"
          >
            <h3 class="sheet-section__title">
              关联 AI 解读
            </h3>
            <ul class="sheet-notes">
              <li
                v-for="(change, idx) in relatedChanges"
                :key="idx"
                class="sheet-note-card"
              >
                <span class="inline-badge is-info">{{ reasonLabel(change.reason) }}</span>
                <p>{{ change.text }}</p>
              </li>
            </ul>
          </section>

          <!-- 关联事件 -->
          <section
            v-if="relatedEvents.length > 0"
            class="sheet-section"
          >
            <h3 class="sheet-section__title">
              关联新闻与未来事件
            </h3>
            <ul class="sheet-notes">
              <li
                v-for="(ev, idx) in relatedEvents"
                :key="idx"
                class="sheet-note-card"
              >
                <div class="sheet-event-head font-numeric">
                  <span>{{ ev.date }}</span>
                  <span class="inline-badge">{{ eventKindMeta(ev.kind).label }}</span>
                </div>
                <p>{{ ev.title }}</p>
                <a
                  :href="ev.source"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="sheet-ext-link"
                >
                  查看原文 · {{ formatSourceDomain(ev.source) }}
                  <ExternalLink
                    class="h-3.5 w-3.5"
                    :stroke-width="1.8"
                  />
                </a>
              </li>
            </ul>
          </section>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.sheet-backdrop {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  justify-content: flex-end;
  background: var(--scrim-bg);
}

.sheet-panel {
  width: min(460px, 100vw);
  height: 100dvh;
  display: flex;
  flex-direction: column;
  background: var(--bg-surface);
  box-shadow: var(--shadow-overlay);
}

.sheet-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 18px 20px 14px;
  border-bottom: 1px solid var(--border-subtle);
}

.sheet-head__title-wrap {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.sheet-title {
  font-size: 16px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--text-primary);
}

.sheet-sub {
  font-size: 12px;
  color: var(--text-tertiary);
}

.sheet-close {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  border: 0;
  border-radius: var(--radius-control);
  background: var(--bg-soft);
  color: var(--text-secondary);
  cursor: pointer;
  touch-action: manipulation;
  flex-shrink: 0;
}

.sheet-close::after {
  content: '';
  position: absolute;
  inset: -4px;
}

.sheet-close:hover {
  background: var(--bg-surface-hover);
  color: var(--text-primary);
}

.sheet-body {
  flex: 1;
  overflow-y: auto;
  padding: 16px 20px calc(20px + env(safe-area-inset-bottom, 0px));
  display: grid;
  align-content: start;
  gap: 18px;
}

.sheet-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  padding: 12px;
  border-radius: var(--radius-control);
  background: var(--bg-soft);
}

.sheet-metric {
  display: grid;
  gap: 3px;
}

.sheet-metric__label {
  font-size: 12px;
  color: var(--text-tertiary);
}

.sheet-metric__val {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
}

.sheet-section {
  display: grid;
  gap: 8px;
}

.sheet-section__title {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-secondary);
}

.sheet-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
}

.sheet-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 0;
  border-bottom: 1px solid var(--border-subtle);
  font-size: 13px;
}

.sheet-row:last-child {
  border-bottom: 0;
}

.sheet-row__name {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  color: var(--text-primary);
}

.sheet-row__vals {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  flex-shrink: 0;
}

.sheet-notes {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 8px;
}

.sheet-note-card {
  display: grid;
  gap: 6px;
  padding: 10px 12px;
  border-radius: var(--radius-control);
  background: var(--bg-soft);
  font-size: 13px;
  line-height: 1.5;
  color: var(--text-primary);
}

.sheet-note-card p {
  margin: 0;
}

.sheet-event-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--text-secondary);
}

.sheet-ext-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--status-info);
  text-decoration: none;
}

.sheet-ext-link:hover {
  text-decoration: underline;
}

@media (max-width: 768px) {
  .sheet-backdrop {
    align-items: flex-end;
    justify-content: center;
  }

  .sheet-panel {
    width: 100%;
    height: auto;
    max-height: calc(100dvh - 12px - env(safe-area-inset-top, 0px));
    border-radius: 18px 18px 0 0;
  }
}
</style>
