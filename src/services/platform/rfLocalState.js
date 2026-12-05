/**
 * rfLocalState - RF 手持本地状态统一清理。
 *
 * 登出时必须清空：草稿（含防抖待写）、client_token、离线队列。
 * 避免共用设备时下一位操作员看到/重放上一账号的操作。
 *
 * @module services/rfLocalState
 */
import { clearAllClientTokens } from '@/stores/mobileTaskStore'
import { clearAllDrafts } from '@/composables/useRfDraft'
import { getOfflineQueue, resetOfflineQueue } from '@/services/platform/offlineQueue'
import { clearTelemetry } from '@/services/platform/rfTelemetry'

export async function clearRfLocalState() {
  clearAllClientTokens()
  clearAllDrafts()
  clearTelemetry()
  try {
    await getOfflineQueue().clearAll()
  } catch { /* IndexedDB 不可用时无需清理 */ }
  resetOfflineQueue()
}

export default { clearRfLocalState }