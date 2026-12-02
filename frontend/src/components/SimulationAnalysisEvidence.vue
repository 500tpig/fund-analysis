<script setup lang="ts">
import type { AnalysisEvidence } from '@/api/types'
import { formatBeijing } from '@/shared/simulation'

defineProps<{
  ids: string[]
  evidence: Record<string, AnalysisEvidence>
}>()

const statusLabels: Record<string, string> = {
  recorded: '已记录', ok: '可用', verified: '模拟规则已核验', conflict: '冲突',
  stale: '陈旧', missing: '缺失', fresh: '当前可用', failed: '采集失败',
  complete: '完整', incomplete: '部分覆盖', calendar_or_session_unknown: '交易时段未知',
  attributable: '归属已核验', reference: '最近参考', awaiting_payment: '待到账',
  pending: '待披露', updated: '已披露', overdue: '披露超期', market_closed: '休市',
  source_failed: '来源失败', unknown_rule: '披露规则未知',
  news_related: '有证据关联', news_background: '市场背景',
  news_historical: '历史敞口', news_blocked: '原文访问失败',
}
</script>

<template>
  <ul class="space-y-3 text-[13px] text-[var(--text-secondary)]">
    <li
      v-for="id in ids"
      :key="id"
      class="break-words border-l-2 border-[var(--border-default)] pl-3"
    >
      <p class="font-medium text-[var(--text-primary)]">
        {{ id.toUpperCase() }} · {{ evidence[id].source }} · {{ statusLabels[evidence[id].status] ?? evidence[id].status }}
      </p>
      <p class="mt-1 [overflow-wrap:anywhere]">
        {{ evidence[id].record }}
      </p>
      <p v-if="evidence[id].obtained_at">
        取得时间 {{ formatBeijing(evidence[id].obtained_at) }}（北京时间）
      </p>
      <dl
        v-if="Object.keys(evidence[id].details).length"
        class="mt-1"
      >
        <div
          v-for="(value, label) in evidence[id].details"
          :key="label"
          class="flex flex-wrap gap-x-2 [overflow-wrap:anywhere]"
        >
          <dt class="text-[var(--text-tertiary)]">
            {{ label }}
          </dt>
          <dd>{{ value }}</dd>
        </div>
      </dl>
      <a
        v-if="evidence[id].url"
        :href="evidence[id].url!"
        class="inline-flex min-h-[44px] items-center underline underline-offset-2"
        target="_blank"
        rel="noopener noreferrer"
      >打开原始来源</a>
    </li>
  </ul>
</template>
