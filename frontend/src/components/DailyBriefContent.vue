<script setup lang="ts">
import { computed } from 'vue'

import type {
  DailyBriefFund,
  DailyBriefOfficialNav,
  DailyBriefPostHoc,
  DailyBriefQuote,
  DailyBriefReport,
  RetroactiveVerification,
} from '@/api/types'
import DailyContributionBar, { type DailyContributionItem } from '@/components/DailyContributionBar.vue'
import { sourceDisplayName } from '@/shared/dataStatus'
import {
  formatBeijingDateTime,
  formatBeijingDateTimeWithYear,
  formatNav,
  formatPercent,
  formatQuoteChange,
  signedMoney,
  signedState,
  valueStateClass,
} from '@/shared/formatters'

const props = defineProps<{ report: DailyBriefReport; review: boolean }>()

const fundsByCode = computed(() => new Map(props.report.funds.map(fund => [fund.code, fund])))
const stripSymbolSet = computed(() => new Set(props.report.market_strip_symbols))
const quotes = computed(() => {
  const bySymbol = new Map(props.report.market_quotes.map(quote => [quote.symbol, quote]))
  return props.report.market_strip_symbols.flatMap(symbol => bySymbol.get(symbol) ?? [])
})
const allQuotes = computed(() => props.report.market_quotes.filter(quote => !stripSymbolSet.value.has(quote.symbol)))
const quoteGroups = computed(() => [
  { key: 'core', items: quotes.value, collapsible: false, summary: '' },
  { key: 'extra', items: allQuotes.value, collapsible: true, summary: '其余行情与汇率' },
])

const navUpdatesByCode = computed(() => {
  const map = new Map<string, DailyBriefReport['nav_updates']>()
  for (const item of props.report.nav_updates) {
    const list = map.get(item.code)
    if (list) list.push(item)
    else map.set(item.code, [item])
  }
  return map
})

const retroByCode = computed(() => {
  const map = new Map<string, RetroactiveVerification[]>()
  for (const item of props.report.retroactive_verifications) {
    const list = map.get(item.code)
    if (list) list.push(item)
    else map.set(item.code, [item])
  }
  return map
})

const received = computed(() => props.report.nav_update_summary)
const estimated = computed(() => props.report.estimate_summary)
const pendingCount = computed(() => props.report.funds.filter(fund => fund.nav_period.status === 'pending').length)
const overdueCount = computed(() => props.report.funds.filter(fund => fund.nav_period.status === 'overdue').length)
const unknownCount = computed(() => props.report.funds.filter(fund => fund.nav_period.status === 'period_unknown').length)

const briefContributionItems = computed<DailyContributionItem[]>(() => {
  const today = props.report.today
  const list: DailyContributionItem[] = []
  for (const fund of props.report.funds) {
    if (
      fund.nav_update?.verified_profit != null
      && fund.nav_update.verified_profit !== 0
      && fund.nav_update.nav_date === today
    ) {
      list.push({
        code: fund.code,
        name: fund.name,
        amount: fund.nav_update.verified_profit,
        returnPct: fund.nav_update.return_pct ?? null,
        isEstimated: false,
      })
    } else if (fund.estimate?.amount != null && fund.estimate.amount !== 0) {
      list.push({
        code: fund.code,
        name: fund.name,
        amount: fund.estimate.amount,
        returnPct: fund.estimate.return_pct ?? null,
        isEstimated: true,
      })
    }
  }
  return list
})

function hasDisclosureAttention(fund: DailyBriefFund): boolean {
  return (
    fund.nav_period.status !== 'disclosed_at_report'
    || fund.nav_period.missing_nav_dates.length > 0
    || (navUpdatesByCode.value.get(fund.code)?.length ?? 0) > 0
    || (retroByCode.value.get(fund.code)?.length ?? 0) > 0
  )
}

const attentionDisclosureFunds = computed(() => props.report.funds.filter(hasDisclosureAttention))
const settledDisclosureFunds = computed(() => props.report.funds.filter(fund => !hasDisclosureAttention(fund)))

const qualityLabels: Partial<Record<DailyBriefQuote['quality'], string>> = {
  stale: '旧报价',
  failed: '来源更新失败',
  missing: '暂无报价',
  calendar_unknown: '日历待更新',
  close_time_unverified: '收盘时间待核实',
}

const resultLabels: Record<DailyBriefPostHoc['status'], string> = {
  awaiting_nav: '仍待官方净值',
  verified_single_day: '单日已核对',
  observed_single_day: '按库内相邻观测记录推断，无已核对收益金额',
  period_unknown: '净值区间待定，仅列结果',
  rule_calendar_mismatch: '官方相邻净值日与日历推算不符，仅列结果',
  multi_day: '覆盖多个交易日，仅列结果',
  awaiting_verification: '已收到官方净值，待按原持仓基准核对',
  basis_invalidated: '原持仓基准已变更，仅列官方净值',
  result_only: '缺少可配对的前一净值，仅列结果',
}

function isParityQuote(quote: DailyBriefQuote): boolean {
  return quote.quote_cadence === 'daily_fixing'
}

function formatOfficialNavPrefix(nav: DailyBriefOfficialNav): string {
  return `${nav.nav_date} 净值 ${formatNav(Number(nav.nav))}`
}

function formatOfficialRate(nav: DailyBriefOfficialNav): string | null {
  if (nav.return_pct == null) return null
  return formatPercent(Number(nav.return_pct), { preserveSmallChanges: true })
}

function moneyTone(value: number | string | null | undefined): string {
  if (value == null) return ''
  const parsed = Number(value)
  if (!Number.isFinite(parsed)) return ''
  return valueStateClass(signedState(parsed))
}

function quoteValue(quote: DailyBriefQuote): string {
  if (quote.last_price == null) return '—'
  const price = quote.last_price.toFixed(quote.decimals ?? 2)
  if (isParityQuote(quote)) return price
  const change = formatQuoteChange(quote)
  if (quote.instrument_type === 'bond_yield') return `${price}% · ${change}`
  if (quote.instrument_type === 'fx') return quote.change_pct == null ? price : `${price} · ${change}`
  return quote.change_pct == null ? price : change
}

function quoteTone(quote: DailyBriefQuote): string {
  if (quote.quality !== 'fresh' || quote.instrument_type === 'bond_yield' || isParityQuote(quote)) return ''
  return valueStateClass(signedState(quote.change_pct))
}

function quoteMeta(quote: DailyBriefQuote): string {
  const status = qualityLabels[quote.quality] ?? quote.session_label
  if (!quote.trade_date) return status
  const dateKind = isParityQuote(quote) ? '中间价' : '交易日'
  const clock = formatBeijingDateTime(quote.quoted_at, '时间待补')
  return `${quote.trade_date} ${dateKind} · 北京时间 ${clock} · ${sourceDisplayName(quote.source, true)} · ${status}`
}

function periodBadge(fund: DailyBriefFund): string {
  if (fund.nav_period.status === 'disclosed_at_report') return '已出新净值'
  if (fund.nav_period.status === 'overdue') return '净值逾期'
  if (fund.nav_period.status === 'pending') return '待更新'
  return '待下一次净值'
}

function estimateFallbackText(fund: DailyBriefFund): string | null {
  if (fund.estimate) return null
  if (fund.estimate_unavailable_reason) return fund.estimate_unavailable_reason
  if (fund.nav_period.status === 'disclosed_at_report' || fund.nav_update) return null
  return '暂无可用的当日盘中预估'
}
</script>

<template>
  <div class="brief-content">
    <p class="brief-meta font-numeric">
      {{ formatBeijingDateTimeWithYear(report.as_of) }} 北京时间 ·
      {{ report.scope === 'all' ? '全部持仓' : '所选基金' }} {{ report.funds.length }} 只
    </p>

    <section v-if="review">
      <h3>事后对照</h3>
      <p
        v-if="!report.post_hoc_check?.length"
        class="brief-meta"
      >
        目标净值在生成报告时已披露，可在原报告查看。
      </p>
      <ul
        v-else
        class="brief-rows"
      >
        <li
          v-for="check in report.post_hoc_check"
          :key="check.code"
          class="brief-row"
        >
          <h4>{{ fundsByCode.get(check.code)?.name }} <span class="brief-meta font-numeric">{{ check.code }}</span></h4>
          <p
            v-if="fundsByCode.get(check.code)?.nav_period.target_nav_date"
            class="brief-meta font-numeric"
          >
            报告目标净值日 {{ fundsByCode.get(check.code)?.nav_period.target_nav_date }}
            · 覆盖 {{ fundsByCode.get(check.code)?.nav_period.covered_trading_dates.length }} 个交易日
          </p>
          <p>{{ resultLabels[check.status] }}</p>
          <template v-if="check.result">
            <p class="font-numeric">
              {{ formatOfficialNavPrefix(check.result) }}
              <template v-if="formatOfficialRate(check.result)">
                · 官方涨跌
                <span :class="moneyTone(check.result.return_pct)">{{ formatOfficialRate(check.result) }}</span>
              </template>
            </p>
            <p
              v-if="check.result.previous_nav_date"
              class="brief-meta font-numeric"
            >
              前一净值 {{ check.result.previous_nav_date }} · 相隔 {{ check.result.span_days }} 个自然日
            </p>
            <p
              v-if="check.result.daily_profit != null"
              class="font-numeric"
            >
              已核对持仓收益
              <span :class="moneyTone(check.result.daily_profit)">{{ signedMoney(Number(check.result.daily_profit)) }} 元</span>
            </p>
          </template>
        </li>
      </ul>
    </section>

    <template v-else>
      <section class="brief-overview">
        <h3>今日速览</h3>
        <ul class="brief-overview-list">
          <li
            v-if="quotes.length"
            class="font-numeric"
          >
            核心行情：
            <template
              v-for="(quote, index) in quotes"
              :key="quote.symbol"
            >
              <span v-if="index > 0"> · </span>
              <span>{{ quote.short_name || quote.name }} </span>
              <span :class="quoteTone(quote)">{{ quoteValue(quote) }}</span>
              <span
                v-if="qualityLabels[quote.quality]"
                class="brief-meta"
              >（{{ qualityLabels[quote.quality] }}）</span>
            </template>
          </li>
          <li class="font-numeric">
            收益进度：
            <template v-if="received.verified_profit != null">
              已核对
              <span :class="moneyTone(received.verified_profit)">{{ signedMoney(Number(received.verified_profit)) }} 元</span>
              （{{ received.verified_count }} 只）
            </template>
            <template v-else>
              今日已核对 0 只
            </template>
            <template v-if="estimated.profit != null">
              · 未披露预估
              <span :class="moneyTone(estimated.profit)">{{ signedMoney(Number(estimated.profit)) }} 元</span>
              （{{ estimated.count }} 只）
            </template>
          </li>
          <li class="brief-meta font-numeric">
            披露进度：今日收到 {{ received.received_count }} 只 · 待披露 {{ pendingCount }} 只
            <template v-if="overdueCount">
              · 逾期 {{ overdueCount }} 只
            </template>
            <template v-if="unknownCount">
              · 区间待定 {{ unknownCount }} 只
            </template>
          </li>
        </ul>
      </section>

      <section
        v-if="briefContributionItems.length"
        class="brief-contrib-section"
      >
        <h3>今日主要拉动与拖累</h3>
        <DailyContributionBar
          :items="briefContributionItems"
          mode="panel"
        />
      </section>

      <section>
        <h3>核心市场表现</h3>
        <p class="brief-meta">
          按当日最新市场行情整理（暂未接入外部新闻解读）
        </p>
        <template
          v-for="group in quoteGroups"
          :key="group.key"
        >
          <template v-if="!group.collapsible">
            <ul
              v-if="group.items.length"
              class="brief-rows"
            >
              <li
                v-for="quote in group.items"
                :key="quote.symbol"
                class="brief-row"
              >
                <div class="brief-row-heading">
                  <h4>{{ quote.short_name || quote.name }}</h4>
                  <span
                    class="font-numeric"
                    :class="quoteTone(quote)"
                  >{{ quoteValue(quote) }}</span>
                </div>
                <p class="brief-meta font-numeric">
                  {{ quoteMeta(quote) }}
                </p>
              </li>
            </ul>
            <p
              v-else
              class="brief-meta"
            >
              核心行情暂无报价
            </p>
          </template>
          <details v-else-if="group.items.length">
            <summary>{{ group.summary }}（{{ group.items.length }}）</summary>
            <ul class="brief-rows">
              <li
                v-for="quote in group.items"
                :key="quote.symbol"
                class="brief-row"
              >
                <div class="brief-row-heading">
                  <h4>{{ quote.short_name || quote.name }}</h4>
                  <span
                    class="font-numeric"
                    :class="quoteTone(quote)"
                  >{{ quoteValue(quote) }}</span>
                </div>
                <p class="brief-meta font-numeric">
                  {{ quoteMeta(quote) }}
                </p>
              </li>
            </ul>
          </details>
        </template>
      </section>

      <section>
        <h3>持仓与行情关联</h3>
        <p
          v-if="estimated.profit != null"
          class="font-numeric"
        >
          当日预估小计
          <span :class="moneyTone(estimated.profit)">{{ signedMoney(Number(estimated.profit)) }} 元</span>
          · {{ estimated.count }} 只
          <span v-if="estimated.weight_pct != null"> · 持仓金额覆盖 {{ estimated.weight_pct.toFixed(1) }}%</span>
        </p>
        <ul class="brief-rows">
          <li
            v-for="fund in report.funds"
            :key="fund.code"
            class="brief-row"
          >
            <div class="brief-row-heading">
              <h4>{{ fund.name }} <span class="brief-meta font-numeric">{{ fund.code }}</span></h4>
              <span class="brief-meta">{{ periodBadge(fund) }}</span>
            </div>
            <p
              v-if="fund.official_nav"
              class="font-numeric"
            >
              {{ formatOfficialNavPrefix(fund.official_nav) }}
              <template v-if="formatOfficialRate(fund.official_nav)">
                · 官方涨跌
                <span :class="moneyTone(fund.official_nav.return_pct)">{{ formatOfficialRate(fund.official_nav) }}</span>
              </template>
            </p>
            <p
              v-if="fund.estimate"
              class="font-numeric"
            >
              预估
              <span :class="moneyTone(fund.estimate.return_pct)">
                {{ formatPercent(fund.estimate.return_pct, { preserveSmallChanges: true }) }}
              </span>
              ·
              <span :class="moneyTone(fund.estimate.amount)">{{ signedMoney(fund.estimate.amount) }} 元</span>
              · 北京时间 {{ formatBeijingDateTime(fund.estimate.observed_at) }}
            </p>
            <p
              v-else-if="estimateFallbackText(fund)"
              class="brief-meta"
            >
              {{ estimateFallbackText(fund) }}
            </p>
            <ul
              v-if="fund.market_linkage?.components.length || fund.market_linkage?.fx_references.length"
              class="brief-linked"
            >
              <li
                v-for="component in fund.market_linkage.components"
                :key="component.symbol"
              >
                {{ component.name }} · {{ component.note || component.date_alignment.label }}
                <span v-if="component.note"> · {{ component.date_alignment.label }}</span>
              </li>
              <li
                v-for="fx in fund.market_linkage.fx_references"
                :key="fx.pair"
              >
                {{ fx.pair }} · {{ fx.note }}
              </li>
            </ul>
            <p
              v-if="fund.market_linkage?.unknown_reason"
              class="brief-meta"
            >
              {{ fund.market_linkage.unknown_reason }}
            </p>
          </li>
        </ul>
      </section>

      <details class="brief-evidence">
        <summary>
          查看净值披露进度（今日收到 {{ received.received_count }} 只 · 待更新 {{ pendingCount }} 只）
        </summary>
        <div class="brief-evidence__body">
          <p
            v-if="received.verified_profit != null"
            class="font-numeric"
          >
            今日已核对小计
            <span :class="moneyTone(received.verified_profit)">{{ signedMoney(Number(received.verified_profit)) }} 元</span>
            · {{ received.verified_count }} 只
            <span v-if="received.verified_weight_pct != null"> · 持仓金额覆盖 {{ received.verified_weight_pct.toFixed(1) }}%</span>
          </p>
          <ul
            v-if="attentionDisclosureFunds.length"
            class="brief-rows"
          >
            <li
              v-for="fund in attentionDisclosureFunds"
              :key="fund.code"
              class="brief-row"
            >
              <h4>{{ fund.name }} <span class="brief-meta font-numeric">{{ fund.code }}</span></h4>
              <p v-if="fund.nav_period.status === 'period_unknown'">
                下一笔官方净值，区间待定
              </p>
              <template v-else-if="fund.nav_period.status === 'disclosed_at_report'">
                <p
                  v-if="fund.target_official_nav"
                  class="font-numeric"
                >
                  {{ formatOfficialNavPrefix(fund.target_official_nav) }}
                  <template v-if="formatOfficialRate(fund.target_official_nav)">
                    · 官方涨跌
                    <span :class="moneyTone(fund.target_official_nav.return_pct)">
                      {{ formatOfficialRate(fund.target_official_nav) }}
                    </span>
                  </template>
                  · 生成时已披露
                </p>
                <p v-else>
                  {{ fund.nav_period.target_nav_date }} 目标净值日 · 库内已更新至 {{ fund.nav_period.snapshot_latest_nav_date }}
                </p>
              </template>
              <template v-else>
                <p class="font-numeric">
                  <template v-if="fund.nav_period.status === 'overdue'">
                    {{ fund.nav_period.target_nav_date }} 净值逾期 · 原预计 {{ fund.nav_period.expected_disclosure_date }} 晚间披露
                  </template>
                  <template v-else>
                    {{ fund.nav_period.target_nav_date }} 净值待披露 · {{ fund.nav_period.expected_disclosure_date }} 晚间预计披露
                  </template>
                </p>
                <p class="brief-meta font-numeric">
                  以上一净值日 {{ fund.nav_period.expected_previous_nav_date }} 为起点
                  · 覆盖 {{ fund.nav_period.covered_trading_dates.length }} 个交易日
                </p>
              </template>
              <p
                v-if="fund.nav_period.missing_nav_truncated"
                class="brief-meta font-numeric"
              >
                另有 {{ fund.nav_period.missing_nav_truncated }} 个更早交易日未入库（共 {{ fund.nav_period.missing_nav_total }} 个，以下为最近 {{ fund.nav_period.missing_nav_dates.length }} 个）
              </p>
              <p
                v-for="missing in fund.nav_period.missing_nav_dates"
                :key="missing.nav_date"
                class="brief-meta font-numeric"
              >
                {{ missing.nav_date }} 净值未入库 · {{ missing.status === 'overdue' ? '逾期' : '待披露' }}
              </p>
              <p
                v-for="update in navUpdatesByCode.get(fund.code) ?? []"
                :key="update.nav_date"
                class="brief-meta font-numeric"
              >
                今日收到 {{ update.nav_date }} 净值 · 北京时间 {{ formatBeijingDateTime(update.first_seen_at) }}
                ·
                <span
                  v-if="update.profit != null"
                  :class="moneyTone(update.profit)"
                >已核对 {{ signedMoney(Number(update.profit)) }} 元</span>
                <span v-else>收益待核对</span>
              </p>
              <p
                v-for="item in retroByCode.get(fund.code) ?? []"
                :key="item.nav_date"
                class="brief-meta font-numeric"
              >
                今日补核对 {{ item.nav_date }} 净值 ·
                <span :class="moneyTone(item.profit)">{{ signedMoney(item.profit) }} 元</span>
              </p>
            </li>
          </ul>
          <details
            v-if="settledDisclosureFunds.length"
            :open="attentionDisclosureFunds.length === 0"
          >
            <summary>已更新且无缺口（{{ settledDisclosureFunds.length }} 只）</summary>
            <ul class="brief-rows">
              <li
                v-for="fund in settledDisclosureFunds"
                :key="fund.code"
                class="brief-row"
              >
                <h4>{{ fund.name }} <span class="brief-meta font-numeric">{{ fund.code }}</span></h4>
                <p
                  v-if="fund.target_official_nav"
                  class="font-numeric"
                >
                  {{ formatOfficialNavPrefix(fund.target_official_nav) }}
                  <template v-if="formatOfficialRate(fund.target_official_nav)">
                    · 官方涨跌
                    <span :class="moneyTone(fund.target_official_nav.return_pct)">
                      {{ formatOfficialRate(fund.target_official_nav) }}
                    </span>
                  </template>
                  · 已更新
                </p>
                <p v-else>
                  {{ fund.nav_period.target_nav_date }} 目标净值日 · 库内已更新至 {{ fund.nav_period.snapshot_latest_nav_date }}
                </p>
              </li>
            </ul>
          </details>
        </div>
      </details>
    </template>
  </div>
</template>

<style scoped>
.brief-content {
  display: grid;
  gap: 18px;
  color: var(--text-primary);
  font-size: 13px;
  line-height: 1.55;
}

.brief-content section {
  display: grid;
  gap: 4px;
  min-width: 0;
  border-top: 1px solid var(--border-subtle);
  padding: 14px 0 0;
}

.brief-overview-list {
  display: grid;
  gap: 6px;
  list-style: none;
  padding: 0;
  margin: 4px 0 0;
}

.brief-content h3 {
  font-size: 15px;
  font-weight: 600;
}

.brief-content h4 {
  min-width: 0;
  font-size: 14px;
  font-weight: 550;
  overflow-wrap: anywhere;
}

.brief-meta,
.brief-linked {
  color: var(--text-secondary);
  font-size: 12px;
}

.brief-rows,
.brief-linked {
  list-style: none;
  padding: 0;
  margin: 0;
}

.brief-row {
  display: grid;
  gap: 3px;
  padding: 9px 0;
}

.brief-row + .brief-row {
  border-top: 1px solid var(--border-subtle);
}

.brief-row-heading {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.brief-row-heading span {
  white-space: nowrap;
}

.brief-content summary {
  align-content: center;
  min-height: 44px;
  color: var(--text-secondary);
  cursor: pointer;
}

.brief-evidence {
  border-top: 1px solid var(--border-subtle);
  padding-top: 4px;
}

.brief-evidence > summary {
  display: flex;
  align-items: center;
  gap: 6px;
  list-style: none;
  font-weight: 500;
  color: var(--text-primary);
}

.brief-evidence > summary::-webkit-details-marker {
  display: none;
}

.brief-evidence > summary::before {
  content: '▸';
  display: inline-block;
  color: var(--text-tertiary);
  transition: transform var(--dur-ui) var(--ease-out);
}

.brief-evidence[open] > summary::before {
  transform: rotate(90deg);
}

.brief-evidence__body {
  display: grid;
  gap: 6px;
  padding-top: 4px;
}
</style>
