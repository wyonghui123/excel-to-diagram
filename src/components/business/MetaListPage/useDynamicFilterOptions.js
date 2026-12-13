/**
 * useDynamicFilterOptions - 动态筛选项懒加载（13.10 B4）
 *
 * 声明（后端已校验后下发）：
 *   field.options_source = { type: 'api', url: '/api/...', label_field, value_field, ttl_ms }
 *
 * 纪律：
 *   - 只在筛选面板首次展开时加载（页面加载不产生额外请求）；
 *   - 结果按 `field.key + url` 缓存，TTL 取声明值（缺省 5min）；
 *   - 同一键并发请求只发一次（in-flight 去重）；
 *   - 请求失败/返回形态不认识 ⇒ 返回空数组，组件继续用静态 options（不回退错误态）。
 *
 * 未声明 options_source 的字段完全不进入本模块，页面行为与旧版一致。
 */
import { ref, watch, toValue } from 'vue'
import { apiRoot, apiV1, apiV2 } from '@/utils/httpClient'

export const DEFAULT_OPTIONS_TTL_MS = 300000
const TTL_RANGE = [1000, 3600000]

function isPlainObject(value) {
  return !!value && typeof value === 'object' && !Array.isArray(value)
}

/** 按点路径取值（'meta.label' 之类），不引入额外依赖 */
function pick(obj, dotPath) {
  if (obj === null || obj === undefined || !dotPath) return undefined
  return String(dotPath)
    .split('.')
    .filter(Boolean)
    .reduce((acc, key) => (acc === null || acc === undefined ? undefined : acc[key]), obj)
}

/** 缓存键：同一字段换 url 视为两份缓存；无合法声明返回空串（不缓存） */
export function buildOptionsCacheKey(field) {
  const source = field?.options_source
  if (!field?.key || !isPlainObject(source) || source.type !== 'api') return ''
  if (typeof source.url !== 'string' || !source.url) return ''
  return `${field.key}::${source.url}`
}

/** 归一 TTL：声明非法/越界时回退默认值并夹取范围 */
export function resolveOptionsTtl(source) {
  const raw = Number(source?.ttl_ms)
  if (!Number.isFinite(raw) || raw <= 0) return DEFAULT_OPTIONS_TTL_MS
  return Math.max(TTL_RANGE[0], Math.min(TTL_RANGE[1], Math.round(raw)))
}

/**
 * 从响应体提取选项数组，兼容三种常见形态：
 *   1) 命名空间解包后的 data 数组（result.data）
 *   2) { data: { items: [...] } }
 *   3) 裸数组 / { items: [...] }
 */
export function extractOptionItems(payload) {
  if (Array.isArray(payload)) return payload
  if (Array.isArray(payload?.data)) return payload.data
  if (Array.isArray(payload?.data?.items)) return payload.data.items
  if (Array.isArray(payload?.items)) return payload.items
  return []
}

/** 按 label_field / value_field 映射成 {label, value}，缺值项丢弃 */
export function mapOptions(items, source) {
  const labelField = source?.label_field || 'label'
  const valueField = source?.value_field || 'value'
  const result = []
  for (const item of items || []) {
    const value = pick(item, valueField)
    if (value === undefined || value === null) continue
    const label = pick(item, labelField)
    result.push({
      value,
      label: label === undefined || label === null || label === '' ? String(value) : String(label)
    })
  }
  return result
}

/** 默认请求器：按 URL 前缀选 httpClient 命名空间（与 metaResourceService 同口径） */
async function defaultRequest(url) {
  const text = String(url || '')
  if (text.startsWith('/api/v1')) {
    return apiV1.get(text.slice('/api/v1'.length) || '/')
  }
  if (text.startsWith('/api/v2')) {
    return apiV2.get(text.slice('/api/v2'.length) || '/')
  }
  if (text.startsWith('/api/')) {
    return apiRoot.get(text)
  }
  return apiV2.get(text)
}

/**
 * 创建动态选项加载器（可注入 request / now，便于单测）。
 * @param {{request?: (url: string) => Promise<any>, now?: () => number}} options
 */
export function createDynamicFilterOptions(options = {}) {
  const request = options.request || defaultRequest
  const now = options.now || (() => Date.now())
  const cache = new Map()
  const inflight = new Map()

  async function load(field, { force = false } = {}) {
    const key = buildOptionsCacheKey(field)
    if (!key) return []
    const source = field.options_source
    const hit = cache.get(key)
    if (!force && hit && hit.expiresAt > now()) return hit.options
    if (inflight.has(key)) return inflight.get(key)

    const promise = (async () => {
      try {
        const payload = await request(source.url)
        const result = mapOptions(extractOptionItems(payload), source)
        cache.set(key, { expiresAt: now() + resolveOptionsTtl(source), options: result })
        return result
      } catch {
        // 失败回退静态 options；不缓存失败，下次展开可重试
        return []
      } finally {
        inflight.delete(key)
      }
    })()
    inflight.set(key, promise)
    return promise
  }

  function invalidate(field) {
    const key = buildOptionsCacheKey(field)
    if (key) cache.delete(key)
  }

  return { load, invalidate, cache, inflight }
}

/**
 * Vue 包装：面板展开（active 变 true）时加载所有声明 api 来源的筛选项。
 * @param {{fields: any, active?: any, request?: Function, now?: Function}} options
 */
export function useDynamicFilterOptions(options = {}) {
  const dynamicOptions = ref({})
  const store = createDynamicFilterOptions(options)

  async function ensureLoaded() {
    const fields = toValue(options.fields) || []
    const targets = fields.filter(field => buildOptionsCacheKey(field))
    if (!targets.length) return
    const loaded = await Promise.all(targets.map(async field => {
      const list = await store.load(field)
      return list.length ? [field.key, list] : null
    }))
    const patch = {}
    loaded.forEach(entry => {
      if (entry) patch[entry[0]] = entry[1]
    })
    if (Object.keys(patch).length) {
      dynamicOptions.value = { ...dynamicOptions.value, ...patch }
    }
  }

  if (options.active !== undefined) {
    watch(
      () => toValue(options.active),
      (visible) => {
        if (visible) ensureLoaded()
      },
      // 面板初始即展开（部分页面）时同样加载；关闭状态不产生请求
      { immediate: true }
    )
  }

  return { dynamicOptions, ensureLoaded, store }
}