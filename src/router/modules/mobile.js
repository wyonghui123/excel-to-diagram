/**
 * 移动端（RF 手持）路由。
 *
 * meta.layout = 'mobile' ⇒ AppRootLayout 只渲染 MobileLayout + <slot/>，
 * 不加载 PC 侧栏 / 多标签。两条路由均为独立页面，不进 keep-alive 缓存
 * （进出须重置扫码缓冲与步骤状态）。
 */
export default [
  {
    path: '/m',
    name: 'mobile-task-list',
    component: () => import('@/views/mobile/MobileTaskList.vue'),
    meta: { layout: 'mobile', title: '现场作业', permission: 'task:read' }
  },
  {
    path: '/m/task/:taskId',
    name: 'mobile-task-execute',
    component: () => import('@/views/mobile/MobileTaskExecute.vue'),
    meta: { layout: 'mobile', title: '作业执行', permission: 'task:read' }
  }
]
