/**
 * offlineEvidence - 离线证据二进制存储（IndexedDB evidence store）
 *
 * 边界（方案 P2-6 / S16）：
 *   - 队列 payload 只存附件 id 引用；只有离线/传输失败时才把 Blob 落到本 store，
 *     payload 里写 `{kind, captured_at, local_id}`。
 *   - 联网重放时先 POST /attachments 拿到 attachment_id，再发送确认；
 *     上传成功后删除本地二进制，避免占满设备。
 *
 * @module services/offlineEvidence
 */
import {
  OFFLINE_EVIDENCE_STORE, OFFLINE_DB_NAME, openOfflineDb
} from '@/services/platform/offlineDb'
import { uploadAttachment } from '@/services/meta/attachmentService'

export { OFFLINE_EVIDENCE_STORE, OFFLINE_DB_NAME }

/** 单条离线证据上限（与签名导出上限一致，照片由后端 max_size_mb 把关）。 */
export const OFFLINE_EVIDENCE_MAX_BYTES = 20 * 1024 * 1024

function defaultFactory() {
  try {
    return globalThis.indexedDB || null
  } catch {
    return null
  }
}

/**
 * @param {{idbFactory?: object, now?: () => number}} [options] 测试注入用
 */
export function createEvidenceStore(options = {}) {
  const clock = options.now || (() => Date.now())
  const idbFactory = options.idbFactory || defaultFactory()
  let dbPromise = null

  function openDb() {
    if (!dbPromise) {
      dbPromise = openOfflineDb(idbFactory).catch((error) => {
        dbPromise = null
        throw error
      })
    }
    return dbPromise
  }

  function withStore(mode, run) {
    return openDb().then(db => new Promise((resolve, reject) => {
      const tx = db.transaction(OFFLINE_EVIDENCE_STORE, mode)
      const result = run(tx.objectStore(OFFLINE_EVIDENCE_STORE))
      tx.oncomplete = () => resolve(result)
      tx.onerror = () => reject(tx.error || new Error('离线证据写入失败'))
      tx.onabort = () => reject(tx.error || new Error('离线证据写入中止'))
    }))
  }

  /** 保存一条离线证据；file 为 File/Blob，返回 local_id。 */
  async function put({ taskId, kind = 'photo', file, capturedAt } = {}) {
    if (!taskId || !file) return null
    if (Number(file.size) > OFFLINE_EVIDENCE_MAX_BYTES) return null
    const now = clock()
    const id = `ev-${now}-${Math.random().toString(36).slice(2, 10)}`
    const record = {
      id,
      taskId: String(taskId),
      kind,
      file,
      capturedAt: capturedAt || new Date(now).toISOString(),
      createdAt: now
    }
    await withStore('readwrite', store => store.put(record))
    return id
  }

  function get(id) {
    if (!id) return Promise.resolve(null)
    return openDb().then(db => new Promise((resolve, reject) => {
      const tx = db.transaction(OFFLINE_EVIDENCE_STORE, 'readonly')
      const req = tx.objectStore(OFFLINE_EVIDENCE_STORE).get(id)
      req.onsuccess = () => resolve(req.result || null)
      req.onerror = () => reject(req.error || new Error('读取离线证据失败'))
    }))
  }

  function remove(id) {
    if (!id) return Promise.resolve(false)
    return withStore('readwrite', store => store.delete(id)).then(() => true)
  }

  /** 清掉某任务的全部本地证据（任务完成/丢弃队列时调用）。 */
  async function clearForTask(taskId) {
    const key = String(taskId || '')
    if (!key) return 0
    const db = await openDb()
    return new Promise((resolve, reject) => {
      const tx = db.transaction(OFFLINE_EVIDENCE_STORE, 'readwrite')
      const store = tx.objectStore(OFFLINE_EVIDENCE_STORE)
      const req = store.openCursor()
      let removed = 0
      req.onsuccess = () => {
        const cursor = req.result
        if (!cursor) return
        if (String(cursor.value?.taskId) === key) {
          cursor.delete()
          removed += 1
        }
        cursor.continue()
      }
      req.onerror = () => reject(req.error || new Error('清理离线证据失败'))
      tx.oncomplete = () => resolve(removed)
      tx.onerror = () => reject(tx.error || new Error('清理离线证据失败'))
    })
  }

  return { put, get, remove, clearForTask }
}

let singleton = null

/** 生产单例（懒创建，避免 import 期触碰 indexedDB）。 */
export function getEvidenceStore() {
  if (!singleton) singleton = createEvidenceStore()
  return singleton
}

/** 单例重置（登出/测试用）。 */
export function resetEvidenceStore() {
  singleton = null
}

/**
 * 重放前把 payload 里的 local_id 证据补传为 attachment_id。
 * 上传失败会抛出，由 offlineQueue 按传输失败退避。
 * @param {object} entry outbox 记录
 * @param {{store?: object, upload?: Function}} [deps] 测试注入
 * @returns {Promise<object>} 更新后的 payload
 */
export async function hydrateEntryEvidence(entry, deps = {}) {
  const store = deps.store || getEvidenceStore()
  const upload = deps.upload || uploadAttachment
  const evidence = entry?.payload?.evidence
  if (!Array.isArray(evidence) || !evidence.length) return entry?.payload
  let changed = false
  const next = []
  for (const item of evidence) {
    if (!item || !item.local_id) {
      next.push(item)
      continue
    }
    const record = await store.get(item.local_id)
    if (!record || !record.file) throw new Error('离线证据已丢失，请重新拍摄')
    const res = await upload({
      file: record.file,
      targetType: 'task',
      targetId: entry.taskId,
      category: 'other',
      linkRole: 'supporting'
    })
    if (!res || res.success !== true) {
      const error = new Error(res?.message || '离线证据上传失败')
      error.cause = res
      throw error
    }
    const attachmentId = res.data?.attachment?.id
    if (!attachmentId) throw new Error('离线证据上传未返回附件 id')
    next.push({
      attachment_id: attachmentId,
      kind: item.kind || record.kind,
      captured_at: item.captured_at || record.capturedAt
    })
    await store.remove(item.local_id)
    changed = true
  }
  return changed ? { ...entry.payload, evidence: next } : entry.payload
}

export default {
  createEvidenceStore,
  getEvidenceStore,
  resetEvidenceStore,
  hydrateEntryEvidence,
  OFFLINE_EVIDENCE_MAX_BYTES
}