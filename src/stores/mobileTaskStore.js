/**
 * mobileTaskStore - RF 手持作业的最小状态机。
 *
 * 单一事实：
 *   - 列表数值（qty_planned / qty_confirmed / qty_remaining）直接展示服务端值，
 *     前端不重算（见方案 13.2）。
 *   - client_token 由本 store 按 taskId 持久化，重试复用；仅成功或任务不可执行时清理。
 */
import { computed, reactive, ref } from 'vue'
import { defineStore } from 'pinia'
import {
  fetchTaskBoard, normalizeBoardResponse, fetchWorkDetail,
  confirmTask, reportTaskException
} from '@/services/domain/X1/taskBoardService'
import { claimTask } from '@/services/domain/X1/taskService'
import { resolveRfIdentity } from '@/utils/rfIdentity'
import { track } from '@/services/platform/rfTelemetry'
import { getOfflineQueue, isTransportFailure } from '@/services/platform/offlineQueue'
import { uploadAttachment } from '@/services/meta/attachmentService'
import { getEvidenceStore } from '@/services/platform/offlineEvidence'

const PAGE_SIZE = 20

export const TOKEN_KEY_PREFIX = 'rf:token:'

/** localStorage 可用性探测；不可用时返回 null（仅内存 token，刷新即失效）。 */
function safeLocalStorage() {
  try {
    const ls = globalThis.localStorage
    const probe = `${TOKEN_KEY_PREFIX}__probe__`
    ls.setItem(probe, '1')
    ls.removeItem(probe)
    return ls
  } catch {
    return null
  }
}

function tokenStorageKey(id) {
  const identity = resolveRfIdentity()
  const key = normalizeTaskId(id)
  if (!key || !identity) return ''
  return `${TOKEN_KEY_PREFIX}${identity.tenant}:${identity.user}:${key}`
}

function normalizeTaskId(value) {
  return value === undefined || value === null ? '' : String(value)
}

/** 证据引用白名单：入队 payload 只允许 id 引用，绝不携带 File/Blob。 */
function evidenceRef(item) {
  return {
    attachment_id: item.attachment_id,
    kind: item.kind,
    captured_at: item.captured_at
  }
}

/** 在线先上传：把带 File 的证据换成 attachment_id；传输失败时返回未完成项。 */
async function uploadEvidenceFiles(evidence, targetId) {
  const next = []
  for (let i = 0; i < evidence.length; i += 1) {
    const item = evidence[i]
    if (!item || item.attachment_id || !item.file) {
      next.push(item)
      continue
    }
    const res = await uploadAttachment({
      file: item.file,
      targetType: 'task',
      targetId,
      category: 'other',
      linkRole: 'supporting'
    })
    const attachmentId = res?.success === true ? res.data?.attachment?.id : null
    if (!attachmentId) {
      return { evidence: next.concat(evidence.slice(i)), failure: res }
    }
    next.push(evidenceRef({ ...item, attachment_id: attachmentId }))
  }
  return { evidence: next, failure: null }
}

function readStoredToken(key) {
  const ls = safeLocalStorage()
  if (!ls || !key) return ''
  try {
    return ls.getItem(key) || ''
  } catch {
    return ''
  }
}

function writeStoredToken(key, token) {
  const ls = safeLocalStorage()
  if (!ls || !key) return
  try {
    ls.setItem(key, token)
  } catch { /* 配额/隐私模式：静默降级为内存 */ }
}

function removeStoredToken(key) {
  const ls = safeLocalStorage()
  if (!ls || !key) return
  try {
    ls.removeItem(key)
  } catch { /* 静默 */ }
}

/** 清理当前设备全部 RF token（登出用；不依赖身份是否存在）。 */
export function clearAllClientTokens() {
  const ls = safeLocalStorage()
  if (!ls) return
  const keys = []
  try {
    for (let i = 0; i < ls.length; i += 1) {
      const key = ls.key(i)
      if (key && key.startsWith(TOKEN_KEY_PREFIX)) keys.push(key)
    }
    keys.forEach(key => ls.removeItem(key))
  } catch { /* 静默 */ }
}

/** 生成幂等键：crypto.randomUUID 不可用时回落时间戳 + 随机数。 */
export function newClientToken() {
  try {
    const c = globalThis.crypto
    if (c && c.randomUUID) return c.randomUUID()
  } catch { /* 回落 */ }
  return `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
}

/** 归一后端/网络错误：{success:false, code, message} → Error 形状。 */
export function normalizeError(res, fallback = '请求失败') {
  const code = res?.code || res?.businessCode || res?.error_code || ''
  const message = res?.message || res?.error || fallback
  return { code, message }
}

/** 任务不可执行（终态/非作业任务）：token 不再有复用价值，需清理。 */
const NOT_EXECUTABLE_CODES = new Set(['TASK_NOT_FOUND', 'TASK_NOT_WORK_TASK'])

function isTaskNotExecutable(res) {
  if (!res) return false
  const code = String(res.code || res.error_code || '')
  return res.httpStatus === 404 || NOT_EXECUTABLE_CODES.has(code)
}

export const useMobileTaskStore = defineStore('mobileTask', () => {
  const scope = ref('pool')            // pool | mine | exceptions
  const sort = ref('priority')
  const items = ref([])
  const total = ref(0)
  const page = ref(1)
  const loading = ref(false)
  const error = ref(null)

  const taskId = ref('')
  const currentTask = ref(null)
  const work = ref(null)
  const execution = ref({})
  const scanTargets = ref({})
  const capabilities = ref({})
  const allowedExceptionTypes = ref([])

  const pendingTokens = reactive({})
  const submitting = ref(false)
  const claimingNext = ref(false)
  const connection = ref('online')     // online | offline

  const hasMore = computed(() => items.value.length < total.value)

  function setScope(next) {
    if (!['pool', 'mine', 'exceptions'].includes(next)) return
    scope.value = next
  }

  async function loadList({ reset = false } = {}) {
    if (reset) {
      page.value = 1
      items.value = []
    }
    loading.value = true
    error.value = null
    try {
      const res = await fetchTaskBoard({
        scope: scope.value, sort: sort.value,
        mobile: true,
        page: page.value, pageSize: PAGE_SIZE
      })
      if (!res || res.success !== true) {
        error.value = normalizeError(res, '加载任务失败')
        return error.value
      }
      const board = normalizeBoardResponse(res)
      items.value = reset || page.value === 1
        ? board.items
        : items.value.concat(board.items)
      total.value = board.total
      return null
    } finally {
      loading.value = false
    }
  }

  async function loadMore() {
    if (loading.value || !hasMore.value) return null
    page.value += 1
    return loadList({ reset: false })
  }

  /**
   * 幂等键：先读 `rf:token:{tenant}:{user}:{taskId}`，命中则复用（刷新/重试不换 token）；
   * 未命中生成并落本地。身份缺失时仅内存态。
   */
  function getOrCreateClientToken(id = taskId.value) {
    if (!id) return ''
    if (pendingTokens[id]) return pendingTokens[id]
    const key = tokenStorageKey(id)
    const stored = readStoredToken(key)
    if (stored) {
      pendingTokens[id] = stored
      return stored
    }
    const token = newClientToken()
    pendingTokens[id] = token
    writeStoredToken(key, token)
    return token
  }

  function clearClientToken(id = taskId.value) {
    if (!id) return
    delete pendingTokens[id]
    removeStoredToken(tokenStorageKey(id))
  }

  async function openTask(id, { silent = false } = {}) {
    taskId.value = String(id)
    if (!silent) {
      currentTask.value = null
      work.value = null
      error.value = null
    }
    const res = await fetchWorkDetail(taskId.value)
    if (!res || res.success !== true) {
      const err = normalizeError(res, '任务详情加载失败')
      if (!silent) error.value = err
      if (isTaskNotExecutable(res)) clearClientToken(taskId.value)
      return err
    }
    const data = res.data || {}
    currentTask.value = data.task || null
    work.value = data.work || null
    execution.value = data.execution || {}
    scanTargets.value = data.scan_targets || {}
    capabilities.value = data.capabilities || {}
    allowedExceptionTypes.value = data.exceptions?.allowed_types || []
    getOrCreateClientToken(taskId.value)
    track('rf_task_open', { task_id: taskId.value })
    return null
  }

  /** 候选池任务：先认领再进入执行页。 */
  async function claimThenOpen(id) {
    const item = items.value.find(t => String(t.task_id || t.id) === String(id))
    if (item && (item.assign_policy || 'direct') === 'claim' && item.status === 'ready') {
      const res = await claimTask(id)
      if (!res || res.success !== true) return normalizeError(res, '认领失败')
    }
    return null
  }

  /**
   * T17 继续下一单：拉取候选池首条可抢任务并认领。
   *
   * - 只认领 `assign_policy='claim'` 且 `status='ready'` 的条目，不绕过服务端 claim 与 409；
   * - 用 `claimingNext` 做同页去重，避免连续点击重复认领；
   * - 结束后恢复调用前的 scope，不改变用户当前视图。
   */
  async function claimNextTask() {
    if (claimingNext.value) return { ok: false, busy: true }
    claimingNext.value = true
    const previousScope = scope.value
    try {
      scope.value = 'pool'
      const err = await loadList({ reset: true })
      if (err) return { ok: false, error: err }
      const next = items.value.find(item =>
        (item.assign_policy || 'direct') === 'claim' && item.status === 'ready')
      if (!next) return { ok: false, empty: true }
      const id = String(next.task_id || next.id)
      const claimErr = await claimThenOpen(id)
      if (claimErr) return { ok: false, error: claimErr }
      return { ok: true, id }
    } finally {
      scope.value = previousScope
      claimingNext.value = false
    }
  }

  async function refreshTask() {
    if (!taskId.value) return null
    return openTask(taskId.value, { silent: true })
  }

  /** 传输失败/断网时入队：已上传证据留 id，未上传的 File 落到本地 evidence store。 */
  async function enqueueOfflineConfirm({ payload, evidence, profile, failureRes }) {
    const store = getEvidenceStore()
    const refs = []
    for (const item of evidence) {
      if (item?.attachment_id) {
        refs.push(evidenceRef(item))
        continue
      }
      if (!item?.file) continue
      let localId = null
      try {
        localId = await store.put({
          taskId: taskId.value,
          kind: item.kind,
          file: item.file,
          capturedAt: item.captured_at
        })
      } catch {
        localId = null
      }
      if (!localId) {
        return {
          ok: false,
          error: { code: 'EVIDENCE_STORE_FAILED', message: '本地证据保存失败，请联网后重试' }
        }
      }
      refs.push({ local_id: localId, kind: item.kind, captured_at: item.captured_at })
    }
    const ttlMinutes = Number(profile.offline_ttl_minutes)
    const queuedPayload = {
      ...payload,
      client_created_at: payload.client_created_at || new Date().toISOString()
    }
    if (Array.isArray(payload.evidence)) queuedPayload.evidence = refs
    const opId = await getOfflineQueue().enqueue({
      taskId: taskId.value,
      kind: 'confirm',
      ttlMs: ttlMinutes * 60 * 1000,
      payload: queuedPayload
    })
    if (!opId) {
      await Promise.all(refs
        .filter(item => item.local_id)
        .map(item => store.remove(item.local_id).catch(() => false)))
      return { ok: false, error: normalizeError(failureRes, '离线队列已满，确认失败') }
    }
    track('rf_confirm_submit', { task_id: taskId.value, ok: true, offline: true })
    return { ok: true, queued: true, opId }
  }

  async function submitConfirm(payload) {
    submitting.value = true
    try {
      const profile = execution.value || {}
      const offline = profile.offline_allowed === true
        && Number(profile.offline_ttl_minutes) > 0
      let evidence = Array.isArray(payload.evidence) ? payload.evidence.slice() : null

      // 在线先上传：只有传输失败才退化为离线引用，避免服务端 4xx 被当可重试。
      if (evidence && evidence.some(item => item && !item.attachment_id && item.file)) {
        const uploaded = await uploadEvidenceFiles(evidence, taskId.value)
        evidence = uploaded.evidence
        if (uploaded.failure) {
          const disconnected = typeof navigator !== 'undefined' && navigator.onLine === false
          if (offline && (disconnected || isTransportFailure(uploaded.failure))) {
            return await enqueueOfflineConfirm({ payload, evidence, profile, failureRes: uploaded.failure })
          }
          track('rf_confirm_submit', { task_id: taskId.value, ok: false, offline: false })
          return { ok: false, error: normalizeError(uploaded.failure, '证据上传失败') }
        }
      }

      const body = evidence ? { ...payload, evidence } : payload
      const res = await confirmTask(taskId.value, body)
      if (res && res.success === true) {
        clearClientToken(taskId.value)
        track('rf_confirm_submit', { task_id: taskId.value, ok: true, offline: false })
        return { ok: true, data: res.data || {} }
      }
      const disconnected = typeof navigator !== 'undefined' && navigator.onLine === false
      if (offline && (disconnected || isTransportFailure(res))) {
        return await enqueueOfflineConfirm({
          payload: body, evidence: evidence || [], profile, failureRes: res
        })
      }
      track('rf_confirm_submit', { task_id: taskId.value, ok: false, offline: false })
      return { ok: false, error: normalizeError(res, '确认失败') }
    } finally {
      submitting.value = false
    }
  }

  async function submitException(payload) {
    submitting.value = true
    try {
      const body = { ...payload, client_token: getOrCreateClientToken(taskId.value) }
      const res = await reportTaskException(taskId.value, body)
      if (res && res.success === true) {
        clearClientToken(taskId.value)
        return { ok: true, data: res.data || {} }
      }
      return { ok: false, error: normalizeError(res, '异常上报失败') }
    } finally {
      submitting.value = false
    }
  }

  function setConnection(next) {
    connection.value = next
  }

  function reset() {
    taskId.value = ''
    currentTask.value = null
    work.value = null
    execution.value = {}
    scanTargets.value = {}
    capabilities.value = {}
    allowedExceptionTypes.value = []
    error.value = null
    submitting.value = false
  }

  return {
    scope, sort, items, total, page, loading, error,
    taskId, currentTask, work, execution, scanTargets, capabilities,
    allowedExceptionTypes, pendingTokens, submitting, connection, hasMore,
    claimingNext,
    setScope, loadList, loadMore,
    getOrCreateClientToken, clearClientToken,
    openTask, claimThenOpen, claimNextTask, refreshTask,
    submitConfirm, submitException, setConnection, reset
  }
})
