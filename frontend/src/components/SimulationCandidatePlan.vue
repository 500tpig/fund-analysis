<script setup lang="ts">
import type { AnalysisCandidatePlan, AnalysisEvidence } from '@/api/types'
import SimulationAnalysisEvidence from '@/components/SimulationAnalysisEvidence.vue'
import { formatBeijing } from '@/shared/simulation'

defineProps<{
  plan: AnalysisCandidatePlan
  evidence: Record<string, AnalysisEvidence>
  validUntil: string
  expired: boolean
}>()
</script>

<template>
  <section
    aria-label="新闻证据与候选计划"
    class="space-y-3"
  >
    <h3 class="text-sm font-semibold text-[var(--text-primary)]">
      新闻证据与候选计划
    </h3>
    <details class="border-b border-[var(--border-subtle)]">
      <summary tabindex="0">
        待确认的个人约束（{{ plan.personal_gaps.length }} 项）
      </summary>
      <ul class="list-disc space-y-1 pb-3 pl-5">
        <li
          v-for="gap in plan.personal_gaps"
          :key="gap"
        >
          {{ gap }}
        </li>
      </ul>
    </details>
    <details
      v-if="plan.events.length"
      class="border-b border-[var(--border-subtle)]"
    >
      <summary tabindex="0">
        新闻证据（{{ plan.events.length }} 个事件）
      </summary>
      <details
        v-for="event in plan.events"
        :key="event.label"
        class="pb-1"
      >
        <summary tabindex="0">
          {{ event.label }}
        </summary>
        <SimulationAnalysisEvidence
          :ids="event.evidence_ids"
          :evidence="evidence"
        />
      </details>
    </details>
    <p v-else>
      截至本次快照，未取得可展示的新闻样例。
    </p>
    <div
      v-for="fund in plan.funds"
      :key="fund.code"
      class="space-y-1"
    >
      <h4 class="py-1 font-medium text-[var(--text-primary)]">
        {{ fund.code }} 候选比较
      </h4>
      <details
        v-for="candidate in fund.candidates"
        :key="candidate.label"
        class="border-b border-[var(--border-subtle)]"
      >
        <summary tabindex="0">
          <span class="font-medium text-[var(--text-primary)]">{{ candidate.label }}</span>
          <span class="ml-2">{{ expired ? '已到期' : candidate.status }}</span>
        </summary>
        <dl class="space-y-2 pb-2">
          <div>
            <dt>依据</dt>
            <dd>{{ candidate.basis }}</dd>
          </div>
          <div>
            <dt>反对理由</dt>
            <dd>{{ candidate.counterargument }}</dd>
          </div>
          <div>
            <dt>费用</dt>
            <dd>{{ candidate.fees }}</dd>
          </div>
          <div>
            <dt>约束</dt>
            <dd>{{ candidate.constraints }}</dd>
          </div>
          <div>
            <dt>有效期</dt>
            <dd>最晚 {{ formatBeijing(validUntil) }}（北京时间）。{{ candidate.window }}</dd>
          </div>
          <div>
            <dt>失效条件</dt>
            <dd>{{ candidate.invalidation }}</dd>
          </div>
        </dl>
        <details
          v-if="candidate.evidence_ids.length"
          class="pb-2"
        >
          <summary tabindex="0">
            依据与来源（{{ candidate.evidence_ids.length }}）
          </summary>
          <SimulationAnalysisEvidence
            :ids="candidate.evidence_ids"
            :evidence="evidence"
          />
        </details>
      </details>
    </div>
  </section>
</template>

<style scoped>
summary {
  min-height: 44px;
  padding-block: 12px;
  cursor: pointer;
}

dt {
  color: var(--text-primary);
  font-weight: 500;
}
</style>
