/**
 * 电子签署路由（custom_page，菜单见 meta/scripts/init_menu_permissions.py）
 *  - /signature-requests       签署请求列表
 *  - /signature-requests/:id   签署请求详情
 *  - /sign/:token              外部签署页（免登录，独立空白布局）
 */
export default [
  {
    path: '/signature-requests',
    name: 'signature-requests',
    component: () => import('@/views/signature/SignatureRequestListPage.vue'),
    meta: { title: '电子签署', requiresAuth: true }
  },
  {
    path: '/signature-requests/:id',
    name: 'signature-request-detail',
    component: () => import('@/views/signature/SignatureRequestDetailPage.vue'),
    meta: {
      title: '签署请求详情',
      requiresAuth: true,
      hiddenFromMenu: true
    }
  },
  {
    // 外部签署页：token 即凭证，免登录；不渲染侧边栏 / 用户信息。
    path: '/sign/:token',
    name: 'sign-request',
    component: () => import('@/views/signature/SignRequestPage.vue'),
    meta: {
      title: '在线签署',
      public: true,
      layout: 'blank',
      openInNewTab: false,
      hiddenFromMenu: true
    }
  }
]