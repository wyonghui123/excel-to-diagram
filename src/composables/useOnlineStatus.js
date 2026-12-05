/**
 * useOnlineStatus - 浏览器在线状态 + 离线队列重放入口。
 *
 * 单一事实：
 *   - 在线点仅作提示，提交是否成功仍以请求结果为准；
 *   - `online` 事件时触发一次队列重放；`offline` 只更新标识，不发请求。
 *
 * @module composables/useOnlineStatus
 */
import { onMounted, onUnmounted, ref } from 'vue'
import { getOfflineQueue } from '@/services/platform/offlineQueue'

function currentOnline() {
  try {
    return typeof navigator === 'undefined' ? true : navigator.onLine !== false
  } catch {
    return true
  }
}

/**
 * @param {{queue?: {replay:Function}}} [options] 测试注入用。
 */
export function useOnlineStatus(options = {}) {
  const queue = options.queue || getOfflineQueue()
  const online = ref(currentOnline())

  function sync() {
    online.value = currentOnline()
  }

  function handleOnline() {
    online.value = true
    Promise.resolve(queue.replay()).catch(() => { /* 重放失败静默，等下次事件 */ })
  }

  function handleOffline() {
    online.value = false
  }

  onMounted(() => {
    if (typeof window === 'undefined') return
    window.addEventListener('online', handleOnline)
    window.addEventListener('offline', handleOffline)
  })

  onUnmounted(() => {
    if (typeof window === 'undefined') return
    window.removeEventListener('online', handleOnline)
    window.removeEventListener('offline', handleOffline)
  })

  return { online, sync, handleOnline, handleOffline }
}

export default { useOnlineStatus }