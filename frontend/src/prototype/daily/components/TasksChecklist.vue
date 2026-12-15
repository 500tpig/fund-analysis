<script setup lang="ts">
import { CheckSquare, RotateCcw, Square } from '@lucide/vue'
import type { DailyReportTask } from '../types'

interface Props {
  tasks: DailyReportTask[]
  completedIds: Set<string>
  highlighted: boolean
}

defineProps<Props>()

const emit = defineEmits<{
  toggle: [id: string]
  reset: []
}>()
</script>

<template>
  <section
    id="tasks-section"
    class="panel-surface"
    :class="{ 'is-highlighted': highlighted }"
    aria-labelledby="tasks-title"
  >
    <header class="panel-head">
      <div class="panel-head__left">
        <h2
          id="tasks-title"
          class="panel-title"
        >
          待核事项
        </h2>
        <span class="panel-subtitle font-numeric">
          共 {{ tasks.length }} 项 · 本轮已勾选 {{ completedIds.size }} 项（仅本地预览勾选，不写入数据库）
        </span>
      </div>

      <button
        v-if="completedIds.size > 0"
        type="button"
        class="reset-btn"
        @click="emit('reset')"
      >
        <RotateCcw
          class="h-3.5 w-3.5 shrink-0"
          :stroke-width="1.8"
          aria-hidden="true"
        />
        重置勾选
      </button>
    </header>

    <ol
      v-if="tasks.length > 0"
      class="tasks-list"
    >
      <li
        v-for="(task, idx) in tasks"
        :key="task.id"
        class="task-item"
        :class="{ 'is-done': completedIds.has(task.id) }"
      >
        <button
          type="button"
          class="task-btn"
          :aria-pressed="completedIds.has(task.id)"
          @click="emit('toggle', task.id)"
        >
          <span
            class="task-check"
            aria-hidden="true"
          >
            <CheckSquare
              v-if="completedIds.has(task.id)"
              class="h-4 w-4 text-[var(--status-info)]"
              :stroke-width="2"
            />
            <Square
              v-else
              class="h-4 w-4 text-[var(--text-tertiary)]"
              :stroke-width="1.8"
            />
          </span>
          <span class="task-index font-numeric">{{ idx + 1 }}.</span>
          <span class="task-text">{{ task.text }}</span>
          <span class="task-id font-mono">{{ task.id }}</span>
        </button>
      </li>
    </ol>

    <p
      v-else
      class="empty-note"
    >
      当前报告无待核事项。
    </p>
  </section>
</template>

<style scoped>
.panel-surface {
  display: grid;
  gap: 12px;
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-panel);
  padding: 18px 20px;
  transition: border-color var(--dur-ui) var(--ease-out);
}

.panel-surface.is-highlighted {
  border-color: var(--brand-accent);
}

.panel-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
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

.reset-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 36px;
  padding: 0 10px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-control);
  background: transparent;
  color: var(--text-secondary);
  font-size: 12px;
  cursor: pointer;
  touch-action: manipulation;
}

.reset-btn:hover {
  background: var(--bg-surface-hover);
  color: var(--text-primary);
}

.tasks-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 4px;
}

.task-item + .task-item {
  border-top: 1px solid color-mix(in srgb, var(--border-subtle) 65%, transparent);
}

.task-btn {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  width: 100%;
  min-height: 44px;
  padding: 10px 6px;
  border: 0;
  border-radius: var(--radius-control);
  background: transparent;
  text-align: left;
  cursor: pointer;
  touch-action: manipulation;
  transition: background-color var(--dur-micro) var(--ease-out);
}

.task-btn:hover {
  background: var(--bg-soft);
}

.task-check {
  padding-top: 2px;
  flex-shrink: 0;
}

.task-index {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-tertiary);
  flex-shrink: 0;
}

.task-text {
  flex: 1;
  font-size: 14px;
  line-height: 1.5;
  color: var(--text-primary);
}

.task-item.is-done .task-text {
  color: var(--text-tertiary);
  text-decoration: line-through;
}

.task-id {
  font-size: 12px;
  color: var(--text-tertiary);
  padding: 1px 6px;
  border-radius: var(--radius-control);
  background: var(--status-muted-bg);
  flex-shrink: 0;
}

.empty-note {
  margin: 0;
  font-size: 13px;
  color: var(--text-tertiary);
}

@media (max-width: 640px) {
  .panel-surface {
    padding: 16px;
  }

  .reset-btn {
    min-height: 44px;
  }

  .task-id {
    display: none;
  }
}
</style>
