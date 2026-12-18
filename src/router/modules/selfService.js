/**
 * 员工自助门户路由（P0）
 *  - /self-service/profile             我的信息（脱敏档案）
 *  - /self-service/requests            我的申请（键集分页）
 *  - /self-service/requests/create     发起申请
 *  - /self-service/requests/:id        申请详情
 *
 * 入口可见性由 GET /api/v1/self/catalog 决定：目录为空时页面不展示发起入口。
 */
import expenseRoutes from '@/generated/expenseRoutes.js'

export default [
  {
    // 公开核验页：免登录、无导航壳（二维码指向 /verify/<code>）
    path: '/verify/:code?',
    name: 'document-verify',
    component: () => import('@/views/self-service/VerifyView.vue'),
    meta: {
      title: '证明文书核验',
      public: true,
      layout: 'blank',
      openInNewTab: false,
      hiddenFromMenu: true
    }
  },
  {
    path: '/self-service',
    redirect: '/self-service/profile'
  },
  {
    path: '/self-service/profile',
    name: 'self-service-profile',
    component: () => import('@/views/self-service/ProfileView.vue'),
    meta: { title: '我的信息', requiresAuth: true }
  },
  {
    path: '/self-service/benefits',
    name: 'self-service-benefits',
    component: () => import('@/views/self-service/BenefitsView.vue'),
    meta: { title: '我的福利', requiresAuth: true, hiddenFromMenu: true }
  },
  {
    // [B6/T5] 我的工资条：只含本人已发布结果（未发布/他人 id 服务端 404）
    path: '/self-service/payslips',
    name: 'self-service-payslips',
    component: () => import('@/views/self-service/PayslipsView.vue'),
    meta: { title: '我的工资条', requiresAuth: true, hiddenFromMenu: true }
  },
  {
    path: '/self-service/payslips/:id',
    name: 'self-service-payslip-detail',
    component: () => import('@/views/self-service/PayslipDetailView.vue'),
    meta: { title: '工资条详情', requiresAuth: true, hiddenFromMenu: true }
  },
  // [B3 自助 2026-12-17] 我的目标 / 我的绩效&反馈（入口在 ProfileView 按钮 + DB 自定义菜单）
  {
    path: '/self-service/goals',
    name: 'self-service-goals',
    component: () => import('@/views/self-service/GoalsView.vue'),
    meta: { title: '我的目标', requiresAuth: true, hiddenFromMenu: true }
  },
  {
    path: '/self-service/performance',
    name: 'self-service-performance',
    component: () => import('@/views/self-service/PerformanceView.vue'),
    meta: { title: '我的绩效', requiresAuth: true, hiddenFromMenu: true }
  },
  // [Skills 2026-12-17] 我的技能（custom_page 静态路由，菜单由 v599 迁移登记）
  {
    path: '/self-service/skills',
    name: 'self-service-skills',
    component: () => import('@/views/self-service/SkillsView.vue'),
    meta: { title: '我的技能', requiresAuth: true, hiddenFromMenu: true }
  },
  // [财务费控 EX-05 2026-12-18] 费控自助路由由 YAML seeds.menus + ui_view_config.route 生成
  ...expenseRoutes
    .filter((route) => String(route.path).startsWith('/self-service/'))
    .map((route) => ({ ...route, meta: { ...route.meta, hiddenFromMenu: true } })),
  {
    path: '/self-service/requests',
    name: 'self-service-requests',
    component: () => import('@/views/self-service/RequestsView.vue'),
    meta: { title: '我的申请', requiresAuth: true }
  },
  {
    // 必须放在 :id 之前，避免 "create" 被当作 id 匹配
    path: '/self-service/requests/create',
    name: 'self-service-request-create',
    component: () => import('@/views/self-service/RequestCreateView.vue'),
    meta: { title: '发起申请', requiresAuth: true, hiddenFromMenu: true }
  },
  {
    path: '/self-service/requests/:id',
    name: 'self-service-request-detail',
    component: () => import('@/views/self-service/RequestDetailView.vue'),
    meta: { title: '申请详情', requiresAuth: true, hiddenFromMenu: true }
  },
  // [B6-T7 2026-12-15] 通用员工帮助中心（非 HR 专属：类型/分类/入口由服务配置下发）
  {
    path: '/self/help',
    name: 'self-help',
    component: () => import('@/views/self/HelpCenterView.vue'),
    meta: { title: '帮助中心', requiresAuth: true }
  },
  {
    path: '/self/help/cases',
    name: 'self-help-cases',
    component: () => import('@/views/self/MyHelpCasesView.vue'),
    meta: { title: '我的工单', requiresAuth: true, hiddenFromMenu: true }
  },
  {
    path: '/self/help/cases/:id',
    name: 'self-help-case-detail',
    component: () => import('@/views/self/HelpCaseDetailView.vue'),
    meta: { title: '工单详情', requiresAuth: true, hiddenFromMenu: true }
  }
]