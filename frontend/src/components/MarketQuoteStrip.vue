<script setup lang="ts">
import { computed } from 'vue'
import { ChevronRight } from '@lucide/vue'

import type {
  MarketQuotesResponse,
  PortfolioMarketLinkage,
} from '@/api/types'
import {
  formatBeijingDateTime,
  formatMonthDay,
  formatPercent,
  quoteSnapshotLabel,
  signedState,
  valueStateClass,
} from '@/shared/formatters'

interface Props {
  quotes: MarketQuotesResponse | null | undefined
  linkage?: PortfolioMarketLinkage | null
  activeSymbol?: string | null
}

const props = defineProps<Props>()
const emit = defineEmits<{
  'select-symbol': [symbol: string]
  'open-drawer': []
}>()

const stripItems = computed(() => {
  const linked = props.linkage?.strip_items
  if (linked?.length) return linked
  return (props.quotes?.items ?? [])
    .filter(item => item.in_intraday_strip !== false)
    .slice(0, 5)
    .map(item => ({ ...item, linked_count: 0, filterable: false }))
})

type DisplayStripItem = (typeof stripItems.value)[number]

function priceText(item: DisplayStripItem): string {
  if (item.last_price == null) return '—'
  return item.last_price.toLocaleString('zh-CN', {
    minimumFractionDigits: item.decimals ?? 2,
    maximumFractionDigits: item.decimals ?? 2,
  })
}

function sessionClass(item: DisplayStripItem): string {
  if (item.status === 'failed' || item.status === 'stale' || item.status === 'missing') {
    return 'is-warning'
  }
  if (item.session_status === 'trading') return 'is-live'
  return 'is-muted'
}

function snapshotText(item: DisplayStripItem): string {
  const label = quoteSnapshotLabel(item)
  if (!label || item.snapshot_status === 'missing') return label
  return `${label} · ${formatBeijingDateTime(item.quoted_at, '时点未知')}`
}

function itemTitle(item: DisplayStripItem): string {
  const parts = [item.name, item.session_label]
  if (item.trade_date) parts.push(`交易日 ${formatMonthDay(item.trade_date)}`)
  if (item.status !== 'fresh') parts.push(snapshotText(item))
  if (item.filterable) parts.push(`点击筛选 ${item.linked_count} 只关联持仓`)
  else parts.push('点击查看全部市场与持仓关联')
  if (item.warning) parts.push(item.warning)
  return parts.join(' · ')
}

function onItemClick(item: DisplayStripItem): void {
  if (item.filterable) {
    emit('select-symbol', item.symbol)
  } else {
    emit('open-drawer')
  }
}
</script>

<template>
  <section
    v-if="stripItems.length"
    class="market-quote-compact-strip"
    aria-label="市场行情与持仓关联"
  >
    <div class="market-quote-compact-scroll">
      <div class="market-quote-compact-list">
        <button
          v-for="item in stripItems"
          :key="item.symbol"
          type="button"
          class="market-quote-item ui-press"
          :class="{
            'is-active': activeSymbol === item.symbol,
            'is-filterable': item.filterable,
          }"
          :aria-pressed="item.filterable ? activeSymbol === item.symbol : undefined"
          :title="itemTitle(item)"
          @click="onItemClick(item)"
        >
          <span
            class="market-quote-item__dot"
            :class="sessionClass(item)"
            aria-hidden="true"
          />
          <span class="market-quote-item__content">
            <span class="market-quote-item__values">
              <span class="market-quote-item__name">{{ item.short_name || item.name }}</span>
              <span
                v-if="item.last_price != null"
                class="market-quote-item__price font-numeric"
                :class="{ 'desktop-only': item.instrument_type !== 'fx' && item.status === 'fresh' }"
              >{{ priceText(item) }}</span>
              <span
                class="market-quote-item__pct font-numeric"
                :class="valueStateClass(item.status === 'fresh' ? signedState(item.change_pct) : 'muted')"
              >{{ formatPercent(item.change_pct) }}</span>
            </span>
            <span
              v-if="item.status !== 'fresh'"
              class="market-quote-item__warn"
            >{{ snapshotText(item) }}</span>
          </span>
        </button>
      </div>
    </div>

    <button
      type="button"
      class="market-quote-all-btn ui-press"
      aria-label="查看全部行情与持仓关联"
      @click="emit('open-drawer')"
    >
      <span>全部关联</span>
      <ChevronRight
        class="h-3.5 w-3.5 shrink-0"
        :stroke-width="1.75"
      />
    </button>
  </section>
</template>

<style scoped>
.market-quote-compact-strip {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  max-width: 100%;
  box-sizing: border-box;
  overflow: hidden;
  border-bottom: 1px solid var(--border-subtle);
  background: transparent;
  padding: 0;
}

.market-quote-compact-scroll {
  flex: 1 1 auto;
  min-width: 0;
  max-width: 100%;
  overflow-x: auto;
  scrollbar-width: none;
  -webkit-overflow-scrolling: touch;
}

.market-quote-compact-scroll::-webkit-scrollbar {
  display: none;
}

.market-quote-compact-list {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: max-content;
}

.market-quote-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 44px;
  padding: 0 8px;
  border: 0;
  border-radius: var(--radius-control);
  background: transparent;
  font-size: 13px;
  white-space: nowrap;
  cursor: pointer;
  touch-action: manipulation;
  color: inherit;
}

.market-quote-item:hover {
  background: var(--bg-surface-hover);
}

.market-quote-item.is-active {
  background: var(--bg-surface);
  box-shadow: inset 0 0 0 1px var(--border-default);
}

.market-quote-item__dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  flex-shrink: 0;
}

.market-quote-item__dot.is-live {
  color: var(--status-live);
}

.market-quote-item__dot.is-warning {
  color: var(--status-warning);
}

.market-quote-item__dot.is-muted {
  color: var(--text-tertiary);
}

.market-quote-item__content {
  display: grid;
  justify-items: start;
  line-height: 18px;
}

.market-quote-item__values {
  display: flex;
  align-items: center;
  gap: 5px;
}

.market-quote-item__name {
  color: var(--text-secondary);
  font-weight: 500;
}

.market-quote-item.is-active .market-quote-item__name {
  color: var(--text-primary);
}

.market-quote-item__price {
  color: var(--text-primary);
  font-size: 13px;
}

.market-quote-item__pct {
  font-size: 13px;
  font-weight: 500;
}

.market-quote-item__warn {
  font-size: 12px;
  font-weight: 500;
  color: var(--status-warning);
}

.market-quote-all-btn {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  flex-shrink: 0;
  min-height: 44px;
  min-width: 44px;
  padding: 0 8px;
  border: 0;
  border-radius: var(--radius-control);
  background: transparent;
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  touch-action: manipulation;
}

.market-quote-all-btn:hover {
  background: var(--bg-surface-hover);
  color: var(--text-primary);
}

@media (max-width: 768px) {
  .market-quote-compact-strip {
    padding: 0;
    gap: 4px;
  }

  .market-quote-compact-list {
    gap: 2px;
  }

  .market-quote-item {
    font-size: 12px;
    padding: 0 7px;
    gap: 4px;
  }

  .desktop-only {
    display: none;
  }

  .market-quote-item__price,
  .market-quote-item__pct {
    font-size: 12px;
  }
}
</style>
