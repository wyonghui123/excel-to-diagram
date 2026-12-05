/**
 * offlineDb - RF 离线库统一打开入口（outbox + evidence 双 store）
 *
 * 版本真源：v2 起同时包含确认队列（outbox）与离线证据二进制（evidence）。
 * offlineQueue 与 offlineEvidence 共用本模块，避免两个模块用不同版本号
 * open 同一个库导致 VersionError。
 *
 * @module services/offlineDb
 */
export const OFFLINE_DB_NAME = 'rf-offline'
export const OFFLINE_DB_VERSION = 2
export const OFFLINE_STORE = 'outbox'
export const OFFLINE_EVIDENCE_STORE = 'evidence'

/**
 * 打开离线库（幂等升级）。缺 IndexedDB 时 reject。
 * @param {object} [idbFactory] 测试注入；生产取 globalThis.indexedDB
 * @returns {Promise<IDBDatabase>}
 */
export function openOfflineDb(idbFactory) {
  const factory = idbFactory || (() => {
    try {
      return globalThis.indexedDB || null
    } catch {
      return null
    }
  })()
  if (!factory) return Promise.reject(new Error('IndexedDB 不可用'))
  return new Promise((resolve, reject) => {
    const request = factory.open(OFFLINE_DB_NAME, OFFLINE_DB_VERSION)
    request.onupgradeneeded = () => {
      const db = request.result
      if (!db.objectStoreNames.contains(OFFLINE_STORE)) {
        const store = db.createObjectStore(OFFLINE_STORE, { keyPath: 'opId' })
        store.createIndex('by_status_nextAttemptAt', ['status', 'nextAttemptAt'])
      }
      if (!db.objectStoreNames.contains(OFFLINE_EVIDENCE_STORE)) {
        const store = db.createObjectStore(OFFLINE_EVIDENCE_STORE, { keyPath: 'id' })
        store.createIndex('by_taskId', 'taskId')
      }
    }
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error || new Error('IndexedDB 打开失败'))
  })
}

export default { openOfflineDb, OFFLINE_DB_NAME, OFFLINE_DB_VERSION }