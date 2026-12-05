/**
 * rfTelemetry - RF 手持轻量埋点（前端缓冲 + 批量上报）。
 *
 * 边界（方案 T9）：
 *   - 事件白名单固定 4 类：rf_task_open / rf_step_scan / rf_confirm_submit / rf_offline_replay；
 *   - 禁止条码、客户、库位明文：按键名拉黑 + 字符串截断，不透传 evidence / token；
 *   - 缓冲上限 200 条，`rf:telemetry` 本地留存，20 条/10s 批量；
 *   - `pagehide` 用 sendBeacon 兜底；上报失败只计数，不影响作业。
 *
 * @module services/rfTelemetry
 */
import { apiV1 } from '@/utils/httpClient'

export const TELEMETRY_ENDPOINT = '/api/v1/rf/telemetry'
export const TELEMETRY_BUFFER_KEY = 'rf:telemetry'
export const TELEMETRY_MAX_BUFFER = 200
export const TELEMETRY_BATCH_SIZE = 20
export const TELEMETRY_FLUSH_MS = 10000
export const TELEMETRY_EVENTS = Object.freeze([
  'rf_task_open', 'rf_step_scan', 'rf_confirm_submit', 'rf_offline_replay'
])

const EVENT_SET = new Set(TELEMETRY_EVENTS)
const FORBIDDEN_KEY = /(barcode|serial|customer|location|item_code|hu_no|batch_no|token|evidence|note)/i
const MAX_VALUE_LENGTH = 64

/** localStorage 探测；不可用时降级为内存缓存。 */
function resolveStorage(custom) {
  if (custom) return custom
  try {
    const ls = globalThis.localStorage
    const probe = `${TELEMETRY_BUFFER_KEY}:__probe__`
    ls.setItem(probe, '1')
    ls.removeItem(probe)
    return ls
  } catch {
    const map = new Map()
    return {
      getItem: key => (map.has(key) ? map.get(key) : null),
      setItem: (key, value) => { map.set(key, String(value)) },
      removeItem: (key) => { map.delete(key) }
    }
  }
}

/** 去掉敏感键，只保留短字符串/数字/布尔。 */
export function sanitizeProps(props = {}) {
  const out = {}
  if (!props || typeof props !== 'object') return out
  Object.keys(props).forEach((key) => {
    if (FORBIDDEN_KEY.test(key)) return
    const value = props[key]
    if (typeof value === 'string') out[key] = value.slice(0, MAX_VALUE_LENGTH)
    else if (typeof value === 'number' || typeof value === 'boolean') out[key] = value
  })
  return out
}

function newEventId() {
  try {
    const c = globalThis.crypto
    if (c && c.randomUUID) return c.randomUUID()
  } catch { /* 回落 */ }
  return `evt-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
}

function defaultSend(payload) {
  return apiV1.post('/rf/telemetry', payload)
}

function defaultBeacon(payload) {
  try {
    const nav = globalThis.navigator
    if (!nav || typeof nav.sendBeacon !== 'function') return false
    const blob = new Blob([JSON.stringify(payload)], { type: 'application/json' })
    return nav.sendBeacon(TELEMETRY_ENDPOINT, blob)
  } catch {
    return false
  }
}

/**
 * @param {{
 *   storage?: object,
 *   send?: (payload:object) => Promise<object>,
 *   beacon?: (payload:object) => boolean,
 *   now?: () => number,
 *   idFactory?: () => string,
 *   flushMs?: number,
 *   batchSize?: number
 * }} [options] 测试注入用；生产不传。
 */
export function createRfTelemetry(options = {}) {
  const storage = resolveStorage(options.storage)
  const send = options.send || defaultSend
  const beacon = options.beacon || defaultBeacon
  const clock = options.now || (() => Date.now())
  const idFactory = options.idFactory || newEventId
  const flushMs = options.flushMs === undefined ? TELEMETRY_FLUSH_MS : options.flushMs
  const batchSize = options.batchSize === undefined ? TELEMETRY_BATCH_SIZE : options.batchSize

  let queue = load()
  let timer = null
  let sending = false
  let failures = 0
  let pagehideBound = false

  function load() {
    try {
      const raw = storage.getItem(TELEMETRY_BUFFER_KEY)
      if (!raw) return []
      const parsed = JSON.parse(raw)
      if (!Array.isArray(parsed)) return []
      return parsed
        .filter(item => item && EVENT_SET.has(item.type) && item.event_id)
        .slice(-TELEMETRY_MAX_BUFFER)
    } catch {
      return []
    }
  }

  function persist() {
    try {
      storage.setItem(TELEMETRY_BUFFER_KEY, JSON.stringify(queue))
    } catch { /* 配额/隐私模式：仅内存 */ }
  }

  function schedule() {
    if (timer || sending || !flushMs) return
    timer = setTimeout(() => {
      timer = null
      flush()
    }, flushMs)
  }

  function onPagehide() {
    flushBeacon()
  }

  function bindPagehide() {
    if (pagehideBound || typeof window === 'undefined') return
    window.addEventListener('pagehide', onPagehide)
    pagehideBound = true
  }

  /**
   * 记录一条埋点；类型不在白名单时静默忽略。
   * @returns {string|null} event_id
   */
  function emit(type, props = {}) {
    if (!EVENT_SET.has(type)) return null
    const event = {
      event_id: idFactory(),
      type,
      ts: clock(),
      ...sanitizeProps(props)
    }
    queue.push(event)
    if (queue.length > TELEMETRY_MAX_BUFFER) {
      queue.splice(0, queue.length - TELEMETRY_MAX_BUFFER)
    }
    persist()
    bindPagehide()
    schedule()
    if (queue.length >= batchSize) flush()
    return event.event_id
  }

  /**
   * 批量上报（每批 ≤ batchSize）。失败时保留队列并计数，等待下一轮。
   * @returns {Promise<{sent:number,failed:boolean,failures:number}>}
   */
  async function flush() {
    if (sending || !queue.length) return { sent: 0, failed: false, failures }
    sending = true
    let sent = 0
    let failed = false
    try {
      while (queue.length) {
        const batch = queue.slice(0, batchSize)
        let res
        try {
          res = await send({ events: batch })
        } catch {
          res = null
        }
        if (res && res.success === true) {
          queue.splice(0, batch.length)
          persist()
          sent += batch.length
          failures = 0
        } else {
          failures += 1
          failed = true
          break
        }
      }
    } finally {
      sending = false
      if (timer) {
        clearTimeout(timer)
        timer = null
      }
      if (queue.length) schedule()
    }
    return { sent, failed, failures }
  }

  /** pagehide 兜底：sendBeacon 发一批（≤ 20 条，避免超 64KB），成功才出队。 */
  function flushBeacon() {
    if (!queue.length) return 0
    const batch = queue.slice(0, Math.min(batchSize, TELEMETRY_BATCH_SIZE))
    let ok = false
    try {
      ok = beacon({ events: batch }) !== false
    } catch {
      ok = false
    }
    if (ok) {
      queue.splice(0, batch.length)
      persist()
    }
    return ok ? batch.length : 0
  }

  function clear() {
    queue = []
    failures = 0
    if (timer) {
      clearTimeout(timer)
      timer = null
    }
    try {
      storage.removeItem(TELEMETRY_BUFFER_KEY)
    } catch { /* 静默 */ }
  }

  function unbind() {
    if (!pagehideBound || typeof window === 'undefined') return
    window.removeEventListener('pagehide', onPagehide)
    pagehideBound = false
  }

  return {
    emit, flush, flushBeacon, clear, unbind,
    getBuffer: () => queue.slice(),
    getFailures: () => failures
  }
}

/**
 * 安全埋点入口：任何异常（本地存储不可用等）都不影响作业主流程。
 * @param {string} type 白名单事件名
 * @param {object} [props] 仅保留短字符串/数字/布尔，敏感键自动丢弃
 * @returns {string|null} event_id
 */
export function track(type, props = {}) {
  try {
    return getRfTelemetry().emit(type, props)
  } catch {
    return null
  }
}

let singleton = null

/** 生产单例（懒创建）。 */
export function getRfTelemetry() {
  if (!singleton) singleton = createRfTelemetry()
  return singleton
}

/** 登出 / 测试用：清空并丢弃单例。 */
export function clearTelemetry() {
  if (singleton) {
    singleton.clear()
    singleton.unbind()
  }
  singleton = null
}

export default { createRfTelemetry, getRfTelemetry, clearTelemetry, track }