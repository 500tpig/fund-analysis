<script setup lang="ts">
import { computed, ref } from 'vue'
import type { DecisionRuleSettings, PortfolioAllocationSummary } from '@/api/types'
import { formatCompactMoney } from '@/shared/formatters'

interface Props {
  allocation: PortfolioAllocationSummary | null | undefined
  targets?: Record<string, [string | number, string | number]> | null
  qdiiLimitPct?: number | string | null
  isReferenceTarget?: boolean
  compact?: boolean
}

const props = withDefaults(defineProps<Props>(), {
  targets: null,
  qdiiLimitPct: 60,
  isReferenceTarget: false,
  compact: false,
})

const DEFAULT_TARGETS: Record<string, [number, number]> = {
  us_broad_equity: [15, 30],
  overseas_tech_active_qdii: [15, 30],
  cn_bond: [20, 35],
  gold: [5, 10],
  cn_equity: [0, 15],
  hk_equity: [0, 10],
}

const DIRECTIONS: Array<{ key: string; backendLabel: string; shortLabel: string }> = [
  { key: 'us_broad_equity', backendLabel: '美股宽基', shortLabel: '美股宽基' },
  { key: 'overseas_tech_active_qdii', backendLabel: '主动／主题科技 QDII', shortLabel: '科技主题 QDII' },
  { key: 'cn_bond', backendLabel: '境内债券', shortLabel: '境内债券' },
  { key: 'gold', backendLabel: '黄金现货', shortLabel: '黄金现货' },
  { key: 'cn_equity', backendLabel: 'A 股权益', shortLabel: 'A 股权益' },
  { key: 'hk_equity', backendLabel: '港股主题', shortLabel: '港股主题' },
]

const showAll = ref(false)

interface DirectionRow {
  key: string
  label: string
  fullLabel: string
  amount: number
  pct: number
  targetMin: number | null
  targetMax: number | null
  status: 'ok' | 'over' | 'under' | 'other'
  statusText: string
}

const totalAmount = computed(() => {
  const parsed = Number(props.allocation?.total ?? 0)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : 0
})

const pendingAmount = computed(() => {
  const parsed = Number(props.allocation?.pending ?? 0)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : 0
})

const rows = computed<DirectionRow[]>(() => {
  if (!props.allocation || totalAmount.value <= 0) return []
  const dirMap = props.allocation.directions ?? {}
  const list: DirectionRow[] = []

  for (const item of DIRECTIONS) {
    const amount = Number(dirMap[item.backendLabel] ?? 0)
    const safeAmount = Number.isFinite(amount) && amount > 0 ? amount : 0
    const pct = (safeAmount / totalAmount.value) * 100
    const rawTarget = props.targets?.[item.key] ?? DEFAULT_TARGETS[item.key]
    const parsedMin = rawTarget ? Number(rawTarget[0]) : Number.NaN
    const parsedMax = rawTarget ? Number(rawTarget[1]) : Number.NaN
    const targetMin = Number.isFinite(parsedMin) ? parsedMin : null
    const targetMax = Number.isFinite(parsedMax) ? parsedMax : null

    let status: DirectionRow['status'] = 'ok'
    let statusText = '在区间内'
    if (targetMax != null && pct > targetMax + 0.05) {
      status = 'over'
      statusText = `偏高 +${(pct - targetMax).toFixed(1)}%`
    } else if (targetMin != null && pct < targetMin - 0.05) {
      status = 'under'
      statusText = `可补 ${(targetMin - pct).toFixed(1)}%`
    }

    list.push({
      key: item.key,
      label: item.shortLabel,
      fullLabel: item.backendLabel,
      amount: safeAmount,
      pct,
      targetMin,
      targetMax,
      status,
      statusText,
    })
  }

  for (const extraLabel of ['其他 QDII', '待归类']) {
    const amount = Number(dirMap[extraLabel] ?? 0)
    if (Number.isFinite(amount) && amount > 0) {
      list.push({
        key: extraLabel,
        label: extraLabel,
        fullLabel: extraLabel,
        amount,
        pct: (amount / totalAmount.value) * 100,
        targetMin: null,
        targetMax: null,
        status: 'other',
        statusText: extraLabel === '待归类' ? '待核对归类' : '其他持仓',
      })
    }
  }

  return list
})

const visibleRows = computed(() => {
  if (!props.compact || showAll.value) return rows.value
  const deviated = rows.value.filter(item => item.status === 'over' || item.status === 'under')
  if (deviated.length >= 4) return deviated.slice(0, 4)
  if (deviated.length > 0) {
    const rest = rows.value.filter(item => item.status !== 'over' && item.status !== 'under')
    return [...deviated, ...rest.slice(0, 4 - deviated.length)]
  }
  return rows.value.slice(0, 4)
})

const hiddenCount = computed(() => Math.max(0, rows.value.length - visibleRows.value.length))

const maxScale = computed(() => {
  const candidates = rows.value.flatMap(item => [item.pct, item.targetMax ?? 0])
  const peak = Math.max(40, ...candidates)
  return Math.min(100, Math.ceil(peak / 10) * 10)
})

const qdiiSummary = computed(() => {
  if (!props.allocation || totalAmount.value <= 0) return null
  const amount = Number(props.allocation.directions?.['QDII 整体'] ?? 0)
  if (!Number.isFinite(amount) || amount <= 0) return null
  const pct = (amount / totalAmount.value) * 100
  const limit = Number(props.qdiiLimitPct ?? 60)
  const safeLimit = Number.isFinite(limit) && limit > 0 ? limit : 60
  return {
    pct,
    limit: safeLimit,
    over: pct > safeLimit + 0.05,
  }
})

const headlineSummary = computed(() => {
  const over = rows.value.filter(item => item.status === 'over')
  const under = rows.value.filter(item => item.status === 'under')
  if (!rows.value.length) return ''
  if (!over.length && !under.length) return '各方向仓位都在目标区间内，整体较均衡'
  const parts: string[] = []
  if (over.length) {
    parts.push(`${over.map(item => item.label).join('、')}偏高`)
  }
  if (under.length) {
    parts.push(`${under.map(item => item.label).join('、')}偏低`)
  }
  return parts.join('；')
})

function scalePct(value: number | null): string {
  if (value == null || value <= 0) return '0%'
  return `${Math.min(100, (value / maxScale.value) * 100)}%`
}

function rangeStyle(row: DirectionRow): Record<string, string> {
  if (row.targetMin == null || row.targetMax == null) return {}
  const left = Math.max(0, Math.min(100, (row.targetMin / maxScale.value) * 100))
  const right = Math.max(left, Math.min(100, (row.targetMax / maxScale.value) * 100))
  const width = Math.max(1.5, right - left)
  return {
    left: `${left}%`,
    width: `${Math.min(100 - left, width)}%`,
  }
}

export type AllocationTargetsInput = DecisionRuleSettings['strategy']['targets']
</script>

<template>
  <div
    v-if="rows.length"
    class="alloc-chart"
    :class="{ 'is-compact': compact }"
  >
    <div class="alloc-chart__head">
      <p class="alloc-chart__summary">
        {{ headlineSummary }}
      </p>
      <span
        v-if="isReferenceTarget"
        class="alloc-chart__ref-tag"
      >
        参考目标区间
      </span>
    </div>

    <ul
      class="alloc-chart__list"
      aria-label="各方向仓位占比与目标区间"
    >
      <li
        v-for="row in visibleRows"
        :key="row.key"
        class="alloc-chart__row"
      >
        <div class="alloc-chart__row-top">
          <div class="alloc-chart__name-wrap">
            <span
              class="alloc-chart__name"
              :title="row.fullLabel"
            >{{ row.label }}</span>
            <span
              class="alloc-chart__pill"
              :class="`is-${row.status}`"
            >{{ row.statusText }}</span>
          </div>
          <div class="alloc-chart__nums font-numeric">
            <strong class="alloc-chart__pct">{{ row.pct.toFixed(1) }}%</strong>
            <span
              v-if="row.targetMin != null && row.targetMax != null"
              class="alloc-chart__target"
            >目标 {{ row.targetMin }}–{{ row.targetMax }}%</span>
          </div>
        </div>

        <div
          class="alloc-chart__track"
          role="img"
          :aria-label="`${row.fullLabel}当前 ${row.pct.toFixed(1)}%${row.targetMin != null ? `，目标 ${row.targetMin}% 到 ${row.targetMax}%` : ''}，金额 ${formatCompactMoney(row.amount)} 元`"
        >
          <div
            v-if="row.targetMin != null && row.targetMax != null"
            class="alloc-chart__band"
            :class="{ 'is-reference': isReferenceTarget }"
            :style="rangeStyle(row)"
          />
          <div
            class="alloc-chart__bar"
            :class="`is-${row.status}`"
            :style="{ width: scalePct(row.pct) }"
          />
        </div>
      </li>
    </ul>

    <div
      class="alloc-chart__scale font-numeric"
      aria-hidden="true"
    >
      <span>0%</span>
      <span>{{ Math.round(maxScale / 2) }}%</span>
      <span>{{ maxScale }}%</span>
    </div>

    <div class="alloc-chart__foot">
      <div class="alloc-chart__legend">
        <span class="alloc-chart__legend-item">
          <i class="alloc-chart__swatch alloc-chart__swatch--band" />
          目标区间
        </span>
        <span class="alloc-chart__legend-item">
          <i class="alloc-chart__swatch alloc-chart__swatch--ok" />
          在区间内
        </span>
        <span class="alloc-chart__legend-item">
          <i class="alloc-chart__swatch alloc-chart__swatch--over" />
          偏高
        </span>
        <span class="alloc-chart__legend-item">
          <i class="alloc-chart__swatch alloc-chart__swatch--under" />
          偏低
        </span>
      </div>

      <span
        v-if="qdiiSummary"
        class="alloc-chart__qdii font-numeric"
        :class="{ 'is-over': qdiiSummary.over }"
      >
        海外 QDII 合计 {{ qdiiSummary.pct.toFixed(1) }}% / 上限 {{ qdiiSummary.limit }}%
      </span>
    </div>

    <p
      v-if="pendingAmount > 0"
      class="alloc-chart__pending font-numeric"
    >
      已计入在途申购 ¥{{ formatCompactMoney(pendingAmount) }}
    </p>

    <button
      v-if="compact && (hiddenCount > 0 || showAll)"
      type="button"
      class="alloc-chart__toggle ui-press"
      @click="showAll = !showAll"
    >
      {{ showAll ? '收起其余方向' : `查看全部 ${rows.length} 个方向` }}
    </button>
  </div>
</template>

<style scoped>
.alloc-chart {
  display: grid;
  gap: 12px;
}

.alloc-chart__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 12px;
}

.alloc-chart__summary {
  margin: 0;
  font-size: 13px;
  line-height: 1.45;
  color: var(--text-primary);
}

.alloc-chart__ref-tag {
  font-size: 12px;
  color: var(--text-tertiary);
}

.alloc-chart__list {
  display: grid;
  gap: 11px;
  list-style: none;
  margin: 0;
  padding: 0;
}

.alloc-chart.is-compact .alloc-chart__list {
  gap: 9px;
}

.alloc-chart__row {
  display: grid;
  gap: 5px;
}

.alloc-chart__row-top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
}

.alloc-chart__name-wrap {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
}

.alloc-chart__name {
  font-size: 13px;
  font-weight: 500;
  color: var(--text-primary);
}

.alloc-chart__pill {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: var(--radius-control);
  font-size: 12px;
  line-height: 16px;
  white-space: nowrap;
}

.alloc-chart__pill.is-ok {
  background: var(--status-info-bg);
  color: var(--status-info);
}

.alloc-chart__pill.is-over {
  background: var(--status-warning-bg);
  color: var(--status-warning);
}

.alloc-chart__pill.is-under {
  background: var(--status-muted-bg);
  color: var(--text-secondary);
}

.alloc-chart__pill.is-other {
  background: var(--status-muted-bg);
  color: var(--text-tertiary);
}

.alloc-chart__nums {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  flex-shrink: 0;
  white-space: nowrap;
}

.alloc-chart__pct {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
}

.alloc-chart__target {
  font-size: 12px;
  color: var(--text-tertiary);
}

.alloc-chart__track {
  position: relative;
  height: 12px;
  border-radius: 999px;
  background: var(--bg-surface-hover);
  overflow: hidden;
}

.alloc-chart__band {
  position: absolute;
  top: 0;
  bottom: 0;
  z-index: 1;
  border-radius: 4px;
  background: color-mix(in srgb, var(--status-info) 22%, transparent);
  box-shadow: inset 1.5px 0 0 color-mix(in srgb, var(--status-info) 65%, transparent),
    inset -1.5px 0 0 color-mix(in srgb, var(--status-info) 65%, transparent);
}

.alloc-chart__band.is-reference {
  background: color-mix(in srgb, var(--text-secondary) 14%, transparent);
  box-shadow: none;
  border: 1px dashed var(--border-strong);
}

.alloc-chart__bar {
  position: relative;
  top: 3px;
  z-index: 2;
  height: 6px;
  border-radius: 999px;
}

.alloc-chart__bar.is-ok {
  background: var(--status-info);
}

.alloc-chart__bar.is-over {
  background: var(--status-warning);
}

.alloc-chart__bar.is-under {
  background: var(--text-secondary);
}

.alloc-chart__bar.is-other {
  background: var(--text-tertiary);
}

.alloc-chart__scale {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--text-tertiary);
  line-height: 1.2;
}

.alloc-chart__foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 14px;
  padding-top: 2px;
  font-size: 12px;
  color: var(--text-tertiary);
}

.alloc-chart__legend {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}

.alloc-chart__legend-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.alloc-chart__swatch {
  display: inline-block;
  width: 10px;
  height: 6px;
  border-radius: 999px;
}

.alloc-chart__swatch--band {
  background: color-mix(in srgb, var(--status-info) 26%, transparent);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--status-info) 55%, transparent);
}

.alloc-chart__swatch--ok {
  background: var(--status-info);
}

.alloc-chart__swatch--over {
  background: var(--status-warning);
}

.alloc-chart__swatch--under {
  background: var(--text-secondary);
}

.alloc-chart__qdii {
  color: var(--text-secondary);
}

.alloc-chart__qdii.is-over {
  color: var(--status-warning);
  font-weight: 500;
}

.alloc-chart__pending {
  margin: 0;
  font-size: 12px;
  color: var(--text-tertiary);
}

.alloc-chart__toggle {
  justify-self: start;
  min-height: 44px;
  padding: 0 4px;
  font-size: 12px;
  color: var(--text-secondary);
  text-decoration: underline;
  text-underline-offset: 3px;
  cursor: pointer;
  touch-action: manipulation;
}

.alloc-chart__toggle:hover {
  color: var(--text-primary);
}
</style>
