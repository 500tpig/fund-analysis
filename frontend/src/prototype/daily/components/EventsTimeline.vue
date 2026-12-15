<script setup lang="ts">
import { computed } from 'vue'
import { CalendarClock, CheckCircle2, Clock3, ExternalLink } from '@lucide/vue'
import type { DailyReportEvent, DailyReportHolding } from '../types'
import { eventKindMeta, formatSourceDomain, shortFundName } from '../reportModel'

interface Props {
  events: DailyReportEvent[]
  eventBasis: string
  holdingsMap: Map<string, DailyReportHolding>
}

const props = defineProps<Props>()

const emit = defineEmits<{
  selectFund: [code: string]
}>()

const orderedEvents = computed(() => {
  const rank: Record<DailyReportEvent['kind'], number> = {
    effective: 0,
    published: 1,
    scheduled: 2,
  }
  return [...props.events].sort((a, b) => {
    if (rank[a.kind] !== rank[b.kind]) return rank[a.kind] - rank[b.kind]
    return a.date.localeCompare(b.date)
  })
})

function holdingName(code: string): string {
  const item = props.holdingsMap.get(code)
  return item ? shortFundName(item.name) : code
}
</script>

<template>
  <section
    class="panel-surface"
    aria-labelledby="events-timeline-title"
  >
    <header class="panel-head">
      <div class="panel-head__left">
        <h2
          id="events-timeline-title"
          class="panel-title"
        >
          重要新闻与未来事件
        </h2>
        <span class="panel-subtitle font-numeric">
          {{ events.length }} 项 · 区分已生效与未发生日程
        </span>
      </div>
    </header>

    <ol
      v-if="orderedEvents.length > 0"
      class="timeline"
    >
      <li
        v-for="(event, idx) in orderedEvents"
        :key="`${event.date}-${event.kind}-${idx}`"
        class="timeline-item"
        :class="`is-${event.kind}`"
      >
        <div
          class="timeline-rail"
          aria-hidden="true"
        >
          <span
            class="timeline-dot"
            :class="`is-${event.kind}`"
          />
          <span
            v-if="idx < orderedEvents.length - 1"
            class="timeline-line"
            :class="{ 'is-dashed': event.kind === 'scheduled' }"
          />
        </div>

        <div
          class="timeline-content"
          :class="{ 'is-future': event.kind === 'scheduled' }"
        >
          <div class="timeline-head">
            <time class="timeline-date font-numeric">{{ event.date }}</time>
            <span
              class="timeline-kind"
              :class="`is-${eventKindMeta(event.kind).tone}`"
            >
              <CheckCircle2
                v-if="event.kind === 'effective'"
                class="h-3 w-3 shrink-0"
                :stroke-width="2"
                aria-hidden="true"
              />
              <Clock3
                v-else-if="event.kind === 'published'"
                class="h-3 w-3 shrink-0"
                :stroke-width="2"
                aria-hidden="true"
              />
              <CalendarClock
                v-else
                class="h-3 w-3 shrink-0"
                :stroke-width="2"
                aria-hidden="true"
              />
              {{ eventKindMeta(event.kind).label }}
            </span>
          </div>

          <p class="timeline-title">
            {{ event.title }}
          </p>

          <div class="timeline-foot">
            <div class="timeline-codes">
              <button
                v-for="code in event.codes"
                :key="code"
                type="button"
                class="fund-chip"
                :title="`查看 ${code} ${holdingsMap.get(code)?.name ?? ''}`"
                @click="emit('selectFund', code)"
              >
                {{ holdingName(code) }}
                <span class="font-mono text-[var(--text-tertiary)]">{{ code }}</span>
              </button>
            </div>

            <a
              :href="event.source"
              target="_blank"
              rel="noopener noreferrer"
              class="source-link"
              :aria-label="`打开 ${event.title} 的原文来源 ${formatSourceDomain(event.source)}（新标签页）`"
            >
              <span>原文 · {{ formatSourceDomain(event.source) }}</span>
              <ExternalLink
                class="h-3.5 w-3.5 shrink-0"
                :stroke-width="1.8"
                aria-hidden="true"
              />
            </a>
          </div>
        </div>
      </li>
    </ol>

    <p
      v-else
      class="empty-note"
    >
      本期暂无已登记的重要公告或未来日程。
    </p>

    <footer class="events-basis">
      口径：{{ eventBasis }}
    </footer>
  </section>
</template>

<style scoped>
.panel-surface {
  display: flex;
  flex-direction: column;
  gap: 14px;
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-panel);
  padding: 18px 20px;
  min-width: 0;
}

.panel-head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px 12px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--border-subtle);
}

.panel-head__left {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px 10px;
}

.panel-title {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
}

.panel-subtitle {
  font-size: 12px;
  color: var(--text-tertiary);
}

.timeline {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 10px;
}

.timeline-item {
  display: grid;
  grid-template-columns: 16px minmax(0, 1fr);
  gap: 10px;
}

.timeline-rail {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding-top: 12px;
}

.timeline-dot {
  width: 9px;
  height: 9px;
  border-radius: 999px;
  flex-shrink: 0;
}

.timeline-dot.is-effective {
  background: var(--status-info);
}

.timeline-dot.is-published {
  background: var(--status-warning);
  box-shadow: 0 0 0 3px var(--status-warning-bg);
}

.timeline-dot.is-scheduled {
  background: var(--bg-surface);
  border: 2px dashed var(--text-tertiary);
}

.timeline-line {
  width: 1px;
  flex: 1;
  margin-top: 6px;
  background: var(--border-subtle);
}

.timeline-line.is-dashed {
  background: none;
  border-left: 1px dashed var(--border-default);
}

.timeline-content {
  display: grid;
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--radius-control);
  background: var(--bg-soft);
}

.timeline-content.is-future {
  background: transparent;
  border: 1px dashed var(--border-default);
}

.timeline-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.timeline-date {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-primary);
}

.timeline-kind {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 1px 7px;
  border-radius: var(--radius-control);
  font-size: 12px;
  line-height: 18px;
  font-weight: 500;
}

.timeline-kind.is-info {
  background: var(--status-info-bg);
  color: var(--status-info);
}

.timeline-kind.is-warning {
  background: var(--status-warning-bg);
  color: var(--status-warning);
}

.timeline-kind.is-muted {
  background: var(--status-muted-bg);
  color: var(--text-secondary);
}

.timeline-title {
  margin: 0;
  font-size: 14px;
  line-height: 1.5;
  color: var(--text-primary);
}

.timeline-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.timeline-codes {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 5px;
}

.fund-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
  padding: 2px 7px;
  border: 0;
  border-radius: var(--radius-control);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: 12px;
  cursor: pointer;
  touch-action: manipulation;
}

.fund-chip:hover {
  background: var(--bg-surface-hover);
  color: var(--text-primary);
}

.source-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 32px;
  padding: 2px 8px;
  border-radius: var(--radius-control);
  color: var(--status-info);
  font-size: 12px;
  font-weight: 500;
  text-decoration: none;
  touch-action: manipulation;
}

.source-link:hover {
  background: var(--status-info-bg);
  text-decoration: underline;
  text-underline-offset: 3px;
}

.empty-note {
  margin: 0;
  font-size: 13px;
  color: var(--text-tertiary);
}

.events-basis {
  margin-top: auto;
  padding-top: 10px;
  border-top: 1px solid var(--border-subtle);
  font-size: 12px;
  line-height: 1.5;
  color: var(--text-tertiary);
}

@media (max-width: 640px) {
  .panel-surface {
    padding: 16px;
  }

  .source-link,
  .fund-chip {
    min-height: 36px;
  }
}
</style>
