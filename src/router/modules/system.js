/**
 * [FR-018] 系统/管理路由 (需要管理员权限)
 *  - 系统管理、权限集、任务调度、审计日志
 */
export default [
  {
    path: '/system-admin',
    name: 'system-admin',
    // [FIX 2026-06-12] 之前误指到 SystemAdmin/index.vue 简化版, 丢失了:
    //   - 行 click 打开 detail drawer
    //   - ID 列 link
    //   - getLogById 拉 extra_data_parsed
    //   - deleted-data-section (DELETE 操作完整明细 JSON 块)
    // 改指完整版 AuditLogManagement.vue, 所有功能立即恢复.
    component: () => import('@/views/SystemManagement/AuditLogManagement.vue'),
    meta: { title: '审计日志管理', requiresAuth: true, requiresAdmin: true }
  },
  {
    path: '/system/permission-set-permission/:roleId',
    name: 'PermissionSetCenter',
    component: () => import('@/views/SystemManagement/PermissionSetCenter.vue'),
    meta: { title: '权限集配置', requiresAuth: true, requiresAdmin: true }
  },
  {
    path: '/system/permission-set-detail/:roleId',
    name: 'PermissionSetDetailContent',
    // [FIX 2026-07-12] 路由原本指向 PermissionSetDetail.vue (简化版, 无联动)
    // 改为 PermissionSetDetailContent.vue, 含 PermissionConfigPanel + useMenuPermission
    // 修复: 权限集详情中勾掉 "管理/编辑" 后对应 "删除" 等操作明细不联动的问题
    component: () => import('@/views/SystemManagement/PermissionSetDetailContent.vue'),
    meta: { title: '权限集详情', requiresAuth: true, requiresAdmin: true }
  },
  {
    path: '/permission-set/:id',
    name: 'PermissionSetDetail',
    component: () => import('@/views/SystemManagement/PermissionSetDetail.vue'),
    meta: {
      title: '权限集详情',
      requiresAuth: true,
      requiresAdmin: true
    }
  },
  {
    // [P1 入口收敛] 本页已由 task.v1 直接接管（TaskCenter.vue：监控 tab + 详情抽屉），
    // 读路径走 /api/v1/tasks。遗留的 task-definitions / task-queues /
    // task-executions / ai-async-tasks 四条路由（scheduled_task 等旧实体泛型列表）
    // 已随菜单收敛一并下线——保留会让 URL 直访落回旧任务体系。
    path: '/system/task-management',
    name: 'task-management',
    component: () => import('@/views/TaskCenter/TaskCenter.vue'),
    meta: { title: '任务管理', requiresAuth: true, requiresAdmin: true }
  },
  {
    // [A15 2026-11-26] 作业任务看板（task_kind 非空；只读聚合）。
    //   非 admin 可访问：权限门禁走 task:read（后端菜单 required_permissions），
    //   行级可见性由 /api/v1/task-board 服务端裁决。
    path: '/task-board',
    name: 'task-board',
    component: () => import('@/views/TaskBoard/TaskBoard.vue'),
    meta: { title: '作业任务看板', requiresAuth: true }
  },
  {
    // 平台运维作业：进程内调度器状态 + 手动触发（只读/触发页，page_type=custom_page）
    path: '/system/platform-ops-jobs',
    name: 'platform-ops-jobs',
    component: () => import('@/views/SystemManagement/PlatformOpsJobs.vue'),
    meta: { title: '平台运维作业', requiresAuth: true, requiresAdmin: true }
  },
  {
    // 统一异步任务账本：执行记录列表 / 详情 / 取消 / 重试（spec IF-002）
    path: '/system/task-runs',
    name: 'task-runs',
    component: () => import('@/views/TaskCenter/TaskRuns.vue'),
    meta: { title: '执行记录', requiresAuth: true, requiresAdmin: true }
  },
  {
    // 作业定义与触发器：运营参数 / 立即运行 / cron·interval·once（spec IF-007/IF-009）
    path: '/system/job-schedules',
    name: 'job-schedules',
    component: () => import('@/views/SystemManagement/JobSchedules.vue'),
    meta: { title: '作业调度', requiresAuth: true, requiresAdmin: true }
  },
  {
    // 打印模板与绑定（spec-print-platform §11 M6）：模板/绑定管理判
    // print_template:{create,update,delete}，故不设 requiresAdmin（权限码即门禁）
    path: '/system/print-platform',
    name: 'print-platform',
    component: () => import('@/views/SystemManagement/PrintPlatform.vue'),
    meta: { title: '打印模板', requiresAuth: true }
  },
  {
    // 集成模块·配置面（spec-integration-module §8 视图一）：连接定义 + 连通性测试
    // 视图由 route.meta.integrationResource + integration_connection.yaml 驱动
    path: '/system/integration-connections',
    name: 'integration-connections',
    component: () => import('@/views/SystemManagement/IntegrationResourceView.vue'),
    meta: {
      title: '集成连接',
      requiresAuth: true,
      requiresAdmin: true,
      integrationResource: {
        objectType: 'integration_connection',
        title: '集成连接',
        subtitle: '配置面：渠道 / 鉴权 / 超时重试；订阅与投递共用同一份连接',
        cardTitle: '连接列表',
        formHint: '密钥只接受引用（env: / vault:），不接受明文；留空表示无密钥。'
      }
    }
  },
  {
    // 集成模块·运行面（§8 视图二）：in/out messages 投递事实 + 单条重试
    // 视图由 route.meta.integrationResource + notification_delivery.yaml 驱动
    path: '/system/integration-deliveries',
    name: 'integration-deliveries',
    component: () => import('@/views/SystemManagement/IntegrationResourceView.vue'),
    meta: {
      title: '消息运行面',
      requiresAuth: true,
      requiresAdmin: true,
      integrationResource: {
        objectType: 'notification_delivery',
        title: '消息运行面',
        subtitle: 'in / out messages：投递事实、失败原因与单条重试',
        cardTitle: '投递实例'
      }
    }
  },
  {
    // 集成模块·入站暂存（S8-P0 2026-11-22）：策略 hold 的原始报文，人工重放/丢弃
    // 视图由 route.meta.integrationResource + collab_inbound_hold.yaml 驱动
    path: '/system/integration-collab-holds',
    name: 'integration-collab-holds',
    component: () => import('@/views/SystemManagement/IntegrationResourceView.vue'),
    meta: {
      title: '入站暂存',
      requiresAuth: true,
      requiresAdmin: true,
      integrationResource: {
        objectType: 'collab_inbound_hold',
        title: '入站暂存',
        subtitle: '跨实例协作：策略命中暂存的原始报文，可人工重放或丢弃',
        cardTitle: '暂存报文'
      }
    }
  },
  {
    // 集成模块·交付面（§8 视图三）：导入批次聚合 + 行级错误 + 错误报告下载
    path: '/system/integration-imports',
    name: 'integration-imports',
    component: () => import('@/views/SystemManagement/IntegrationImports.vue'),
    meta: { title: '导入交付面', requiresAuth: true, requiresAdmin: true }
  },
  {
    // 消息中心（FR-10）：顶栏铃铛入口，登录用户均可访问
    path: '/notifications',
    name: 'notifications',
    component: () => import('@/views/NotificationCenter/NotificationCenterPage.vue'),
    meta: { title: '消息中心', requiresAuth: true }
  },
  {
    // 消息订阅设置（FR-10）：对象类型 × 事件类型 × 通道
    path: '/settings/notifications',
    name: 'notification-settings',
    component: () => import('@/views/Settings/NotificationSettingsPage.vue'),
    meta: { title: '消息订阅设置', requiresAuth: true }
  }
]
