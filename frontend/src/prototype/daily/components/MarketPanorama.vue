<script setup lang="ts">
import { computed, ref } from 'vue'
import { Calendar, TrendingDown, TrendingUp } from '@lucide/vue'
import type { DailyReportHolding, DailyReportQuote } from '../types'
import {
  formatQuoteClock,
  formatQuoteDelta,
  formatQuoteValue,
  shortFundName,
  type MarketGroup,
} from '../reportModel'

interface Props {
  groups: MarketGroup[]
  reportDate: string
  holdingsMap: Map<string, DailyReportHolding>
}

const props = defineProps<Props>()

const emit = defineEmits<{
  selectFund: [code: string]
}>()

const expandedQuoteSymbols = ref<Set<string>>(new Set())

const totalQuotes = computed(() =>
  props.groups.reduce((sum, group) => sum + group.quotes.length, 0),
)

const distinctDates = computed(() => {
  const dates = new Set<string>()
  for (const group of props.groups) {
    for (const quote of group.quotes) {
      dates.add(quote.tradeDate)
    }
  }
  return [...dates].sort((a, b) => b.localeCompare(a))
})

function isPriorDate(quote: DailyReportQuote): boolean {
  return quote.tradeDate !== props.reportDate
}

function toggleCodes(symbol: string): void {
  const next = new Set(expandedQuoteSymbols.value)
  if (next.has(symbol)) {
    next.delete(symbol)
  } else {
    next.add(symbol)
  }
  expandedQuoteSymbols.value = next
}

function quoteDeltaClass(quote: DailyReportQuote): string {
  if (quote.changeUnit === 'bp') {
    // 债券收益率下行通常对应债券价格上涨，避免直接用股票红绿误导
    return 'is-yield'
  }
  if (quote.market === 'FX') {
    return 'is-fx'
  }
  if (quote.change > 0) return 'value-rise'
  if (quote.change < 0) return 'value-fall'
  return 'value-muted'
}

function yieldHint(quote: DailyReportQuote): string {
  if (quote.changeUnit !== 'bp') return ''
  if (quote.change < 0) return '收益率下行'
  if (quote.change > 0) return '收益率上行'
  return '持平'
}

function fundShortLabel(code: string): string {
  const holding = props.holdingsMap.get(code)
  return holding ? shortFundName(holding.name) : code
}

function visibleCodes(quote: DailyReportQuote): string[] {
  if (expandedQuoteSymbols.value.has(quote.symbol)) return quote.codes
  return quote.codes.slice(0, 2)
}
</script>

<template>
  <section
    class="panel-surface"
    aria-labelledby="market-panorama-title"
  >
    <header class="panel-head">
      <div class="panel-head__left">
        <h2
          id="market-panorama-title"
          class="panel-title"
        >
          市场全景
        </h2>
        <span class="panel-subtitle font-numeric">
          {{ totalQuotes }} 项关联行情 · 交易日 {{ distinctDates.map((d) => d.slice(5)).join(' / ') }}
        </span>
      </div>
      <span class="panel-legend">
        债券用 bp · 美股与境内分日标明
      </span>
    </header>

    <div class="market-groups">
      <div
        v-for="group in groups"
        :key="group.id"
        class="market-group"
      >
        <div class="market-group__head">
          <h3 class="market-group__title">
            {{ group.title }}
          </h3>
          <span
            class="market-group__date font-numeric"
            :class="{ 'is-prior': group.hasPriorDate }"
          >
            <Calendar
              class="h-3 w-3 shrink-0"
              :stroke-width="1.8"
              aria-hidden="true"
            />
            {{ group.dateSummary }}{{ group.id === 'us' ? ' 美东收盘' : '' }}
          </span>
        </div>

        <ul class="quote-list">
          <li
            v-for="quote in group.quotes"
            :key="quote.symbol"
            class="quote-row"
          >
            <div class="quote-row__main">
              <div class="quote-row__name-line">
                <span class="quote-row__name">{{ quote.name }}</span>
                <span
                  v-if="isPriorDate(quote)"
                  class="inline-badge is-warning font-numeric"
                >
                  {{ quote.tradeDate.slice(5) }} 收盘
                </span>
                <span
                  v-if="quote.changeUnit === 'bp'"
                  class="inline-badge is-info"
                >
                  {{ yieldHint(quote) }}
                </span>
              </div>

              <div class="quote-row__meta font-numeric">
                <span>{{ quote.tradeDate.slice(5) }} · {{ formatQuoteClock(quote) }}</span>
                <span
                  class="quote-row__codes"
                  aria-label="关联持仓"
                >
                  <button
                    v-for="code in visibleCodes(quote)"
                    :key="`${quote.symbol}-${code}`"
                    type="button"
                    class="code-chip"
                    :title="`查看 ${code} ${holdingsMap.get(code)?.name ?? ''}`"
                    @click="emit('selectFund', code)"
                  >
                    {{ fundShortLabel(code) }}
                  </button>
                  <button
                    v-if="quote.codes.length > 2"
                    type="button"
                    class="code-chip code-chip--more"
                    :aria-expanded="expandedQuoteSymbols.has(quote.symbol)"
                    @click="toggleCodes(quote.symbol)"
                  >
                    {{ expandedQuoteSymbols.has(quote.symbol) ? '收起' : `+${quote.codes.length - 2} 只` }}
                  </button>
                </span>
              </div>
            </div>

            <div class="quote-row__nums font-numeric">
              <span class="quote-row__value">{{ formatQuoteValue(quote) }}</span>
              <span
                class="quote-row__delta"
                :class="quoteDeltaClass(quote)"
              >
                <TrendingUp
                  v-if="quote.changeUnit === '%' && quote.market !== 'FX' && quote.change > 0"
                  class="h-3.5 w-3.5 shrink-0"
                  :stroke-width="2"
                  aria-hidden="true"
                />
                <TrendingDown
                  v-else-if="quote.changeUnit === '%' && quote.market !== 'FX' && quote.change < 0"
                  class="h-3.5 w-3.5 shrink-0"
                  :stroke-width="2"
                  aria-hidden="true"
                />
                <span>{{ formatQuoteDelta(quote) }}</span>
              </span>
            </div>
          </li>
        </ul>
      </div>
    </div>
  </section>
</template>

<style scoped>
.panel-surface {
  display: flex;
  flex-direction: column;
  gap: 14px;
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-panel);
  padding: 18px 20px;
  min-width: 0;
}

.panel-head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px 12px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--border-subtle);
}

.panel-head__left {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px 10px;
}

.panel-title {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
  line-height: 22px;
}

.panel-subtitle,
.panel-legend {
  font-size: 12px;
  color: var(--text-tertiary);
}

.market-groups {
  display: grid;
  gap: 10px;
}

.market-group {
  display: grid;
  gap: 3px;
}

.market-group + .market-group {
  padding-top: 10px;
  border-top: 1px solid var(--border-subtle);
}

.market-group__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 2px;
}

.market-group__title {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-secondary);
  letter-spacing: 0.02em;
}

.market-group__date {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--text-tertiary);
}

.market-group__date.is-prior {
  color: var(--status-warning);
  font-weight: 500;
}

.quote-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
}

.quote-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 6px 4px;
  border-radius: var(--radius-control);
  transition: background-color var(--dur-micro) var(--ease-out);
}

.quote-row + .quote-row {
  border-top: 1px solid color-mix(in srgb, var(--border-subtle) 65%, transparent);
}

.quote-row:hover {
  background: var(--bg-soft);
}

.quote-row__main {
  display: grid;
  gap: 4px;
  min-width: 0;
  flex: 1;
}

.quote-row__name-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.quote-row__name {
  font-size: 14px;
  font-weight: 500;
  color: var(--text-primary);
  line-height: 20px;
}

.quote-row__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 8px;
  font-size: 12px;
  color: var(--text-tertiary);
}

.quote-row__codes {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
}

.code-chip {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border: 0;
  border-radius: var(--radius-control);
  background: var(--status-muted-bg);
  color: var(--text-secondary);
  font-size: 12px;
  line-height: 18px;
  cursor: pointer;
  touch-action: manipulation;
  transition: background-color var(--dur-micro) var(--ease-out), color var(--dur-micro) var(--ease-out);
}

.code-chip:hover {
  background: var(--bg-surface-hover);
  color: var(--text-primary);
}

.code-chip--more {
  color: var(--brand-accent);
  background: transparent;
  padding: 1px 4px;
}

.quote-row__nums {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
  flex-shrink: 0;
  text-align: right;
}

.quote-row__value {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
  line-height: 20px;
}

.quote-row__delta {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: 13px;
  font-weight: 560;
  line-height: 18px;
  white-space: nowrap;
}

.quote-row__delta.is-yield {
  color: var(--status-info);
}

.quote-row__delta.is-fx {
  color: var(--text-secondary);
}

@media (max-width: 640px) {
  .panel-surface {
    padding: 16px;
  }

  .quote-row__name,
  .quote-row__value {
    font-size: 15px;
  }

  .code-chip {
    min-height: 28px;
    padding: 2px 8px;
  }
}
</style>
