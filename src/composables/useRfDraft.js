/**
 * useRfDraft - RF 扫码进度草稿（单任务单用户）。
 *
 * 单一事实：
 *   - 进度真源仍是 useScanStepMachine，本模块只做持久化副本；
 *   - 存储键统一 `rf:progress:{tenant}:{user}:{taskId}`，JSON v1；
 *   - 指纹同步 FNV-1a 32 位（PDA 多为 http:// 非安全上下文，禁用 crypto.subtle）。
 *
 * 身份键：
 *   tenant = tenantStore.current?.id ?? current?.code
 *   user   = authStore.user?.user_id ?? user?.id ?? user?.username
 *   任一缺失时读写均为 no-op（不写任何 key）。
 */
import { useAuthStore } from '@/stores/authStore'
import { useTenantStore } from '@/stores/tenantStore'

export const DRAFT_VERSION = 1
export const DRAFT_TTL_MS = 12 * 60 * 60 * 1000
export const DRAFT_MAX_ENTRIES = 20
export const DRAFT_MAX_BYTES = 8 * 1024
export const DRAFT_DEBOUNCE_MS = 300

const KEY_PREFIX = 'rf:progress:'

/** 内存兜底存储：localStorage 不可用时仅本会话有效。 */
const memoryStorage = (() => {
  const map = new Map()
  return {
    getItem: key => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => { map.set(key, String(value)) },
    removeItem: (key) => { map.delete(key) },
    key: index => Array.from(map.keys())[index] || null,
    get length() { return map.size }
  }
})()

function resolveStorage(custom) {
  if (custom) return custom
  try {
    const ls = globalThis.localStorage
    const probe = `${KEY_PREFIX}__probe__`
    ls.setItem(probe, '1')
    ls.removeItem(probe)
    return ls
  } catch {
    return memoryStorage
  }
}

function storageKeys(storage) {
  const out = []
  try {
    for (let i = 0; i < storage.length; i += 1) {
      const key = storage.key(i)
      if (key) out.push(key)
    }
  } catch { /* 忽略不可枚举的存储实现 */ }
  return out
}

/** 清理本设备全部 RF 草稿（登出用；不依赖身份是否存在）。 */
export function clearAllDrafts(customStorage) {
  const storage = resolveStorage(customStorage)
  storageKeys(storage).forEach((key) => {
    if (!key.startsWith(KEY_PREFIX)) return
    try {
      storage.removeItem(key)
    } catch { /* 静默 */ }
  })
}

function pick(source, keys) {
  if (!source || typeof source !== 'object') return null
  const out = {}
  keys.forEach((key) => { out[key] = source[key] === undefined ? null : source[key] })
  return out
}

/** 键排序后的稳定序列化（canonical JSON）。 */
export function canonicalJson(value) {
  if (Array.isArray(value)) {
    return `[${value.map(canonicalJson).join(',')}]`
  }
  if (value && typeof value === 'object') {
    return `{${Object.keys(value).sort()
      .map(key => `${JSON.stringify(key)}:${canonicalJson(value[key])}`)
      .join(',')}}`
  }
  return JSON.stringify(value === undefined ? null : value)
}

/** 同步 FNV-1a 32 位哈希。 */
export function fnv1a32(input) {
  const text = String(input)
  let hash = 0x811c9dc5
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i)
    hash = Math.imul(hash, 0x01000193) >>> 0
  }
  return hash >>> 0
}

/**
 * 工作指纹：任务关键字段 + 步骤键序列；`status` 不参与。
 * @param {object} work
 * @param {Array<{key:string}>} steps
 * @returns {number}
 */
export function fingerprint(work = {}, steps = []) {
  const source = work || {}
  return fnv1a32(canonicalJson({
    steps: (steps || []).map(step => step && step.key).filter(Boolean),
    item: pick(source.item, ['code', 'barcode']),
    from_location: pick(source.from_location, ['code']),
    to_location: pick(source.to_location, ['code']),
    batch: pick(source.batch, ['batch_no']),
    handling_unit: pick(source.handling_unit, ['hu_no']),
    uom_code: source.uom_code === undefined ? null : source.uom_code,
    qty_planned: source.qty_planned === undefined ? null : source.qty_planned,
    qty_remaining: source.qty_remaining === undefined ? null : source.qty_remaining,
    stock_status: source.stock_status === undefined ? null : source.stock_status
  }))
}

/**
 * @param {{tenant?:string,user?:string,storage?:object}} [options] 测试注入用；生产不传。
 */
/* eslint-disable max-lines-per-function -- 草稿的防抖/落盘/清理共享同一组闭包，拆分会引入参数透传 */
export function useRfDraft(options = {}) {
  const storage = resolveStorage(options.storage)
  const identityProvided = options.tenant !== undefined || options.user !== undefined
  let timer = null
  let pending = null

  function identity() {
    if (identityProvided) {
      if (!options.tenant || !options.user) return null
      return { tenant: String(options.tenant), user: String(options.user) }
    }
    try {
      const tenantStore = useTenantStore()
      const authStore = useAuthStore()
      const tenant = tenantStore.current?.id ?? tenantStore.current?.code
      const user = authStore.user?.user_id ?? authStore.user?.id ?? authStore.user?.username
      if (tenant && user) return { tenant: String(tenant), user: String(user) }
    } catch { /* 无 active pinia：禁用本地能力 */ }
    return null
  }

  function prefixOf(id) {
    return `${KEY_PREFIX}${id.tenant}:${id.user}:`
  }

  function keyOf(taskId) {
    if (!taskId) return ''
    const id = identity()
    return id ? `${prefixOf(id)}${taskId}` : ''
  }

  function writeDraft(key, data) {
    const payload = {
      v: DRAFT_VERSION,
      savedAt: Date.now(),
      stepIndex: data.stepIndex,
      evidence: data.evidence || {},
      qty: data.qty === undefined || data.qty === null ? '' : String(data.qty),
      fp: data.fp === undefined || data.fp === null ? '' : String(data.fp)
    }
    let raw
    try {
      raw = JSON.stringify(payload)
    } catch {
      return false
    }
    if (raw.length > DRAFT_MAX_BYTES) return false
    try {
      storage.setItem(key, raw)
    } catch {
      return false
    }
    pruneDrafts()
    return true
  }

  /**
   * 保存草稿（300ms 防抖）。返回 false 表示无法保存（身份缺失等）。
   */
  function saveDraft(taskId, data = {}) {
    const key = keyOf(taskId)
    if (!key) return false
    pending = { key, data }
    if (timer) clearTimeout(timer)
    timer = setTimeout(() => {
      timer = null
      flush()
    }, DRAFT_DEBOUNCE_MS)
    return true
  }

  /** 立即写入待保存草稿（页面隐藏 / 卸载时调用）。 */
  function flush() {
    if (timer) {
      clearTimeout(timer)
      timer = null
    }
    if (!pending) return false
    const { key, data } = pending
    pending = null
    return writeDraft(key, data)
  }

  /** 取消待保存草稿，不写盘。 */
  function cancel() {
    if (timer) {
      clearTimeout(timer)
      timer = null
    }
    pending = null
  }

  /**
   * 读取草稿；过期 / 损坏 / 版本不符返回 null 并清理。
   */
  function loadDraft(taskId) {
    const key = keyOf(taskId)
    if (!key) return null
    let raw
    try {
      raw = storage.getItem(key)
    } catch {
      return null
    }
    if (!raw) return null
    let parsed
    try {
      parsed = JSON.parse(raw)
    } catch {
      removeKey(key)
      return null
    }
    if (!parsed || parsed.v !== DRAFT_VERSION || !Number.isFinite(parsed.savedAt)) {
      removeKey(key)
      return null
    }
    if (Date.now() - parsed.savedAt > DRAFT_TTL_MS) {
      removeKey(key)
      return null
    }
    return parsed
  }

  function removeKey(key) {
    try {
      storage.removeItem(key)
    } catch { /* 静默 */ }
  }

  /** 删除单任务草稿（含尚未落盘的防抖任务）。 */
  function clearDraft(taskId) {
    const key = keyOf(taskId)
    if (pending && pending.key === key) {
      pending = null
      if (timer) {
        clearTimeout(timer)
        timer = null
      }
    }
    if (key) removeKey(key)
  }

  /**
   * 清理当前用户的过期草稿并执行 20 条 LRU。
   * @returns {number} 删除条数
   */
  function pruneDrafts(now = Date.now()) {
    const id = identity()
    if (!id) return 0
    const prefix = prefixOf(id)
    const entries = []
    let removed = 0
    storageKeys(storage).forEach((key) => {
      if (!key.startsWith(prefix)) return
      let parsed = null
      try {
        parsed = JSON.parse(storage.getItem(key))
      } catch { /* 损坏 */ }
      if (!parsed || !Number.isFinite(parsed.savedAt) || now - parsed.savedAt > DRAFT_TTL_MS) {
        removeKey(key)
        removed += 1
        return
      }
      entries.push({ key, savedAt: parsed.savedAt })
    })
    if (entries.length > DRAFT_MAX_ENTRIES) {
      entries.sort((a, b) => b.savedAt - a.savedAt)
      entries.slice(DRAFT_MAX_ENTRIES).forEach((entry) => {
        removeKey(entry.key)
        removed += 1
      })
    }
    return removed
  }

  return {
    saveDraft, flush, cancel, loadDraft, clearDraft, pruneDrafts, fingerprint
  }
}