/**
 * 页面类型唯一真源（spec T6 / FE-L1 路由注册表）
 *
 * 新增/调整 page_type 只改本文件，以下 4 处统一从这里取：
 *   1. src/router/dynamicRoutes.js      —— 动态路由组件解析
 *   2. src/utils/routeTemplate.js       —— 菜单默认路径模板
 *   3. src/composables/useMenuPermissions.js —— landing / 叶子菜单判定
 *   4. src/views/GenericTabContainer.vue —— hub tab 的页面族判定
 */

export const PAGE_TYPE = {
  OBJECT_LIST: 'object_list',
  OBJECT_DETAIL: 'object_detail',
  MULTI_OBJECT_HUB: 'multi_object_hub',
  REPORT: 'report',
  WORKLIST: 'worklist',
  RULE_CENTER: 'rule_center',
  CUSTOM_PAGE: 'custom_page',
  DASHBOARD: 'dashboard',
}

/**
 * page_type → 路由组件（懒加载）。
 * 未登记的类型由 dynamicRoutes 回退 object_list；custom_page 必须有静态路由。
 */
export const PAGE_TYPE_COMPONENTS = {
  [PAGE_TYPE.OBJECT_LIST]: () => import('@/components/business/object/GenericObjectList.vue'),
  [PAGE_TYPE.OBJECT_DETAIL]: () => import('@/views/ObjectDetailPage.vue'),
  [PAGE_TYPE.MULTI_OBJECT_HUB]: () => import('@/views/GenericTabContainer.vue'),
  [PAGE_TYPE.REPORT]: () => import('@/views/MetaReportPage.vue'),
  // [N1c 2026-12-14] worklist 复用资源页壳：list.queues 队列条 + list.stats 指标 + 行级动作已在该组件内
  [PAGE_TYPE.WORKLIST]: () => import('@/components/business/MetaResourcePage.vue'),
  [PAGE_TYPE.RULE_CENTER]: () => import('@/views/RuleCenterPage.vue'),
}

/**
 * page_type → 默认路径模板（菜单未显式配置 menu_path / route_template 时使用）。
 */
export const PAGE_TYPE_ROUTE_TEMPLATES = {
  [PAGE_TYPE.OBJECT_LIST]: '/objects/{primary_object_type}',
  [PAGE_TYPE.OBJECT_DETAIL]: '/objects/{primary_object_type}/{id}',
  [PAGE_TYPE.MULTI_OBJECT_HUB]: '/{menu_code}',
  [PAGE_TYPE.WORKLIST]: '/{menu_code}',
  [PAGE_TYPE.CUSTOM_PAGE]: '/{menu_code}',
  [PAGE_TYPE.DASHBOARD]: '/{menu_code}',
}