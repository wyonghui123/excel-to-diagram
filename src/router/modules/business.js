/**
 * [FR-018] 业务路由 (需要鉴权)
 *  - 列表/详情/工作台/架构图/账户
 */
export default [
  {
    path: '/archdata-chart',
    name: 'archdata-chart',
    component: () => import('@/views/AADiagramApp/index.vue'),
    meta: {
      title: '架构数据图表',
      requiresAuth: true,
      hiddenFromMenu: true
    }
  },
  {
    path: '/config',
    name: 'config',
    component: () => import('@/views/ConfigApp.vue'),
    meta: { title: '配置', requiresAuth: true }
  },
  {
    path: '/product-management',
    name: 'product-management',
    component: () => import('@/components/business/object/GenericObjectList.vue'),
    props: { objectType: 'product' },
    meta: { title: '产品版本管理', requiresAuth: true }
  },
  {
    path: '/user-permission/:tab?',
    name: 'user-permission',
    component: () => import('@/views/GenericTabContainer.vue'),
    props: { group: 'user-permission' },
    meta: {
      title: '用户与权限管理',
      requiresAuth: true,
      requiresAdmin: true,
      baseTabPath: '/user-permission'
    }
  },
  {
    path: '/business-config/:tab?',
    name: 'business-config',
    component: () => import('@/views/GenericTabContainer.vue'),
    props: { group: 'business-config' },
    meta: {
      title: '业务配置',
      requiresAuth: true,
      requiresAdmin: true,
      baseTabPath: '/business-config'
    }
  },
  {
    path: '/detail/:objectType',
    name: 'ObjectDetailCreate',
    component: () => import('@/views/ObjectDetailPage.vue'),
    meta: {
      title: '新建对象',
      requiresAuth: true,
      objectTypeParam: 'objectType',
      isDetailRoute: true
    }
  },
  {
    path: '/detail/:objectType/:id',
    name: 'ObjectDetail',
    component: () => import('@/views/ObjectDetailPage.vue'),
    meta: {
      title: '对象详情',
      requiresAuth: true,
      objectTypeParam: 'objectType',
      isDetailRoute: true
    }
  },
  {
    path: '/system/archdata',
    name: 'ArchDataManagement',
    component: () => import('@/views/SystemManagement/ArchDataManagement.vue'),
    meta: { title: '架构数据管理', requiresAuth: true }
  },
  {
    path: '/org-management',
    // [模型驱动 2026-10-24] 组织管理页不再有独立 Vue 壳：页面形态取自 org.yaml 的
    //   ui_view_config.hub（左树 = 组织层级，右表 = 组织列表），由通用 hub 页渲染。
    //   name 与 menu_code 对齐，使 dynamicRoutes 的 hasRoute 去重生效（不再重复注册）。
    name: 'org-management',
    component: () => import('@/components/business/MultiObjectHubPage/MultiObjectHubPage.vue'),
    props: { objectType: 'org', menuCode: 'org-management' },
    meta: { title: '组织管理', requiresAuth: true }
  },
  {
    path: '/account',
    name: 'AccountSettings',
    component: () => import('@/views/AccountSettings/index.vue'),
    meta: { title: '账户设置', requiresAuth: true }
  },
  // [P6a-2 v218 2026-11-05] 包装容器查询 / 封箱作业（custom_page 静态路由）。
  {
    path: '/warehouse/handling-unit-docs',
    name: 'handling-unit-docs',
    component: () => import('@/views/HandlingUnitDocs.vue'),
    meta: { title: '包装容器查询', requiresAuth: true }
  },
  {
    path: '/warehouse/handling-unit-seal',
    name: 'handling-unit-seal',
    component: () => import('@/views/HandlingUnitSeal.vue'),
    meta: { title: '封箱作业', requiresAuth: true }
  },
  // [v407 2026-11-29] 供应商待开票台账（custom_page 静态路由，菜单由迁移登记）。
  {
    path: '/purchase/supplier-uninvoiced-ledger',
    name: 'supplier-uninvoiced-ledger',
    component: () => import('@/views/Purchase/SupplierUninvoicedLedger.vue'),
    meta: { title: '供应商待开票台账', requiresAuth: true }
  },
  // [v414 2026-11-30] 设备运行时看板（custom_page 静态路由，菜单由迁移登记）。
  {
    path: '/equipment/equipment-runtime-board',
    name: 'equipment-runtime-board',
    component: () => import('@/views/Equipment/EquipmentRuntimeBoard.vue'),
    meta: { title: '设备运行时', requiresAuth: true }
  },
  // [v546 2026-12-12] 福利工作台（custom_page 静态路由，菜单由迁移登记）。
  {
    path: '/hr-core/benefits',
    name: 'benefit-workbench',
    component: () => import('@/views/Benefit/BenefitWorkbench.vue'),
    meta: { title: '福利工作台', requiresAuth: true }
  },
  // [Skills 2026-12-17] 技能核验（custom_page 静态路由，菜单由 v599 迁移登记）。
  {
    path: '/hr-core/skills/verification',
    name: 'skill-verification',
    component: () => import('@/views/Skill/SkillVerificationView.vue'),
    meta: { title: '技能核验', requiresAuth: true }
  },
  // [Skills 2026-12-17] 团队技能盘点（custom_page 静态路由，菜单由 v599 迁移登记）。
  {
    path: '/hr-core/skills/team-overview',
    name: 'skill-team-overview',
    component: () => import('@/views/Skill/TeamSkillsView.vue'),
    meta: { title: '团队技能盘点', requiresAuth: true }
  },
  // [财务费控 P0 2026-12-18] 报销管理 / 费用政策 / 报销付款（custom_page 静态路由，菜单由 v603 迁移登记）。
  {
    path: '/finance/expenses',
    name: 'expense-claims',
    component: () => import('@/views/expense/ExpenseClaimsView.vue'),
    meta: { title: '费用报销管理', requiresAuth: true }
  },
  {
    path: '/finance/expense-policies',
    name: 'expense-policies',
    component: () => import('@/views/expense/ExpensePoliciesView.vue'),
    meta: { title: '费用政策', requiresAuth: true }
  },
  {
    path: '/finance/expense-payments',
    name: 'expense-payments',
    component: () => import('@/views/expense/ExpenseClaimsView.vue'),
    props: { initialTab: 'payments' },
    meta: { title: '报销付款', requiresAuth: true }
  },
  {
    path: '/finance/expense-budgets',
    name: 'expense-budgets',
    component: () => import('@/views/expense/ExpenseBudgetsView.vue'),
    meta: { title: '费用预算', requiresAuth: true }
  }
]
