import { useMenuPermissions } from '@/composables/useMenuPermissions'

// [DBG 2026-09-04] 产线 console 噪音治理: window 探测 useDebugMode 注册的 __archPage.debug,
//   仅 ?mode=debug 时输出. 产线静默, 排查者调 __archPage.debug.getLogs() 即可取全量.
//   避免 services 层耦合 Vue composable, 同时统一 UI / services 处理方式.
const _dbgLog = (...args) => { const d = (typeof window !== 'undefined' && window.__archPage && window.__archPage.debug); if (d && d.isDebug) d.debugLog(...args) }
const _dbgTrace = (...args) => { const d = (typeof window !== 'undefined' && window.__archPage && window.__archPage.debug); if (d && d.isDebug && typeof d.debugTrace === 'function') d.debugTrace(...args) }

import { useMenuCache } from '@/composables/useMetaCache'
import { resolveRoutePath } from '@/utils/routeTemplate'
import { PAGE_TYPE, PAGE_TYPE_COMPONENTS } from '@/router/pageRegistry'

const STATIC_ROUTE_NAMES = new Set([
  'landing', 'login', 'theme-preview', 'archdata-chart', 'config',
  'test', 'component-comparison', 'navigation-test',
  'ObjectDetail', 'ObjectDetailCreate', 'PermissionSetDetail',
  'AccountSettings', 'PermissionSetCenter', 'PermissionSetDetailContent',
  'system-admin', 'ArchDataManagement',
  // 供应来源规则试算（静态路由在 router/modules/masterData.js 注册）
  'SourcingRuleDetailContent',
  // [P1 入口收敛] 遗留 task-definitions / task-queues / task-executions /
  // ai-async-tasks 已随菜单收敛下线，不再登记为静态路由。
  'task-management',
  // 平台运维作业（custom_page，静态路由在 router/modules/system.js 注册）
  'platform-ops-jobs',
  // 包装容器查询 / 封箱作业（custom_page，静态路由在 router/modules/business.js 注册）
  'handling-unit-docs', 'handling-unit-seal',
  // 供应商待开票台账（custom_page，静态路由在 router/modules/business.js 注册）
  'supplier-uninvoiced-ledger',
  // 设备运行时看板（custom_page，静态路由在 router/modules/business.js 注册）
  'equipment-runtime-board',
  // 福利工作台（custom_page，静态路由在 router/modules/business.js 注册）
  'benefit-workbench',
  // 消息中心 / 订阅设置（FR-10，静态路由在 router/modules/system.js 注册）
  'notifications', 'notification-settings',
  // 电子签署（custom_page，静态路由在 router/modules/signature.js 注册）
  'signature-requests',
  // 技能核验 / 我的技能 / 团队技能盘点（custom_page 静态路由已注册）
  'skill-verification', 'skill-my-skills', 'skill-team-overview'
])

const STATIC_ROUTE_PATHS = new Set([
  '/dev/theme-preview', '/archdata-chart', '/config', '/test',
  '/component-comparison', '/dev/navigation-test', '/account',
  '/detail/', '/system-admin', '/role/', '/org/',
  '/system/role-permission/', '/system/role-detail/',
  '/permission-set/', '/permission-bundle/',
  '/sourcing-rules/calc/',
  '/system/task-management',
  '/system/platform-ops-jobs',
  // 包装容器查询 / 封箱作业（custom_page）
  '/warehouse/handling-unit-docs', '/warehouse/handling-unit-seal',
  // 供应商待开票台账（custom_page）
  '/purchase/supplier-uninvoiced-ledger',
  // 设备运行时看板（custom_page）
  '/equipment/equipment-runtime-board',
  // 福利工作台（custom_page）
  '/hr-core/benefits',
  // 消息中心 / 订阅设置（FR-10）
  '/notifications', '/settings/notifications',
  // 电子签署（custom_page）
  '/signature-requests',
  // 技能核验 / 我的技能 / 团队技能盘点（custom_page）
  '/hr-core/skills/verification', '/self-service/skills',
  '/hr-core/skills/team-overview',
])

let _routesRegistered = false
let _registeredPathKeys = new Set()

function _resolveComponent(menu) {
  const component = PAGE_TYPE_COMPONENTS[menu.page_type]
  if (component) return component

  if (menu.page_type === PAGE_TYPE.CUSTOM_PAGE) {
    console.warn(
      `[DynamicRoutes] menu "${menu.menu_code}" page_type=custom_page requires a static route ` +
      `in router/index.js. No dynamic route will be registered — page will be blank.`
    )
    return null
  }
  console.warn(
    `[DynamicRoutes] unknown page_type "${menu.page_type}" for menu "${menu.menu_code}", ` +
    `falling back to object_list`
  )
  return PAGE_TYPE_COMPONENTS[PAGE_TYPE.OBJECT_LIST]
}

function _buildProps(menu) {
  const props = {}

  if ([PAGE_TYPE.OBJECT_LIST, PAGE_TYPE.REPORT, PAGE_TYPE.WORKLIST].includes(menu.page_type)) {
    if (menu.primary_object_type) {
      props.objectType = menu.primary_object_type
    }
  }

  if (menu.page_type === PAGE_TYPE.MULTI_OBJECT_HUB) {
    props.group = menu.menu_code
  }

  if (menu.object_types && menu.object_types.length > 0) {
    props.objectTypes = menu.object_types
  }

  if (menu.page_config && typeof menu.page_config === 'object' && Object.keys(menu.page_config).length > 0) {
    props.pageConfig = menu.page_config
  }

  return Object.keys(props).length > 0 ? props : undefined
}

function _isStaticRoute(name, path) {
  if (name && STATIC_ROUTE_NAMES.has(name)) return true
  if (path) {
    for (const staticPath of STATIC_ROUTE_PATHS) {
      if (path.startsWith(staticPath)) return true
    }
  }
  return false
}

function _registerRoute(router, menu) {
  const component = _resolveComponent(menu)
  if (!component) {
    _dbgLog(`[DynamicRoutes] SKIP ${menu.menu_code}: no component (page_type=${menu.page_type})`)
    return false
  }

  const path = resolveRoutePath(menu)

  if (_isStaticRoute(menu.menu_code, path)) {
    _dbgLog(`[DynamicRoutes] SKIP ${menu.menu_code}: static route (path=${path})`)
    return false
  }

  const pathKey = `${path}|${menu.menu_code}`
  if (_registeredPathKeys.has(pathKey)) {
    _dbgLog(`[DynamicRoutes] SKIP ${menu.menu_code}: already registered pathKey`)
    return false
  }

  const name = menu.menu_code

  if (router.hasRoute(name)) {
    _dbgLog(`[DynamicRoutes] skip duplicate: ${name} (already registered)`)
    _registeredPathKeys.add(pathKey)
    return false
  }

  _dbgLog(`[DynamicRoutes] REGISTER ${menu.menu_code}: path=${path}, page_type=${menu.page_type}`)

  const route = {
    path,
    name,
    component,
    meta: {
      title: menu.menu_name || menu.menu_code,
      requiresAuth: true,
      requiredPermissions: menu.required_permissions || [],
      requiredAny: menu.required_any_permission || false,
      dataPermissionHint: menu.data_permission_hint || null,
      pageType: menu.page_type || null,
      primaryObjectType: menu.primary_object_type || null,
    },
  }

  const props = _buildProps(menu)
  if (props) {
    route.props = props
  }

  router.addRoute(route)
  _registeredPathKeys.add(pathKey)
  return true
}

export async function generateDynamicRoutes(router) {
  // [FIX 2026-09-26] 短路条件与 isDynamicRouteRegistered() 谓词保持一致 (要求 size>0):
  //   旧实现仅看 _routesRegistered, 与 isDynamicRouteRegistered() (_routesRegistered && size>0)
  //   矛盾 —— 0 注册时 beforeEach 判定"未注册"反复调用本函数, 却被顶部短路, 形成永久死锁,
  //   后续导航永远无法补注册 (用户实测: 硬刷新深链空白 + No match warn)。
  if (_routesRegistered && _registeredPathKeys.size > 0) return

  const { accessibleMenus, loadMenuPermissions } = useMenuPermissions()
  const menuCache = useMenuCache()

  let menus = []
  try {
    await loadMenuPermissions()
    menus = accessibleMenus.value || []

    _dbgLog('[DynamicRoutes] accessibleMenus:', menus.length, menus.map(m => m.menu_code))

    if (menus.length > 0) {
      const menuCacheForStore = useMenuCache()
      const cached = menuCacheForStore.getCache()
      menuCacheForStore.setCache(menus, cached?.version || null)
    }
  } catch (e) {
    console.warn('[DynamicRoutes] api load failed, using cache:', e)
    const cached = menuCache.getCache()
    menus = cached?.data || []
  }

  let count = 0
  for (const menu of menus) {
    if (!menu.menu_code || menu.menu_code === 'dashboard') continue

    const flatMenus = [menu]
    if (menu.children && menu.children.length > 0) {
      flatMenus.push(...menu.children.filter(c => c.menu_code !== 'dashboard'))
    }

    _dbgLog(`[DynamicRoutes] processing ${menu.menu_code}, children: ${menu.children?.length || 0}, flatMenus: ${flatMenus.length}`)

    for (const m of flatMenus) {
      if (_registerRoute(router, m)) count++
    }
  }

  // [FIX 2026-09-26] 仅在确实注册了路由时置位:
  //   注册 0 条 (菜单 API 失败且无缓存 / 全是 static/custom_page) 时不置位,
  //   允许后续导航重跑本函数补注册, 消除"已注册却匹配不到"的死锁状态。
  if (count > 0) {
    _routesRegistered = true
  }
  _dbgLog(`[DynamicRoutes] registered ${count} dynamic routes`)
  return count
}

export function isDynamicRouteRegistered() {
  return _routesRegistered && _registeredPathKeys.size > 0
}

export function resetDynamicRoutes() {
  _routesRegistered = false
  _registeredPathKeys = new Set()
}
