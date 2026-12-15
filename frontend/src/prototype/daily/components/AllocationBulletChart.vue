<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  AlertTriangle,
  ArrowDown,
  CheckCircle2,
  ChevronDown,
  HelpCircle,
  ShieldAlert,
} from '@lucide/vue'
import { formatBeijingDateTimeWithYear, formatMoney } from '@/shared/formatters'
import {
  shortFundName,
  type ComputedAllocationRow,
  type PortfolioLimitsCheck,
  type RulesHealthView,
} from '../reportModel'

interface Props {
  rows: ComputedAllocationRow[]
  bookTotal: number
  limitsCheck: PortfolioLimitsCheck
  rulesHealth: RulesHealthView
}

const props = defineProps<Props>()

const emit = defineEmits<{
  selectFund: [code: string]
}>()

const expandedKeys = ref<Set<string>>(new Set())

function toggleRow(key: string): void {
  const next = new Set(expandedKeys.value)
  if (next.has(key)) {
    next.delete(key)
  } else {
    next.add(key)
  }
  expandedKeys.value = next
}

const maxScale = computed(() => {
  const candidates = props.rows.flatMap((row) => [
    row.weightPct,
    row.targetPct[1],
    row.limitPct ?? 0,
  ])
  const peak = Math.max(40, ...candidates)
  return Math.min(100, Math.ceil((peak + 4) / 10) * 10)
})

const scaleTicks = computed(() => {
  const max = maxScale.value
  const step = max <= 50 ? 10 : 15
  const ticks: number[] = []
  for (let v = 0; v < max; v += step) {
    ticks.push(v)
  }
  ticks.push(max)
  return ticks
})

function posPct(value: number): string {
  return `${Math.max(0, Math.min(100, (value / maxScale.value) * 100))}%`
}

function targetBandStyle(row: ComputedAllocationRow): Record<string, string> {
  const left = Math.max(0, Math.min(100, (row.targetPct[0] / maxScale.value) * 100))
  const right = Math.max(left, Math.min(100, (row.targetPct[1] / maxScale.value) * 100))
  return {
    left: `${left}%`,
    width: `${Math.max(1.5, right - left)}%`,
  }
}
</script>

<template>
  <section
    id="allocation-section"
    class="panel-surface"
    aria-labelledby="allocation-title"
  >
    <header class="panel-head">
      <div class="panel-head__left">
        <h2
          id="allocation-title"
          class="panel-title"
        >
          仓位配置与目标区间
        </h2>
        <span class="panel-subtitle font-numeric">
          分母：当前基金账面 ¥{{ formatMoney(bookTotal) }}（不含存款与未承诺现金）
        </span>
      </div>

      <div class="alloc-legend">
        <span class="legend-item">
          <i class="swatch swatch--band" />
          策略目标区间
        </span>
        <span class="legend-item">
          <i class="swatch swatch--limit" />
          方向硬上限
        </span>
        <span class="legend-item">
          <i class="swatch swatch--error" />
          超硬限
        </span>
        <span class="legend-item">
          <i class="swatch swatch--warning" />
          超策略目标
        </span>
        <span class="legend-item">
          <i class="swatch swatch--info" />
          区间内
        </span>
        <span class="legend-item">
          <i class="swatch swatch--under" />
          低于目标
        </span>
      </div>
    </header>

    <!-- 横向子弹图列表 -->
    <ul
      class="bullet-list"
      aria-label="各资产方向当前仓位、策略目标区间与硬上限"
    >
      <li
        v-for="row in rows"
        :key="row.key"
        class="bullet-item"
        :class="`is-${row.status}`"
      >
        <button
          type="button"
          class="bullet-row-btn"
          :aria-expanded="expandedKeys.has(row.key)"
          @click="toggleRow(row.key)"
        >
          <div class="bullet-row__top">
            <div class="bullet-row__title-group">
              <span class="bullet-row__name">{{ row.label }}</span>
              <span class="bullet-row__count font-numeric">{{ row.holdings.length }} 只</span>
              <span
                class="status-tag"
                :class="`is-${row.status}`"
              >
                <ShieldAlert
                  v-if="row.status === 'exceeds_limit'"
                  class="h-3 w-3 shrink-0"
                  :stroke-width="2"
                  aria-hidden="true"
                />
                <AlertTriangle
                  v-else-if="row.status === 'above_target'"
                  class="h-3 w-3 shrink-0"
                  :stroke-width="2"
                  aria-hidden="true"
                />
                <ArrowDown
                  v-else-if="row.status === 'below_target'"
                  class="h-3 w-3 shrink-0"
                  :stroke-width="2"
                  aria-hidden="true"
                />
                <CheckCircle2
                  v-else
                  class="h-3 w-3 shrink-0"
                  :stroke-width="2"
                  aria-hidden="true"
                />
                <span>{{ row.statusLabel }}</span>
                <span
                  v-if="row.status !== 'in_range'"
                  class="font-numeric"
                >· {{ row.deviationText }}</span>
              </span>
            </div>

            <div class="bullet-row__metrics font-numeric">
              <strong class="bullet-row__weight">{{ row.weightPct.toFixed(2) }}%</strong>
              <span class="bullet-row__amount">¥{{ formatMoney(row.amount) }}</span>
              <span class="bullet-row__target">
                目标 {{ row.targetPct[0] }}%–{{ row.targetPct[1] }}%
              </span>
              <span
                v-if="row.limitPct !== null"
                class="bullet-row__limit"
                :class="{ 'is-breached': row.status === 'exceeds_limit' }"
              >
                硬限 {{ row.limitPct }}%
              </span>
              <span
                v-else
                class="bullet-row__limit is-none"
              >
                无单独硬限
              </span>
              <ChevronDown
                class="h-4 w-4 text-[var(--text-tertiary)] transition-transform shrink-0"
                :class="{ 'rotate-180': expandedKeys.has(row.key) }"
                :stroke-width="1.8"
                aria-hidden="true"
              />
            </div>
          </div>

          <!-- 子弹图轨道 -->
          <div
            class="bullet-track"
            role="img"
            :aria-label="`${row.label} 当前仓位 ${row.weightPct.toFixed(2)}%，金额 ${formatMoney(row.amount)} 元，策略目标 ${row.targetPct[0]}% 到 ${row.targetPct[1]}%${row.limitPct !== null ? `，硬上限 ${row.limitPct}%` : ''}，状态：${row.statusLabel}`"
          >
            <!-- 目标区间色带 -->
            <div
              class="bullet-target-band"
              :style="targetBandStyle(row)"
            />

            <!-- 当前仓位条 -->
            <div
              class="bullet-bar"
              :class="`is-${row.status}`"
              :style="{ width: posPct(row.weightPct) }"
            />

            <!-- 硬上限红线标记 -->
            <div
              v-if="row.limitPct !== null"
              class="bullet-limit-mark"
              :style="{ left: posPct(row.limitPct) }"
              :title="`方向硬上限 ${row.limitPct}%`"
            />
          </div>
        </button>

        <!-- 展开该方向持仓明细 -->
        <div
          v-if="expandedKeys.has(row.key)"
          class="dir-holdings"
        >
          <div
            v-if="row.excessAmount !== null"
            class="dir-holdings__note font-numeric"
          >
            超过 {{ row.limitPct }}% 硬限对应的风险敞口规模为 ¥{{ formatMoney(row.excessAmount) }}（仅为超限量化，不构成卖出指令）。
          </div>
          <ul class="dir-holdings__list">
            <li
              v-for="holding in row.holdings"
              :key="holding.code"
            >
              <button
                type="button"
                class="dir-holding-row"
                @click="emit('selectFund', holding.code)"
              >
                <span class="dir-holding-row__left">
                  <span class="dir-holding-row__name">{{ shortFundName(holding.name) }}</span>
                  <span class="dir-holding-row__code font-mono">{{ holding.code }}</span>
                  <span
                    v-if="holding.basisDate === null"
                    class="inline-badge is-warning"
                  >基准待核</span>
                  <span
                    v-else
                    class="dir-holding-row__date font-numeric"
                  >{{ holding.basisDate.slice(5) }} 基准</span>
                </span>
                <span class="dir-holding-row__right font-numeric">
                  <strong>¥{{ formatMoney(holding.amount) }}</strong>
                  <span class="text-[var(--text-tertiary)]">
                    {{ bookTotal > 0 ? ((holding.amount / bookTotal) * 100).toFixed(2) : '0.00' }}%
                  </span>
                </span>
              </button>
            </li>
          </ul>
        </div>
      </li>
    </ul>

    <!-- 统一横轴刻度 -->
    <div
      class="bullet-scale font-numeric"
      aria-hidden="true"
    >
      <span
        v-for="tick in scaleTicks"
        :key="tick"
        class="bullet-scale__tick"
        :style="{ left: posPct(tick) }"
      >{{ tick }}%</span>
    </div>

    <!-- 底部组合级纪律与规则冷静期状态栏 -->
    <div class="discipline-footer">
      <div class="discipline-item">
        <span class="discipline-item__label">单只基金硬限</span>
        <div
          v-if="limitsCheck.largestHolding"
          class="discipline-item__val font-numeric"
        >
          <span>
            最大单只 {{ shortFundName(limitsCheck.largestHolding.holding.name) }}
            <strong>{{ limitsCheck.largestHolding.pct.toFixed(2) }}%</strong> / 上限 {{ limitsCheck.largestHolding.limitPct }}%
          </span>
          <span
            class="inline-badge"
            :class="limitsCheck.largestHolding.exceeded ? 'is-error' : 'is-info'"
          >
            {{ limitsCheck.largestHolding.exceeded ? '超限' : '未超' }}
          </span>
        </div>
      </div>

      <div class="discipline-item">
        <span class="discipline-item__label">全部 QDII 硬限</span>
        <div class="discipline-item__val font-numeric">
          <span>
            {{ limitsCheck.qdiiTotal.count }} 只合计 ¥{{ formatMoney(limitsCheck.qdiiTotal.amount) }}（<strong>{{ limitsCheck.qdiiTotal.pct.toFixed(2) }}%</strong> / 上限 {{ limitsCheck.qdiiTotal.limitPct }}%）
          </span>
          <span
            class="inline-badge"
            :class="limitsCheck.qdiiTotal.exceeded ? 'is-error' : 'is-info'"
          >
            {{ limitsCheck.qdiiTotal.exceeded ? '超限' : '未超' }}
          </span>
        </div>
      </div>

      <div
        class="discipline-item discipline-item--cooling"
        :class="`is-${rulesHealth.status}`"
      >
        <span class="discipline-item__label">组合规则修改冷静期（{{ rulesHealth.version }}）</span>
        <div class="discipline-item__val">
          <span class="cooling-status-text">
            <HelpCircle
              v-if="rulesHealth.status === 'unknown'"
              class="h-3.5 w-3.5 shrink-0"
              :stroke-width="2"
              aria-hidden="true"
            />
            <strong>{{ rulesHealth.label }}</strong>
            <span>· {{ rulesHealth.detail }}</span>
          </span>
        </div>
        <div class="discipline-item__meta font-numeric">
          计算于 {{ formatBeijingDateTimeWithYear(rulesHealth.calculatedAt) }} · 有效期至 {{ formatBeijingDateTimeWithYear(rulesHealth.validUntil) }}{{ rulesHealth.expired ? '（已过期）' : '' }}
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.panel-surface {
  display: grid;
  gap: 14px;
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-panel);
  padding: 18px 20px;
}

.panel-head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px 16px;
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
}

.panel-subtitle {
  font-size: 12px;
  color: var(--text-tertiary);
}

.alloc-legend {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 14px;
  font-size: 12px;
  color: var(--text-secondary);
}

.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.swatch {
  display: inline-block;
  width: 11px;
  height: 7px;
  border-radius: 999px;
}

.swatch--band {
  background: color-mix(in srgb, var(--status-info) 22%, transparent);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--status-info) 55%, transparent);
  border-radius: 2px;
}

.swatch--limit {
  width: 3px;
  height: 11px;
  background: var(--status-error);
  border-radius: 1px;
}

.swatch--error { background: var(--status-error); }
.swatch--warning { background: var(--status-warning); }
.swatch--info { background: var(--status-info); }
.swatch--under { background: var(--text-secondary); }

.bullet-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 8px;
}

.bullet-item {
  border-radius: var(--radius-control);
  transition: background-color var(--dur-micro) var(--ease-out);
}

.bullet-row-btn {
  display: grid;
  gap: 8px;
  width: 100%;
  padding: 9px 8px;
  border: 0;
  border-radius: var(--radius-control);
  background: transparent;
  text-align: left;
  cursor: pointer;
  touch-action: manipulation;
}

.bullet-row-btn:hover {
  background: var(--bg-soft);
}

.bullet-row__top {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 12px;
}

.bullet-row__title-group {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
}

.bullet-row__name {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
}

.bullet-row__count {
  font-size: 12px;
  color: var(--text-tertiary);
}

.status-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 1px 7px;
  border-radius: var(--radius-control);
  font-size: 12px;
  line-height: 18px;
  font-weight: 500;
}

.status-tag.is-exceeds_limit {
  background: var(--status-error-bg);
  color: var(--status-error);
}

.status-tag.is-above_target {
  background: var(--status-warning-bg);
  color: var(--status-warning);
}

.status-tag.is-below_target {
  background: var(--status-muted-bg);
  color: var(--text-secondary);
}

.status-tag.is-in_range {
  background: var(--status-info-bg);
  color: var(--status-info);
}

.bullet-row__metrics {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px 12px;
  font-size: 12px;
  color: var(--text-secondary);
}

.bullet-row__weight {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
  min-width: 58px;
  text-align: right;
}

.bullet-row__amount {
  color: var(--text-secondary);
  min-width: 78px;
  text-align: right;
}

.bullet-row__target {
  color: var(--text-tertiary);
}

.bullet-row__limit {
  color: var(--text-secondary);
}

.bullet-row__limit.is-breached {
  color: var(--status-error);
  font-weight: 600;
}

.bullet-row__limit.is-none {
  color: var(--text-tertiary);
}

.bullet-track {
  position: relative;
  height: 16px;
  border-radius: 999px;
  background: var(--bg-surface-hover);
  overflow: visible;
}

.bullet-target-band {
  position: absolute;
  top: 0;
  bottom: 0;
  z-index: 1;
  border-radius: 4px;
  background: color-mix(in srgb, var(--status-info) 20%, transparent);
  box-shadow:
    inset 1.5px 0 0 color-mix(in srgb, var(--status-info) 60%, transparent),
    inset -1.5px 0 0 color-mix(in srgb, var(--status-info) 60%, transparent);
}

.bullet-bar {
  position: relative;
  top: 4px;
  z-index: 2;
  height: 8px;
  border-radius: 999px;
}

.bullet-bar.is-exceeds_limit { background: var(--status-error); }
.bullet-bar.is-above_target { background: var(--status-warning); }
.bullet-bar.is-in_range { background: var(--status-info); }
.bullet-bar.is-below_target { background: var(--text-secondary); }

.bullet-limit-mark {
  position: absolute;
  top: -3px;
  bottom: -3px;
  z-index: 3;
  width: 2.5px;
  border-radius: 2px;
  background: var(--status-error);
  transform: translateX(-50%);
}

.bullet-scale {
  position: relative;
  height: 18px;
  margin: -4px 8px 0;
  font-size: 12px;
  color: var(--text-tertiary);
}

.bullet-scale__tick {
  position: absolute;
  top: 0;
  transform: translateX(-50%);
  white-space: nowrap;
}

.bullet-scale__tick:first-child {
  transform: translateX(0);
}

.bullet-scale__tick:last-child {
  transform: translateX(-100%);
}

.dir-holdings {
  margin: 2px 8px 8px;
  padding: 10px 12px;
  border-radius: var(--radius-control);
  background: var(--bg-soft);
  display: grid;
  gap: 8px;
}

.dir-holdings__note {
  font-size: 12px;
  color: var(--status-error);
}

.dir-holdings__list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 2px;
}

.dir-holding-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 12px;
  width: 100%;
  min-height: 36px;
  padding: 4px 6px;
  border: 0;
  border-radius: var(--radius-control);
  background: transparent;
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}

.dir-holding-row:hover {
  background: var(--bg-surface);
}

.dir-holding-row__left,
.dir-holding-row__right {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 8px;
}

.dir-holding-row__name {
  font-weight: 500;
  color: var(--text-primary);
}

.dir-holding-row__code,
.dir-holding-row__date {
  font-size: 12px;
  color: var(--text-tertiary);
}

.discipline-footer {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  padding-top: 14px;
  border-top: 1px solid var(--border-subtle);
}

.discipline-item {
  display: grid;
  align-content: start;
  gap: 4px;
  padding: 10px 12px;
  border-radius: var(--radius-control);
  background: var(--bg-soft);
}

.discipline-item--cooling.is-unknown {
  background: var(--status-warning-bg);
}

.discipline-item--cooling.is-active {
  background: var(--status-error-bg);
}

.discipline-item__label {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-secondary);
}

.discipline-item__val {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--text-primary);
}

.cooling-status-text {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
}

.discipline-item--cooling.is-unknown .cooling-status-text {
  color: var(--status-warning);
}

.discipline-item--cooling.is-active .cooling-status-text {
  color: var(--status-error);
}

.discipline-item__meta {
  font-size: 12px;
  color: var(--text-tertiary);
}

@media (max-width: 960px) {
  .discipline-footer {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 640px) {
  .panel-surface {
    padding: 16px;
  }

  .bullet-row-btn {
    padding: 10px 4px;
  }

  .bullet-row__weight,
  .bullet-row__amount {
    min-width: auto;
    text-align: left;
  }

  .dir-holding-row {
    min-height: 44px;
  }
}
</style>
