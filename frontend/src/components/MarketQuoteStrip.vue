<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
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
  sessionDate?: string | null
}

const props = defineProps<Props>()
const emit = defineEmits<{
  'select-symbol': [symbol: string]
  'open-trend': [symbol: string]
  'open-drawer': []
}>()

const scrollRef = ref<HTMLElement | null>(null)
const hasOverflowStart = ref(false)
const hasOverflowEnd = ref(false)
let resizeObserver: ResizeObserver | null = null

function updateScrollHints(): void {
  const el = scrollRef.value
  if (!el) return
  const maxScroll = el.scrollWidth - el.clientWidth
  hasOverflowStart.value = el.scrollLeft > 4
  hasOverflowEnd.value = maxScroll - el.scrollLeft > 4
}

onMounted(() => {
  updateScrollHints()
  if (scrollRef.value && typeof ResizeObserver !== 'undefined') {
    resizeObserver = new ResizeObserver(updateScrollHints)
    resizeObserver.observe(scrollRef.value)
  }
})

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  resizeObserver = null
})

const stripItems = computed(() => {
  const linked = props.linkage?.strip_items
  if (linked?.length) return linked
  return (props.quotes?.items ?? [])
    .filter(item => item.in_intraday_strip !== false)
    .slice(0, 5)
    .map(item => ({ ...item, linked_count: 0, filterable: false }))
})

watch(stripItems, () => {
  requestAnimationFrame(updateScrollHints)
})

type DisplayStripItem = (typeof stripItems.value)[number]

/** 快照本身新鲜时（仅上次刷新偶发失败），顶条仍按正常收盘/最新价展示，失败细节收进抽屉。 */
function isSnapshotHealthy(item: DisplayStripItem): boolean {
  return item.snapshot_status === 'fresh' || item.status === 'fresh'
}

function priceText(item: DisplayStripItem): string {
  if (item.last_price == null) return '—'
  return item.last_price.toLocaleString('zh-CN', {
    minimumFractionDigits: item.decimals ?? 2,
    maximumFractionDigits: item.decimals ?? 2,
  })
}

function sessionClass(item: DisplayStripItem): string {
  if (!isSnapshotHealthy(item)) return 'is-warning'
  if (item.session_status === 'trading') return 'is-live'
  return 'is-muted'
}

function dateTag(item: DisplayStripItem): string {
  if (!isSnapshotHealthy(item)) {
    return item.snapshot_status === 'missing' ? '无报价' : '延迟'
  }
  if (item.symbol === 'AU9999' && item.session_label.includes('夜盘')) {
    return '夜盘'
  }
  if (props.sessionDate && item.trade_date && item.trade_date > props.sessionDate) {
    return formatMonthDay(item.trade_date)
  }
  return ''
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
  parts.push('点击查看趋势图与关联持仓')
  if (item.warning) parts.push(item.warning)
  return parts.join(' · ')
}

function onItemClick(item: DisplayStripItem): void {
  emit('open-trend', item.symbol)
}
</script>

<template>
  <section
    v-if="stripItems.length"
    class="market-quote-compact-strip"
    aria-label="市场行情与趋势入口"
  >
    <div
      ref="scrollRef"
      class="market-quote-compact-scroll"
      :class="{
        'has-fade-start': hasOverflowStart,
        'has-fade-end': hasOverflowEnd,
      }"
      @scroll.passive="updateScrollHints"
    >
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
          <span class="market-quote-item__values">
            <span class="market-quote-item__name">{{ item.short_name || item.name }}</span>
            <span
              v-if="dateTag(item)"
              class="market-quote-item__tag font-numeric"
              :class="{ 'is-warning': !isSnapshotHealthy(item) }"
            >{{ dateTag(item) }}</span>
            <span
              v-if="item.last_price != null"
              class="market-quote-item__price font-numeric"
              :class="{ 'desktop-only': item.instrument_type !== 'fx' && isSnapshotHealthy(item) }"
            >{{ priceText(item) }}</span>
            <span
              class="market-quote-item__pct font-numeric"
              :class="valueStateClass(isSnapshotHealthy(item) ? signedState(item.change_pct) : 'muted')"
            >{{ formatPercent(item.change_pct) }}</span>
          </span>
        </button>
      </div>
    </div>

    <button
      type="button"
      class="market-quote-all-btn ui-press"
      aria-label="查看全部市场趋势与持仓关联"
      @click="emit('open-drawer')"
    >
      <span>趋势与关联</span>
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
  overscroll-behavior-x: none;
  scroll-padding-inline: 16px;
  scrollbar-width: none;
  -webkit-overflow-scrolling: touch;
  --quote-fade-start: 0px;
  --quote-fade-end: 0px;
  -webkit-mask-image: linear-gradient(
    to right,
    transparent 0,
    #000 var(--quote-fade-start),
    #000 calc(100% - var(--quote-fade-end)),
    transparent 100%
  );
  mask-image: linear-gradient(
    to right,
    transparent 0,
    #000 var(--quote-fade-start),
    #000 calc(100% - var(--quote-fade-end)),
    transparent 100%
  );
}

.market-quote-compact-scroll.has-fade-start {
  --quote-fade-start: 18px;
}

.market-quote-compact-scroll.has-fade-end {
  --quote-fade-end: 24px;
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

.market-quote-item__tag {
  font-size: 12px;
  color: var(--text-tertiary);
}

.market-quote-item__tag.is-warning {
  color: var(--status-warning);
  font-weight: 500;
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
