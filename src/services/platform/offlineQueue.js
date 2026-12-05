/**
 * offlineQueue - RF 离线确认队列（IndexedDB outbox）
 *
 * 边界（方案 T7）：
 *   - 仅传输层失败入队：success === false 且无 httpStatus 且 errorCode ∈ {NETWORK_ERROR, TIMEOUT}；
 *     4xx / 5xx / ABORTED / PARSE_ERROR 一律不入队，避免把业务拒绝当成可重试。
 *   - 上限 200 条、单条 payload ≤ 8KB、TTL 7 天；退避 [2s,5s,15s,60s,300s]，之后置 failed。
 *   - 串行重放；payload 内的 client_token 原样复用，重放不重新生成（服务端幂等）。
 *   - 401：保留队列并中止本轮，等重新登录后手动/自动重放。
 *
 * 存储：db `rf-offline` / store `outbox`（keyPath=opId，索引 by_status_nextAttemptAt）。
 *
 * @module services/offlineQueue
 */
import { confirmTask, reportTaskException } from '@/services/domain/X1/taskBoardService'
import { resolveRfIdentity } from '@/utils/rfIdentity'
import { track } from '@/services/platform/rfTelemetry'
import { openOfflineDb, OFFLINE_DB_NAME, OFFLINE_STORE } from '@/services/platform/offlineDb'
import { hydrateEntryEvidence } from '@/services/platform/offlineEvidence'

export { OFFLINE_DB_NAME, OFFLINE_STORE }
export const OFFLINE_MAX_ITEMS = 200
export const OFFLINE_MAX_PAYLOAD_BYTES = 8 * 1024
export const OFFLINE_TTL_MS = 7 * 24 * 60 * 60 * 1000
export const OFFLINE_BACKOFF_MS = [2000, 5000, 15000, 60000, 300000]
export const OFFLINE_RETRY_TICK_MS = 60000

const TRANSPORT_CODES = new Set(['NETWORK_ERROR', 'TIMEOUT'])
const KINDS = new Set(['confirm', 'exception'])

/**
 * 终态冲突码：服务端已推进（任务完成/状态非法/结论冲突）时，重放不再自动重试。
 * 队列置 `conflict`，仅手动「刷新任务 / 丢弃」或 force 重放处理。
 */
export const OFFLINE_CONFLICT_CODES = new Set([
  'TASK_OFFLINE_CONFLICT',
  'TASK_OFFLINE_STATUS_INVALID',
  'TASK_STATUS_INVALID',
  'TASK_ALREADY_COMPLETED'
])

/**
 * 是否为可重试的传输层失败。
 * @param {{success?:boolean,httpStatus?:number,errorCode?:string,code?:string}|null} res
 * @returns {boolean}
 */
export function isTransportFailure(res) {
  if (!res || res.success !== false) return false
  if (res.httpStatus) return false
  const code = String(res.errorCode || res.code || '')
  return TRANSPORT_CODES.has(code)
}

/** 第 attempts 次失败后的等待时长（attempts 从 1 开始）。 */
export function backoffDelay(attempts) {
  const index = Math.min(Math.max(Math.trunc(attempts) - 1, 0), OFFLINE_BACKOFF_MS.length - 1)
  return OFFLINE_BACKOFF_MS[index]
}

function messageOf(res) {
  return String(res?.message || res?.error || res?.code || '重放失败')
}

/**
 * @param {{
 *   idbFactory?: object,
 *   now?: () => number,
 *   identity?: () => ({tenant:string,user:string}|null),
 *   confirm?: (taskId:string, payload:object) => Promise<object>,
 *   reportException?: (taskId:string, payload:object) => Promise<object>,
 *   hydrateEvidence?: (entry:object) => Promise<object>
 * }} [options] 测试注入用；生产不传。
 */
export function createOfflineQueue(options = {}) {
  const clock = options.now || (() => Date.now())
  const identityOf = options.identity || resolveRfIdentity
  const sendConfirm = options.confirm || confirmTask
  const sendException = options.reportException || reportTaskException
  const hydrateEvidence = options.hydrateEvidence || null
  const idbFactory = options.idbFactory || (() => {
    try {
      return globalThis.indexedDB || null
    } catch {
      return null
    }
  })()

  let dbPromise = null
  let replaying = false
  let running = false
  let timer = null

  function openDb() {
    if (!idbFactory) return Promise.reject(new Error('IndexedDB 不可用'))
    if (dbPromise) return dbPromise
    dbPromise = openOfflineDb(idbFactory).catch((error) => {
      dbPromise = null
      throw error
    })
    return dbPromise
  }

  async function readAll() {
    const db = await openDb()
    return new Promise((resolve, reject) => {
      const tx = db.transaction(OFFLINE_STORE, 'readonly')
      const req = tx.objectStore(OFFLINE_STORE).getAll()
      req.onsuccess = () => resolve(Array.isArray(req.result) ? req.result : [])
      req.onerror = () => reject(req.error || new Error('读取离线队列失败'))
    })
  }

  async function put(record) {
    const db = await openDb()
    return new Promise((resolve, reject) => {
      const tx = db.transaction(OFFLINE_STORE, 'readwrite')
      tx.objectStore(OFFLINE_STORE).put(record)
      tx.oncomplete = () => resolve(true)
      tx.onerror = () => reject(tx.error || new Error('写入离线队列失败'))
      tx.onabort = () => reject(tx.error || new Error('写入离线队列中止'))
    })
  }

  async function remove(opId) {
    if (!opId) return
    const db = await openDb()
    return new Promise((resolve, reject) => {
      const tx = db.transaction(OFFLINE_STORE, 'readwrite')
      tx.objectStore(OFFLINE_STORE).delete(opId)
      tx.oncomplete = () => resolve(true)
      tx.onerror = () => reject(tx.error || new Error('删除离线任务失败'))
    })
  }

  /** 清理过期条目；返回仍有效的记录（按 createdAt 升序）。 */
  async function list() {
    let entries
    try {
      entries = await readAll()
    } catch {
      return []
    }
    const now = clock()
    const alive = []
    const expired = []
    entries.forEach((entry) => {
      const expiresAt = Number.isFinite(entry?.expiresAt)
        ? entry.expiresAt
        : (Number.isFinite(entry?.createdAt) ? entry.createdAt + OFFLINE_TTL_MS : NaN)
      if (!entry || !Number.isFinite(entry.createdAt) || !Number.isFinite(expiresAt)
        || now > expiresAt) {
        if (entry?.opId) expired.push(entry.opId)
        return
      }
      alive.push(entry)
    })
    if (expired.length) {
      for (const opId of expired) {
        try { await remove(opId) } catch { /* 静默 */ }
      }
    }
    alive.sort((a, b) => (a.createdAt || 0) - (b.createdAt || 0))
    return alive
  }

  /**
   * 入队一条确认/异常操作；不满足边界（身份缺失/超限/超 8KB）返回 null。
   * 相同 client_token 已存在时返回原 opId（避免重复点击产生重复过账）。
   */
  async function enqueue({ taskId, kind = 'confirm', payload, ttlMs } = {}) {
    if (!taskId || !payload || !KINDS.has(kind)) return null
    const identity = identityOf()
    if (!identity) return null
    let raw
    try {
      raw = JSON.stringify(payload)
    } catch {
      return null
    }
    if (raw.length > OFFLINE_MAX_PAYLOAD_BYTES) return null

    const entries = await list()
    const duplicate = entries.find(item => (
      String(item.taskId) === String(taskId)
      && item.kind === kind
      && item.payload?.client_token
      && item.payload.client_token === payload.client_token
    ))
    if (duplicate) return duplicate.opId
    if (entries.length >= OFFLINE_MAX_ITEMS) return null

    const now = clock()
    const ttl = Number(ttlMs)
    const boundedTtl = Number.isFinite(ttl) && ttl > 0
      ? Math.min(ttl, OFFLINE_TTL_MS)
      : OFFLINE_TTL_MS
    const record = {
      opId: `${now}-${Math.random().toString(36).slice(2, 10)}`,
      tenant: identity.tenant,
      user: identity.user,
      taskId: String(taskId),
      kind,
      payload,
      status: 'pending',
      attempts: 0,
      nextAttemptAt: now,
      createdAt: now,
      expiresAt: now + boundedTtl,
      updatedAt: now,
      lastError: ''
    }
    await put(record)
    if (running) scheduleNext()
    return record.opId
  }

  async function send(entry) {
    if (entry.kind === 'exception') return sendException(entry.taskId, entry.payload)
    return sendConfirm(entry.taskId, entry.payload)
  }

  /**
   * 串行重放。默认只处理到期的 pending；force=true 时立即重试（含 failed / conflict，供手动重放）。
   * @returns {Promise<{attempted:number,succeeded:number,pending:number,failed:number,conflict:number,unauthorized:boolean}>}
   */
  async function replay({ force = false } = {}) {
    const stats = { attempted: 0, succeeded: 0, pending: 0, failed: 0, conflict: 0, unauthorized: false }
    if (replaying) return stats
    const identity = identityOf()
    if (!identity) return stats
    replaying = true
    try {
      const entries = await list()
      for (const entry of entries) {
        if (entry.tenant !== identity.tenant || entry.user !== identity.user) {
          stats.pending += 1
          continue
        }
        if (!force) {
          if (entry.status === 'failed') {
            stats.failed += 1
            continue
          }
          if (entry.status === 'conflict') {
            stats.conflict += 1
            continue
          }
          if (Number(entry.nextAttemptAt) > clock()) {
            stats.pending += 1
            continue
          }
        }
        // 确认类条目重放前先落地本地证据（上传换 attachment_id）；失败按传输失败退避
        let current = entry
        let res
        if (hydrateEvidence && entry.kind !== 'exception') {
          try {
            const hydrated = await hydrateEvidence(current)
            if (hydrated && hydrated !== current.payload) {
              current = { ...current, payload: hydrated, updatedAt: clock() }
              await put(current)
            }
          } catch (error) {
            res = { success: false, message: error?.message || '证据上传失败', errorCode: 'NETWORK_ERROR' }
          }
        }
        if (!res) {
          try {
            res = await send(current)
          } catch (error) {
            res = { success: false, message: error?.message || '网络错误', errorCode: 'NETWORK_ERROR' }
          }
        }
        stats.attempted += 1

        if (res && res.success === true) {
          try { await remove(entry.opId) } catch { /* 下次 list 会再清理 */ }
          stats.succeeded += 1
          track('rf_offline_replay', {
            task_id: entry.taskId,
            kind: entry.kind,
            attempts: entry.attempts || 0
          })
          continue
        }
        if (res?.httpStatus === 401) {
          stats.unauthorized = true
          stats.pending += 1
          break
        }
        // 服务端已推进（任务完成/状态非法/结论冲突）：服务端赢，队列置 conflict 终态
        const errorCode = String(res?.errorCode || res?.code || '')
        if (res?.httpStatus === 409 && OFFLINE_CONFLICT_CODES.has(errorCode)) {
          await put({
            ...current,
            status: 'conflict',
            attempts: (entry.attempts || 0) + 1,
            nextAttemptAt: Number.MAX_SAFE_INTEGER,
            updatedAt: clock(),
            lastError: messageOf(res)
          })
          stats.conflict += 1
          continue
        }
        const attempts = (entry.attempts || 0) + 1
        if (isTransportFailure(res) && attempts < OFFLINE_BACKOFF_MS.length) {
          await put({
            ...current,
            status: 'pending',
            attempts,
            nextAttemptAt: clock() + backoffDelay(attempts),
            updatedAt: clock(),
            lastError: messageOf(res)
          })
          stats.pending += 1
          continue
        }
        // 传输失败达上限 / 4xx / 5xx / 解析失败：不再自动重试，留待人工处理
        await put({
          ...current,
          status: 'failed',
          attempts,
          nextAttemptAt: Number.MAX_SAFE_INTEGER,
          updatedAt: clock(),
          lastError: messageOf(res)
        })
        stats.failed += 1
      }
    } finally {
      replaying = false
    }
    return stats
  }

  function scheduleNext() {
    if (!running) return
    if (timer) {
      clearTimeout(timer)
      timer = null
    }
    list().then((entries) => {
      if (!running) return
      const identity = identityOf()
      if (!identity) return
      const nextAt = entries
        .filter(item => item.status !== 'failed' && item.status !== 'conflict'
          && item.tenant === identity.tenant
          && item.user === identity.user
          && Number.isFinite(item.nextAttemptAt))
        .map(item => item.nextAttemptAt)
        .sort((a, b) => a - b)[0]
      if (nextAt === undefined) return
      const delay = Math.min(Math.max(nextAt - clock(), 1000), OFFLINE_RETRY_TICK_MS)
      timer = setTimeout(() => {
        timer = null
        replay().finally(() => { if (running) scheduleNext() })
      }, delay)
    }).catch(() => { /* 打不开库时静默，等下次 online 事件再试 */ })
  }

  /** 启动单例重放器（MobileLayout 挂载时调用）。 */
  function start() {
    if (running) return
    running = true
    replay().finally(() => { if (running) scheduleNext() })
  }

  function stop() {
    running = false
    if (timer) {
      clearTimeout(timer)
      timer = null
    }
  }

  async function summary() {
    const entries = await list()
    return {
      total: entries.length,
      pending: entries.filter(item => item.status !== 'failed' && item.status !== 'conflict').length,
      failed: entries.filter(item => item.status === 'failed').length,
      conflict: entries.filter(item => item.status === 'conflict').length
    }
  }

  /** 清空队列（登出 / 手动清理）。 */
  async function clearAll() {
    try {
      const db = await openDb()
      await new Promise((resolve, reject) => {
        const tx = db.transaction(OFFLINE_STORE, 'readwrite')
        tx.objectStore(OFFLINE_STORE).clear()
        tx.oncomplete = () => resolve(true)
        tx.onerror = () => reject(tx.error)
        tx.onabort = () => reject(tx.error)
      })
    } catch { /* 库不可用时无需清理 */ }
  }

  return {
    enqueue, list, replay, start, stop, summary, clearAll,
    remove: opId => remove(opId).catch(() => false)
  }
}

let singleton = null

/** 生产单例（懒创建，避免 import 期触碰 indexedDB）。 */
export function getOfflineQueue() {
  if (!singleton) {
    singleton = createOfflineQueue({ hydrateEvidence: entry => hydrateEntryEvidence(entry) })
  }
  return singleton
}

/** 单例工厂重置（登出/测试用）。 */
export function resetOfflineQueue() {
  if (singleton) singleton.stop()
  singleton = null
}

export default { createOfflineQueue, getOfflineQueue, isTransportFailure }