/**
 * useListViewMode - 列表呈现视图（table / board / calendar）状态
 *
 * [B2 §5.3 ②③ 2026-12-14] 见 spec-list-views-board-calendar §2.3：
 * - `?view=` 当前视图；缺省取 views.default，非法值回落默认；
 * - `?anchor=` 日历锚点（YYYY-MM / YYYY-MM-DD），非法回落当前月；
 * - 未声明 views 的对象恒 table（hasViews=false），URL 不写、DOM 不变。
 */
import { computed, ref, unref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { LIST_VIEW_MODES, normalizeAnchor, resolveListViews } from '@/services/meta/listViewService'

function _readQuery(route, key) {
  const raw = route?.query?.[key]
  return Array.isArray(raw) ? raw[0] : raw
}

function _safeUseRouter() {
  try {
    return useRouter()
  } catch {
    return null
  }
}

function _safeUseRoute() {
  try {
    return useRoute()
  } catch {
    return null
  }
}

function _writeQuery(urlSync, router, route, patch) {
  if (!urlSync || !router) return
  const query = { ...(route?.query || {}), ...patch }
  Object.keys(query).forEach((key) => {
    if (query[key] === '' || query[key] === null || query[key] === undefined) {
      delete query[key]
    }
  })
  const result = router.replace({ query })
  if (result && typeof result.catch === 'function') result.catch(() => {})
}

function _resolveCurrentView(views, urlSync, route, localView) {
  if (!views.hasViews) return 'table'
  if (!urlSync) {
    return views.enabled.includes(localView) ? localView : views.default
  }
  const requested = _readQuery(route, 'view')
  return views.enabled.includes(requested) ? requested : views.default
}

function _applyView(ctx, views, view) {
  if (!views.hasViews || !views.enabled.includes(view)
      || !LIST_VIEW_MODES.includes(view)) return
  if (!ctx.urlSync) {
    ctx.localView.value = view
    return
  }
  _writeQuery(ctx.urlSync, ctx.router, ctx.route, { view })
}

function _applyAnchor(ctx, value) {
  const next = normalizeAnchor(value)
  if (!ctx.urlSync) {
    ctx.localAnchor.value = next
    return
  }
  _writeQuery(ctx.urlSync, ctx.router, ctx.route, { anchor: next })
}

export function useListViewMode(options = {}) {
  const ctx = {
    router: options.router || _safeUseRouter(),
    route: options.route || _safeUseRoute(),
    urlSync: options.urlSync !== false,
    localView: ref(''),
    localAnchor: ref('')
  }

  const views = computed(() => resolveListViews(unref(options.metaConfig)))
  const hasViews = computed(() => views.value.hasViews)
  const currentView = computed(
    () => _resolveCurrentView(views.value, ctx.urlSync, ctx.route, ctx.localView.value))
  const anchor = computed(() => normalizeAnchor(
    ctx.urlSync ? _readQuery(ctx.route, 'anchor') : ctx.localAnchor.value
  ))

  return {
    views,
    hasViews,
    currentView,
    anchor,
    setView: (view) => _applyView(ctx, views.value, view),
    setAnchor: (value) => _applyAnchor(ctx, value),
    showSwitcher: hasViews
  }
}

export default useListViewMode
