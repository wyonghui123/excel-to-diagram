/**
 * notificationService - 消息中心服务层
 *
 * 唯一事实：所有消息/订阅状态以服务端返回为准，本模块不缓存、不派生持久状态。
 *
 * 端点（P1-f 以现网 v1 蓝图为准，FR-9 的 v2 前缀待后端迁移）：
 *   GET  /api/v1/notifications/inbox
 *   GET  /api/v1/notifications/inbox/unread-count
 *   POST /api/v1/notifications/inbox/<id>/read
 *   POST /api/v1/notifications/inbox/read-all
 *   POST /api/v1/notifications/inbox/<id>/dismiss
 *   GET/POST /api/v1/notifications/subscriptions
 *   PUT/DELETE /api/v1/notifications/subscriptions/<id>
 *   POST /api/v1/notifications/subscriptions/<id>/test
 *
 * @module services/notificationService
 */

import { apiV1, apiV2 } from '@/utils/httpClient'
import { objectTypeService } from '@/services/meta/objectTypeService'

const BASE = '/notifications'

/** 与 meta/core/change_event_types.py CANONICAL_EVENT_TYPES 对齐（仅 id，文案走 i18n）。 */
export const EVENT_TYPES = ['created', 'updated', 'deleted', 'state_changed']

/** 订阅页暴露的通道；webhook 旧数据只读展示。 */
export const SUBSCRIPTION_CHANNELS = ['in_app', 'im']

function _unwrapList(result) {
  if (!result.success) {
    return { success: false, message: result.message || '加载失败', items: [], total: 0 }
  }
  const items = Array.isArray(result.data) ? result.data : []
  const total = Number(
    result.pagination?.total ?? result.total ?? items.length
  )
  return { success: true, items, total, message: '' }
}

/**
 * 收件箱分页查询。
 * @returns {Promise<{success:boolean, items:Array, total:number, unreadCount:number, message:string}>}
 */
export async function fetchInbox({
  unreadOnly = false,
  objectType = '',
  eventType = '',
  keyword = '',
  page = 1,
  pageSize = 20,
} = {}) {
  const result = await apiV1.get(`${BASE}/inbox`, {
    params: {
      unread_only: unreadOnly ? 'true' : '',
      object_type: objectType || '',
      event_type: eventType || '',
      q: keyword || '',
      page,
      page_size: pageSize,
    },
  })
  const normalized = _unwrapList(result)
  return {
    ...normalized,
    unreadCount: Number(result.unread_count ?? 0),
  }
}

/** 未读数（排除已忽略）。 */
export async function fetchUnreadCount() {
  const result = await apiV1.get(`${BASE}/inbox/unread-count`, { silent: true })
  if (!result.success) {
    return { success: false, unreadCount: 0, message: result.message || '' }
  }
  const data = result.data || {}
  return {
    success: true,
    unreadCount: Number(data.unread_count ?? data.count ?? 0),
    message: '',
  }
}

/** 单条已读；返回更新后的行。 */
export async function markInboxRead(inboxId) {
  return apiV1.post(`${BASE}/inbox/${inboxId}/read`)
}

/** 全部已读（可带当前筛选），返回 {affected, unread_count}。 */
export async function markAllInboxRead({ objectType = '', eventType = '' } = {}) {
  return apiV1.post(`${BASE}/inbox/read-all`, {
    object_type: objectType || null,
    event_type: eventType || null,
  })
}

/** 忽略单条（保留在「全部」，不计未读）。 */
export async function dismissInboxItem(inboxId) {
  return apiV1.post(`${BASE}/inbox/${inboxId}/dismiss`)
}

/** 订阅列表（服务端已脱敏 webhook_secret → has_secret）。 */
export async function listSubscriptions() {
  const result = await apiV1.get(`${BASE}/subscriptions`)
  return _unwrapList(result)
}

export async function createSubscription(payload) {
  return apiV1.post(`${BASE}/subscriptions`, payload)
}

export async function updateSubscription(subscriptionId, payload) {
  return apiV1.put(`${BASE}/subscriptions/${subscriptionId}`, payload)
}

export async function deleteSubscription(subscriptionId) {
  return apiV1.delete(`${BASE}/subscriptions/${subscriptionId}`)
}

/** 测试发送（站内推送在线连接；webhook/im 走真实投递链）。 */
export async function testSubscription(subscriptionId) {
  return apiV1.post(`${BASE}/subscriptions/${subscriptionId}/test`)
}

/** 对象类型选项：复用 objectTypeService 的注册表缓存（单一来源 /meta/objects）。 */
export async function listObjectTypeOptions() {
  await objectTypeService.init()
  return Object.entries(objectTypeService.labels || {})
    .map(([id, name]) => ({ id, name: name || id }))
    .sort((a, b) => String(a.name).localeCompare(String(b.name), 'zh-CN'))
}

/** 飞书配置状态（静默失败，仅用于订阅页指引）。 */
export async function fetchFeishuStatus() {
  const result = await apiV2.get('/system/settings/integrations', { silent: true })
  if (!result.success) {
    return { success: false, hasChatId: null }
  }
  const feishu = result.data?.feishu || {}
  return {
    success: true,
    hasChatId: feishu.has_chat_id === undefined ? null : Boolean(feishu.has_chat_id),
  }
}

/** 订阅行的 event_types 可能是 JSON 字符串（后端存储为 TEXT）。 */
export function parseEventTypes(value) {
  if (Array.isArray(value)) return value
  if (!value) return []
  try {
    const parsed = JSON.parse(value)
    return Array.isArray(parsed) ? parsed : []
  } catch {
    return String(value).split(',').map(s => s.trim()).filter(Boolean)
  }
}

export default {
  EVENT_TYPES,
  SUBSCRIPTION_CHANNELS,
  fetchInbox,
  fetchUnreadCount,
  markInboxRead,
  markAllInboxRead,
  dismissInboxItem,
  listSubscriptions,
  createSubscription,
  updateSubscription,
  deleteSubscription,
  testSubscription,
  listObjectTypeOptions,
  fetchFeishuStatus,
  parseEventTypes,
}
