import { describe, it, expect, vi, beforeEach } from 'vitest'
import {
  createOfflineQueue, isTransportFailure, backoffDelay,
  OFFLINE_MAX_ITEMS, OFFLINE_MAX_PAYLOAD_BYTES, OFFLINE_TTL_MS
} from '@/services/platform/offlineQueue'

/**
 * 最小 IndexedDB 假实现：只覆盖 outbox 用到的 open / createObjectStore /
 * transaction(getAll, put, delete, clear)，测试注入 idbFactory。
 */
function createFakeIdb() {
  const data = new Map()
  const storeNames = new Set()
  const clone = value => JSON.parse(JSON.stringify(value))
  const defer = fn => Promise.resolve().then(fn)

  const db = {
    objectStoreNames: { contains: name => storeNames.has(name) },
    createObjectStore(name) {
      storeNames.add(name)
      return { createIndex: () => {} }
    },
    transaction() {
      const store = {
        getAll() {
          const req = { result: undefined, onsuccess: null, onerror: null }
          defer(() => {
            req.result = Array.from(data.values()).map(clone)
            if (req.onsuccess) req.onsuccess()
          })
          return req
        },
        put(value) { data.set(value.opId, clone(value)) },
        delete(key) { data.delete(key) },
        clear() { data.clear() }
      }
      const tx = { oncomplete: null, onerror: null, onabort: null, error: null, objectStore: () => store }
      defer(() => { if (tx.oncomplete) tx.oncomplete() })
      return tx
    }
  }

  return {
    _data: data,
    open() {
      const req = { result: db, onupgradeneeded: null, onsuccess: null, onerror: null, error: null }
      defer(() => {
        if (req.onupgradeneeded) req.onupgradeneeded()
        if (req.onsuccess) req.onsuccess()
      })
      return req
    }
  }
}

const PAYLOAD = { client_token: 'tok-1', lines: [{ seq: 1, qty: 1 }] }

describe('offlineQueue', () => {
  let idb
  let now
  let confirm
  let reportException
  let queue

  function build(identity = () => ({ tenant: '3', user: '7' })) {
    return createOfflineQueue({
      idbFactory: idb,
      now: () => now,
      identity,
      confirm,
      reportException
    })
  }

  beforeEach(() => {
    idb = createFakeIdb()
    now = 1_000_000
    confirm = vi.fn()
    reportException = vi.fn()
    queue = build()
  })

  it('isTransportFailure 只认无 httpStatus 的 NETWORK_ERROR / TIMEOUT', () => {
    expect(isTransportFailure({ success: false, errorCode: 'NETWORK_ERROR' })).toBe(true)
    expect(isTransportFailure({ success: false, code: 'TIMEOUT' })).toBe(true)
    expect(isTransportFailure({ success: false, errorCode: 'NETWORK_ERROR', httpStatus: 500 })).toBe(false)
    expect(isTransportFailure({ success: false, httpStatus: 409, errorCode: 'CONFLICT' })).toBe(false)
    expect(isTransportFailure({ success: false, httpStatus: 502, errorCode: 'BAD_GATEWAY' })).toBe(false)
    expect(isTransportFailure({ success: false, errorCode: 'PARSE_ERROR' })).toBe(false)
    expect(isTransportFailure({ success: true })).toBe(false)
    expect(isTransportFailure(null)).toBe(false)
  })

  it('backoffDelay 按 [2s,5s,15s,60s,300s] 封顶', () => {
    expect([1, 2, 3, 4, 5, 9].map(backoffDelay)).toEqual([2000, 5000, 15000, 60000, 300000, 300000])
  })

  it('入队后可按 createdAt 升序列出，同 client_token 去重', async () => {
    const opId = await queue.enqueue({ taskId: 'T1', payload: PAYLOAD })
    const again = await queue.enqueue({ taskId: 'T1', payload: PAYLOAD })
    const entries = await queue.list()

    expect(opId).toBeTruthy()
    expect(again).toBe(opId)
    expect(entries).toHaveLength(1)
    expect(entries[0]).toMatchObject({
      opId, taskId: 'T1', kind: 'confirm', status: 'pending', attempts: 0,
      tenant: '3', user: '7'
    })
  })

  it('身份缺失或 payload 超 8KB 时拒绝入队', async () => {
    const anonymous = build(() => null)
    expect(await anonymous.enqueue({ taskId: 'T1', payload: PAYLOAD })).toBeNull()

    const huge = { client_token: 'tok-huge', note: 'x'.repeat(OFFLINE_MAX_PAYLOAD_BYTES) }
    expect(await queue.enqueue({ taskId: 'T1', payload: huge })).toBeNull()
    expect(await queue.list()).toHaveLength(0)
  })

  it('重放成功即删除；异常与确认走各自端点', async () => {
    confirm.mockResolvedValue({ success: true, data: {} })
    reportException.mockResolvedValue({ success: true, data: {} })
    await queue.enqueue({ taskId: 'T1', payload: PAYLOAD })
    await queue.enqueue({ taskId: 'T2', kind: 'exception', payload: { ...PAYLOAD, client_token: 'tok-2' } })

    const stats = await queue.replay()

    expect(stats).toMatchObject({ attempted: 2, succeeded: 2, pending: 0, failed: 0 })
    expect(confirm).toHaveBeenCalledWith('T1', PAYLOAD)
    expect(reportException).toHaveBeenCalledWith('T2', expect.objectContaining({ client_token: 'tok-2' }))
    expect(await queue.list()).toHaveLength(0)
  })

  it('传输失败按退避递增，未到期不重放', async () => {
    confirm.mockResolvedValue({ success: false, errorCode: 'NETWORK_ERROR', message: '网络错误' })
    await queue.enqueue({ taskId: 'T1', payload: PAYLOAD })

    const first = await queue.replay()
    let entry = (await queue.list())[0]
    expect(first.pending).toBe(1)
    expect(entry.attempts).toBe(1)
    expect(entry.nextAttemptAt).toBe(now + 2000)

    now += 1999
    expect((await queue.replay()).attempted).toBe(0)

    now += 1
    await queue.replay()
    entry = (await queue.list())[0]
    expect(entry.attempts).toBe(2)
    expect(entry.nextAttemptAt).toBe(now + 5000)
  })

  it('传输失败达 5 次后置 failed，自动重放不再尝试', async () => {
    confirm.mockResolvedValue({ success: false, errorCode: 'TIMEOUT' })
    await queue.enqueue({ taskId: 'T1', payload: PAYLOAD })

    for (let i = 0; i < 5; i += 1) {
      await queue.replay({ force: true })
    }

    const entry = (await queue.list())[0]
    expect(entry.status).toBe('failed')
    expect(entry.attempts).toBe(5)

    confirm.mockClear()
    const stats = await queue.replay()
    expect(stats.attempted).toBe(0)
    expect(stats.failed).toBe(1)
    expect(confirm).not.toHaveBeenCalled()
  })

  it('4xx 立即置 failed，不作为可重试项', async () => {
    confirm.mockResolvedValue({ success: false, httpStatus: 409, code: 'CONFLICT', message: '扫码证据不符' })
    await queue.enqueue({ taskId: 'T1', payload: PAYLOAD })

    const stats = await queue.replay()

    expect(stats.failed).toBe(1)
    const entry = (await queue.list())[0]
    expect(entry.status).toBe('failed')
    expect(entry.lastError).toBe('扫码证据不符')
  })

  it('ttlMs 写入 expiresAt 且按离线时效过期', async () => {
    await queue.enqueue({ taskId: 'T1', payload: PAYLOAD, ttlMs: 60_000 })
    let entry = (await queue.list())[0]
    expect(entry.expiresAt).toBe(now + 60_000)

    now += 60_001
    expect(await queue.list()).toHaveLength(0)

    // 超过全局上限时按 7 天封顶
    await queue.enqueue({ taskId: 'T2', payload: { ...PAYLOAD, client_token: 'tok-2' }, ttlMs: OFFLINE_TTL_MS * 2 })
    entry = (await queue.list())[0]
    expect(entry.expiresAt).toBe(now + OFFLINE_TTL_MS)
  })

  it('409 冲突码置 conflict 终态，不自动重试，force 才重放', async () => {
    confirm.mockResolvedValue({
      success: false, httpStatus: 409, code: 'TASK_OFFLINE_STATUS_INVALID', message: '任务已完成'
    })
    await queue.enqueue({ taskId: 'T1', payload: PAYLOAD })

    const stats = await queue.replay()
    expect(stats.conflict).toBe(1)
    expect(stats.failed).toBe(0)
    const entry = (await queue.list())[0]
    expect(entry.status).toBe('conflict')
    expect(entry.lastError).toBe('任务已完成')

    const summary = await queue.summary()
    expect(summary).toMatchObject({ total: 1, pending: 0, failed: 0, conflict: 1 })

    confirm.mockClear()
    expect((await queue.replay()).attempted).toBe(0)
    expect(confirm).not.toHaveBeenCalled()

    confirm.mockResolvedValue({ success: true, data: {} })
    const forced = await queue.replay({ force: true })
    expect(forced.succeeded).toBe(1)
    expect(confirm).toHaveBeenCalledTimes(1)
    expect(await queue.list()).toHaveLength(0)
  })

  it('401 保留队列待重新登录后重放', async () => {
    confirm.mockResolvedValue({ success: false, httpStatus: 401, errorCode: 'UNAUTHORIZED' })
    await queue.enqueue({ taskId: 'T1', payload: PAYLOAD })

    const stats = await queue.replay()

    expect(stats.unauthorized).toBe(true)
    expect(stats.pending).toBe(1)
    expect((await queue.list())[0].status).toBe('pending')
  })

  it('队列上限 200 条', async () => {
    for (let i = 0; i < OFFLINE_MAX_ITEMS; i += 1) {
      await queue.enqueue({ taskId: `T${i}`, payload: { client_token: `tok-${i}`, lines: [] } })
    }
    const overflow = await queue.enqueue({ taskId: 'T-overflow', payload: { client_token: 'tok-x', lines: [] } })

    expect(overflow).toBeNull()
    expect(await queue.list()).toHaveLength(OFFLINE_MAX_ITEMS)
  })

  it('超过 7 天 TTL 的条目被清理且不再重放', async () => {
    confirm.mockResolvedValue({ success: true })
    await queue.enqueue({ taskId: 'T1', payload: PAYLOAD })

    now += OFFLINE_TTL_MS + 1
    const stats = await queue.replay()

    expect(stats.attempted).toBe(0)
    expect(await queue.list()).toHaveLength(0)
    expect(confirm).not.toHaveBeenCalled()
  })

  it('其他用户/租户的队列条目不重放', async () => {
    await queue.enqueue({ taskId: 'T1', payload: PAYLOAD })

    const other = build(() => ({ tenant: '3', user: 'other' }))
    const stats = await other.replay()

    expect(stats.attempted).toBe(0)
    expect(stats.pending).toBe(1)
    expect(confirm).not.toHaveBeenCalled()
  })

  it('clearAll 清空队列', async () => {
    await queue.enqueue({ taskId: 'T1', payload: PAYLOAD })
    await queue.clearAll()
    expect(await queue.list()).toHaveLength(0)
  })

  it('重放前先 hydrate 本地证据，用换回的 attachment_id 发送', async () => {
    const hydrated = {
      ...PAYLOAD,
      evidence: [{ attachment_id: 9, kind: 'photo', captured_at: '2026-12-05T10:00:00Z' }]
    }
    const hydrateEvidence = vi.fn().mockResolvedValue(hydrated)
    confirm.mockResolvedValue({ success: true, data: {} })
    const withHydrate = createOfflineQueue({
      idbFactory: idb,
      now: () => now,
      identity: () => ({ tenant: '3', user: '7' }),
      confirm,
      reportException,
      hydrateEvidence
    })
    await withHydrate.enqueue({
      taskId: 'T1',
      payload: { ...PAYLOAD, evidence: [{ local_id: 'ev-1', kind: 'photo' }] }
    })

    const stats = await withHydrate.replay()

    expect(hydrateEvidence).toHaveBeenCalledTimes(1)
    expect(confirm).toHaveBeenCalledWith('T1', hydrated)
    expect(stats.succeeded).toBe(1)
    expect(await withHydrate.list()).toHaveLength(0)
  })

  it('hydrate 失败按传输失败退避，不发确认', async () => {
    const hydrateEvidence = vi.fn().mockRejectedValue(new Error('证据上传失败'))
    const withHydrate = createOfflineQueue({
      idbFactory: idb,
      now: () => now,
      identity: () => ({ tenant: '3', user: '7' }),
      confirm,
      reportException,
      hydrateEvidence
    })
    await withHydrate.enqueue({
      taskId: 'T1',
      payload: { ...PAYLOAD, evidence: [{ local_id: 'ev-1', kind: 'photo' }] }
    })

    const stats = await withHydrate.replay()

    expect(confirm).not.toHaveBeenCalled()
    expect(stats.pending).toBe(1)
    const entry = (await withHydrate.list())[0]
    expect(entry.attempts).toBe(1)
    expect(entry.lastError).toBe('证据上传失败')
    expect(entry.nextAttemptAt).toBe(now + 2000)
  })

  it('异常类条目不触发 hydrate', async () => {
    const hydrateEvidence = vi.fn()
    reportException.mockResolvedValue({ success: true, data: {} })
    const withHydrate = createOfflineQueue({
      idbFactory: idb,
      now: () => now,
      identity: () => ({ tenant: '3', user: '7' }),
      confirm,
      reportException,
      hydrateEvidence
    })
    await withHydrate.enqueue({ taskId: 'T1', kind: 'exception', payload: PAYLOAD })

    await withHydrate.replay()

    expect(hydrateEvidence).not.toHaveBeenCalled()
  })
})