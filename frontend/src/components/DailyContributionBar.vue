<script setup lang="ts">
import { computed, ref } from 'vue'
import { ChevronDown } from '@lucide/vue'
import { formatPercent, signedCompactMoney } from '@/shared/formatters'
import type { DailyContributionItem } from '@/shared/todayProfit'

interface Props {
  items: DailyContributionItem[]
  mode?: 'strip' | 'panel'
  clickable?: boolean
  dateHint?: string
}

const props = withDefaults(defineProps<Props>(), {
  mode: 'strip',
  clickable: false,
  dateHint: '',
})

const emit = defineEmits<{
  select: [code: string]
}>()

const expanded = ref(false)

const gainers = computed(() => (
  props.items
    .filter(item => item.amount > 0)
    .sort((a, b) => b.amount - a.amount || a.code.localeCompare(b.code))
    .slice(0, 3)
))

const losers = computed(() => (
  props.items
    .filter(item => item.amount < 0)
    .sort((a, b) => a.amount - b.amount || a.code.localeCompare(b.code))
    .slice(0, 3)
))

const hasData = computed(() => gainers.value.length > 0 || losers.value.length > 0)

const maxAbs = computed(() => {
  const values = [...gainers.value, ...losers.value].map(item => Math.abs(item.amount))
  return values.length ? Math.max(0.01, ...values) : 1
})

function barWidth(amount: number): string {
  const ratio = Math.abs(amount) / maxAbs.value
  return `${Math.max(2, Math.min(100, ratio * 100))}%`
}

function shortName(name: string): string {
  return name.replace(/[（(][^）)]*(?:QDII|LOF|FOF)[^）)]*[）)]/gi, '').replace(/[AC]$/, '').trim()
}

function onSelect(code: string): void {
  if (!props.clickable) return
  emit('select', code)
}
</script>

<template>
  <section
    v-if="hasData"
    class="contrib"
    :class="[`contrib--${mode}`, { 'is-expanded': expanded }]"
    aria-label="今日主要拉动与拖累"
  >
    <!-- strip 模式（桌面与手机统一）：默认约 44px 单行摘要（各显示贡献最大 1 只），点击展开各 Top 3 -->
    <button
      v-if="mode === 'strip'"
      type="button"
      class="contrib__summary-bar ui-press"
      :aria-expanded="expanded"
      @click="expanded = !expanded"
    >
      <span class="contrib__summary-main">
        <span
          v-if="dateHint"
          class="contrib__summary-date font-numeric"
        >{{ dateHint }}</span>
        <span
          v-if="gainers[0]"
          class="contrib__summary-item"
        >
          <span class="contrib__summary-role">拉动</span>
          <span
            class="contrib__summary-name"
            :title="gainers[0].name"
          >{{ shortName(gainers[0].name) }}</span>
          <span
            v-if="gainers[0].dateLabel"
            class="contrib__summary-date font-numeric"
          >{{ gainers[0].dateLabel }}</span>
          <span
            v-if="gainers[0].isEstimated"
            class="contrib__est"
          >估</span>
          <span
            class="font-numeric contrib__summary-amt"
            :class="gainers[0].isEstimated ? 'is-up-muted' : 'is-up'"
          >{{ signedCompactMoney(gainers[0].amount) }}</span>
          <span
            v-if="gainers[0].returnPct != null"
            class="contrib__summary-pct font-numeric"
          >{{ formatPercent(gainers[0].returnPct) }}</span>
        </span>
        <span
          v-if="gainers[0] && losers[0]"
          class="contrib__summary-sep"
          aria-hidden="true"
        >·</span>
        <span
          v-if="losers[0]"
          class="contrib__summary-item"
        >
          <span class="contrib__summary-role">拖累</span>
          <span
            class="contrib__summary-name"
            :title="losers[0].name"
          >{{ shortName(losers[0].name) }}</span>
          <span
            v-if="losers[0].dateLabel"
            class="contrib__summary-date font-numeric"
          >{{ losers[0].dateLabel }}</span>
          <span
            v-if="losers[0].isEstimated"
            class="contrib__est"
          >估</span>
          <span
            class="font-numeric contrib__summary-amt"
            :class="losers[0].isEstimated ? 'is-down-muted' : 'is-down'"
          >{{ signedCompactMoney(losers[0].amount) }}</span>
          <span
            v-if="losers[0].returnPct != null"
            class="contrib__summary-pct font-numeric"
          >{{ formatPercent(losers[0].returnPct) }}</span>
        </span>
      </span>
      <span class="contrib__summary-toggle">
        <span class="contrib__summary-toggle-label">{{ expanded ? '收起' : '展开 Top 3' }}</span>
        <ChevronDown
          class="contrib__chevron h-3.5 w-3.5 shrink-0"
          :class="{ 'is-open': expanded }"
          :stroke-width="1.75"
        />
      </span>
    </button>

    <!-- 桌面常驻薄型双栏 / 手机点击展开 / 抽屉面板直接展示 -->
    <div
      class="contrib__grid"
      :class="{
        'is-single': gainers.length === 0 || losers.length === 0,
        'contrib__grid--strip': mode === 'strip',
      }"
    >
      <div
        v-if="gainers.length"
        class="contrib__col"
      >
        <div class="contrib__col-title">
          {{ dateHint ? `${dateHint} 主要拉动` : '主要拉动' }}
        </div>
        <ul class="contrib__list">
          <li
            v-for="item in gainers"
            :key="item.code"
            class="contrib__item"
          >
            <component
              :is="clickable ? 'button' : 'div'"
              :type="clickable ? 'button' : undefined"
              class="contrib__row"
              :class="{ 'is-clickable ui-press': clickable }"
              @click="onSelect(item.code)"
            >
              <div class="contrib__row-head">
                <span
                  class="contrib__name"
                  :title="item.name"
                >{{ shortName(item.name) }}</span>
                <span class="contrib__values font-numeric">
                  <span
                    v-if="item.dateLabel"
                    class="contrib__pct"
                  >{{ item.dateLabel }}</span>
                  <span
                    v-if="item.isEstimated"
                    class="contrib__est"
                  >估</span>
                  <span :class="item.isEstimated ? 'is-up-muted' : 'is-up'">
                    {{ signedCompactMoney(item.amount) }}
                  </span>
                  <span
                    v-if="item.returnPct != null"
                    class="contrib__pct"
                  >{{ formatPercent(item.returnPct) }}</span>
                </span>
              </div>
              <div class="contrib__track">
                <div
                  class="contrib__fill"
                  :class="item.isEstimated ? 'is-up-muted' : 'is-up'"
                  :style="{ width: barWidth(item.amount) }"
                />
              </div>
            </component>
          </li>
        </ul>
      </div>

      <div
        v-if="losers.length"
        class="contrib__col"
      >
        <div class="contrib__col-title">
          {{ dateHint ? `${dateHint} 主要拖累` : '主要拖累' }}
        </div>
        <ul class="contrib__list">
          <li
            v-for="item in losers"
            :key="item.code"
            class="contrib__item"
          >
            <component
              :is="clickable ? 'button' : 'div'"
              :type="clickable ? 'button' : undefined"
              class="contrib__row"
              :class="{ 'is-clickable ui-press': clickable }"
              @click="onSelect(item.code)"
            >
              <div class="contrib__row-head">
                <span
                  class="contrib__name"
                  :title="item.name"
                >{{ shortName(item.name) }}</span>
                <span class="contrib__values font-numeric">
                  <span
                    v-if="item.dateLabel"
                    class="contrib__pct"
                  >{{ item.dateLabel }}</span>
                  <span
                    v-if="item.isEstimated"
                    class="contrib__est"
                  >估</span>
                  <span :class="item.isEstimated ? 'is-down-muted' : 'is-down'">
                    {{ signedCompactMoney(item.amount) }}
                  </span>
                  <span
                    v-if="item.returnPct != null"
                    class="contrib__pct"
                  >{{ formatPercent(item.returnPct) }}</span>
                </span>
              </div>
              <div class="contrib__track">
                <div
                  class="contrib__fill"
                  :class="item.isEstimated ? 'is-down-muted' : 'is-down'"
                  :style="{ width: barWidth(item.amount) }"
                />
              </div>
            </component>
          </li>
        </ul>
      </div>
    </div>
  </section>
</template>

<style scoped>
.contrib {
  min-width: 0;
}

.contrib--strip {
  padding: 0;
  border-top: 1px solid var(--border-subtle);
  border-bottom: 1px solid var(--border-subtle);
  background: transparent;
}

.contrib__summary-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  width: 100%;
  min-height: 44px;
  padding: 6px 2px;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
  touch-action: manipulation;
  transition: color var(--dur-micro) var(--ease-out);
}

.contrib__summary-bar:hover .contrib__summary-toggle {
  color: var(--text-primary);
}

.contrib__summary-main {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  flex: 1;
  overflow: hidden;
  font-size: 13px;
}

.contrib__summary-item {
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
  flex: 0 1 auto;
  min-width: 0;
}

.contrib__summary-date,
.contrib__summary-role,
.contrib__summary-sep,
.contrib__summary-pct {
  color: var(--text-tertiary);
  flex-shrink: 0;
  font-size: 12px;
}

.contrib__summary-name {
  color: var(--text-primary);
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
}

.contrib__summary-amt {
  font-weight: 500;
  flex-shrink: 0;
}

.contrib__summary-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
  font-size: 12px;
  color: var(--text-secondary);
  white-space: nowrap;
}

.contrib__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 28px;
}

.contrib__grid--strip {
  display: none;
  padding: 10px 2px 12px;
  border-top: 1px solid var(--border-subtle);
}

.contrib--strip.is-expanded .contrib__grid--strip {
  display: grid;
}

.contrib__grid.is-single {
  grid-template-columns: minmax(0, 1fr);
}

.contrib__col {
  display: grid;
  align-content: start;
  gap: 5px;
  min-width: 0;
}

.contrib__col-title {
  font-size: 12px;
  color: var(--text-tertiary);
}

.contrib__list {
  display: grid;
  gap: 4px;
  list-style: none;
  margin: 0;
  padding: 0;
}

.contrib__row {
  display: grid;
  gap: 3px;
  width: 100%;
  padding: 2px 0;
  text-align: left;
  background: transparent;
  border: 0;
  min-width: 0;
}

.contrib__row.is-clickable {
  position: relative;
  cursor: pointer;
  touch-action: manipulation;
  border-radius: var(--radius-control);
}

.contrib__row.is-clickable::after {
  content: '';
  position: absolute;
  inset: -2px -4px;
}

.contrib__row.is-clickable:hover .contrib__name {
  color: var(--text-primary);
}

.contrib__row-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
  font-size: 12px;
}

.contrib__name {
  color: var(--text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
}

.contrib__values {
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
  flex-shrink: 0;
  white-space: nowrap;
  font-weight: 500;
}

.contrib__est {
  font-size: 12px;
  color: var(--status-info);
  font-weight: 400;
  flex-shrink: 0;
}

.contrib__pct {
  color: var(--text-tertiary);
  font-weight: 400;
}

.contrib__track {
  height: 4px;
  border-radius: 999px;
  background: var(--bg-surface-hover);
  overflow: hidden;
}

.contrib__fill {
  height: 100%;
  border-radius: 999px;
}

.is-up {
  color: var(--market-up-strong);
}

.is-up-muted {
  color: var(--market-up-muted);
}

.is-down {
  color: var(--market-down-strong);
}

.is-down-muted {
  color: var(--market-down-muted);
}

.contrib__fill.is-up {
  background: var(--market-up-strong);
}

.contrib__fill.is-up-muted {
  background: var(--market-up-muted);
}

.contrib__fill.is-down {
  background: var(--market-down-strong);
}

.contrib__fill.is-down-muted {
  background: var(--market-down-muted);
}

.contrib__chevron {
  color: var(--text-tertiary);
  transition: transform var(--dur-ui) var(--ease-out);
}

.contrib__chevron.is-open {
  transform: rotate(180deg);
}

@media (max-width: 768px) {
  .contrib--strip {
    border-top: 0;
  }

  .contrib__summary-bar {
    gap: 8px;
    padding: 4px 0;
  }

  .contrib__summary-main {
    gap: 6px;
    font-size: 12px;
  }

  .contrib__summary-item {
    flex: 1 1 0;
    gap: 3px;
  }

  .contrib__summary-name {
    color: var(--text-secondary);
    font-weight: 400;
  }

  .contrib__summary-pct,
  .contrib__summary-toggle-label {
    display: none;
  }

  .contrib__row.is-clickable {
    min-height: 44px;
    align-content: center;
    padding: 6px 0;
  }

  .contrib__row.is-clickable::after {
    display: none;
  }

  .contrib__grid--strip {
    grid-template-columns: minmax(0, 1fr);
    gap: 10px;
    padding: 8px 0 10px;
  }

  .contrib--panel .contrib__grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
