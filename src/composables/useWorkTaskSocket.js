/**
 * useWorkTaskSocket - 作业页实时刷新（复用消息中心唯一 socket + 15s 轮询兜底）。
 *
 * 设计取舍：
 *   - 不新建 socket 连接（notificationStore 已持有一条 io('/')）；
 *   - WS 事件只做「触发刷新」的提示，任务状态仍以 GET /tasks/<id>/work 为准；
 *   - 页面隐藏时暂停轮询；WS 断开时轮询继续兜底。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useNotificationStore } from '@/stores/notificationStore'

const DEFAULT_POLL_MS = 15000

function resolveTaskId(source) {
  if (typeof source === 'function') return source()
  if (source && typeof source === 'object' && 'value' in source) return source.value
  return source
}

function eventTaskId(event) {
  const data = event?.data || event?.payload || {}
  return data.task_id ?? data.taskId ?? event?.object_id ?? null
}

function isHidden() {
  return typeof document !== 'undefined' && document.hidden
}

/** 轮询 + WS 事件过滤（与组件生命周期解耦）。 */
function createSyncController(getTaskId, trigger, pollMs) {
  let timer = null
  function startTimer() {
    if (!timer) timer = window.setInterval(() => { if (!isHidden()) trigger() }, pollMs)
  }
  function stopTimer() {
    if (timer) {
      clearInterval(timer)
      timer = null
    }
  }
  function handleEvent(event) {
    const expected = resolveTaskId(getTaskId)
    const actual = eventTaskId(event)
    if (expected && actual && String(actual) === String(expected)) trigger()
  }
  function handleVisibility() {
    if (isHidden()) stopTimer()
    else {
      startTimer()
      trigger()
    }
  }
  return { startTimer, stopTimer, handleEvent, handleVisibility }
}

/** 绑定/解绑 WS 订阅 + 轮询 + 可见性监听。 */
function bindSyncLifecycle(store, sync, holder) {
  onMounted(() => {
    store.startRealtime()
    holder.unsubscribe = store.onChangeEvent(sync.handleEvent)
    sync.startTimer()
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', sync.handleVisibility)
    }
  })
  onUnmounted(() => {
    sync.stopTimer()
    if (holder.unsubscribe) holder.unsubscribe()
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', sync.handleVisibility)
    }
  })
}

export function useWorkTaskSocket(getTaskId, onChange, options = {}) {
  const pollMs = options.pollMs || DEFAULT_POLL_MS
  const notificationStore = useNotificationStore()
  const connected = computed(() => notificationStore.realtimeConnected)
  const lastSyncAt = ref(0)

  function trigger() {
    lastSyncAt.value = Date.now()
    try {
      onChange?.()
    } catch {
      /* 刷新失败由页面自身反馈 */
    }
  }

  const sync = createSyncController(getTaskId, trigger, pollMs)
  bindSyncLifecycle(notificationStore, sync, { unsubscribe: null })

  return { connected, lastSyncAt, refresh: trigger }
}

export default useWorkTaskSocket
