<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { AlertTriangle, ChevronDown, RefreshCw, Search, ArrowRightLeft } from '@lucide/vue'

import {
  fetchFundDossier,
  refreshFundDossier,
  searchFunds,
  syncFundDossiers,
} from '@/api/client'
import type {
  DossierProvenance,
  FundDossierResponse,
  FundSearchHit,
} from '@/api/types'
import Button from '@/components/ui/Button.vue'
import {
  formatDateTime,
  formatPercent,
  signedState,
  valueStateClass,
} from '@/shared/formatters'
import { useMessage } from '@/shared/toast'

const props = defineProps<{
  code: string
  isHeld: boolean
}>()

const emit = defineEmits<{
  'open-fund': [payload: { code: string; name: string }]
  'dossier-loaded': [dossier: FundDossierResponse]
}>()

const message = useMessage()
const dossier = ref<FundDossierResponse | null>(null)
const loading = ref(false)
const refreshing = ref(false)
const syncing = ref(false)
const error = ref<string | null>(null)
const selectedHorizonDays = ref<number>(365)
const extraCompareCodes = ref<string[]>([])

const compareQuery = ref('')
const compareSearching = ref(false)
const compareHits = ref<FundSearchHit[]>([])
const compareSearchError = ref<string | null>(null)
let compareTimer: ReturnType<typeof setTimeout> | null = null

onBeforeUnmount(() => {
  if (compareTimer) clearTimeout(compareTimer)
})

async function loadDossier(code: string, compareCodes: string[] = extraCompareCodes.value): Promise<void> {
  if (!code || code === 'CASH') {
    dossier.value = null
    error.value = null
    return
  }
  loading.value = dossier.value?.code !== code
  error.value = null
  try {
    const data = await fetchFundDossier(code, compareCodes)
    if (props.code !== code) return
    dossier.value = data
    emit('dossier-loaded', data)
  } catch (caught) {
    if (props.code !== code) return
    error.value = caught instanceof Error ? caught.message : '加载基金档案失败'
  } finally {
    if (props.code === code) loading.value = false
  }
}

async function doRefresh(): Promise<void> {
  if (!props.code || refreshing.value) return
  refreshing.value = true
  error.value = null
  try {
    const data = await refreshFundDossier(props.code, extraCompareCodes.value)
    if (props.code !== data.code) return
    dossier.value = data
    emit('dossier-loaded', data)
    message.success(data.stale_fallback ? '上游刷新失败，已保留原档案缓存' : '基金档案已刷新')
  } catch (caught) {
    const msg = caught instanceof Error ? caught.message : '刷新基金档案失败'
    error.value = msg
    message.error(msg)
  } finally {
    refreshing.value = false
  }
}

async function doSyncHoldingsDossiers(): Promise<void> {
  if (syncing.value) return
  syncing.value = true
  try {
    const res = await syncFundDossiers({ force: false })
    message.success(`已同步档案：更新 ${res.refreshed_count} 只，命中缓存 ${res.cached_count} 只${res.failed_count ? `，失败 ${res.failed_count} 只` : ''}`)
    await loadDossier(props.code, extraCompareCodes.value)
  } catch (caught) {
    message.error(caught instanceof Error ? caught.message : '同步持仓档案失败')
  } finally {
    syncing.value = false
  }
}

void loadDossier(props.code)

watch(compareQuery, (raw) => {
  if (compareTimer) clearTimeout(compareTimer)
  const key = raw.trim()
  compareSearchError.value = null
  if (key.length < 2) {
    compareHits.value = []
    compareSearching.value = false
    return
  }
  compareSearching.value = true
  compareTimer = setTimeout(async () => {
    try {
      const res = await searchFunds(key, 6)
      if (compareQuery.value.trim() !== key) return
      compareHits.value = res.items.filter((hit) => hit.code !== props.code)
    } catch (caught) {
      if (compareQuery.value.trim() !== key) return
      compareSearchError.value = caught instanceof Error ? caught.message : '搜索基金失败'
      compareHits.value = []
    } finally {
      if (compareQuery.value.trim() === key) compareSearching.value = false
    }
  }, 260)
})

function addCompareFund(hit: FundSearchHit): void {
  if (hit.code === props.code) return
  if (!extraCompareCodes.value.includes(hit.code)) {
    extraCompareCodes.value = [...extraCompareCodes.value.slice(-2), hit.code]
  }
  compareQuery.value = ''
  compareHits.value = []
  void loadDossier(props.code, extraCompareCodes.value)
}

const activeHorizon = computed(() => {
  const horizons = dossier.value?.share_class_comparison.horizons ?? []
  if (!horizons.length) return null
  return horizons.find((item) => item.days === selectedHorizonDays.value) ?? horizons[0] ?? null
})

const provenanceEntries = computed<Array<{ label: string; item: DossierProvenance }>>(() => {
  const d = dossier.value
  if (!d) return []
  return [
    { label: '基础概况', item: d.basic.provenance },
    { label: '费率与限额', item: d.fees.provenance },
    { label: '季报持仓与配置', item: d.holdings_disclosure.provenance },
    { label: '历史收益与回撤', item: d.performance_provenance },
    { label: '基金经理', item: d.managers_provenance },
  ]
})

function formatFeePct(val: number | null | undefined): string {
  if (val == null) return '—'
  return `${val.toFixed(2)}%`
}

function formatDrawdown(val: number | null | undefined): string {
  if (val == null) return '—'
  return `-${val.toFixed(2)}%`
}

function overlapToneClass(level: string): string {
  if (level === 'high') return 'is-warning'
  if (level === 'medium') return 'is-info'
  return ''
}
</script>

<template>
  <section
    class="dossier-root"
    aria-label="基金档案与查基金"
  >
    <div class="dossier-header">
      <div class="dossier-header__titles">
        <h3 class="dossier-section-title">
          基金档案与决策依据
        </h3>
        <div
          v-if="dossier"
          class="dossier-tags"
        >
          <span class="dossier-tag">{{ dossier.basic.fund_category_label }}</span>
          <span class="dossier-tag">{{ dossier.basic.share_class }}</span>
          <span class="dossier-tag">{{ dossier.basic.direction_label }}</span>
          <span
            v-if="dossier.basic.is_qdii"
            class="dossier-tag is-info"
          >QDII</span>
        </div>
      </div>
      <Button
        variant="ghost"
        size="sm"
        class="min-h-[44px] shrink-0"
        :loading="refreshing"
        @click="doRefresh"
      >
        <template #icon>
          <RefreshCw
            class="h-3.5 w-3.5"
            :stroke-width="1.75"
          />
        </template>
        刷新档案
      </Button>
    </div>

    <div
      v-if="loading && !dossier"
      class="skeleton skeleton--block loading-state [--skeleton-min-height:10rem]"
      role="status"
    >
      正在拉取基金档案、费率与季报持仓
    </div>

    <div
      v-else-if="error && !dossier"
      class="alert-banner alert-banner--error"
    >
      <AlertTriangle
        class="h-4 w-4 shrink-0"
        :stroke-width="1.75"
      />
      <span class="flex-1">{{ error }}</span>
      <button
        type="button"
        class="dossier-link-btn"
        @click="loadDossier(code)"
      >
        重试
      </button>
    </div>

    <template v-if="dossier">
      <div
        v-if="dossier.stale_fallback"
        class="alert-banner alert-banner--warn"
      >
        <AlertTriangle
          class="h-4 w-4 shrink-0"
          :stroke-width="1.75"
        />
        <span>最新档案刷新失败，当前展示缓存数据（拉取于 {{ formatDateTime(dossier.fetched_at, '—') }}）。</span>
      </div>

      <!-- 1. 按基金类型的核心评估指标 -->
      <div class="dossier-card">
        <div class="dossier-card__head">
          <h4 class="dossier-card__title">
            核心评估维度（{{ dossier.basic.fund_category_label }}）
          </h4>
          <span
            v-if="dossier.basic.fund_size_billion != null"
            class="dossier-card__meta font-numeric"
          >
            规模 {{ dossier.basic.fund_size_billion.toFixed(2) }} 亿
            <template v-if="dossier.basic.fund_size_date">（{{ dossier.basic.fund_size_date }}）</template>
          </span>
        </div>

        <!-- 指数基金 -->
        <div
          v-if="dossier.type_evaluation.index"
          class="dossier-kv-grid"
        >
          <div class="dossier-kv">
            <span class="dossier-kv__label">年化运作费</span>
            <span class="dossier-kv__value font-numeric">{{ formatFeePct(dossier.type_evaluation.index.total_annual_fee_pct) }}</span>
          </div>
          <div class="dossier-kv">
            <span class="dossier-kv__label">跟踪误差</span>
            <span class="dossier-kv__value font-numeric">
              {{ dossier.type_evaluation.index.tracking_error_pct != null ? `${dossier.type_evaluation.index.tracking_error_pct.toFixed(4)}%` : '未披露' }}
            </span>
          </div>
          <div class="dossier-kv">
            <span class="dossier-kv__label">标的指数</span>
            <span class="dossier-kv__value">
              {{ dossier.type_evaluation.index.index_name || dossier.basic.benchmark_name || '—' }}
              <template v-if="dossier.type_evaluation.index.index_code">（{{ dossier.type_evaluation.index.index_code }}）</template>
            </span>
          </div>
          <div
            v-if="dossier.type_evaluation.index.target_etf"
            class="dossier-kv"
          >
            <span class="dossier-kv__label">目标 ETF</span>
            <span class="dossier-kv__value font-numeric">
              {{ dossier.type_evaluation.index.target_etf.name }}（{{ dossier.type_evaluation.index.target_etf.code }}）
            </span>
          </div>
        </div>

        <!-- 主动基金 -->
        <div
          v-else-if="dossier.type_evaluation.active"
          class="dossier-stack"
        >
          <div
            v-for="(manager, index) in dossier.managers.length ? dossier.managers : [null]"
            :key="index"
            class="dossier-kv-grid"
          >
            <div class="dossier-kv">
              <span class="dossier-kv__label">现任基金经理</span>
              <span class="dossier-kv__value">
                {{ manager?.name || '未披露' }}
                <template v-if="manager?.start_date"> · {{ manager.start_date }} 起</template>
              </span>
            </div>
            <div class="dossier-kv">
              <span class="dossier-kv__label">任职年限 / 回报</span>
              <span class="dossier-kv__value font-numeric">
                {{ manager?.tenure_years != null ? `${manager.tenure_years.toFixed(1)} 年` : '—' }}
                <template v-if="manager?.tenure_return_pct != null">
                  · {{ formatPercent(manager.tenure_return_pct) }}
                </template>
              </span>
            </div>
          </div>
          <p class="dossier-note">
            <strong>风格稳定性：</strong>{{ dossier.type_evaluation.active.style_drift.label }}
            <template v-if="dossier.type_evaluation.active.style_drift.details">
              （{{ dossier.type_evaluation.active.style_drift.details }}）
            </template>
          </p>
          <p class="dossier-note">
            <strong>相对基准超额：</strong>{{ dossier.type_evaluation.active.excess_return_note }}
          </p>
        </div>

        <!-- 债券基金 -->
        <div
          v-else-if="dossier.type_evaluation.bond"
          class="dossier-stack"
        >
          <p class="dossier-note">
            <strong>久期线索：</strong>{{ dossier.type_evaluation.bond.duration_clue }}
          </p>
          <p class="dossier-note">
            <strong>信用与杠杆：</strong>{{ dossier.type_evaluation.bond.credit_risk_clue }}
          </p>
          <p class="dossier-subnote">
            {{ dossier.type_evaluation.bond.duration_boundary_note }}
          </p>
        </div>

        <!-- 黄金基金 -->
        <div
          v-else-if="dossier.type_evaluation.gold"
          class="dossier-stack"
        >
          <div class="dossier-kv-grid">
            <div class="dossier-kv">
              <span class="dossier-kv__label">跟踪误差</span>
              <span class="dossier-kv__value font-numeric">
                {{ dossier.type_evaluation.gold.tracking_error_pct != null ? `${dossier.type_evaluation.gold.tracking_error_pct.toFixed(4)}%` : '未披露' }}
              </span>
            </div>
            <div class="dossier-kv">
              <span class="dossier-kv__label">年化运作费</span>
              <span class="dossier-kv__value font-numeric">{{ formatFeePct(dossier.type_evaluation.gold.total_annual_fee_pct) }}</span>
            </div>
          </div>
          <p class="dossier-note">
            {{ dossier.type_evaluation.gold.spot_tracking_note }}
          </p>
        </div>

        <!-- QDII 叠加评估 -->
        <div
          v-if="dossier.type_evaluation.qdii"
          class="dossier-subbox"
        >
          <div class="dossier-subbox__title">
            QDII 汇率与限购
          </div>
          <div class="dossier-kv-grid">
            <div class="dossier-kv">
              <span class="dossier-kv__label">汇率敞口</span>
              <span class="dossier-kv__value">{{ dossier.type_evaluation.qdii.fx_exposure.join(' / ') }}</span>
            </div>
            <div class="dossier-kv">
              <span class="dossier-kv__label">申购状态与限额</span>
              <span class="dossier-kv__value font-numeric">
                {{ dossier.type_evaluation.qdii.purchase_status || '—' }}
                <template v-if="dossier.type_evaluation.qdii.daily_limit_text"> · {{ dossier.type_evaluation.qdii.daily_limit_text }}</template>
              </span>
            </div>
            <div
              v-if="dossier.type_evaluation.qdii.buy_confirm || dossier.type_evaluation.qdii.sell_confirm"
              class="dossier-kv"
            >
              <span class="dossier-kv__label">确认周期</span>
              <span class="dossier-kv__value font-numeric">
                买 {{ dossier.type_evaluation.qdii.buy_confirm || '—' }} / 卖 {{ dossier.type_evaluation.qdii.sell_confirm || '—' }}
              </span>
            </div>
          </div>
          <p class="dossier-subnote">
            {{ dossier.type_evaluation.qdii.fx_note }}
          </p>
        </div>
      </div>

      <!-- 2. 近 1 月至 3 年收益与最大回撤（官方净值复算） -->
      <div class="dossier-card">
        <div class="dossier-card__head">
          <h4 class="dossier-card__title">
            历史收益与最大回撤
          </h4>
          <span class="dossier-card__meta font-numeric">
            截至 {{ dossier.performance_provenance.data_date || '—' }}
          </span>
        </div>

        <div class="dossier-table-wrap">
          <table class="dossier-table font-numeric">
            <thead>
              <tr>
                <th class="text-left">
                  区间
                </th>
                <th class="text-right">
                  收益率
                </th>
                <th class="text-right">
                  最大回撤
                </th>
                <th class="text-right">
                  年化波动
                </th>
                <th class="text-left">
                  回撤高点 → 低点
                </th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="m in dossier.performance_metrics"
                :key="m.key"
              >
                <td class="text-left font-medium text-(--text-primary)">
                  {{ m.label }}
                </td>
                <template v-if="m.status === 'ok'">
                  <td
                    class="text-right"
                    :class="valueStateClass(signedState(m.return_pct))"
                  >
                    {{ formatPercent(m.return_pct) }}
                  </td>
                  <td class="text-right text-(--text-primary)">
                    {{ formatDrawdown(m.max_drawdown_pct) }}
                  </td>
                  <td class="text-right text-(--text-secondary)">
                    {{ m.annualized_volatility_pct != null ? `${m.annualized_volatility_pct.toFixed(2)}%` : '—' }}
                  </td>
                  <td class="text-left text-(--text-secondary)">
                    <template v-if="m.peak_date && m.trough_date">
                      {{ m.peak_date.slice(2) }} → {{ m.trough_date.slice(2) }}
                      <span v-if="m.recovered_date">（已修复）</span>
                      <span v-else>（未修复）</span>
                    </template>
                    <template v-else>
                      —
                    </template>
                  </td>
                </template>
                <td
                  v-else
                  colspan="4"
                  class="text-left text-(--text-tertiary)"
                >
                  {{ m.reason || '数据不足' }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="dossier-subnote">
          {{ dossier.performance_provenance.note }}
        </p>
      </div>

      <!-- 3. 费用结构与 A/C 份额选择 -->
      <div class="dossier-card">
        <div class="dossier-card__head">
          <h4 class="dossier-card__title">
            各项费用与 A / C 类选择
          </h4>
          <span class="dossier-card__meta font-numeric">
            年化合计 {{ formatFeePct(dossier.fees.total_annual_fee_pct) }}
          </span>
        </div>

        <div class="dossier-fee-strip font-numeric">
          <div class="dossier-fee-pill">
            <span class="dossier-kv__label">管理费</span>
            <span class="dossier-kv__value">{{ formatFeePct(dossier.fees.management_fee_pct) }}</span>
          </div>
          <div class="dossier-fee-pill">
            <span class="dossier-kv__label">托管费</span>
            <span class="dossier-kv__value">{{ formatFeePct(dossier.fees.custody_fee_pct) }}</span>
          </div>
          <div class="dossier-fee-pill">
            <span class="dossier-kv__label">销售服务费</span>
            <span class="dossier-kv__value">{{ formatFeePct(dossier.fees.sales_service_fee_pct) }}</span>
          </div>
        </div>

        <details class="dossier-details">
          <summary class="dossier-details__summary">
            <span>展开申购与赎回分档费率</span>
            <ChevronDown
              class="h-4 w-4 shrink-0"
              :stroke-width="1.75"
            />
          </summary>
          <div class="dossier-details__body">
            <div
              v-if="dossier.fees.purchase_tiers.length"
              class="dossier-tier-block"
            >
              <div class="dossier-tier-block__title">
                申购费率（公开原费率 / 渠道优惠参考）
              </div>
              <div
                v-for="(tier, idx) in dossier.fees.purchase_tiers"
                :key="`buy-${idx}`"
                class="dossier-tier-row font-numeric"
              >
                <span>{{ tier.condition }}</span>
                <span>
                  {{ tier.original_raw }}
                  <template v-if="tier.discount_ref_raw"> / 参考 {{ tier.discount_ref_raw }}</template>
                </span>
              </div>
            </div>
            <div
              v-if="dossier.fees.redemption_tiers.length"
              class="dossier-tier-block"
            >
              <div class="dossier-tier-block__title">
                赎回费率（按持有期限）
              </div>
              <div
                v-for="(tier, idx) in dossier.fees.redemption_tiers"
                :key="`sell-${idx}`"
                class="dossier-tier-row font-numeric"
              >
                <span>{{ tier.condition }}</span>
                <span>{{ tier.rate_raw }}</span>
              </div>
            </div>
            <p
              v-if="!dossier.fees.purchase_tiers.length && !dossier.fees.redemption_tiers.length"
              class="dossier-subnote"
            >
              暂未解析到分档费率明细，请核对基金招募说明书与支付宝下单页。
            </p>
          </div>
        </details>

        <!-- A/C 类预计持有期试算 -->
        <div
          v-if="dossier.share_class_comparison.status === 'ok' && dossier.share_class_comparison.horizons.length"
          class="dossier-subbox"
        >
          <div class="dossier-subbox__head">
            <span class="dossier-subbox__title">A 类 vs C 类按预计持有期试算</span>
            <button
              v-if="dossier.share_class_comparison.sibling"
              type="button"
              class="dossier-link-btn font-numeric"
              @click="emit('open-fund', {
                code: dossier.share_class_comparison.sibling.code,
                name: dossier.share_class_comparison.sibling.name,
              })"
            >
              <ArrowRightLeft
                class="h-3.5 w-3.5"
                :stroke-width="1.75"
              />
              看 {{ dossier.share_class_comparison.sibling.share_class }}（{{ dossier.share_class_comparison.sibling.code }}）
            </button>
          </div>

          <div
            class="dossier-horizon-tabs"
            role="tablist"
            aria-label="选择预计持有期"
          >
            <button
              v-for="h in dossier.share_class_comparison.horizons"
              :key="h.days"
              type="button"
              role="tab"
              class="dossier-horizon-tab ui-press font-numeric"
              :class="activeHorizon?.days === h.days ? 'is-active' : ''"
              :aria-selected="activeHorizon?.days === h.days"
              @click="selectedHorizonDays = h.days"
            >
              {{ h.label }}
            </button>
          </div>

          <div
            v-if="activeHorizon"
            class="dossier-kv-grid font-numeric"
          >
            <div class="dossier-kv">
              <span class="dossier-kv__label">A 类估算总费（参考折扣 / 原费率）</span>
              <span class="dossier-kv__value">
                {{ activeHorizon.a_total_discount_pct.toFixed(2) }}% / {{ activeHorizon.a_total_original_pct.toFixed(2) }}%
              </span>
            </div>
            <div class="dossier-kv">
              <span class="dossier-kv__label">C 类估算总费</span>
              <span class="dossier-kv__value">
                {{ activeHorizon.c_total_pct.toFixed(2) }}%
              </span>
            </div>
          </div>

          <p
            v-if="activeHorizon"
            class="dossier-note"
          >
            {{ activeHorizon.favored_discount === 'tie'
              ? '按参考折扣估算，所选持有期两类总费接近。'
              : `按参考折扣估算，所选持有期 ${activeHorizon.favored_discount === 'A类' ? 'A 类' : 'C 类'} 总费较低。` }}
            <template v-if="dossier.share_class_comparison.breakeven_days_discount != null">
              {{ dossier.share_class_comparison.summary }}
            </template>
          </p>
        </div>
        <p
          v-else-if="dossier.share_class_comparison.reason"
          class="dossier-subnote"
        >
          {{ dossier.share_class_comparison.reason }}
        </p>
        <p class="dossier-subnote">
          {{ dossier.fees.notice }}
        </p>
      </div>

      <!-- 4. 季报前十大持仓、资产与地区配置 -->
      <div class="dossier-card">
        <div class="dossier-card__head">
          <h4 class="dossier-card__title">
            投向、资产配置与季报重仓
          </h4>
          <span class="dossier-card__meta font-numeric">
            报告期 {{ dossier.holdings_disclosure.report_period || '未披露' }}
          </span>
        </div>

        <div
          v-if="dossier.holdings_disclosure.asset_allocation"
          class="dossier-fee-strip font-numeric"
        >
          <div class="dossier-fee-pill">
            <span class="dossier-kv__label">股票</span>
            <span class="dossier-kv__value">{{ formatFeePct(dossier.holdings_disclosure.asset_allocation.stock_pct) }}</span>
          </div>
          <div class="dossier-fee-pill">
            <span class="dossier-kv__label">债券</span>
            <span class="dossier-kv__value">{{ formatFeePct(dossier.holdings_disclosure.asset_allocation.bond_pct) }}</span>
          </div>
          <div class="dossier-fee-pill">
            <span class="dossier-kv__label">现金</span>
            <span class="dossier-kv__value">{{ formatFeePct(dossier.holdings_disclosure.asset_allocation.cash_pct) }}</span>
          </div>
          <div
            v-if="dossier.holdings_disclosure.asset_allocation.fund_pct != null"
            class="dossier-fee-pill"
          >
            <span class="dossier-kv__label">基金/ETF</span>
            <span class="dossier-kv__value">{{ formatFeePct(dossier.holdings_disclosure.asset_allocation.fund_pct) }}</span>
          </div>
        </div>

        <div
          v-if="dossier.holdings_disclosure.region_allocation"
          class="dossier-subbox"
        >
          <div class="dossier-subbox__title">
            地区配置口径
          </div>
          <div
            v-if="dossier.holdings_disclosure.region_allocation.top10_market_breakdown.length"
            class="dossier-tags font-numeric"
          >
            <span
              v-for="item in dossier.holdings_disclosure.region_allocation.top10_market_breakdown"
              :key="item.region"
              class="dossier-tag"
            >
              {{ item.region }} {{ item.top10_weight_pct.toFixed(2) }}%
            </span>
          </div>
          <p class="dossier-subnote">
            {{ dossier.holdings_disclosure.region_allocation.note }}
          </p>
        </div>

        <div
          v-if="dossier.holdings_disclosure.top_industries.length"
          class="dossier-stack"
        >
          <div class="dossier-tier-block__title">
            前五大行业（{{ dossier.holdings_disclosure.industry_report_period || dossier.holdings_disclosure.report_period || '季报' }}）
          </div>
          <div class="dossier-tags font-numeric">
            <span
              v-for="ind in dossier.holdings_disclosure.top_industries.slice(0, 5)"
              :key="ind.name"
              class="dossier-tag"
            >
              {{ ind.name }} {{ ind.weight_pct.toFixed(2) }}%
            </span>
          </div>
        </div>

        <div
          v-if="dossier.holdings_disclosure.top_stocks.length"
          class="dossier-stack"
        >
          <div class="dossier-tier-block__title font-numeric">
            前十大重仓股（合计 {{ dossier.holdings_disclosure.top_stocks_weight_sum_pct != null ? `${dossier.holdings_disclosure.top_stocks_weight_sum_pct.toFixed(2)}%` : '—' }}）
            <template v-if="dossier.holdings_disclosure.etf_penetration?.penetrated">
              · 穿透目标 ETF {{ dossier.holdings_disclosure.etf_penetration.name }}（{{ dossier.holdings_disclosure.etf_penetration.code }}）
            </template>
          </div>
          <div class="dossier-holdings-list font-numeric">
            <div
              v-for="stock in dossier.holdings_disclosure.top_stocks"
              :key="`${stock.code}-${stock.name}`"
              class="dossier-holdings-row"
            >
              <span class="dossier-holdings-row__name">
                {{ stock.name }}
                <span class="dossier-holdings-row__meta">{{ stock.code }} · {{ stock.market }}</span>
              </span>
              <span class="dossier-holdings-row__val">{{ stock.weight_pct != null ? `${stock.weight_pct.toFixed(2)}%` : '—' }}</span>
            </div>
          </div>
        </div>

        <div
          v-if="dossier.holdings_disclosure.top_bonds.length"
          class="dossier-stack"
        >
          <div class="dossier-tier-block__title">
            前五大重仓债券
          </div>
          <div class="dossier-holdings-list font-numeric">
            <div
              v-for="bond in dossier.holdings_disclosure.top_bonds"
              :key="`${bond.code}-${bond.name}`"
              class="dossier-holdings-row"
            >
              <span class="dossier-holdings-row__name">
                {{ bond.name }}
                <span class="dossier-holdings-row__meta">{{ bond.code }}</span>
              </span>
              <span class="dossier-holdings-row__val">{{ bond.weight_pct != null ? `${bond.weight_pct.toFixed(2)}%` : '—' }}</span>
            </div>
          </div>
        </div>

        <p
          v-if="!dossier.holdings_disclosure.top_stocks.length && !dossier.holdings_disclosure.top_bonds.length"
          class="dossier-subnote"
        >
          最新季报暂无股票或债券前十大持仓明细（例如黄金现货 ETF 联接主要持有黄金现货合约／目标 ETF）。
        </p>
      </div>

      <!-- 5. 与已有持仓的重叠检查 -->
      <div class="dossier-card">
        <div class="dossier-card__head">
          <h4 class="dossier-card__title">
            与已有持仓重叠检查
          </h4>
          <span
            class="dossier-tag"
            :class="overlapToneClass(dossier.overlap.overall_level)"
          >
            {{ dossier.overlap.overall_label }}
          </span>
        </div>

        <div
          v-if="dossier.overlap.missing_dossier_count > 0"
          class="dossier-sync-bar"
        >
          <span class="dossier-subnote">
            当前有 {{ dossier.overlap.missing_dossier_count }} 只持仓尚未缓存季报档案，补齐后可完整核对重仓股重合。
          </span>
          <Button
            variant="outline"
            size="sm"
            class="min-h-[44px] shrink-0"
            :loading="syncing"
            @click="doSyncHoldingsDossiers"
          >
            补齐持仓档案
          </Button>
        </div>

        <div
          v-if="dossier.overlap.matches.length"
          class="dossier-overlap-list"
        >
          <article
            v-for="match in dossier.overlap.matches"
            :key="match.code"
            class="dossier-overlap-item"
          >
            <div class="dossier-overlap-item__head">
              <button
                type="button"
                class="dossier-overlap-item__name"
                @click="emit('open-fund', { code: match.code, name: match.name })"
              >
                {{ match.name }}（{{ match.code }}）
              </button>
              <span
                class="dossier-tag"
                :class="overlapToneClass(match.level)"
              >{{ match.level_label }}</span>
            </div>
            <p class="dossier-note">
              {{ match.reasons.join('；') }}
              <template v-if="match.shared_stock_weight_est_pct != null">
                （前十大重合权重下限约 {{ match.shared_stock_weight_est_pct.toFixed(2) }}%）
              </template>
            </p>
            <div
              v-if="match.shared_stocks.length"
              class="dossier-tags font-numeric"
            >
              <span
                v-for="s in match.shared_stocks.slice(0, 6)"
                :key="s.code || s.name"
                class="dossier-tag"
              >
                {{ s.name }} {{ s.target_weight_pct ?? '—' }}% / {{ s.holding_weight_pct ?? '—' }}%
              </span>
            </div>
            <p
              v-if="match.report_period_mismatch"
              class="dossier-warn-text"
            >
              注意：两只基金最新季报报告期不同（{{ match.target_report_period }} vs {{ match.holding_report_period }}）。
            </p>
          </article>
        </div>
        <p
          v-else
          class="dossier-subnote"
        >
          已核对 {{ dossier.overlap.checked_holding_count }} 只其他持仓，未发现同指数、同基准或前十大重仓明显重合。
        </p>
        <p class="dossier-subnote">
          {{ dossier.overlap.basis_note }}
        </p>
      </div>

      <!-- 6. 同方向比较（加仓原有 vs 换一只） -->
      <div class="dossier-card">
        <div class="dossier-card__head">
          <h4 class="dossier-card__title">
            {{ dossier.peer_comparison.direction_key === 'other'
              ? '基金横向比较'
              : `同方向比较（${dossier.peer_comparison.direction_label}）` }}
          </h4>
          <span class="dossier-card__meta">
            重点：{{ dossier.peer_comparison.metric_focus.slice(0, 3).join(' · ') }}
          </span>
        </div>

        <ul
          v-if="dossier.peer_comparison.takeaways.length"
          class="dossier-takeaways"
        >
          <li
            v-for="(note, idx) in dossier.peer_comparison.takeaways"
            :key="idx"
          >
            {{ note }}
          </li>
        </ul>

        <!-- 添加任意基金加入对比 -->
        <div class="dossier-compare-add">
          <div class="dossier-compare-input-wrap">
            <Search
              class="h-3.5 w-3.5 text-(--text-tertiary) shrink-0"
              :stroke-width="1.75"
            />
            <input
              v-model="compareQuery"
              type="text"
              class="dossier-compare-input"
              placeholder="输入代码或名称添加同方向基金对比"
              aria-label="添加对比基金"
            >
          </div>
          <div
            v-if="compareSearching"
            class="dossier-subnote"
          >
            正在搜索基金…
          </div>
          <div
            v-else-if="compareSearchError"
            class="dossier-warn-text"
          >
            {{ compareSearchError }}
          </div>
          <div
            v-else-if="compareHits.length"
            class="dossier-compare-hits"
          >
            <button
              v-for="hit in compareHits"
              :key="hit.code"
              type="button"
              class="dossier-compare-hit ui-press"
              @click="addCompareFund(hit)"
            >
              <span class="truncate">{{ hit.name }}</span>
              <span class="font-numeric text-(--text-tertiary) shrink-0">{{ hit.code }} · 加入对比</span>
            </button>
          </div>
        </div>

        <div
          v-if="dossier.peer_comparison.items.length"
          class="dossier-table-wrap"
        >
          <table class="dossier-table font-numeric">
            <thead>
              <tr>
                <th class="text-left">
                  基金
                </th>
                <th class="text-right">
                  年化费
                </th>
                <th
                  v-if="dossier.peer_comparison.fund_category === 'index' || dossier.peer_comparison.fund_category === 'gold'"
                  class="text-right"
                >
                  跟踪误差
                </th>
                <th
                  v-if="dossier.peer_comparison.fund_category === 'active'"
                  class="text-left"
                >
                  首位经理/年限
                </th>
                <th class="text-right">
                  规模(亿)
                </th>
                <th class="text-right">
                  近1年
                </th>
                <th class="text-right">
                  1年回撤
                </th>
                <th
                  v-if="dossier.peer_comparison.is_qdii"
                  class="text-left"
                >
                  限购
                </th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="peer in dossier.peer_comparison.items"
                :key="peer.code"
                :class="peer.is_target ? 'is-target-row' : ''"
              >
                <td class="text-left">
                  <button
                    type="button"
                    class="dossier-peer-btn"
                    @click="emit('open-fund', { code: peer.code, name: peer.name })"
                  >
                    <span class="dossier-peer-btn__name">{{ peer.name }}</span>
                    <span class="dossier-peer-btn__sub">
                      {{ peer.code }}
                      <template v-if="peer.is_target"> · 当前</template>
                      <template v-else-if="peer.is_held"> · 已持有</template>
                      <template v-else> · 未持有</template>
                    </span>
                  </button>
                </td>
                <td class="text-right">
                  {{ formatFeePct(peer.total_annual_fee_pct) }}
                </td>
                <td
                  v-if="dossier.peer_comparison.fund_category === 'index' || dossier.peer_comparison.fund_category === 'gold'"
                  class="text-right"
                >
                  {{ peer.tracking_error_pct != null ? `${peer.tracking_error_pct.toFixed(4)}%` : '—' }}
                </td>
                <td
                  v-if="dossier.peer_comparison.fund_category === 'active'"
                  class="text-left"
                >
                  {{ peer.manager_name || '—' }}
                  <template v-if="peer.manager_tenure_years != null">
                    · {{ peer.manager_tenure_years.toFixed(1) }}年
                  </template>
                </td>
                <td class="text-right">
                  {{ peer.fund_size_billion != null ? peer.fund_size_billion.toFixed(2) : '—' }}
                </td>
                <td
                  class="text-right"
                  :class="valueStateClass(signedState(peer.return_1y_pct))"
                >
                  {{ formatPercent(peer.return_1y_pct) }}
                </td>
                <td class="text-right">
                  {{ formatDrawdown(peer.max_drawdown_1y_pct) }}
                </td>
                <td
                  v-if="dossier.peer_comparison.is_qdii"
                  class="text-left text-(--text-secondary)"
                >
                  {{ peer.daily_limit_text || peer.purchase_status || '—' }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <!-- 7. 出处与资料日期（可展开，补齐 A7） -->
      <details class="dossier-details dossier-details--card">
        <summary class="dossier-details__summary">
          <span>资料来源与日期（共 {{ provenanceEntries.length }} 项可核对）</span>
          <ChevronDown
            class="h-4 w-4 shrink-0"
            :stroke-width="1.75"
          />
        </summary>
        <div class="dossier-details__body">
          <div
            v-for="entry in provenanceEntries"
            :key="entry.label"
            class="dossier-prov-row"
          >
            <div class="dossier-prov-row__head">
              <span class="dossier-prov-row__label">{{ entry.label }}</span>
              <span class="font-numeric text-(--text-secondary)">
                资料日 {{ entry.item.data_date || '未知' }} · 抓取 {{ formatDateTime(entry.item.fetched_at, '—') }}
              </span>
            </div>
            <div class="dossier-prov-row__source">
              <span>{{ entry.item.source }}</span>
              <a
                v-if="entry.item.source_url"
                :href="entry.item.source_url"
                target="_blank"
                rel="noopener noreferrer"
                class="dossier-ext-link"
              >
                原文链接
              </a>
            </div>
            <p
              v-if="entry.item.note"
              class="dossier-subnote"
            >
              {{ entry.item.note }}
            </p>
          </div>
        </div>
      </details>
    </template>
  </section>
</template>

<style scoped>
.dossier-root {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

.dossier-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.dossier-header__titles {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.dossier-section-title {
  margin: 0;
  font-size: 15px;
  font-weight: 500;
  color: var(--text-primary);
}

.dossier-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.dossier-tag {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--bg-elevated);
  color: var(--text-secondary);
  font-size: 12px;
  line-height: 18px;
}

.dossier-tag.is-info {
  color: var(--status-live);
}

.dossier-tag.is-warning {
  color: var(--status-warning);
}

.dossier-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
  border-radius: var(--radius-control);
  background: var(--bg-elevated);
  min-width: 0;
}

.dossier-card__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 4px 10px;
}

.dossier-card__title {
  margin: 0;
  font-size: 14px;
  font-weight: 500;
  color: var(--text-primary);
}

.dossier-card__meta {
  font-size: 12px;
  color: var(--text-secondary);
}

.dossier-kv-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.dossier-kv {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  min-width: 0;
}

.dossier-kv__label {
  font-size: 12px;
  color: var(--text-secondary);
}

.dossier-kv__value {
  font-size: 13px;
  font-weight: 500;
  color: var(--text-primary);
  word-break: break-word;
}

.dossier-stack {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.dossier-note {
  margin: 0;
  font-size: 13px;
  line-height: 20px;
  color: var(--text-primary);
}

.dossier-subnote {
  margin: 0;
  font-size: 12px;
  line-height: 18px;
  color: var(--text-secondary);
}

.dossier-warn-text {
  margin: 0;
  font-size: 12px;
  line-height: 18px;
  color: var(--status-warning);
}

.dossier-subbox {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
}

.dossier-subbox__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px;
}

.dossier-subbox__title {
  font-size: 13px;
  font-weight: 500;
  color: var(--text-primary);
}

.dossier-fee-strip {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.dossier-fee-pill {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
}

.dossier-table-wrap {
  width: 100%;
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
}

.dossier-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
  line-height: 18px;
}

.dossier-table th,
.dossier-table td {
  padding: 7px 6px;
  border-bottom: 1px solid var(--border-subtle);
  white-space: nowrap;
}

.dossier-table th {
  color: var(--text-secondary);
  font-weight: 500;
}

.dossier-table tr:last-child td {
  border-bottom: 0;
}

.dossier-table tr.is-target-row {
  background: var(--bg-surface-hover);
}

.dossier-details {
  border-radius: var(--radius-control);
  background: var(--bg-surface);
}

.dossier-details--card {
  background: var(--bg-elevated);
}

.dossier-details__summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 44px;
  padding: 0 12px;
  font-size: 13px;
  color: var(--text-primary);
  cursor: pointer;
  list-style: none;
  touch-action: manipulation;
}

.dossier-details__summary::-webkit-details-marker {
  display: none;
}

.dossier-details__body {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 0 12px 12px;
}

.dossier-tier-block {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.dossier-tier-block__title {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-secondary);
}

.dossier-tier-row,
.dossier-holdings-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  padding: 4px 0;
  border-bottom: 1px solid var(--border-subtle);
  font-size: 12px;
  line-height: 18px;
}

.dossier-tier-row:last-child,
.dossier-holdings-row:last-child {
  border-bottom: 0;
}

.dossier-holdings-list {
  display: flex;
  flex-direction: column;
}

.dossier-holdings-row__name {
  min-width: 0;
  color: var(--text-primary);
}

.dossier-holdings-row__meta {
  margin-left: 6px;
  color: var(--text-tertiary);
}

.dossier-holdings-row__val {
  flex-shrink: 0;
  color: var(--text-primary);
  font-weight: 500;
}

.dossier-horizon-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.dossier-horizon-tab {
  min-height: 44px;
  min-width: 44px;
  padding: 0 10px;
  border-radius: 999px;
  background: var(--bg-elevated);
  color: var(--text-secondary);
  font-size: 12px;
  cursor: pointer;
  touch-action: manipulation;
}

.dossier-horizon-tab.is-active {
  background: var(--bg-surface-hover);
  color: var(--text-primary);
  font-weight: 600;
}

.dossier-link-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 44px;
  padding: 0 8px;
  border-radius: var(--radius-control);
  color: var(--text-primary);
  font-size: 12px;
  cursor: pointer;
  touch-action: manipulation;
}

.dossier-link-btn:hover {
  background: var(--bg-surface-hover);
}

.dossier-sync-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 8px 10px;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
}

.dossier-overlap-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dossier-overlap-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
}

.dossier-overlap-item__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.dossier-overlap-item__name {
  min-height: 44px;
  padding: 0;
  text-align: left;
  font-size: 13px;
  font-weight: 500;
  color: var(--text-primary);
  cursor: pointer;
  touch-action: manipulation;
}

.dossier-overlap-item__name:hover {
  text-decoration: underline;
}

.dossier-takeaways {
  margin: 0;
  padding-left: 16px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  line-height: 18px;
  color: var(--text-secondary);
}

.dossier-compare-add {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.dossier-compare-input-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 44px;
  padding: 0 10px;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
}

.dossier-compare-input {
  flex: 1;
  min-width: 0;
  background: transparent;
  border: 0;
  color: var(--text-primary);
  font-size: 13px;
  outline: none;
}

.dossier-compare-hits {
  display: flex;
  flex-direction: column;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  overflow: hidden;
}

.dossier-compare-hit {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 44px;
  padding: 0 10px;
  font-size: 12px;
  color: var(--text-primary);
  text-align: left;
  border-bottom: 1px solid var(--border-subtle);
  cursor: pointer;
  touch-action: manipulation;
}

.dossier-compare-hit:last-child {
  border-bottom: 0;
}

.dossier-compare-hit:hover {
  background: var(--bg-surface-hover);
}

.dossier-peer-btn {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  min-height: 44px;
  justify-content: center;
  padding: 2px 0;
  text-align: left;
  color: var(--text-primary);
  cursor: pointer;
  touch-action: manipulation;
}

.dossier-peer-btn:hover .dossier-peer-btn__name {
  text-decoration: underline;
}

.dossier-peer-btn__name {
  font-size: 12px;
  font-weight: 500;
  max-width: 140px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.dossier-peer-btn__sub {
  font-size: 12px;
  color: var(--text-tertiary);
}

.dossier-prov-row {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-top: 8px;
  border-top: 1px solid var(--border-subtle);
  font-size: 12px;
}

.dossier-prov-row:first-child {
  padding-top: 0;
  border-top: 0;
}

.dossier-prov-row__head,
.dossier-prov-row__source {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 4px 10px;
}

.dossier-prov-row__label {
  font-weight: 500;
  color: var(--text-primary);
}

.dossier-prov-row__source {
  color: var(--text-secondary);
}

.dossier-ext-link {
  display: inline-flex;
  align-items: center;
  min-height: 44px;
  color: var(--text-primary);
  text-decoration: underline;
}

:root:not([data-theme="dark"]) .dossier-card,
:root:not([data-theme="dark"]) .dossier-details--card,
:root:not([data-theme="dark"]) .dossier-tag {
  background: var(--bg-canvas);
}

:root:not([data-theme="dark"]) .dossier-kv,
:root:not([data-theme="dark"]) .dossier-subbox,
:root:not([data-theme="dark"]) .dossier-fee-pill,
:root:not([data-theme="dark"]) .dossier-details,
:root:not([data-theme="dark"]) .dossier-sync-bar,
:root:not([data-theme="dark"]) .dossier-overlap-item,
:root:not([data-theme="dark"]) .dossier-compare-input-wrap,
:root:not([data-theme="dark"]) .dossier-compare-hits {
  background: var(--bg-surface);
}

@media (max-width: 768px) {
  .dossier-root {
    padding-top: 20px;
    border-top: 1px solid var(--border-subtle);
  }

  .dossier-kv-grid {
    grid-template-columns: 1fr;
  }
}
</style>
