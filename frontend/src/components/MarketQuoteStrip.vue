<script setup lang="ts">
import { computed } from 'vue'
import { ChevronRight } from '@lucide/vue'

import type {
  MarketLinkageStripItem,
  MarketQuoteItem,
  MarketQuotesResponse,
  PortfolioMarketLinkage,
  ValueState,
} from '@/api/types'
import { formatMonthDay, formatPercent, signedState, valueStateClass } from '@/shared/formatters'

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

interface DisplayStripItem {
  symbol: string
  name: string
  shortName: string
  decimals: number
  lastPrice: number | null
  changePct: number | null
  tradeDate: string | null
  status: MarketQuoteItem['status']
  sessionStatus: MarketQuoteItem['session_status']
  sessionLabel: string
  warning: string | null
  linkedCount: number
  filterable: boolean
  isFx: boolean
}

const stripItems = computed<DisplayStripItem[]>(() => {
  const fromLinkage = props.linkage?.strip_items
  if (fromLinkage?.length) {
    return fromLinkage.map((item: MarketLinkageStripItem) => ({
      symbol: item.symbol,
      name: item.name,
      shortName: item.short_name || item.name,
      decimals: item.decimals || 2,
      lastPrice: item.last_price,
      changePct: item.change_pct,
      tradeDate: item.trade_date,
      status: item.status,
      sessionStatus: item.session_status,
      sessionLabel: item.session_label,
      warning: item.warning,
      linkedCount: item.linked_count,
      filterable: item.filterable,
      isFx: item.instrument_type === 'fx',
    }))
  }
  const fallback = (props.quotes?.items ?? []).filter((item) => item.in_intraday_strip !== false).slice(0, 5)
  return fallback.map((item) => ({
    symbol: item.symbol,
    name: item.name,
    shortName: item.short_name || item.name,
    decimals: item.decimals || 2,
    lastPrice: item.last_price,
    changePct: item.change_pct,
    tradeDate: item.trade_date,
    status: item.status,
    sessionStatus: item.session_status,
    sessionLabel: item.session_label,
    warning: item.warning,
    linkedCount: 0,
    filterable: false,
    isFx: item.instrument_type === 'fx',
  }))
})

function priceText(item: DisplayStripItem): string {
  if (item.lastPrice == null) return '—'
  return item.lastPrice.toLocaleString('zh-CN', {
    minimumFractionDigits: item.decimals,
    maximumFractionDigits: item.decimals,
  })
}

function quoteState(item: DisplayStripItem): ValueState {
  if (item.status === 'missing') return 'muted'
  return signedState(item.changePct)
}

function sessionClass(item: DisplayStripItem): string {
  if (item.status === 'failed' || item.status === 'stale' || item.status === 'missing') {
    return 'is-warning'
  }
  if (item.sessionStatus === 'trading') return 'is-live'
  return 'is-muted'
}

function statusTag(item: DisplayStripItem): string | null {
  if (item.status === 'stale') return '延迟'
  if (item.status === 'failed') return '失败'
  if (item.status === 'missing') return '暂无'
  return null
}

function itemTitle(item: DisplayStripItem): string {
  const parts = [item.name, item.sessionLabel]
  if (item.tradeDate) parts.push(`报价日 ${formatMonthDay(item.tradeDate)}`)
  if (item.filterable) parts.push(`点击筛选 ${item.linkedCount} 只关联持仓`)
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
          <span class="market-quote-item__name">{{ item.shortName }}</span>
          <span class="market-quote-item__price font-numeric desktop-only">{{ priceText(item) }}</span>
          <span
            v-if="item.isFx && item.lastPrice != null"
            class="market-quote-item__price font-numeric mobile-only"
          >{{ priceText(item) }}</span>
          <span
            v-if="statusTag(item)"
            class="market-quote-item__warn"
          >{{ statusTag(item) }}</span>
          <span
            v-else
            class="market-quote-item__pct font-numeric"
            :class="valueStateClass(quoteState(item))"
          >{{ formatPercent(item.changePct) }}</span>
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
  border-radius: var(--radius-container);
  background: var(--bg-surface);
  padding: 2px 6px 2px 8px;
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
  background: var(--bg-elevated);
  box-shadow: inset 0 0 0 1px var(--border-subtle);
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

.mobile-only {
  display: none;
}

@media (max-width: 768px) {
  .market-quote-compact-strip {
    padding: 0 4px 0 6px;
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

  .mobile-only {
    display: inline;
  }

  .market-quote-item__price,
  .market-quote-item__pct {
    font-size: 12px;
  }
}
</style>
