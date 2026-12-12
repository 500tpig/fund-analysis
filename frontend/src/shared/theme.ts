import { readonly, ref } from 'vue'

export type ThemeMode = 'light' | 'dark'

const STORAGE_KEY = 'fundpilot:theme'
const LIGHT_THEME_COLOR = '#F5F6F8'
const DARK_THEME_COLOR = '#12151B'

function readInitialTheme(): ThemeMode {
  if (typeof document !== 'undefined' && document.documentElement.dataset.theme === 'dark') {
    return 'dark'
  }
  try {
    return localStorage.getItem(STORAGE_KEY) === 'dark' ? 'dark' : 'light'
  } catch {
    return 'light'
  }
}

const currentTheme = ref<ThemeMode>(readInitialTheme())
let storageBound = false

function applyThemeToDocument(mode: ThemeMode): void {
  if (typeof document === 'undefined') return
  document.documentElement.dataset.theme = mode
  const colorScheme = document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]')
  if (colorScheme) colorScheme.content = mode
  const themeColor = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')
  if (themeColor) themeColor.content = mode === 'dark' ? DARK_THEME_COLOR : LIGHT_THEME_COLOR
}

function bindStorageSync(): void {
  if (storageBound || typeof window === 'undefined') return
  storageBound = true
  window.addEventListener('storage', (event: StorageEvent) => {
    if (event.key !== STORAGE_KEY) return
    const next: ThemeMode = event.newValue === 'dark' ? 'dark' : 'light'
    currentTheme.value = next
    applyThemeToDocument(next)
  })
}

export function setTheme(mode: ThemeMode): void {
  currentTheme.value = mode
  applyThemeToDocument(mode)
  try {
    localStorage.setItem(STORAGE_KEY, mode)
  } catch {
    // 隐私模式或禁存场景下保持当前会话内生效
  }
}

export function toggleTheme(): void {
  setTheme(currentTheme.value === 'dark' ? 'light' : 'dark')
}

export function useTheme() {
  bindStorageSync()
  return {
    theme: readonly(currentTheme),
    setTheme,
    toggleTheme,
  }
}
