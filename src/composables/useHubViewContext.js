/**
 * [OM-UI-P0 2026-12-19] useHubViewContext — 通用视图上下文状态（泛型，无领域字面量）。
 *
 * 调用方用 reactive() 包裹本函数返回的普通对象：
 *   const state = reactive(createHubViewContext(config, { treeViews, today, persistKey }))
 *
 * 注意：所有 getter / 方法均通过 `this` 读写，确保经 reactive 代理访问时依赖追踪与
 * 写通知正常工作（不直接闭包引用原始 state 对象）。
 *
 * 状态：perspective / architecture / asOf / includeHistory；
 * 派生：readonly（asOf !== 注入的 today）、contextKey、contextParams；
 * 持久化：URL query（syncFromRoute/toRouteQuery）与 stateKey + ':viewContext'（serialize/restore/persist/load）。
 *
 * 约束：
 *   · “今天”由 today provider 注入（缺省走平台业务日期工具），组件不各自 new Date()；
 *   · 无 router 环境由本模块只处理普通对象 query，不引用 router；
 *   · 服务端返回 NOT_SUPPORTED/409 时由调用方按服务端结果校正状态。
 */
import { getBusinessToday, isValidDateString } from '@/utils/businessDate'

function normalizeConfig(config) {
  const raw = config && typeof config === 'object' ? config : {}
  const perspectives = Array.isArray(raw.perspectives)
    ? raw.perspectives
      .filter((item) => item && item.key && Array.isArray(item.treeViews) && item.treeViews.length)
      .map((item) => ({
        key: item.key,
        label: item.label || item.key,
        treeViews: [...item.treeViews],
        defaultTreeView: item.defaultTreeView || item.treeViews[0],
        tabs: Array.isArray(item.tabs) ? [...item.tabs] : []
      }))
    : []
  if (!perspectives.length) return null
  const defaultPerspective = perspectives.some((p) => p.key === raw.defaultPerspective)
    ? raw.defaultPerspective
    : perspectives[0].key
  return {
    enabled: raw.enabled !== false,
    defaultPerspective,
    defaultAsOf: raw.defaultAsOf || 'today',
    allowHistory: raw.allowHistory !== false,
    urlSync: raw.urlSync !== false,
    perspectives
  }
}

function resolveDefaultAsOf(cfg, today) {
  const spec = String(cfg.defaultAsOf || 'today')
  if (spec === 'today') return today
  if (spec.startsWith('fixed:')) {
    const fixed = spec.slice('fixed:'.length)
    return isValidDateString(fixed) ? fixed : today
  }
  return isValidDateString(spec) ? spec : today
}

function findPerspective(cfg, key) {
  return cfg ? (cfg.perspectives.find((p) => p.key === key) || null) : null
}

function applySnapshotTo(target, cfg, snapshot) {
  if (!snapshot || typeof snapshot !== 'object') return false
  let changed = false
  if (snapshot.perspective && (!cfg || findPerspective(cfg, snapshot.perspective))) {
    if (target.perspective !== snapshot.perspective) {
      target.perspective = snapshot.perspective
      changed = true
    }
    const p = findPerspective(cfg, snapshot.perspective)
    if (p && !p.treeViews.includes(target.architecture)) {
      target.architecture = p.defaultTreeView
    }
  }
  if (snapshot.architecture) {
    const p = findPerspective(cfg, target.perspective)
    if (!p || p.treeViews.includes(snapshot.architecture)) {
      if (target.architecture !== snapshot.architecture) {
        target.architecture = snapshot.architecture
        changed = true
      }
    }
  }
  const asOfRaw = snapshot.asOf !== undefined ? snapshot.asOf : snapshot.as_of
  if (isValidDateString(asOfRaw)) {
    if (target.asOf !== asOfRaw) {
      target.asOf = asOfRaw
      changed = true
    }
  }
  if (snapshot.includeHistory !== undefined || snapshot.include_history !== undefined) {
    const raw = snapshot.includeHistory !== undefined ? snapshot.includeHistory : snapshot.include_history
    const next = raw === true || raw === 1 || raw === '1' || raw === 'true'
    if (target.includeHistory !== next) {
      target.includeHistory = next
      changed = true
    }
  }
  return changed
}

/**
 * @param {object|null} config 归一化后的 viewContextConfig
 * @param {{ initialState?: object, persistKey?: string, today?: (() => string) | string, treeViews?: object }} options
 */
export function createHubViewContext(config, options = {}) {
  const cfg = normalizeConfig(config)
  const treeViews = options.treeViews && typeof options.treeViews === 'object'
    ? options.treeViews
    : {}
  const persistKey = options.persistKey || ''
  const todayProvider = typeof options.today === 'function'
    ? options.today
    : (typeof options.today === 'string' ? () => options.today : getBusinessToday)

  function today() {
    return todayProvider()
  }

  const state = {
    enabled: !!cfg,
    perspective: '',
    architecture: '',
    asOf: '',
    includeHistory: false
  }

  function initState(target) {
    if (!cfg) {
      target.perspective = ''
      target.architecture = ''
      target.asOf = ''
      target.includeHistory = false
      return
    }
    target.perspective = cfg.defaultPerspective
    const p = findPerspective(cfg, cfg.defaultPerspective)
    target.architecture = p ? p.defaultTreeView : ''
    target.asOf = resolveDefaultAsOf(cfg, today())
    target.includeHistory = false
  }
  initState(state)
  if (options.initialState) applySnapshotTo(state, cfg, options.initialState)

  Object.defineProperties(state, {
    readonly: {
      enumerable: true,
      get() {
        if (!cfg || !this.asOf) return false
        return this.asOf !== today()
      }
    },
    contextKey: {
      enumerable: true,
      get() {
        return `${this.perspective}|${this.architecture}|${this.asOf}|${this.includeHistory ? 1 : 0}`
      }
    },
    contextParams: {
      enumerable: true,
      get() {
        return {
          as_of: this.asOf,
          include_history: this.includeHistory ? '1' : '0'
        }
      }
    },
    availablePerspectives: {
      enumerable: true,
      get() {
        return cfg ? cfg.perspectives.map((p) => ({ key: p.key, label: p.label })) : []
      }
    },
    availableViews: {
      enumerable: true,
      get() {
        if (!cfg) return []
        const p = findPerspective(cfg, this.perspective)
        if (!p) return []
        return p.treeViews.map((key) => ({
          key,
          label: treeViews[key]?.label || key
        }))
      }
    },
    activePerspective: {
      enumerable: true,
      get() {
        return findPerspective(cfg, this.perspective)
      }
    }
  })

  state.setPerspective = function setPerspective(key) {
    if (!cfg) return false
    const p = findPerspective(cfg, key)
    if (!p) return false
    this.perspective = p.key
    if (!p.treeViews.includes(this.architecture)) {
      this.architecture = p.defaultTreeView
    }
    return true
  }
  state.setArchitecture = function setArchitecture(key) {
    if (!cfg) return false
    const p = findPerspective(cfg, this.perspective)
    if (!p || !p.treeViews.includes(key)) return false
    this.architecture = key
    return true
  }
  state.setAsOf = function setAsOf(dateStr) {
    if (!cfg) return false
    if (!isValidDateString(dateStr)) return false
    if (!cfg.allowHistory && dateStr !== today()) return false
    this.asOf = dateStr
    return true
  }
  state.setIncludeHistory = function setIncludeHistory(value) {
    if (!cfg) return false
    this.includeHistory = value === true
    return true
  }
  state.reset = function reset() {
    initState(this)
  }
  state.toContextParams = function toContextParams() {
    return {
      as_of: this.asOf,
      include_history: this.includeHistory ? '1' : '0'
    }
  }
  state.serialize = function serialize() {
    return {
      v: 1,
      perspective: this.perspective,
      architecture: this.architecture,
      asOf: this.asOf,
      includeHistory: this.includeHistory
    }
  }
  state.restore = function restore(snapshot) {
    if (!cfg || !snapshot) return false
    let data = snapshot
    if (typeof snapshot === 'string') {
      try {
        data = JSON.parse(snapshot)
      } catch (e) {
        return false
      }
    }
    if (!data || typeof data !== 'object') return false
    if (data.v !== undefined && data.v !== 1) return false
    return applySnapshotTo(this, cfg, data)
  }
  state.persist = function persist() {
    if (!persistKey || !cfg) return false
    try {
      if (typeof localStorage !== 'undefined') {
        localStorage.setItem(persistKey, JSON.stringify(this.serialize()))
        return true
      }
    } catch (e) {
      // 持久化失败不影响页面
    }
    return false
  }
  state.load = function load() {
    if (!persistKey || !cfg) return false
    try {
      if (typeof localStorage === 'undefined') return false
      const raw = localStorage.getItem(persistKey)
      if (!raw) return false
      return this.restore(raw)
    } catch (e) {
      return false
    }
  }
  state.syncFromRoute = function syncFromRoute(query) {
    if (!cfg || !query || typeof query !== 'object') return false
    const pick = (value) => (Array.isArray(value) ? value[0] : value)
    const snapshot = {}
    const perspective = pick(query.perspective)
    const architecture = pick(query.architecture)
    const asOf = pick(query.as_of) || pick(query.asOf)
    const includeHistory = pick(query.include_history) ?? pick(query.includeHistory)
    if (typeof perspective === 'string' && perspective) snapshot.perspective = perspective
    if (typeof architecture === 'string' && architecture) snapshot.architecture = architecture
    if (typeof asOf === 'string' && asOf) snapshot.asOf = asOf
    if (includeHistory !== undefined && includeHistory !== null && includeHistory !== '') {
      snapshot.includeHistory = includeHistory
    }
    return applySnapshotTo(this, cfg, snapshot)
  }
  state.toRouteQuery = function toRouteQuery() {
    if (!cfg || cfg.urlSync === false) return {}
    return {
      perspective: this.perspective,
      architecture: this.architecture,
      as_of: this.asOf,
      include_history: this.includeHistory ? '1' : '0'
    }
  }
  return state
}
