import { ref, watch, type Ref } from 'vue'

const MAX_TIMEOUT_MS = 2_147_483_647

// 报告停留在页面上时也遵守服务端给出的有效期，不自动生成新报告。
export function useReportExpiry(report: Ref<{
  expired: boolean
  valid_until: string
  server_time?: string
} | null>) {
  const expired = ref(false)
  watch(report, (current, _, onCleanup) => {
    if (!current) {
      expired.value = false
      return
    }
    const deadline = Date.parse(current.valid_until)
    const now = current.server_time ? Date.parse(current.server_time) : Date.now()
    if (current.expired) {
      expired.value = true
      return
    }
    if (!Number.isFinite(deadline) || !Number.isFinite(now)) {
      expired.value = false
      return
    }
    const remaining = deadline - now
    expired.value = remaining <= 0
    if (expired.value) return
    let timer: ReturnType<typeof setTimeout> | null = null
    let pending = remaining
    const schedule = () => {
      const delay = Math.min(pending, MAX_TIMEOUT_MS)
      timer = setTimeout(() => {
        pending -= delay
        if (pending <= 0) expired.value = true
        else schedule()
      }, delay)
    }
    schedule()
    onCleanup(() => { if (timer != null) clearTimeout(timer) })
  }, { immediate: true })
  return expired
}
