import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { io, type Socket } from 'socket.io-client'
import * as notificationService from '@/services/integration/notificationService'

/**
 * 消息中心 store（FR-10）
 *
 * 单一事实：
 *   - `unreadCount` 只由服务端返回 / WS 推送覆盖，不在本地累加持久化；
 *   - 列表数据只来自 `fetchInbox()`，不写 sessionStorage；
 *   - 轮询与 WebSocket 写同一个 `unreadCount`，先到先得，后到覆盖。
 */

export interface InboxItem {
  id: number
  object_type?: string
  object_id?: number
  event_type?: string | null
  title?: string
  body?: string
  link?: string | null
  task_id?: number | null
  message_code?: string | null
  message_type?: string | null
  read_at?: string | null
  dismissed_at?: string | null
  created_at?: string
  /** 兼容开发页 NavigationTest 的本地假数据 */
  read?: boolean
  type?: 'info' | 'success' | 'warning' | 'error'
}

export type Notification = InboxItem

const POLL_INTERVAL_MS = 30000

export const useNotificationStore = defineStore('notification', () => {
  const notifications = ref<InboxItem[]>([])
  const unreadCount = ref(0)
  // [批2] change_event 订阅者（移动端作业页刷新用）
  const changeListeners = new Set<(event: Record<string, unknown>) => void>()

  function onChangeEvent(fn: (event: Record<string, unknown>) => void) {
    changeListeners.add(fn)
    return () => { changeListeners.delete(fn) }
  }
  const total = ref(0)
  const loading = ref(false)
  const activeTab = ref<'unread' | 'all'>('unread')
  const page = ref(1)
  const pageSize = ref(20)
  const filters = ref({ objectType: '', eventType: '', keyword: '' })
  const selectedId = ref<number | null>(null)
  const realtimeConnected = ref(false)

  const hasUnread = computed(() => unreadCount.value > 0)

  let socket: Socket | null = null
  let pollTimer: ReturnType<typeof setInterval> | null = null
  let started = false

  function isUnread(item: InboxItem | null | undefined): boolean {
    if (!item) return false
    if (item.read === true) return false
    return !item.read_at && !item.dismissed_at
  }

  async function fetchUnreadCount() {
    const result = await notificationService.fetchUnreadCount()
    if (result.success) {
      unreadCount.value = result.unreadCount
    }
    return result
  }

  async function fetchInbox() {
    loading.value = true
    try {
      const result = await notificationService.fetchInbox({
        unreadOnly: activeTab.value === 'unread',
        objectType: filters.value.objectType,
        eventType: filters.value.eventType,
        keyword: filters.value.keyword,
        page: page.value,
        pageSize: pageSize.value,
      })
      if (result.success) {
        notifications.value = result.items
        total.value = result.total
        unreadCount.value = result.unreadCount
      }
      return result
    } finally {
      loading.value = false
    }
  }

  async function markRead(id: number) {
    const item = notifications.value.find(n => n.id === id)
    if (!item || !isUnread(item)) {
      return { success: true, skipped: true }
    }
    const previousReadAt = item.read_at
    item.read_at = new Date().toISOString()
    unreadCount.value = Math.max(0, unreadCount.value - 1)

    const result = await notificationService.markInboxRead(id)
    if (!result.success) {
      item.read_at = previousReadAt
      unreadCount.value += 1
    }
    return result
  }

  async function markAllRead() {
    const result = await notificationService.markAllInboxRead({
      objectType: filters.value.objectType,
      eventType: filters.value.eventType,
    })
    if (result.success) {
      unreadCount.value = Number(result.data?.unread_count ?? 0)
      await fetchInbox()
    }
    return result
  }

  async function dismiss(id: number) {
    const item = notifications.value.find(n => n.id === id)
    const wasUnread = isUnread(item)
    const previousDismissedAt = item?.dismissed_at || null
    if (item) item.dismissed_at = new Date().toISOString()
    if (wasUnread) unreadCount.value = Math.max(0, unreadCount.value - 1)

    const result = await notificationService.dismissInboxItem(id)
    if (!result.success) {
      if (item) item.dismissed_at = previousDismissedAt
      if (wasUnread) unreadCount.value += 1
    }
    return result
  }

  function handlePush(payload: Record<string, unknown> | null | undefined) {
    const count = payload?.unread_count
    if (typeof count === 'number') {
      unreadCount.value = count
    }
    // [批2] 业务事件（change_event：object_type/event_type/data）转发给移动端订阅者，
    // 复用同一条 socket 连接，禁止再建第二条。
    if (payload && typeof payload === 'object' && payload.object_type) {
      changeListeners.forEach((fn) => {
        try { fn(payload) } catch (_) { /* 订阅者异常不影响 unread 更新 */ }
      })
    }
  }

  function connectSocket() {
    if (socket) return
    try {
      socket = io('/', {
        withCredentials: true,
        transports: ['websocket', 'polling'],
        reconnection: true,
      })
      socket.on('connect', () => {
        realtimeConnected.value = true
        fetchUnreadCount()
      })
      socket.on('disconnect', () => {
        realtimeConnected.value = false
      })
      socket.on('change_event', handlePush)
    } catch (_) {
      socket = null
    }
  }

  function startRealtime() {
    if (started) return
    started = true
    fetchUnreadCount()
    connectSocket()
    if (typeof window !== 'undefined') {
      pollTimer = window.setInterval(fetchUnreadCount, POLL_INTERVAL_MS)
    }
  }

  function stopRealtime() {
    started = false
    if (pollTimer) {
      clearInterval(pollTimer)
      pollTimer = null
    }
    if (socket) {
      socket.off('change_event', handlePush)
      socket.disconnect()
      socket = null
    }
    realtimeConnected.value = false
  }

  function reset() {
    stopRealtime()
    notifications.value = []
    unreadCount.value = 0
    total.value = 0
    page.value = 1
    selectedId.value = null
  }

  function setNotifications(items: InboxItem[]) {
    // 仅开发页 NavigationTest 使用；生产数据一律经 fetchInbox 读取。
    notifications.value = items
    unreadCount.value = items.filter(isUnread).length
  }

  function markNotificationRead(id: string | number) {
    return markRead(Number(id))
  }

  function markAllNotificationsRead() {
    return markAllRead()
  }

  return {
    notifications,
    unreadCount,
    total,
    loading,
    activeTab,
    page,
    pageSize,
    filters,
    selectedId,
    realtimeConnected,
    hasUnread,
    isUnread,
    fetchUnreadCount,
    fetchInbox,
    markRead,
    markAllRead,
    dismiss,
    startRealtime,
    stopRealtime,
    reset,
    setNotifications,
    markNotificationRead,
    markAllNotificationsRead,
    onChangeEvent,
  }
})

export default useNotificationStore
