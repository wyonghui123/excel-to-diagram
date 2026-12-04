/**
 * useVisiblePolling - 页面可见时的轻量轮询（列表刷新用）。
 *
 * 规则：
 *   - 默认 15s 触发一次；`document.hidden` 时暂停，回前台立即刷新并恢复计时；
 *   - `online` 事件立即刷新一次（断网恢复后不用等下一个周期）；
 *   - 同视图 in-flight 去重：上一次回调未结束时不叠加请求；
 *   - 失败静默：回调异常不外抛，也不中断后续轮询。
 */
import { onMounted, onUnmounted } from 'vue'

export const DEFAULT_VISIBLE_POLL_MS = 15000

function isHidden() {
  return typeof document !== 'undefined' && document.hidden
}

/**
 * @param {() => (void|Promise<void>)} callback 每次轮询执行的刷新逻辑
 * @param {{intervalMs?:number}} [options]
 */
/* eslint-disable max-lines-per-function -- 计时/可见性/联网/去重共享同一组闭包状态，拆分会引入参数透传 */
export function useVisiblePolling(callback, options = {}) {
  const intervalMs = options.intervalMs || DEFAULT_VISIBLE_POLL_MS
  let timer = null
  let inFlight = false

  async function run() {
    if (inFlight) return
    inFlight = true
    try {
      await callback()
    } catch {
      /* 失败静默：刷新结果由页面自身反馈 */
    } finally {
      inFlight = false
    }
  }

  function start() {
    if (timer || isHidden()) return
    timer = setInterval(run, intervalMs)
  }

  function stop() {
    if (!timer) return
    clearInterval(timer)
    timer = null
  }

  function handleVisibility() {
    if (isHidden()) {
      stop()
      return
    }
    start()
    run()
  }

  function handleOnline() {
    if (!isHidden()) run()
  }

  onMounted(() => {
    start()
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', handleVisibility)
    }
    if (typeof window !== 'undefined') {
      window.addEventListener('online', handleOnline)
    }
  })

  onUnmounted(() => {
    stop()
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', handleVisibility)
    }
    if (typeof window !== 'undefined') {
      window.removeEventListener('online', handleOnline)
    }
  })

  return { run, start, stop }
}

export default useVisiblePolling