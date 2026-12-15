<script setup lang="ts">
import { computed, ref } from 'vue'
import { ChevronDown, Info } from '@lucide/vue'
import { formatMoney, formatPercent, signedMoney } from '@/shared/formatters'
import { shortFundName, type ContributionBatchView } from '../reportModel'

interface Props {
  batches: ContributionBatchView[]
  totalHoldingsCount: number
}

const props = defineProps<Props>()

const emit = defineEmits<{
  selectFund: [code: string]
}>()

const showUncovered = ref(false)

const activeBatch = computed(() => props.batches[0])

const maxAbsAmount = computed(() => {
  if (!activeBatch.value) return 1
  const values = activeBatch.value.sortedItems.map((item) => Math.abs(item.amount))
  return Math.max(1, ...values)
})

function halfWidthPct(amount: number): string {
  const ratio = Math.abs(amount) / maxAbsAmount.value
  return `${Math.max(2, Math.min(100, ratio * 100))}%`
}

</script>

<template>
  <section
    id="contribution-section"
    class="panel-surface"
    aria-labelledby="contribution-title"
  >
    <header class="panel-head">
      <div class="panel-head__left">
        <h2
          id="contribution-title"
          class="panel-title"
        >
          收益贡献
        </h2>
        <span class="panel-subtitle">
          按贡献金额绝对值排序 · 零变动计入覆盖
        </span>
      </div>
    </header>

    <div
      v-if="activeBatch"
      class="contrib-body"
    >
      <!-- 同屏口径与覆盖范围提示条 -->
      <div class="scope-box">
        <div class="scope-box__metrics font-numeric">
          <span class="scope-chip is-primary">
            {{ activeBatch.batch.date }} · {{ activeBatch.kindLabel }}
          </span>
          <span class="scope-chip">
            已覆盖 {{ activeBatch.coveredCount }}/{{ totalHoldingsCount }} 只 · {{ activeBatch.batch.coveragePct.toFixed(2) }}% 账面（¥{{ formatMoney(activeBatch.batch.coveredBookAmount) }}）
          </span>
          <span
            v-if="activeBatch.uncoveredCount"
            class="scope-chip is-warn"
          >
            未纳入 {{ activeBatch.uncoveredCount }} 只 · {{ activeBatch.uncoveredPct.toFixed(2) }}%
          </span>
        </div>
        <p class="scope-box__text">
          <Info
            class="h-3.5 w-3.5 shrink-0 mt-0.5 text-[var(--status-info)]"
            :stroke-width="1.8"
            aria-hidden="true"
          />
          <span>{{ activeBatch.batch.scope }}</span>
        </p>
      </div>

      <!-- 零轴居中横向正负双向柱状图 -->
      <div class="diverging-axis-head font-numeric">
        <span class="axis-label-left">拖累（−）</span>
        <span class="axis-label-zero">0</span>
        <span class="axis-label-right">拉动（+）</span>
      </div>

      <ul
        class="contrib-list"
        :aria-label="`${activeBatch.shortLabel} 基金收益贡献`"
      >
        <li
          v-for="item in activeBatch.sortedItems"
          :key="`${activeBatch.batch.date}-${activeBatch.batch.kind}-${item.code}`"
          class="contrib-row"
        >
          <button
            type="button"
            class="contrib-row__btn"
            @click="emit('selectFund', item.code)"
          >
            <div class="contrib-row__top">
              <div class="contrib-row__name-wrap">
                <span
                  class="contrib-row__name"
                  :title="item.name"
                >{{ item.shortName }}</span>
                <span class="contrib-row__code font-mono">{{ item.code }}</span>
                <span class="inline-badge is-info">
                  {{ item.status === 'verified' ? '已核对' : item.status === 'measured' ? '官方测算' : '预估' }}
                  {{ item.returnDate?.slice(5) ?? '多日' }}
                </span>
                <span
                  v-if="item.basisPending"
                  class="inline-badge is-warning"
                >金额基准待核</span>
              </div>

              <div class="contrib-row__nums font-numeric">
                <span
                  class="contrib-row__amt"
                  :class="
                    item.amount > 0
                      ? (item.status !== 'verified' ? 'value-rise-muted' : 'value-rise')
                      : (item.status !== 'verified' ? 'value-fall-muted' : 'value-fall')
                  "
                >
                  {{ signedMoney(item.amount) }} 元
                </span>
                <span
                  v-if="item.returnPct !== null"
                  class="contrib-row__pct"
                >
                  {{ formatPercent(item.returnPct) }}
                </span>
              </div>
            </div>

            <!-- 正负对称柱轨 -->
            <div
              class="diverging-track"
              aria-hidden="true"
            >
              <div class="diverging-half diverging-half--neg">
                <div
                  v-if="item.amount < 0"
                  class="diverging-bar is-neg"
                  :class="{ 'is-est': item.status !== 'verified' }"
                  :style="{ width: halfWidthPct(item.amount) }"
                />
              </div>
              <div class="diverging-zero-line" />
              <div class="diverging-half diverging-half--pos">
                <div
                  v-if="item.amount > 0"
                  class="diverging-bar is-pos"
                  :class="{ 'is-est': item.status !== 'verified' }"
                  :style="{ width: halfWidthPct(item.amount) }"
                />
              </div>
            </div>
          </button>
        </li>
      </ul>

      <!-- 本批次小计 -->
      <div class="subtotal-bar font-numeric">
        <span class="subtotal-bar__label">
          已覆盖 {{ activeBatch.coveredCount }} 只小计（{{ activeBatch.batch.coveragePct.toFixed(2) }}% 账面）
        </span>
        <strong
          class="subtotal-bar__value"
          :class="activeBatch.batch.subtotal > 0 ? 'value-rise' : activeBatch.batch.subtotal < 0 ? 'value-fall' : 'value-muted'"
        >
          {{ signedMoney(activeBatch.batch.subtotal) }} 元
        </strong>
      </div>

      <!-- 未计入的基金清单（明确不视作零收益） -->
      <div
        v-if="activeBatch.uncoveredCount > 0"
        class="uncovered-section"
      >
        <button
          type="button"
          class="uncovered-toggle"
          :aria-expanded="showUncovered"
          @click="showUncovered = !showUncovered"
        >
          <span class="font-numeric">
            未计入：{{ activeBatch.uncoveredCount }} 只（占 {{ activeBatch.uncoveredPct.toFixed(2) }}% · ¥{{ formatMoney(activeBatch.uncoveredAmount) }}，不视作零收益）
          </span>
          <ChevronDown
            class="h-4 w-4 shrink-0 transition-transform"
            :class="{ 'rotate-180': showUncovered }"
            :stroke-width="1.8"
            aria-hidden="true"
          />
        </button>

        <ul
          v-if="showUncovered"
          class="uncovered-list"
        >
          <li
            v-for="entry in activeBatch.uncoveredHoldings"
            :key="entry.holding.code"
            class="uncovered-item"
          >
            <button
              type="button"
              class="uncovered-item__btn"
              @click="emit('selectFund', entry.holding.code)"
            >
              <span class="uncovered-item__left">
                <span class="uncovered-item__name">{{ shortFundName(entry.holding.name) }}</span>
                <span class="uncovered-item__code font-mono">{{ entry.holding.code }}</span>
              </span>
              <span class="uncovered-item__right font-numeric">
                <span class="inline-badge">{{ entry.reasonTag }}</span>
                <span class="text-[var(--text-secondary)]">¥{{ formatMoney(entry.holding.amount) }}</span>
              </span>
            </button>
          </li>
        </ul>
      </div>
    </div>

    <p
      v-else
      class="empty-note"
    >
      暂无可计入的收益贡献。
    </p>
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

.panel-subtitle {
  font-size: 12px;
  color: var(--text-tertiary);
}

.contrib-body {
  display: grid;
  gap: 12px;
}

.scope-box {
  display: grid;
  gap: 6px;
  padding: 10px 12px;
  border-radius: var(--radius-control);
  background: var(--bg-soft);
}

.scope-box__metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.scope-chip {
  font-size: 12px;
  padding: 1px 7px;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  color: var(--text-secondary);
}

.scope-chip.is-primary {
  background: var(--status-info-bg);
  color: var(--status-info);
  font-weight: 500;
}

.scope-chip.is-warn {
  background: var(--status-warning-bg);
  color: var(--status-warning);
}

.scope-box__text {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--text-secondary);
}

.diverging-axis-head {
  display: grid;
  grid-template-columns: 1fr auto 1fr;
  align-items: center;
  font-size: 12px;
  color: var(--text-tertiary);
  padding: 0 4px;
}

.axis-label-left {
  text-align: left;
}

.axis-label-zero {
  text-align: center;
  padding: 0 8px;
}

.axis-label-right {
  text-align: right;
}

.contrib-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 4px;
}

.contrib-row__btn {
  display: grid;
  gap: 6px;
  width: 100%;
  padding: 8px 6px;
  border: 0;
  border-radius: var(--radius-control);
  background: transparent;
  text-align: left;
  cursor: pointer;
  touch-action: manipulation;
  transition: background-color var(--dur-micro) var(--ease-out);
}

.contrib-row__btn:hover {
  background: var(--bg-soft);
}

.contrib-row__top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
}

.contrib-row__name-wrap {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
  min-width: 0;
}

.contrib-row__name {
  font-size: 13px;
  font-weight: 500;
  color: var(--text-primary);
}

.contrib-row__code {
  font-size: 12px;
  color: var(--text-tertiary);
}

.contrib-row__nums {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  flex-shrink: 0;
  white-space: nowrap;
}

.contrib-row__amt {
  font-size: 13px;
  font-weight: 600;
}

.contrib-row__pct {
  font-size: 12px;
  color: var(--text-tertiary);
  min-width: 52px;
  text-align: right;
}

.diverging-track {
  display: grid;
  grid-template-columns: 1fr 2px 1fr;
  align-items: center;
  height: 10px;
  border-radius: 999px;
  background: var(--bg-surface-hover);
  overflow: visible;
}

.diverging-half {
  display: flex;
  align-items: center;
  height: 100%;
  min-width: 0;
}

.diverging-half--neg {
  justify-content: flex-end;
  padding-right: 1px;
}

.diverging-half--pos {
  justify-content: flex-start;
  padding-left: 1px;
}

.diverging-zero-line {
  position: relative;
  width: 2px;
  height: 14px;
  background: var(--chart-zero-line);
  border-radius: 1px;
}

.diverging-bar {
  height: 8px;
  border-radius: 2px;
}

.diverging-bar.is-pos {
  background: var(--market-up-strong);
  border-top-right-radius: 999px;
  border-bottom-right-radius: 999px;
}

.diverging-bar.is-pos.is-est {
  background: var(--market-up-muted);
}

.diverging-bar.is-neg {
  background: var(--market-down-strong);
  border-top-left-radius: 999px;
  border-bottom-left-radius: 999px;
}

.diverging-bar.is-neg.is-est {
  background: var(--market-down-muted);
}

.subtotal-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 6px 2px;
  border-top: 1px solid var(--border-subtle);
  font-size: 13px;
}

.subtotal-bar__label {
  color: var(--text-secondary);
}

.subtotal-bar__value {
  font-size: 15px;
  font-weight: 600;
}

.uncovered-section {
  border-top: 1px dashed var(--border-default);
  padding-top: 10px;
  display: grid;
  gap: 8px;
}

.uncovered-toggle {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  min-height: 44px;
  padding: 6px 8px;
  border: 0;
  border-radius: var(--radius-control);
  background: var(--bg-soft);
  color: var(--text-secondary);
  font-size: 12px;
  text-align: left;
  cursor: pointer;
  touch-action: manipulation;
}

.uncovered-toggle:hover {
  background: var(--bg-surface-hover);
  color: var(--text-primary);
}

.uncovered-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 2px;
}

.uncovered-item__btn {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 10px;
  width: 100%;
  min-height: 36px;
  padding: 6px 8px;
  border: 0;
  border-radius: var(--radius-control);
  background: transparent;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}

.uncovered-item__btn:hover {
  background: var(--bg-soft);
}

.uncovered-item__left,
.uncovered-item__right {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.uncovered-item__name {
  color: var(--text-primary);
  font-weight: 500;
}

.uncovered-item__code {
  color: var(--text-tertiary);
}

.empty-note {
  margin: 0;
  font-size: 13px;
  color: var(--text-tertiary);
}

@media (max-width: 640px) {
  .panel-surface {
    padding: 16px;
  }

  .contrib-row__name,
  .contrib-row__amt {
    font-size: 14px;
  }

  .uncovered-item__btn {
    min-height: 44px;
  }
}
</style>
