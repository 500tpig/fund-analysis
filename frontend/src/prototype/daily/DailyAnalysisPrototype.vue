<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import {
  AlertCircle,
  FileJson,
  Moon,
  RefreshCw,
  Sun,
  Upload,
} from '@lucide/vue'
import { useTheme } from '@/shared/theme'
import AllocationBulletChart from './components/AllocationBulletChart.vue'
import AiAnalysisPanel from './components/AiAnalysisPanel.vue'
import ContributionChart from './components/ContributionChart.vue'
import EventsTimeline from './components/EventsTimeline.vue'
import FundSnapshotSheet from './components/FundSnapshotSheet.vue'
import MarketPanorama from './components/MarketPanorama.vue'
import SummaryBand from './components/SummaryBand.vue'
import TasksChecklist from './components/TasksChecklist.vue'
import {
  buildHoldingsMap,
  computeAllocationRows,
  computeContributionBatches,
  computeHoldingsSummary,
  computePortfolioLimits,
  computeRulesHealth,
  groupMarketQuotes,
  validateDailyReport,
} from './reportModel'
import type { DailyReport, DevReportMeta } from './types'

const { theme, toggleTheme } = useTheme()

const report = ref<DailyReport | null>(null)
const loading = ref(false)
const loadErrors = ref<string[]>([])
const sourceLabel = ref('')
const availableDevReports = ref<DevReportMeta[]>([])
const selectedDevReportId = ref('')
const selectedFundCode = ref<string | null>(null)
const completedTaskIds = ref<Set<string>>(new Set())
const tasksHighlighted = ref(false)
const isDraggingFile = ref(false)
const fileInputRef = ref<HTMLInputElement | null>(null)

const holdingsMap = computed(() =>
  report.value ? buildHoldingsMap(report.value.account.holdings) : new Map(),
)

const holdingsSummary = computed(() =>
  report.value ? computeHoldingsSummary(report.value) : null,
)

const contributionBatches = computed(() =>
  report.value ? computeContributionBatches(report.value) : [],
)

const allocationRows = computed(() =>
  report.value ? computeAllocationRows(report.value) : [],
)

const portfolioLimits = computed(() =>
  report.value ? computePortfolioLimits(report.value) : null,
)

const rulesHealth = computed(() =>
  report.value ? computeRulesHealth(report.value) : null,
)

const marketGroups = computed(() =>
  report.value ? groupMarketQuotes(report.value) : [],
)

function applyRawPayload(raw: unknown, label: string): void {
  const result = validateDailyReport(raw)
  if (!result.ok || !result.data) {
    loadErrors.value = result.errors
    return
  }
  loadErrors.value = []
  report.value = result.data
  sourceLabel.value = label
  completedTaskIds.value = new Set()
  selectedFundCode.value = null
}

async function loadDevReportById(id: string): Promise<void> {
  if (!id) return
  loading.value = true
  loadErrors.value = []
  try {
    const response = await fetch(`/__dev/daily-reports/${encodeURIComponent(id)}`, {
      cache: 'no-store',
    })
    if (!response.ok) {
      loadErrors.value = [`读取本地日报失败（HTTP ${response.status}）`]
      return
    }
    const json: unknown = await response.json()
    selectedDevReportId.value = id
    applyRawPayload(json, `本地目录 · ${id}/report.json`)
  } catch (err) {
    loadErrors.value = [err instanceof Error ? `读取失败：${err.message}` : '无法读取本地日报 JSON']
  } finally {
    loading.value = false
  }
}

async function discoverDevReports(): Promise<void> {
  loading.value = true
  loadErrors.value = []
  try {
    const response = await fetch('/__dev/daily-reports', { cache: 'no-store' })
    if (!response.ok) {
      availableDevReports.value = []
      return
    }
    const data = (await response.json()) as { reports?: DevReportMeta[] }
    const list = Array.isArray(data.reports) ? data.reports : []
    availableDevReports.value = list
    if (list.length > 0) {
      const targetId =
        list.some((item) => item.id === selectedDevReportId.value)
          ? selectedDevReportId.value
          : list[0].id
      await loadDevReportById(targetId)
    }
  } catch {
    availableDevReports.value = []
  } finally {
    loading.value = false
  }
}

async function handleJsonFile(file: File): Promise<void> {
  loading.value = true
  loadErrors.value = []
  try {
    const text = await file.text()
    const parsed: unknown = JSON.parse(text)
    applyRawPayload(parsed, `本地文件 · ${file.name}`)
  } catch (err) {
    loadErrors.value = [
      err instanceof Error ? `JSON 解析失败：${err.message}` : '文件不是合法的 JSON 格式',
    ]
  } finally {
    loading.value = false
  }
}

function onFileSelected(event: Event): void {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (file) {
    void handleJsonFile(file)
  }
  input.value = ''
}

function triggerFilePicker(): void {
  fileInputRef.value?.click()
}

function onDragOver(event: DragEvent): void {
  event.preventDefault()
  isDraggingFile.value = true
}

function onDragLeave(event: DragEvent): void {
  if (event.currentTarget === event.target) {
    isDraggingFile.value = false
  }
}

function onDrop(event: DragEvent): void {
  event.preventDefault()
  isDraggingFile.value = false
  const file = event.dataTransfer?.files?.[0]
  if (file) {
    void handleJsonFile(file)
  }
}

function toggleTask(id: string): void {
  const next = new Set(completedTaskIds.value)
  if (next.has(id)) {
    next.delete(id)
  } else {
    next.add(id)
  }
  completedTaskIds.value = next
}

function resetTasks(): void {
  completedTaskIds.value = new Set()
}

function jumpToTasks(): void {
  const el = document.getElementById('tasks-section')
  if (!el) return
  el.scrollIntoView({ behavior: 'smooth', block: 'start' })
  tasksHighlighted.value = true
  window.setTimeout(() => {
    tasksHighlighted.value = false
  }, 1600)
}

function jumpToContribution(): void {
  const el = document.getElementById('contribution-section')
  el?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function jumpToAllocation(): void {
  const el = document.getElementById('allocation-section')
  el?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function reloadCurrentSource(): void {
  if (selectedDevReportId.value) {
    void loadDevReportById(selectedDevReportId.value)
  } else {
    void discoverDevReports()
  }
}

onMounted(() => {
  void discoverDevReports()
})
</script>

<template>
  <div
    class="proto-shell"
    :class="{ 'is-dragging': isDraggingFile }"
    @dragover="onDragOver"
    @dragleave="onDragLeave"
    @drop="onDrop"
  >
    <a
      href="#daily-main"
      class="skip-link"
    >跳到主要内容</a>

    <!-- 顶栏：产品身份、报告日期、本地数据加载与明暗主题切换 -->
    <header class="topbar">
      <div class="topbar__inner">
        <div class="topbar__brand">
          <div
            class="brand-mark"
            aria-hidden="true"
          >
            <span />
            <span />
            <span />
          </div>
          <div class="topbar__titles">
            <div class="topbar__title-row">
              <h1 class="topbar__title">
                每日投资分析
              </h1>
              <span class="proto-badge">本地原型</span>
            </div>
            <p
              v-if="sourceLabel"
              class="topbar__source font-numeric"
            >
              数据源：{{ sourceLabel }}
            </p>
          </div>
        </div>

        <div class="topbar__controls">
          <select
            v-if="availableDevReports.length > 1"
            v-model="selectedDevReportId"
            class="ctrl-select font-numeric"
            aria-label="选择本地日报"
            @change="loadDevReportById(selectedDevReportId)"
          >
            <option
              v-for="item in availableDevReports"
              :key="item.id"
              :value="item.id"
            >
              {{ item.reportDate }}（{{ item.id }}）
            </option>
          </select>

          <button
            v-if="availableDevReports.length > 0"
            type="button"
            class="ctrl-btn"
            :disabled="loading"
            title="从本地磁盘重新读取当前 report.json"
            @click="reloadCurrentSource"
          >
            <RefreshCw
              class="h-3.5 w-3.5 shrink-0"
              :class="{ 'animate-spin': loading }"
              :stroke-width="1.8"
              aria-hidden="true"
            />
            <span>重新读取</span>
          </button>

          <button
            type="button"
            class="ctrl-btn"
            @click="triggerFilePicker"
          >
            <Upload
              class="h-3.5 w-3.5 shrink-0"
              :stroke-width="1.8"
              aria-hidden="true"
            />
            <span>载入 JSON</span>
          </button>
          <input
            ref="fileInputRef"
            type="file"
            accept=".json,application/json"
            class="visually-hidden"
            aria-label="选择本地日报 JSON 文件"
            @change="onFileSelected"
          >

          <button
            type="button"
            class="ctrl-btn ctrl-btn--icon"
            :aria-label="theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
            :title="theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
            @click="toggleTheme"
          >
            <Sun
              v-if="theme === 'dark'"
              class="h-4 w-4"
              :stroke-width="1.8"
              aria-hidden="true"
            />
            <Moon
              v-else
              class="h-4 w-4"
              :stroke-width="1.8"
              aria-hidden="true"
            />
          </button>
        </div>
      </div>
    </header>

    <!-- 主内容区 -->
    <main
      id="daily-main"
      class="workspace"
    >
      <!-- 契约校验或读取错误提示 -->
      <div
        v-if="loadErrors.length > 0"
        class="error-box"
        role="alert"
      >
        <div class="error-box__head">
          <AlertCircle
            class="h-4 w-4 shrink-0"
            :stroke-width="1.9"
            aria-hidden="true"
          />
          <strong>日报 JSON 未通过契约校验或读取失败</strong>
        </div>
        <ul class="error-box__list">
          <li
            v-for="(err, idx) in loadErrors"
            :key="idx"
          >
            {{ err }}
          </li>
        </ul>
      </div>

      <!-- 尚未载入数据时的引导态（支持拖拽 / 选择本地 JSON） -->
      <section
        v-if="!report && !loading"
        class="empty-dropzone"
      >
        <FileJson
          class="h-9 w-9 text-[var(--text-tertiary)]"
          :stroke-width="1.5"
          aria-hidden="true"
        />
        <h2 class="empty-dropzone__title">
          选择或拖入本地 report.json
        </h2>
        <p class="empty-dropzone__desc">
          符合 <code>daily-report.v1</code> 契约的 JSON 将在本地浏览器内存中解析展示，不上传至任何外部服务。
        </p>
        <button
          type="button"
          class="primary-action-btn"
          @click="triggerFilePicker"
        >
          <Upload
            class="h-4 w-4"
            :stroke-width="1.8"
            aria-hidden="true"
          />
          选择本地 JSON 文件
        </button>
      </section>

      <!-- 六个核心模块 + 待核清单 -->
      <template v-else-if="report && holdingsSummary && portfolioLimits && rulesHealth">
        <!-- 模块 1：今日摘要与待办 -->
        <SummaryBand
          :report="report"
          :holdings-summary="holdingsSummary"
          :contribution-batches="contributionBatches"
          :allocation-rows="allocationRows"
          :rules-health="rulesHealth"
          :completed-task-count="completedTaskIds.size"
          @jump-tasks="jumpToTasks"
          @jump-contribution="jumpToContribution"
          @jump-allocation="jumpToAllocation"
          @select-fund="selectedFundCode = $event"
        />

        <!-- 第一双栏：模块 2 市场全景 + 模块 3 收益贡献 -->
        <div class="two-col-grid">
          <MarketPanorama
            :groups="marketGroups"
            :report-date="report.reportDate"
            :holdings-map="holdingsMap"
            @select-fund="selectedFundCode = $event"
          />

          <ContributionChart
            :batches="contributionBatches"
            :total-holdings-count="holdingsSummary.count"
            @select-fund="selectedFundCode = $event"
          />
        </div>

        <!-- 全宽：模块 4 仓位与风险 -->
        <AllocationBulletChart
          :rows="allocationRows"
          :book-total="report.account.bookTotal"
          :limits-check="portfolioLimits"
          :rules-health="rulesHealth"
          @select-fund="selectedFundCode = $event"
        />

        <!-- 第二双栏：模块 5 AI 市场解读 + 模块 6 重要新闻与未来事件 -->
        <div class="two-col-grid">
          <AiAnalysisPanel
            :analysis="report.analysis"
            :holdings-map="holdingsMap"
            :book-total="report.account.bookTotal"
            @select-fund="selectedFundCode = $event"
          />

          <EventsTimeline
            :events="report.market.events"
            :event-basis="report.market.eventBasis"
            :holdings-map="holdingsMap"
            @select-fund="selectedFundCode = $event"
          />
        </div>

        <!-- 底部：待核事项（顶栏计数点击直达此处） -->
        <TasksChecklist
          :tasks="report.account.tasks"
          :completed-ids="completedTaskIds"
          :highlighted="tasksHighlighted"
          @toggle="toggleTask"
          @reset="resetTasks"
        />
      </template>
    </main>

    <!-- 拖拽覆盖提示 -->
    <div
      v-if="isDraggingFile"
      class="drag-overlay"
      aria-hidden="true"
    >
      <div class="drag-overlay__card">
        <Upload
          class="h-6 w-6 text-[var(--brand-accent)]"
          :stroke-width="1.8"
        />
        <span>松手以本地解析日报 JSON</span>
      </div>
    </div>

    <!-- 单基事实速览抽屉 -->
    <FundSnapshotSheet
      :code="selectedFundCode"
      :report="report"
      @close="selectedFundCode = null"
    />
  </div>
</template>

<style scoped>
.proto-shell {
  min-height: 100dvh;
  background: var(--bg-canvas);
  color: var(--text-primary);
  padding-bottom: calc(36px + env(safe-area-inset-bottom, 0px));
}

.topbar {
  position: sticky;
  top: 0;
  z-index: 30;
  background: var(--nav-translucent-bg);
  backdrop-filter: blur(10px);
  border-bottom: 1px solid var(--border-subtle);
}

.topbar__inner {
  max-width: 1320px;
  margin: 0 auto;
  padding: 12px 24px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 16px;
}

.topbar__brand {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.topbar__titles {
  display: grid;
  gap: 2px;
  min-width: 0;
}

.topbar__title-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.topbar__title {
  font-size: 18px;
  font-weight: 600;
  line-height: 24px;
  letter-spacing: -0.02em;
  color: var(--text-primary);
}

.proto-badge {
  padding: 1px 7px;
  border-radius: var(--radius-control);
  background: var(--status-muted-bg);
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 500;
}

.topbar__source {
  margin: 0;
  font-size: 12px;
  color: var(--text-tertiary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.topbar__controls {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.ctrl-select {
  height: 36px;
  padding: 0 10px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 12px;
}

.ctrl-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 36px;
  padding: 0 12px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  touch-action: manipulation;
  transition: background-color var(--dur-micro) var(--ease-out);
}

.ctrl-btn:hover:not(:disabled) {
  background: var(--bg-surface-hover);
}

.ctrl-btn:disabled {
  opacity: 0.55;
  cursor: default;
}

.ctrl-btn--icon {
  min-width: 36px;
  padding: 0;
}

.workspace {
  max-width: 1320px;
  margin: 0 auto;
  padding: 20px 24px 0;
  display: grid;
  gap: 18px;
}

.two-col-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 18px;
  align-items: start;
}

.error-box {
  display: grid;
  gap: 8px;
  padding: 14px 16px;
  border: 1px solid var(--status-error-border);
  border-radius: var(--radius-panel);
  background: var(--status-error-bg);
  color: var(--status-error);
  font-size: 13px;
}

.error-box__head {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.error-box__list {
  margin: 0;
  padding-left: 20px;
  display: grid;
  gap: 4px;
}

.empty-dropzone {
  display: grid;
  justify-items: center;
  gap: 10px;
  padding: 48px 24px;
  border: 1px dashed var(--border-strong);
  border-radius: var(--radius-panel);
  background: var(--bg-surface);
  text-align: center;
}

.empty-dropzone__title {
  font-size: 17px;
  font-weight: 600;
  color: var(--text-primary);
}

.empty-dropzone__desc {
  margin: 0;
  max-width: 440px;
  font-size: 13px;
  color: var(--text-secondary);
}

.primary-action-btn {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 44px;
  padding: 0 18px;
  margin-top: 6px;
  border: 0;
  border-radius: var(--radius-control);
  background: var(--action-primary-bg);
  color: var(--action-primary-text);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  touch-action: manipulation;
}

.primary-action-btn:hover {
  background: var(--action-primary-hover);
}

.drag-overlay {
  position: fixed;
  inset: 0;
  z-index: 70;
  display: grid;
  place-items: center;
  background: var(--scrim-bg);
  pointer-events: none;
}

.drag-overlay__card {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  padding: 18px 24px;
  border-radius: var(--radius-panel);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 14px;
  font-weight: 600;
  box-shadow: var(--shadow-overlay);
}

@media (max-width: 1024px) {
  .two-col-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 640px) {
  .topbar {
    position: static;
  }

  .topbar__inner {
    padding: 10px 14px;
  }

  .workspace {
    padding: 14px 12px 0;
    gap: 14px;
  }

  .ctrl-btn {
    min-height: 44px;
    padding: 0 12px;
  }

  .ctrl-btn--icon {
    min-width: 44px;
  }
}
</style>
