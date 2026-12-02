<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import HoldingsView from './HoldingsView.vue'
import PersonalJournal from '@/components/PersonalJournal.vue'

const route = useRoute()
const journal = computed(() => route.query.view === 'journal')
</script>

<template>
  <component :is="journal ? PersonalJournal : HoldingsView">
    <nav
      aria-label="持仓视图"
      class="flex gap-2"
    >
      <RouterLink
        :to="{ name: 'holdings' }"
        class="text-filter min-h-11"
        :class="{ 'is-active': !journal }"
        :aria-current-value="!journal ? 'page' : 'false'"
      >
        当前持仓
      </RouterLink>
      <RouterLink
        :to="{ name: 'holdings', query: { view: 'journal' } }"
        class="text-filter min-h-11"
        :class="{ 'is-active': journal }"
        :aria-current-value="journal ? 'page' : 'false'"
      >
        操作日记
      </RouterLink>
    </nav>
  </component>
</template>
