<script setup lang="ts">
import { Sparkles } from '@lucide/vue'
import type { DailyReportAnalysis, DailyReportHolding } from '../types'
import { reasonLabel, shortFundName } from '../reportModel'

interface Props {
  analysis: DailyReportAnalysis
  holdingsMap: Map<string, DailyReportHolding>
  bookTotal: number
}

const props = defineProps<Props>()

const emit = defineEmits<{
  selectFund: [code: string]
}>()

function reasonTone(reason: DailyReportAnalysis['changes'][number]['reason']): string {
  if (reason === 'divergence') return 'is-warning'
  if (reason === 'announcement') return 'is-info'
  if (reason === 'movement') return 'is-error'
  return ''
}

function holdingLabel(code: string): string {
  const item = props.holdingsMap.get(code)
  return item ? shortFundName(item.name) : code
}

function holdingWeightText(code: string): string {
  const item = props.holdingsMap.get(code)
  if (!item || props.bookTotal <= 0) return ''
  return `${((item.amount / props.bookTotal) * 100).toFixed(1)}%`
}
</script>

<template>
  <section
    class="panel-surface"
    aria-labelledby="ai-analysis-title"
  >
    <header class="panel-head">
      <div class="panel-head__left">
        <h2
          id="ai-analysis-title"
          class="panel-title"
        >
          AI 市场解读
        </h2>
        <span class="ai-boundary-tag">
          <Sparkles
            class="h-3 w-3 shrink-0"
            :stroke-width="1.9"
            aria-hidden="true"
          />
          研究判断 · 与事实数据隔离
        </span>
      </div>
      <span class="panel-subtitle font-numeric">
        {{ analysis.changes.length > 0 ? `展开 ${analysis.changes.length} 项有证据变化` : '无新增异动解读' }}
      </span>
    </header>

    <ul
      v-if="analysis.changes.length > 0"
      class="changes-list"
    >
      <li
        v-for="(item, idx) in analysis.changes"
        :key="`${item.reason}-${item.codes.join('-')}-${idx}`"
        class="change-card"
      >
        <div class="change-card__head">
          <span
            class="inline-badge"
            :class="reasonTone(item.reason)"
          >
            {{ reasonLabel(item.reason) }}
          </span>
          <div class="change-card__funds">
            <button
              v-for="code in item.codes"
              :key="code"
              type="button"
              class="fund-chip"
              :title="`查看 ${code} ${holdingsMap.get(code)?.name ?? ''}`"
              @click="emit('selectFund', code)"
            >
              <span>{{ holdingLabel(code) }}</span>
              <span class="fund-chip__code font-mono">{{ code }}</span>
              <span
                v-if="holdingWeightText(code)"
                class="fund-chip__weight font-numeric"
              >{{ holdingWeightText(code) }}</span>
            </button>
          </div>
        </div>
        <p class="change-card__text">
          {{ item.text }}
        </p>
      </li>
    </ul>

    <div
      v-else
      class="empty-analysis"
    >
      <p class="empty-analysis__title">
        本期无新增异动解读
      </p>
      <p class="empty-analysis__desc">
        仅在存在明确证据时展开方向解读；其余持仓保持观察，不能据此推断缺数据方向无波动。
      </p>
    </div>

    <footer class="ai-footer">
      说明：此处仅展示 AI 对有证据变化的解读，不替代账户净值与行情事实，也不构成操作指令。
    </footer>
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
  align-items: center;
  justify-content: space-between;
  gap: 6px 12px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--border-subtle);
}

.panel-head__left {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.panel-title {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
}

.ai-boundary-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 7px;
  border-radius: var(--radius-control);
  background: var(--status-muted-bg);
  color: var(--text-secondary);
  font-size: 12px;
}

.panel-subtitle {
  font-size: 12px;
  color: var(--text-tertiary);
}

.changes-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 12px;
}

.change-card {
  display: grid;
  gap: 8px;
  padding: 12px 14px;
  border-radius: var(--radius-control);
  background: var(--bg-soft);
  border-left: 2px solid var(--brand-accent-muted);
}

.change-card__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
}

.change-card__funds {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.fund-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
  padding: 2px 8px;
  border: 0;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  touch-action: manipulation;
  transition: background-color var(--dur-micro) var(--ease-out);
}

.fund-chip:hover {
  background: var(--bg-surface-hover);
}

.fund-chip__code,
.fund-chip__weight {
  color: var(--text-tertiary);
  font-weight: 400;
}

.change-card__text {
  margin: 0;
  font-size: 14px;
  line-height: 1.6;
  color: var(--text-primary);
}

.empty-analysis {
  display: grid;
  gap: 6px;
  padding: 16px 14px;
  border-radius: var(--radius-control);
  background: var(--bg-soft);
}

.empty-analysis__title {
  margin: 0;
  font-size: 14px;
  font-weight: 560;
  color: var(--text-primary);
}

.empty-analysis__desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.55;
  color: var(--text-secondary);
}

.ai-footer {
  margin-top: auto;
  padding-top: 10px;
  border-top: 1px solid var(--border-subtle);
  font-size: 12px;
  color: var(--text-tertiary);
}

@media (max-width: 640px) {
  .panel-surface {
    padding: 16px;
  }

  .fund-chip {
    min-height: 32px;
  }
}
</style>
