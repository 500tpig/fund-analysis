<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { fetchUnitNavHistory } from '@/api/client'
import type { JournalEntry, UnitNavPoint } from '@/api/types'
import FundCurveChart from './FundCurveChart.vue'
import { chartColors } from '@/theme'

const props = defineProps<{ entry: JournalEntry; entries: JournalEntry[] }>()
const emit = defineEmits<{ select: [entry: JournalEntry, nav: string] }>()
const points = ref<UnitNavPoint[]>([])
const loading = ref(true)
const error = ref('')
const picked = ref('')
const series = computed(() => [{
  name: '官方单位净值', color: chartColors.fund,
  points: points.value.map(p => ({ x: p.nav_date, y: Number(p.unit_nav) })),
}])
const groups = computed(() => {
  const days = new Map<string, JournalEntry[]>()
  for (const entry of props.entries) {
    if (entry.code !== props.entry.code || !entry.nav_date || !entry.nav_date_evidence) continue
    const rows = days.get(entry.nav_date) ?? []
    rows.push(entry)
    days.set(entry.nav_date, rows)
  }
  return days
})
const marked = computed(() => points.value.filter(p => groups.value.has(p.nav_date)))
watch(() => props.entry, async (entry, _, onCleanup) => {
  let current = true
  onCleanup(() => { current = false })
  picked.value = ''
  points.value = []
  loading.value = true
  error.value = ''
  const anchor = entry.nav_date || entry.confirmed_on || entry.applied_on || entry.created_at.slice(0, 10)
  const center = Date.parse(anchor + 'T00:00:00Z')
  const day = (offset: number) => new Date(center + offset * 86400000).toISOString().slice(0, 10)
  try {
    const data = await fetchUnitNavHistory(entry.code, day(-20), day(20))
    if (current) points.value = data.points
  } catch (e) {
    if (current) error.value = e instanceof Error ? e.message : '净值读取失败'
  } finally {
    if (current) loading.value = false
  }
}, { immediate: true })

function inspect(point: UnitNavPoint) {
  const entries = groups.value.get(point.nav_date) ?? []
  if (entries.length === 1) emit('select', entries[0]!, point.unit_nav)
  else picked.value = point.nav_date
}
</script>
<template>
  <section class="space-y-3">
    <h3 class="font-medium">
      历史单位净值
    </h3>
    <p v-if="loading">
      读取中…
    </p>
    <p
      v-else-if="error"
      role="status"
    >
      {{ error }}
    </p>
    <template v-else>
      <FundCurveChart
        v-if="points.length"
        :series="series"
        x-mode="date"
        value-kind="nav"
      >
        <template #markers="{ scaleX, scaleY }">
          <button
            v-for="point in marked"
            :key="point.nav_date"
            type="button"
            class="nav-marker"
            :style="{ left: scaleX(point.nav_date) + 'px', top: scaleY(Number(point.unit_nav)) + 'px' }"
            :aria-label="`${point.nav_date} 单位净值 ${point.unit_nav}，查看操作`"
            @pointerdown.stop
            @pointerup.stop
            @keydown.stop
            @click.stop="inspect(point)"
          >
            <span>{{ (groups.get(point.nav_date)?.length ?? 0) > 1 ? '多' : groups.get(point.nav_date)?.[0]?.side === 'buy' ? '买' : '卖' }}</span>
          </button>
        </template>
      </FundCurveChart>
      <p v-if="!entry.nav_date">
        净值归属日待补，本笔仅在日记中展示。
      </p>
      <p v-else-if="!points.some(p => p.nav_date === entry.nav_date)">
        归属日尚无官方单位净值。
      </p>
      <button
        v-for="item in groups.get(picked)"
        :key="item.id"
        class="text-filter"
        @click="emit('select', item, points.find(p => p.nav_date === picked)!.unit_nav)"
      >
        {{ item.side === 'buy' ? '买入' : '卖出' }} · {{ item.reason || item.name }} · #{{ item.id }}
      </button>
    </template>
  </section>
</template>
<style scoped>
.nav-marker { position: absolute; transform: translate(-50%, -50%); width: 44px; height: 44px; z-index: 2; cursor: pointer; }
.nav-marker span { background: var(--bg-elevated); border: 1px solid currentColor; border-radius: 50%; font-size: 12px; padding: 3px; }
</style>
