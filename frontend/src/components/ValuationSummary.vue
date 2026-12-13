<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { Info, X } from '@lucide/vue'

import {
  formatCompactMoney,
  formatPercent,
  signedCompactMoney,
  signedState,
  valueStateClass,
} from '@/shared/formatters'
import type { ValuationSummaryView } from '@/shared/todayProfit'

defineProps<{
  view: ValuationSummaryView
}>()

const infoOpen = ref(false)
const infoBtnRef = ref<HTMLButtonElement | null>(null)

function toggleInfo(): void {
  if (infoOpen.value) {
    closeInfo()
  } else {
    infoOpen.value = true
  }
}

function closeInfo(): void {
  infoOpen.value = false
  nextTick(() => {
    infoBtnRef.value?.focus()
  })
}

function handleGlobalClick(event: MouseEvent): void {
  const target = event.target as HTMLElement | null
  if (!target?.closest('.valuation-summary__info-wrap')) {
    infoOpen.value = false
  }
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && infoOpen.value) {
    event.stopPropagation()
    closeInfo()
  }
}

onMounted(() => {
  document.addEventListener('click', handleGlobalClick)
  document.addEventListener('keydown', handleKeydown)
})

onBeforeUnmount(() => {
  document.removeEventListener('click', handleGlobalClick)
  document.removeEventListener('keydown', handleKeydown)
})

function amountClass(
  value: number | null | undefined,
  level: 'strong' | 'muted' = 'strong',
): string {
  if (value == null) return 'valuation-summary__empty-val'
  if (value === 0) return 'valuation-summary__flat-val'
  return valueStateClass(signedState(value), level)
}

function badgeToneClass(tone: ValuationSummaryView['badgeTone']): string {
  if (tone === 'info') return 'is-info'
  if (tone === 'warning') return 'is-warning'
  return ''
}
</script>

<template>
  <section
    class="valuation-summary shrink-0"
    :class="{ 'has-secondary': Boolean(view.secondary) }"
    aria-label="今日估值汇总"
  >
    <!-- 主位：今日变动核心读数 -->
    <div class="valuation-summary__primary">
      <div class="valuation-summary__head">
        <div class="valuation-summary__title-row">
          <span class="valuation-summary__label">{{ view.title }}</span>
          <span
            v-if="view.badge"
            class="inline-badge valuation-summary__badge"
            :class="badgeToneClass(view.badgeTone)"
          >{{ view.badge }}</span>
        </div>

        <div
          v-if="view.infoDetails.length"
          class="valuation-summary__info-wrap"
        >
          <button
            ref="infoBtnRef"
            type="button"
            class="valuation-summary__info-btn ui-press"
            :aria-expanded="infoOpen"
            aria-controls="valuation-summary-popover"
            aria-label="查看口径与净值日拆解"
            @click.stop="toggleInfo"
          >
            <Info
              class="h-3.5 w-3.5"
              :stroke-width="1.75"
            />
          </button>

          <div
            v-if="infoOpen"
            id="valuation-summary-popover"
            class="valuation-summary__popover"
            role="region"
            aria-label="收益口径说明"
          >
            <div class="valuation-summary__popover-body">
              <p
                v-for="(line, index) in view.infoDetails"
                :key="index"
              >
                {{ line }}
              </p>
            </div>
            <button
              type="button"
              class="valuation-summary__popover-close ui-press"
              aria-label="关闭说明"
              @click.stop="closeInfo"
            >
              <X
                class="h-3.5 w-3.5"
                :stroke-width="1.75"
              />
            </button>
          </div>
        </div>
      </div>

      <div
        class="valuation-summary__main-value font-numeric"
        :class="amountClass(view.amount, view.valueToneLevel)"
      >
        <span>{{ view.amount == null ? '—' : signedCompactMoney(view.amount) }}</span>
        <span
          v-if="view.ratePct != null"
          class="valuation-summary__subpct"
          :class="amountClass(view.ratePct, view.valueToneLevel)"
        >{{ formatPercent(view.ratePct) }}</span>
      </div>

      <p class="valuation-summary__hint">
        {{ view.hint }}
      </p>

      <!-- 手机端次位紧贴主卡底部显示，避免多占一块大卡片 -->
      <div
        v-if="view.secondary"
        class="valuation-summary__mobile-secondary font-numeric"
      >
        <span class="valuation-summary__mobile-sec-label">{{ view.secondary.label }}</span>
        <template v-if="view.secondary.kind === 'pending_estimate'">
          <span
            class="valuation-summary__mobile-sec-val"
            :class="amountClass(view.secondary.amount, 'muted')"
          >
            {{ view.secondary.amount == null ? '—' : signedCompactMoney(view.secondary.amount) }}
            <template v-if="view.secondary.ratePct != null">
              ({{ formatPercent(view.secondary.ratePct) }})
            </template>
          </span>
          <span class="valuation-summary__mobile-sec-hint">· {{ view.secondary.hint }}</span>
        </template>
        <template v-else>
          <span class="valuation-summary__mobile-sec-progress">{{ view.secondary.progressText }}</span>
          <span class="valuation-summary__mobile-sec-hint">· {{ view.secondary.hint }}</span>
        </template>
      </div>
    </div>

    <!-- 桌面端次位：按需展示未披露预估或今日新净值进度 -->
    <div
      v-if="view.secondary"
      class="valuation-summary__secondary valuation-summary__desktop-col"
    >
      <div class="valuation-summary__label">
        {{ view.secondary.label }}
      </div>
      <div
        v-if="view.secondary.kind === 'pending_estimate'"
        class="valuation-summary__col-value font-numeric"
        :class="amountClass(view.secondary.amount, 'muted')"
      >
        <span>{{ view.secondary.amount == null ? '—' : signedCompactMoney(view.secondary.amount) }}</span>
        <span
          v-if="view.secondary.ratePct != null"
          class="valuation-summary__col-subpct"
        >{{ formatPercent(view.secondary.ratePct) }}</span>
      </div>
      <div
        v-else
        class="valuation-summary__col-value valuation-summary__col-value--neutral font-numeric"
      >
        {{ view.secondary.progressText }}
      </div>
      <p class="valuation-summary__hint">
        {{ view.secondary.hint }}
      </p>
    </div>

    <!-- 桌面端账户底盘：持仓合计 + 持有收益 -->
    <div class="valuation-summary__anchor valuation-summary__desktop-col">
      <div class="valuation-summary__label">
        持仓合计
      </div>
      <div class="valuation-summary__col-value valuation-summary__col-value--neutral font-numeric">
        <span class="currency-symbol">¥</span>{{ formatCompactMoney(view.totalAmount) }}
      </div>
    </div>

    <div class="valuation-summary__anchor valuation-summary__desktop-col">
      <div class="valuation-summary__label">
        持有收益
      </div>
      <div
        class="valuation-summary__col-value font-numeric"
        :class="amountClass(view.holdingProfit, 'muted')"
      >
        {{ view.holdingProfit == null ? '—' : signedCompactMoney(view.holdingProfit) }}
      </div>
    </div>

    <!-- 手机端紧凑单行账户底盘 -->
    <div class="valuation-summary__mobile-anchors font-numeric">
      <span class="valuation-summary__mobile-anchor">
        <span class="valuation-summary__mobile-anchor-label">持仓合计</span>
        <span class="valuation-summary__mobile-anchor-val valuation-summary__col-value--neutral">¥{{ formatCompactMoney(view.totalAmount) }}</span>
      </span>
      <span class="valuation-summary__mobile-anchor">
        <span class="valuation-summary__mobile-anchor-label">持有</span>
        <span
          class="valuation-summary__mobile-anchor-val"
          :class="amountClass(view.holdingProfit, 'muted')"
        >{{ view.holdingProfit == null ? '—' : signedCompactMoney(view.holdingProfit) }}</span>
      </span>
    </div>
  </section>
</template>

<style scoped>
.valuation-summary {
  display: grid;
  grid-template-columns: minmax(280px, 1.8fr) minmax(145px, 0.9fr) minmax(145px, 0.9fr);
  align-items: start;
  padding: 2px 0 4px;
}

.valuation-summary.has-secondary {
  grid-template-columns: minmax(260px, 1.5fr) minmax(175px, 1fr) minmax(135px, 0.85fr) minmax(135px, 0.85fr);
}

.valuation-summary__primary {
  min-width: 0;
  padding-right: 24px;
}

.valuation-summary__desktop-col {
  min-width: 0;
  padding: 0 20px;
  border-left: 1px solid var(--border-subtle);
}

.valuation-summary__desktop-col:last-of-type {
  padding-right: 0;
}

.valuation-summary__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 4px;
}

.valuation-summary__title-row {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.valuation-summary__label {
  font-size: 12px;
  line-height: 18px;
  color: var(--text-secondary);
  white-space: nowrap;
}

.valuation-summary__badge {
  font-size: 11px;
  line-height: 16px;
  padding: 0 6px;
}

.valuation-summary__main-value {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 0 8px;
  font-size: clamp(26px, 2.3vw, 32px);
  font-weight: 600;
  line-height: 36px;
  letter-spacing: -0.02em;
}

.valuation-summary__subpct {
  font-size: 15px;
  font-weight: 500;
  line-height: 22px;
  letter-spacing: -0.01em;
}

.valuation-summary__col-value {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 0 6px;
  margin-top: 4px;
  font-size: 19px;
  font-weight: 560;
  line-height: 26px;
  letter-spacing: -0.015em;
}

.valuation-summary__col-value--neutral {
  color: var(--text-primary);
}

.valuation-summary__col-subpct {
  font-size: 13px;
  font-weight: 500;
}

.valuation-summary__empty-val {
  color: var(--text-tertiary);
}

.valuation-summary__flat-val {
  color: var(--color-flat);
}

.valuation-summary__hint {
  margin-top: 4px;
  font-size: 12px;
  line-height: 18px;
  color: var(--text-secondary);
}

.valuation-summary__info-wrap {
  position: relative;
  display: inline-flex;
  align-items: center;
}

.valuation-summary__info-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  margin: -3px -4px -3px 0;
  border-radius: var(--radius-control);
  color: var(--text-tertiary);
  cursor: pointer;
  transition: color var(--dur-micro) var(--ease-out), transform var(--dur-micro) var(--ease-on);
}

.valuation-summary__info-btn:hover,
.valuation-summary__info-btn:focus-visible {
  color: var(--text-primary);
}

.valuation-summary__popover {
  position: absolute;
  top: calc(100% + 6px);
  right: 0;
  z-index: 50;
  width: min(360px, 90vw);
  padding: 12px 14px;
  border-radius: var(--radius-panel);
  background: var(--bg-elevated);
  box-shadow: var(--shadow-overlay);
  display: flex;
  align-items: flex-start;
  gap: 8px;
}

.valuation-summary__popover-body {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
  line-height: 18px;
  color: var(--text-secondary);
}

.valuation-summary__popover-close {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 28px;
  min-height: 28px;
  border-radius: var(--radius-control);
  color: var(--text-tertiary);
  cursor: pointer;
  transition: color var(--dur-micro) var(--ease-out);
}

.valuation-summary__popover-close:hover,
.valuation-summary__popover-close:focus-visible {
  color: var(--text-primary);
}

.valuation-summary__mobile-secondary,
.valuation-summary__mobile-anchors {
  display: none;
}

/* 769px~1279px 桌面紧凑适配 */
@media (min-width: 769px) and (max-width: 1279px) {
  .valuation-summary__primary {
    padding-right: 16px;
  }

  .valuation-summary__desktop-col {
    padding: 0 14px;
  }

  .valuation-summary__main-value {
    font-size: 26px;
    line-height: 32px;
  }

  .valuation-summary__col-value {
    font-size: 17px;
    line-height: 24px;
  }
}

/* ≤768px 手机单主卡 + 单行底盘 */
@media (max-width: 768px) {
  .valuation-summary,
  .valuation-summary.has-secondary {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: 0;
    padding: 0;
    border-top: 1px solid var(--border-subtle);
    border-bottom: 1px solid var(--border-subtle);
  }

  .valuation-summary__desktop-col {
    display: none;
  }

  .valuation-summary__primary {
    padding: 5px 0 6px;
  }

  .valuation-summary__head {
    margin-bottom: 1px;
  }

  .valuation-summary__badge {
    font-size: 12px;
    line-height: 16px;
  }

  .valuation-summary__main-value {
    font-size: clamp(23px, 6.8vw, 26px);
    line-height: 30px;
  }

  .valuation-summary__subpct {
    font-size: 14px;
  }

  .valuation-summary__hint {
    margin-top: 1px;
    font-size: 12px;
    line-height: 16px;
  }

  .valuation-summary__info-btn {
    min-width: 44px;
    min-height: 44px;
    margin: -12px -10px -12px 0;
  }

  .valuation-summary__popover {
    width: calc(100vw - 32px);
    right: 0;
  }

  .valuation-summary__popover-close {
    min-width: 44px;
    min-height: 44px;
    margin: -8px -8px -8px 0;
  }

  .valuation-summary__mobile-secondary {
    display: flex;
    align-items: baseline;
    flex-wrap: wrap;
    gap: 2px 6px;
    margin-top: 6px;
    font-size: 13px;
    line-height: 18px;
  }

  .valuation-summary__mobile-sec-label {
    color: var(--text-secondary);
  }

  .valuation-summary__mobile-sec-val {
    font-weight: 520;
  }

  .valuation-summary__mobile-sec-progress {
    font-weight: 520;
    color: var(--text-primary);
  }

  .valuation-summary__mobile-sec-hint {
    font-size: 12px;
    color: var(--text-tertiary);
  }

  .valuation-summary__mobile-anchors {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 4px 12px;
    padding: 5px 0;
    border-top: 1px solid var(--border-subtle);
    font-size: 13px;
    line-height: 18px;
  }

  .valuation-summary__mobile-anchor {
    display: inline-flex;
    align-items: baseline;
    gap: 5px;
    min-width: 0;
  }

  .valuation-summary__mobile-anchor-label {
    font-size: 12px;
    color: var(--text-secondary);
  }

  .valuation-summary__mobile-anchor-val {
    font-weight: 520;
  }
}
</style>
