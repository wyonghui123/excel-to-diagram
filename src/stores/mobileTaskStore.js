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
} from '@/services/taskBoardService'
import { claimTask } from '@/services/taskService'
import { useAuthStore } from '@/stores/authStore'
import { useTenantStore } from '@/stores/tenantStore'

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

/**
 * 解析 RF 本地状态身份键（与 useRfDraft 同口径）：
 *   tenant = tenantStore.current?.id ?? current?.code
 *   user   = authStore.user?.user_id ?? user?.id ?? user?.username
 * 任一缺失返回 null（此时不落本地，仅内存态）。
 * @returns {{tenant:string,user:string}|null}
 */
export function resolveRfIdentity() {
  try {
    const tenantStore = useTenantStore()
    const authStore = useAuthStore()
    const tenant = tenantStore.current?.id ?? tenantStore.current?.code
    const user = authStore.user?.user_id ?? authStore.user?.id ?? authStore.user?.username
    if (tenant && user) return { tenant: String(tenant), user: String(user) }
  } catch { /* 无 active pinia：不落本地 */ }
  return null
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
  const scanTargets = ref({})
  const capabilities = ref({})
  const allowedExceptionTypes = ref([])

  const pendingTokens = reactive({})
  const submitting = ref(false)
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
    scanTargets.value = data.scan_targets || {}
    capabilities.value = data.capabilities || {}
    allowedExceptionTypes.value = data.exceptions?.allowed_types || []
    getOrCreateClientToken(taskId.value)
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

  async function refreshTask() {
    if (!taskId.value) return null
    return openTask(taskId.value, { silent: true })
  }

  async function submitConfirm(payload) {
    submitting.value = true
    try {
      const res = await confirmTask(taskId.value, payload)
      if (res && res.success === true) {
        clearClientToken(taskId.value)
        return { ok: true, data: res.data || {} }
      }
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
    scanTargets.value = {}
    capabilities.value = {}
    allowedExceptionTypes.value = []
    error.value = null
    submitting.value = false
  }

  return {
    scope, sort, items, total, page, loading, error,
    taskId, currentTask, work, scanTargets, capabilities,
    allowedExceptionTypes, pendingTokens, submitting, connection, hasMore,
    setScope, loadList, loadMore,
    getOrCreateClientToken, clearClientToken,
    openTask, claimThenOpen, refreshTask,
    submitConfirm, submitException, setConnection, reset
  }
})
