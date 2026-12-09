<script setup lang="ts">
import type { DisplaySession, HoldingRow, MarketSessionStatus } from '@/api/types'
import Drawer from '@/components/ui/Drawer.vue'
import FundDetailPanel from '@/components/FundDetailPanel.vue'
import FundIdentityHeader from '@/components/FundIdentityHeader.vue'

interface Props {
  show: boolean
  fund: HoldingRow | null
  displaySession?: DisplaySession | null
  todayDate?: string | null
  marketSessionStatus?: MarketSessionStatus | null
}

const props = withDefaults(defineProps<Props>(), {
  show: false,
  fund: null,
  displaySession: null,
  todayDate: null,
  marketSessionStatus: null,
})

const emit = defineEmits<{
  'update:show': [value: boolean]
  close: []
  'copy-code': [code: string]
  'analyze-fund': [code: string]
  'open-fund': [payload: { code: string; name: string }]
}>()
</script>

<template>
  <Drawer
    :show="show"
    :title="props.fund ? props.fund.name : '基金明细'"
    width="clamp(620px, 42vw, 760px)"
    @update:show="emit('update:show', $event)"
    @close="emit('close')"
  >
    <template
      v-if="fund"
      #header
    >
      <div class="min-w-0 pr-4">
        <FundIdentityHeader
          :fund="fund"
          @copy-code="emit('copy-code', $event)"
        />
      </div>
    </template>

    <FundDetailPanel
      v-if="fund"
      :fund="fund"
      :display-session="displaySession"
      :today-date="todayDate"
      :market-session-status="marketSessionStatus"
      @analyze-fund="emit('analyze-fund', $event)"
      @open-fund="emit('open-fund', $event)"
    />
  </Drawer>
</template>
