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

const PAGE_SIZE = 20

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

  function getOrCreateClientToken(id = taskId.value) {
    if (!id) return ''
    if (!pendingTokens[id]) pendingTokens[id] = newClientToken()
    return pendingTokens[id]
  }

  function clearClientToken(id = taskId.value) {
    if (id) delete pendingTokens[id]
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
