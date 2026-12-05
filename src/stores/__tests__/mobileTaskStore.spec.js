import { describe, it, expect, vi, beforeEach } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const mocks = vi.hoisted(() => ({
  fetchTaskBoard: vi.fn(),
  normalizeBoardResponse: vi.fn(),
  fetchWorkDetail: vi.fn(),
  confirmTask: vi.fn(),
  reportTaskException: vi.fn(),
  claimTask: vi.fn(),
  enqueue: vi.fn(),
  uploadAttachment: vi.fn(),
  evidencePut: vi.fn(),
  evidenceRemove: vi.fn()
}))

vi.mock('@/services/platform/offlineQueue', async (importOriginal) => {
  const actual = await importOriginal()
  return { ...actual, getOfflineQueue: () => ({ enqueue: mocks.enqueue }) }
})

vi.mock('@/services/domain/X1/taskBoardService', () => ({
  fetchTaskBoard: mocks.fetchTaskBoard,
  normalizeBoardResponse: mocks.normalizeBoardResponse,
  fetchWorkDetail: mocks.fetchWorkDetail,
  confirmTask: mocks.confirmTask,
  reportTaskException: mocks.reportTaskException
}))

vi.mock('@/services/domain/X1/taskService', () => ({
  claimTask: mocks.claimTask
}))

vi.mock('@/services/meta/attachmentService', () => ({
  uploadAttachment: mocks.uploadAttachment
}))

vi.mock('@/services/platform/offlineEvidence', () => ({
  getEvidenceStore: () => ({ put: mocks.evidencePut, remove: mocks.evidenceRemove })
}))

import { useAuthStore } from '@/stores/authStore'
import { useTenantStore } from '@/stores/tenantStore'
import {
  useMobileTaskStore, clearAllClientTokens, TOKEN_KEY_PREFIX
} from '@/stores/mobileTaskStore'

const TASK_ID = 'T-1001'
const TOKEN_KEY = `${TOKEN_KEY_PREFIX}3:7:${TASK_ID}`

function setupIdentity() {
  useAuthStore().user = { user_id: 7, username: 'pda01' }
  useTenantStore().current = { id: 3, code: 'ACME' }
}

describe('mobileTaskStore client_token 持久化', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
    mocks.normalizeBoardResponse.mockReturnValue({ items: [], total: 0, page: 1, pageSize: 20 })
  })

  it('loadList 传 mobile=1，不再传前端 kind 白名单', async () => {
    setupIdentity()
    mocks.fetchTaskBoard.mockResolvedValue({ success: true, data: { items: [], total: 0 } })
    const store = useMobileTaskStore()
    await store.loadList()
    const params = mocks.fetchTaskBoard.mock.calls[0][0]
    expect(params.mobile).toBe(true)
    expect(params.taskKinds).toBeUndefined()
  })

  it('同一任务两次生成复用同一 token，并写入本地', () => {
    setupIdentity()
    const store = useMobileTaskStore()
    const first = store.getOrCreateClientToken(TASK_ID)
    const second = store.getOrCreateClientToken(TASK_ID)

    expect(first).toBeTruthy()
    expect(second).toBe(first)
    expect(localStorage.getItem(TOKEN_KEY)).toBe(first)
  })

  it('刷新（新 store 实例）后从本地复用原 token', () => {
    setupIdentity()
    const first = useMobileTaskStore().getOrCreateClientToken(TASK_ID)

    setActivePinia(createPinia())
    setupIdentity()
    const second = useMobileTaskStore().getOrCreateClientToken(TASK_ID)

    expect(second).toBe(first)
  })

  it('身份缺失时不写本地，仅内存态', () => {
    const store = useMobileTaskStore()
    const token = store.getOrCreateClientToken(TASK_ID)
    expect(token).toBeTruthy()
    expect(localStorage.getItem(TOKEN_KEY)).toBeNull()
    expect(Object.keys(localStorage)).toHaveLength(0)
  })

  it('确认成功后清理 token（内存 + 本地）', async () => {
    setupIdentity()
    mocks.confirmTask.mockResolvedValue({ success: true, data: {} })
    const store = useMobileTaskStore()
    store.taskId = TASK_ID
    const token = store.getOrCreateClientToken()

    const result = await store.submitConfirm({ client_token: token, lines: [{ seq: 1, qty: 1 }] })

    expect(result.ok).toBe(true)
    expect(store.pendingTokens[TASK_ID]).toBeUndefined()
    expect(localStorage.getItem(TOKEN_KEY)).toBeNull()
  })

  it('任务不可执行（TASK_NOT_WORK_TASK）时清理 token', async () => {
    setupIdentity()
    mocks.fetchWorkDetail.mockResolvedValue({
      success: false, code: 'TASK_NOT_WORK_TASK', httpStatus: 409, message: '非作业任务'
    })
    const store = useMobileTaskStore()
    store.taskId = TASK_ID
    store.getOrCreateClientToken()
    expect(localStorage.getItem(TOKEN_KEY)).toBeTruthy()

    await store.openTask(TASK_ID)

    expect(store.pendingTokens[TASK_ID]).toBeUndefined()
    expect(localStorage.getItem(TOKEN_KEY)).toBeNull()
  })

  it('任务详情正常加载时保留 token 供重试复用', async () => {
    setupIdentity()
    mocks.fetchWorkDetail.mockResolvedValue({
      success: true,
      data: {
        task: { task_id: TASK_ID }, work: {}, scan_targets: {},
        execution: { mobile_enabled: true, mobile_profile: 'wms_default', offline_allowed: true }
      }
    })
    const store = useMobileTaskStore()
    store.taskId = TASK_ID
    const before = store.getOrCreateClientToken()

    const err = await store.openTask(TASK_ID)

    expect(err).toBeNull()
    expect(store.execution).toEqual({
      mobile_enabled: true, mobile_profile: 'wms_default', offline_allowed: true
    })
    expect(store.pendingTokens[TASK_ID]).toBe(before)
    expect(localStorage.getItem(TOKEN_KEY)).toBe(before)
  })

  it('clearAllClientTokens 清空本设备全部 rf token', () => {
    setupIdentity()
    const store = useMobileTaskStore()
    store.getOrCreateClientToken(TASK_ID)
    store.getOrCreateClientToken('T-1002')
    localStorage.setItem('other:key', 'keep')

    clearAllClientTokens()

    const keys = Object.keys(localStorage)
    expect(keys).toEqual(['other:key'])
  })
})

describe('mobileTaskStore 离线确认', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
    mocks.enqueue.mockResolvedValue('op-1')
  })

  function storeWithExecution(execution) {
    const store = useMobileTaskStore()
    store.taskId = TASK_ID
    store.execution = execution
    return store
  }

  it('允许离线且传输失败时入队并返回 queued', async () => {
    setupIdentity()
    mocks.confirmTask.mockResolvedValue({
      success: false, errorCode: 'NETWORK_ERROR', message: '网络错误'
    })
    const store = storeWithExecution({ offline_allowed: true, offline_ttl_minutes: 60 })
    const token = store.getOrCreateClientToken()

    const result = await store.submitConfirm({
      client_token: token, lines: [{ seq: 1, qty: 1 }]
    })

    expect(result).toMatchObject({ ok: true, queued: true, opId: 'op-1' })
    const arg = mocks.enqueue.mock.calls[0][0]
    expect(arg.taskId).toBe(TASK_ID)
    expect(arg.kind).toBe('confirm')
    expect(arg.ttlMs).toBe(60 * 60 * 1000)
    expect(arg.payload.client_token).toBe(token)
    expect(typeof arg.payload.client_created_at).toBe('string')
  })

  it('未允许离线时传输失败不入队，token 保留重试', async () => {
    setupIdentity()
    mocks.confirmTask.mockResolvedValue({
      success: false, errorCode: 'NETWORK_ERROR', message: '网络错误'
    })
    const store = storeWithExecution({ offline_allowed: false, offline_ttl_minutes: 0 })
    const token = store.getOrCreateClientToken()

    const result = await store.submitConfirm({ client_token: token, lines: [] })

    expect(result.ok).toBe(false)
    expect(mocks.enqueue).not.toHaveBeenCalled()
    expect(store.pendingTokens[TASK_ID]).toBe(token)
  })

  it('允许离线但业务失败（409）不入队', async () => {
    setupIdentity()
    mocks.confirmTask.mockResolvedValue({
      success: false, httpStatus: 409, code: 'TASK_STATUS_INVALID', message: '任务已完成'
    })
    const store = storeWithExecution({ offline_allowed: true, offline_ttl_minutes: 60 })
    const token = store.getOrCreateClientToken()

    const result = await store.submitConfirm({ client_token: token, lines: [] })

    expect(result.ok).toBe(false)
    expect(result.error.code).toBe('TASK_STATUS_INVALID')
    expect(mocks.enqueue).not.toHaveBeenCalled()
  })
})

describe('mobileTaskStore 证据上传与离线证据', () => {
  const file = new File(['img'], 'photo.jpg', { type: 'image/jpeg' })
  const CAPTURED_AT = '2026-12-05T10:00:00Z'

  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
    mocks.enqueue.mockResolvedValue('op-ev-1')
    mocks.evidencePut.mockResolvedValue('ev-1')
    mocks.evidenceRemove.mockResolvedValue(true)
  })

  function storeWithExecution(execution) {
    const store = useMobileTaskStore()
    store.taskId = TASK_ID
    store.execution = execution
    return store
  }

  it('在线先上传证据，再用 attachment_id 确认', async () => {
    setupIdentity()
    mocks.uploadAttachment.mockResolvedValue({
      success: true, data: { attachment: { id: 501 }, link: {} }
    })
    mocks.confirmTask.mockResolvedValue({ success: true, data: { task_status: 'done' } })
    const store = storeWithExecution({ offline_allowed: true, offline_ttl_minutes: 60 })
    const token = store.getOrCreateClientToken()

    const result = await store.submitConfirm({
      client_token: token,
      evidence: [{ kind: 'photo', file, captured_at: CAPTURED_AT }]
    })

    expect(result.ok).toBe(true)
    expect(mocks.uploadAttachment).toHaveBeenCalledWith(expect.objectContaining({
      targetType: 'task', targetId: TASK_ID, category: 'other', linkRole: 'supporting', file
    }))
    expect(mocks.confirmTask.mock.calls[0][1].evidence).toEqual([
      { attachment_id: 501, kind: 'photo', captured_at: CAPTURED_AT }
    ])
    expect(mocks.evidencePut).not.toHaveBeenCalled()
    expect(mocks.enqueue).not.toHaveBeenCalled()
  })

  it('证据上传传输失败且允许离线：File 落本地，队列只存 local_id', async () => {
    setupIdentity()
    mocks.uploadAttachment.mockResolvedValue({
      success: false, errorCode: 'NETWORK_ERROR', message: '网络错误'
    })
    const store = storeWithExecution({ offline_allowed: true, offline_ttl_minutes: 60 })
    const token = store.getOrCreateClientToken()

    const result = await store.submitConfirm({
      client_token: token,
      evidence: [{ kind: 'photo', file, captured_at: CAPTURED_AT }]
    })

    expect(result).toMatchObject({ ok: true, queued: true, opId: 'op-ev-1' })
    expect(mocks.confirmTask).not.toHaveBeenCalled()
    expect(mocks.evidencePut).toHaveBeenCalledWith(expect.objectContaining({
      taskId: TASK_ID, kind: 'photo', file, capturedAt: CAPTURED_AT
    }))
    const payload = mocks.enqueue.mock.calls[0][0].payload
    expect(payload.evidence).toEqual([
      { local_id: 'ev-1', kind: 'photo', captured_at: CAPTURED_AT }
    ])
    expect(JSON.stringify(payload)).not.toContain('photo.jpg')
  })

  it('证据上传失败且未允许离线：报错且不入队', async () => {
    setupIdentity()
    mocks.uploadAttachment.mockResolvedValue({
      success: false, errorCode: 'NETWORK_ERROR', message: '网络错误'
    })
    const store = storeWithExecution({ offline_allowed: false, offline_ttl_minutes: 0 })

    const result = await store.submitConfirm({
      client_token: store.getOrCreateClientToken(),
      evidence: [{ kind: 'photo', file, captured_at: CAPTURED_AT }]
    })

    expect(result.ok).toBe(false)
    expect(result.error.message).toBe('网络错误')
    expect(mocks.confirmTask).not.toHaveBeenCalled()
    expect(mocks.enqueue).not.toHaveBeenCalled()
  })

  it('本地证据保存失败时不入队', async () => {
    setupIdentity()
    mocks.uploadAttachment.mockResolvedValue({
      success: false, errorCode: 'NETWORK_ERROR', message: '网络错误'
    })
    mocks.evidencePut.mockResolvedValue(null)
    const store = storeWithExecution({ offline_allowed: true, offline_ttl_minutes: 60 })

    const result = await store.submitConfirm({
      client_token: store.getOrCreateClientToken(),
      evidence: [{ kind: 'photo', file, captured_at: CAPTURED_AT }]
    })

    expect(result).toMatchObject({ ok: false, error: { code: 'EVIDENCE_STORE_FAILED' } })
    expect(mocks.enqueue).not.toHaveBeenCalled()
  })

  it('确认传输失败时已上传证据直接入队，不再落本地 Blob', async () => {
    setupIdentity()
    mocks.uploadAttachment.mockResolvedValue({
      success: true, data: { attachment: { id: 9 } }
    })
    mocks.confirmTask.mockResolvedValue({
      success: false, errorCode: 'NETWORK_ERROR', message: '网络错误'
    })
    const store = storeWithExecution({ offline_allowed: true, offline_ttl_minutes: 60 })

    const result = await store.submitConfirm({
      client_token: store.getOrCreateClientToken(),
      evidence: [{ kind: 'photo', file, captured_at: CAPTURED_AT }]
    })

    expect(result).toMatchObject({ ok: true, queued: true })
    expect(mocks.evidencePut).not.toHaveBeenCalled()
    expect(mocks.enqueue.mock.calls[0][0].payload.evidence).toEqual([
      { attachment_id: 9, kind: 'photo', captured_at: CAPTURED_AT }
    ])
  })
})

describe('mobileTaskStore 继续下一单', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
    mocks.fetchTaskBoard.mockResolvedValue({ success: true })
  })

  function board(items) {
    mocks.normalizeBoardResponse.mockReturnValue({ items, total: items.length })
  }

  it('取候选池首条可抢任务并认领，结束后恢复原 scope', async () => {
    board([
      { task_id: 'T-1', status: 'ready', assign_policy: 'direct' },
      { task_id: 'T-2', status: 'ready', assign_policy: 'claim' },
      { task_id: 'T-3', status: 'ready', assign_policy: 'claim' }
    ])
    mocks.claimTask.mockResolvedValue({ success: true })
    const store = useMobileTaskStore()
    store.setScope('mine')

    const res = await store.claimNextTask()

    expect(res).toEqual({ ok: true, id: 'T-2' })
    expect(mocks.claimTask).toHaveBeenCalledWith('T-2')
    expect(store.scope).toBe('mine')
    expect(store.claimingNext).toBe(false)
  })

  it('无可抢任务时返回 empty 且不认领', async () => {
    board([{ task_id: 'T-1', status: 'claimed', assign_policy: 'claim' }])
    const store = useMobileTaskStore()

    const res = await store.claimNextTask()

    expect(res).toEqual({ ok: false, empty: true })
    expect(mocks.claimTask).not.toHaveBeenCalled()
  })

  it('连续点击只认领一次', async () => {
    board([{ task_id: 'T-2', status: 'ready', assign_policy: 'claim' }])
    let resolveClaim
    mocks.claimTask.mockReturnValue(new Promise((resolve) => { resolveClaim = resolve }))
    const store = useMobileTaskStore()

    const first = store.claimNextTask()
    const second = await store.claimNextTask()
    expect(second).toEqual({ ok: false, busy: true })

    resolveClaim({ success: true })
    const res = await first

    expect(res).toEqual({ ok: true, id: 'T-2' })
    expect(mocks.claimTask).toHaveBeenCalledTimes(1)
  })

  it('认领 409 原样返回错误，不重试下一条', async () => {
    board([
      { task_id: 'T-2', status: 'ready', assign_policy: 'claim' },
      { task_id: 'T-3', status: 'ready', assign_policy: 'claim' }
    ])
    mocks.claimTask.mockResolvedValue({
      success: false, code: 'TASK_CLAIM_CONFLICT', message: '任务已被认领'
    })
    const store = useMobileTaskStore()

    const res = await store.claimNextTask()

    expect(res.ok).toBe(false)
    expect(res.error.code).toBe('TASK_CLAIM_CONFLICT')
    expect(mocks.claimTask).toHaveBeenCalledTimes(1)
  })
})