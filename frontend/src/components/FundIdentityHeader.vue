<script setup lang="ts">
import { Copy } from '@lucide/vue'

import type { HoldingRow } from '@/api/types'
import DataStatus from '@/components/DataStatus.vue'
import Button from '@/components/ui/Button.vue'

defineProps<{
  fund: HoldingRow
}>()

const emit = defineEmits<{
  'copy-code': [code: string]
}>()
</script>

<template>
  <div class="min-w-0">
    <div class="flex items-start gap-3">
      <h2
        class="min-w-0 text-[clamp(20px,1.9vw,30px)] font-semibold leading-snug tracking-tight"
        :title="fund.name"
      >
        {{ fund.name }}
      </h2>
      <Button
        v-if="!fund.is_cash_asset"
        variant="ghost"
        size="icon"
        aria-label="复制基金代码"
        @click="emit('copy-code', fund.code)"
      >
        <Copy
          class="h-3.5 w-3.5"
          :stroke-width="1.75"
        />
      </Button>
    </div>
    <div class="mt-1! flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-(--text-secondary)">
      <span
        v-if="!fund.is_cash_asset"
        class="font-numeric"
      >{{ fund.code }}</span>
      <span
        v-if="fund.is_unheld_lookup"
        class="inline-badge is-info unheld-lookup-badge"
      >未持有 · 公开档案</span>
      <DataStatus
        v-else
        :row="fund"
      />
    </div>
  </div>
</template>

<style scoped>
.unheld-lookup-badge {
  font-size: 12px;
  line-height: 18px;
}
</style>
