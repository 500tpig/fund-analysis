<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import HoldingsView from './HoldingsView.vue'
import PersonalJournal from '@/components/PersonalJournal.vue'
import PortfolioAnalysisWorkspace from '@/components/PortfolioAnalysisWorkspace.vue'

const route = useRoute()
const activeView = computed<'holdings' | 'journal' | 'analysis'>(() => {
  if (route.query.view === 'journal') return 'journal'
  if (route.query.view === 'analysis') return 'analysis'
  return 'holdings'
})

const currentComponent = computed(() => {
  if (activeView.value === 'journal') return PersonalJournal
  if (activeView.value === 'analysis') return PortfolioAnalysisWorkspace
  return HoldingsView
})
</script>

<template>
  <component :is="currentComponent">
    <nav
      aria-label="持仓视图"
      class="flex flex-wrap gap-2"
    >
      <RouterLink
        :to="{ name: 'holdings' }"
        class="text-filter min-h-[44px]"
        :class="{ 'is-active': activeView === 'holdings' }"
        :aria-current="activeView === 'holdings' ? 'page' : undefined"
      >
        当前持仓
      </RouterLink>
      <RouterLink
        :to="{ name: 'holdings', query: { view: 'journal' } }"
        class="text-filter min-h-[44px]"
        :class="{ 'is-active': activeView === 'journal' }"
        :aria-current="activeView === 'journal' ? 'page' : undefined"
      >
        操作日记
      </RouterLink>
      <RouterLink
        :to="{ name: 'holdings', query: { view: 'analysis' } }"
        class="text-filter min-h-[44px]"
        :class="{ 'is-active': activeView === 'analysis' }"
        :aria-current="activeView === 'analysis' ? 'page' : undefined"
      >
        组合分析
      </RouterLink>
    </nav>
  </component>
</template>
