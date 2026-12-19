/**
 * [OM-UI-P0 2026-12-19] useHubViewContext — 通用视图上下文状态（泛型，无领域字面量）。
 *
 * 调用方用 reactive() 包裹本函数返回的普通对象：
 *   const state = reactive(createHubViewContext(config, { treeViews, today, persistKey }))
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
  return cfg.perspectives.find((p) => p.key === key) || null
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

  const state = {
    enabled: !!cfg,
    perspective: '',
    architecture: '',
    asOf: '',
    includeHistory: false
  }

  function today() {
    return todayProvider()
  }

  function defaultArchitecture(perspectiveKey) {
    const p = cfg ? findPerspective(cfg, perspectiveKey) : null
    return p ? p.defaultTreeView : ''
  }

  function applyPerspective(key) {
    const p = cfg ? findPerspective(cfg, key) : null
    if (!p) return false
    state.perspective = p.key
    if (!p.treeViews.includes(state.architecture)) {
      state.architecture = p.defaultTreeView
    }
    return true
  }

  function reset() {
    if (!cfg) {
      state.perspective = ''
      state.architecture = ''
      state.asOf = ''
      state.includeHistory = false
      return
    }
    state.perspective = cfg.defaultPerspective
    state.architecture = defaultArchitecture(cfg.defaultPerspective)
    state.asOf = resolveDefaultAsOf(cfg, today())
    state.includeHistory = false
  }

  function applySnapshot(snapshot) {
    if (!snapshot || typeof snapshot !== 'object') return false
    let changed = false
    if (snapshot.perspective && (!cfg || findPerspective(cfg, snapshot.perspective))) {
      if (state.perspective !== snapshot.perspective) {
        state.perspective = snapshot.perspective
        changed = true
      }
      const p = cfg ? findPerspective(cfg, snapshot.perspective) : null
      if (p && !p.treeViews.includes(state.architecture)) {
        state.architecture = p.defaultTreeView
      }
    }
    if (snapshot.architecture) {
      const p = cfg ? findPerspective(cfg, state.perspective) : null
      if (!p || p.treeViews.includes(snapshot.architecture)) {
        if (state.architecture !== snapshot.architecture) {
          state.architecture = snapshot.architecture
          changed = true
        }
      }
    }
    if (isValidDateString(snapshot.asOf)) {
      if (state.asOf !== snapshot.asOf) {
        state.asOf = snapshot.asOf
        changed = true
      }
    } else if (isValidDateString(snapshot.as_of)) {
      if (state.asOf !== snapshot.as_of) {
        state.asOf = snapshot.as_of
        changed = true
      }
    }
    if (snapshot.includeHistory !== undefined || snapshot.include_history !== undefined) {
      const raw = snapshot.includeHistory !== undefined ? snapshot.includeHistory : snapshot.include_history
      const next = raw === true || raw === 1 || raw === '1' || raw === 'true'
      if (state.includeHistory !== next) {
        state.includeHistory = next
        changed = true
      }
    }
    return changed
  }

  reset()
  if (options.initialState) applySnapshot(options.initialState)

  Object.defineProperties(state, {
    readonly: {
      enumerable: true,
      get() {
        if (!cfg || !state.asOf) return false
        return state.asOf !== today()
      }
    },
    contextKey: {
      enumerable: true,
      get() {
        return `${state.perspective}|${state.architecture}|${state.asOf}|${state.includeHistory ? 1 : 0}`
      }
    },
    contextParams: {
      enumerable: true,
      get() {
        return {
          as_of: state.asOf,
          include_history: state.includeHistory ? '1' : '0'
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
        const p = findPerspective(cfg, state.perspective)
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
        return cfg ? findPerspective(cfg, state.perspective) : null
      }
    }
  })

  state.setPerspective = (key) => {
    if (!cfg) return false
    const prev = state.perspective
    const ok = applyPerspective(key)
    return ok && (prev !== state.perspective || true)
  }
  state.setArchitecture = (key) => {
    if (!cfg) return false
    const p = findPerspective(cfg, state.perspective)
    if (!p || !p.treeViews.includes(key)) return false
    state.architecture = key
    return true
  }
  state.setAsOf = (dateStr) => {
    if (!cfg) return false
    if (!isValidDateString(dateStr)) return false
    if (!cfg.allowHistory && dateStr !== today()) return false
    state.asOf = dateStr
    return true
  }
  state.setIncludeHistory = (value) => {
    if (!cfg) return false
    state.includeHistory = value === true
    return true
  }
  state.reset = reset
  state.toContextParams = () => ({
    as_of: state.asOf,
    include_history: state.includeHistory ? '1' : '0'
  })
  state.serialize = () => ({
    v: 1,
    perspective: state.perspective,
    architecture: state.architecture,
    asOf: state.asOf,
    includeHistory: state.includeHistory
  })
  state.restore = (snapshot) => {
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
    return applySnapshot(data)
  }
  state.persist = () => {
    if (!persistKey || !cfg) return false
    try {
      if (typeof localStorage !== 'undefined') {
        localStorage.setItem(persistKey, JSON.stringify(state.serialize()))
        return true
      }
    } catch (e) {
      // 持久化失败不影响页面
    }
    return false
  }
  state.load = () => {
    if (!persistKey || !cfg) return false
    try {
      if (typeof localStorage === 'undefined') return false
      const raw = localStorage.getItem(persistKey)
      if (!raw) return false
      return state.restore(raw)
    } catch (e) {
      return false
    }
  }
  state.syncFromRoute = (query) => {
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
    return applySnapshot(snapshot)
  }
  state.toRouteQuery = () => {
    if (!cfg || cfg.urlSync === false) return {}
    return {
      perspective: state.perspective,
      architecture: state.architecture,
      as_of: state.asOf,
      include_history: state.includeHistory ? '1' : '0'
    }
  }
  return state
}
