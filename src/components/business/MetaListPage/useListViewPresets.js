/**
 * useListViewPresets - 列表「命名视图」本地预设（13.10 B3）
 *
 * 定位：把「列可见集 + 列序 + 列宽 + 分页 + 筛选 + 排序」整体存成一个命名快照，
 * 供页面后续一键切换。纯 localStorage，不进 URL、不进后端，也不改 schema。
 *
 * 与既有单点通道的关系：
 *   - 快照内容复用 `useListPreferences` 的 `normalizePreferences`（同一套清洗规则），
 *     应用快照时仍走 `listPreferences.patch(...)`，不另建一套列设置通道。
 *   - 排序不在 `useListPreferences` 里，这里只做形状归一（{prop, order}），
 *     由页面接入时对接现有排序状态。
 *
 * 存储键：`meta-ui:list-views:<objectType>`（与 `meta-ui:list:<objectType>:<version>`
 * 分离：偏好是「当前状态」，视图是可命名的历史快照）。
 * 形态：{ version: 1, views: { [name]: { ...归一快照, updatedAt } } }
 *
 * 降级：隐私模式 / 配额超限 / 非法 JSON / 版本不匹配 / 键缺失 → 一律按「无预设」处理，
 * 不抛错、不影响页面。
 */
import { ref } from 'vue'
import { normalizePreferences, resolvePageSize } from '@/composables/useListPreferences'

export const VIEW_PRESETS_VERSION = 1
export const VIEW_PRESETS_PREFIX = 'meta-ui:list-views'
const MAX_NAME_LENGTH = 40

export function buildViewPresetsKey(objectType) {
  if (!objectType) return ''
  return `${VIEW_PRESETS_PREFIX}:${objectType}`
}

function isPlainObject(value) {
  return !!value && typeof value === 'object' && !Array.isArray(value)
}

function normalizeName(name) {
  if (typeof name !== 'string') return ''
  return name.trim().slice(0, MAX_NAME_LENGTH)
}

/** 排序快照只接受 { prop, order: 'asc' | 'desc' }，其余形态一律丢弃 */
export function normalizeSort(raw) {
  if (!isPlainObject(raw)) return null
  const prop = typeof raw.prop === 'string' ? raw.prop.trim() : ''
  const order = raw.order === 'desc' ? 'desc' : raw.order === 'asc' ? 'asc' : ''
  if (!prop || !order) return null
  return { prop, order }
}

/** 快照归一：列相关复用 normalizePreferences，排序单独归一 */
export function normalizeViewPreset(raw) {
  const preset = normalizePreferences(raw)
  preset.sort = normalizeSort(raw?.sort)
  return preset
}

function getDefaultStorage() {
  try {
    return typeof window !== 'undefined' ? window.localStorage : null
  } catch {
    return null
  }
}

function readStore(storage, objectType) {
  const empty = { version: VIEW_PRESETS_VERSION, views: {} }
  const key = buildViewPresetsKey(objectType)
  if (!key || !storage) return empty
  let parsed = null
  try {
    parsed = JSON.parse(storage.getItem(key) || 'null')
  } catch {
    return empty
  }
  // 版本不匹配 / 形态非法：整份丢弃（预设是可再生的本地数据，不做迁移）
  if (!isPlainObject(parsed) || parsed.version !== VIEW_PRESETS_VERSION) return empty
  if (!isPlainObject(parsed.views)) return empty
  const views = {}
  for (const [rawName, rawPreset] of Object.entries(parsed.views)) {
    const name = normalizeName(rawName)
    if (!name || !isPlainObject(rawPreset)) continue
    views[name] = {
      ...normalizeViewPreset(rawPreset),
      updatedAt: typeof rawPreset.updatedAt === 'string' ? rawPreset.updatedAt : ''
    }
  }
  return { version: VIEW_PRESETS_VERSION, views }
}

function writeStore(storage, objectType, store) {
  const key = buildViewPresetsKey(objectType)
  if (!key || !storage) return false
  try {
    storage.setItem(key, JSON.stringify(store))
    return true
  } catch {
    return false
  }
}

/**
 * 创建某对象类型的命名视图存取器。
 * @param {{objectType: string, storage?: Storage}} options
 */
export function createViewPresetStore(options = {}) {
  const objectType = options.objectType || ''
  const storage = options.storage ?? getDefaultStorage()

  function list() {
    return Object.entries(readStore(storage, objectType).views)
      .map(([name, preset]) => ({ name, updatedAt: preset.updatedAt || '', preset }))
      .sort((a, b) => String(b.updatedAt).localeCompare(String(a.updatedAt)))
  }

  function get(name) {
    const key = normalizeName(name)
    if (!key) return null
    return readStore(storage, objectType).views[key] || null
  }

  function save(name, prefs, now = new Date().toISOString()) {
    const key = normalizeName(name)
    if (!key) return false
    const store = readStore(storage, objectType)
    store.views[key] = { ...normalizeViewPreset(prefs), updatedAt: now }
    return writeStore(storage, objectType, store)
  }

  function remove(name) {
    const key = normalizeName(name)
    if (!key) return false
    const store = readStore(storage, objectType)
    if (!(key in store.views)) return false
    delete store.views[key]
    return writeStore(storage, objectType, store)
  }

  return { objectType, list, get, save, remove }
}

/**
 * 响应式包装：页面接入时用 `presets.names` 渲染下拉，操作走 `presets.store.*`。
 * 未接入（无人调用）时不存在任何副作用。
 */
export function useListViewPresets(options = {}) {
  const store = createViewPresetStore(options)
  const names = ref(store.list().map(item => item.name))

  function refresh() {
    names.value = store.list().map(item => item.name)
  }

  return {
    store,
    names,
    refresh,
    save(name, prefs) {
      const ok = store.save(name, prefs)
      if (ok) refresh()
      return ok
    },
    remove(name) {
      const ok = store.remove(name)
      if (ok) refresh()
      return ok
    }
  }
}

/**
 * 页面级接线：把「当前列设置 + 分页 + 筛选 + 排序」与命名视图互转。
 * 依赖全部由调用方注入，便于单测；页面侧只管把 ref 传进来。
 * 应用视图时列设置仍走 listPreferences.patch（唯一偏好通道）。
 *
 * @param {{
 *   presets: ReturnType<typeof useListViewPresets>,
 *   isEnabled: {value: boolean},
 *   preferences: {prefs: {value: object}, patch: Function},
 *   pagination: {current: number, pageSize: number},
 *   paginationConfig: {value: object},
 *   filterValues: {value: object},
 *   headerFilterValues: {value: object},
 *   sortInfo: {value: object},
 *   loadList: Function,
 *   autoLoad: () => boolean
 * }} options
 */
export function useViewPresetActions(options) {
  const {
    presets, isEnabled, preferences, pagination, paginationConfig,
    filterValues, headerFilterValues, sortInfo, loadList, autoLoad
  } = options

  function captureViewSnapshot() {
    const prefs = preferences.prefs?.value || {}
    return {
      columnOrder: [...(prefs.columnOrder || [])],
      hidden: [...(prefs.hidden || [])],
      width: { ...(prefs.width || {}) },
      pageSize: pagination.pageSize,
      filters: {
        panel: { ...(filterValues.value || {}) },
        header: { ...(headerFilterValues.value || {}) }
      },
      sort: sortInfo.value?.prop && sortInfo.value?.order
        ? { prop: sortInfo.value.prop, order: sortInfo.value.order }
        : null
    }
  }

  function saveViewPreset(name) {
    if (!isEnabled.value) return false
    return presets.save(name, captureViewSnapshot())
  }

  function applyViewPreset(name) {
    if (!isEnabled.value) return false
    const preset = presets.store.get(name)
    if (!preset) return false
    preferences.patch({
      columnOrder: preset.columnOrder,
      hidden: preset.hidden,
      width: preset.width,
      pageSize: preset.pageSize,
      filters: preset.filters
    })
    pagination.pageSize = resolvePageSize(
      preset.pageSize,
      paginationConfig.value?.pageSizes,
      pagination.pageSize
    )
    pagination.current = 1
    filterValues.value = { ...(preset.filters?.panel || {}) }
    headerFilterValues.value = { ...(preset.filters?.header || {}) }
    sortInfo.value = preset.sort || { prop: null, order: null }
    if (autoLoad()) loadList()
    return true
  }

  function deleteViewPreset(name) {
    return presets.remove(name)
  }

  return {
    viewPresetNames: presets.names,
    saveViewPreset,
    applyViewPreset,
    deleteViewPreset
  }
}