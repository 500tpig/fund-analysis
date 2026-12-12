<script setup lang="ts">
import { Moon, Sun } from '@lucide/vue'
import { useTheme } from '@/shared/theme'

defineProps<{
  title: string
  description?: string
}>()

const { theme, toggleTheme } = useTheme()
</script>

<template>
  <header class="page-header shrink-0 md:flex-row md:items-start md:justify-between">
    <div class="page-header__heading min-w-0">
      <h1 class="page-title">
        {{ title }}
      </h1>
      <p
        v-if="description"
        class="page-description"
      >
        {{ description }}
      </p>
    </div>

    <div
      class="page-header__tools flex shrink-0 flex-wrap items-center justify-start gap-2 md:justify-end md:gap-3"
    >
      <slot name="meta" />
      <div class="header-actions flex items-center gap-1 md:gap-2">
        <slot name="actions" />
        <button
          type="button"
          class="mobile-theme-toggle ui-press"
          :aria-label="theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
          :title="theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
          @click="toggleTheme"
        >
          <Sun
            v-if="theme === 'dark'"
            class="h-4 w-4"
            :stroke-width="1.75"
          />
          <Moon
            v-else
            class="h-4 w-4"
            :stroke-width="1.75"
          />
        </button>
      </div>
    </div>
  </header>
</template>

<style scoped>
.mobile-theme-toggle {
  display: none;
}

@media (max-width: 768px) {
  .mobile-theme-toggle {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-width: 44px;
    min-height: 44px;
    border-radius: var(--radius-control);
    color: var(--text-secondary);
    cursor: pointer;
    touch-action: manipulation;
    transition: color var(--dur-micro) var(--ease-out), background-color var(--dur-micro) var(--ease-out);
  }

  .mobile-theme-toggle:hover,
  .mobile-theme-toggle:active {
    color: var(--text-primary);
    background: var(--bg-surface-hover);
  }
}
</style>
