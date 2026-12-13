import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import { useAuthStore } from '@/stores/authStore'

// 换壳后每个用例都会挂载完整的 MetaListPage：不卸载会累积 watcher / resize 监听，
// 后续用例耗时逐例增长直至 5s 超时。
enableAutoUnmount(afterEach)

const mocks = vi.hoisted(() => ({
  listChanges: vi.fn()
}))

vi.mock('@/services/domain/D06/engineeringChangeService', () => ({
  listChanges: mocks.listChanges,
  default: { listChanges: mocks.listChanges }
}))

// [T13-9 2026-11-13] 枚举改为后端 batch 下发后，单元测试禁止走真实网络：
// 之前未 mock 导致 getEnum 重试超时，onMounted 的 await 阻塞 listChanges。
vi.mock('@/services/meta/metaEnumService', () => ({
  getEnum: vi.fn(async name =>
    name === 'engineering_change_status'
      ? [
          { value: 'draft', label: '草稿', color: 'info' },
          { value: 'in_review', label: '评审中', color: 'primary' },
          { value: 'approved', label: '已批准', color: 'success' },
          { value: 'applied', label: '已应用', color: 'success' },
          { value: 'rejected', label: '已驳回', color: 'danger' }
        ]
      : []
  ),
  getEnumBatch: vi.fn(async names => {
    const out = {}
    for (const n of names || []) out[n] = []
    return out
  })
}))

import { metaService } from '@/services/meta/metaService'
// [M2 2026-12-13] 换壳后 MetaListPage 内部仍会调 field-policies 等真实端点，
// 单元测试必须隔离网络，否则 ECONNRESET 会让用例挂到 5s 超时。
import { apiV1, apiV2 } from '@/utils/httpClient'

import EngineeringChangeListPage from '../EngineeringChangeListPage.vue'

vi.spyOn(apiV1, 'get').mockResolvedValue({ success: false, data: null })
vi.spyOn(apiV2, 'get').mockResolvedValue({ success: false, data: null })

// [M2 2026-12-13] 页面换壳为 MetaListPage：列来自 ui-meta，单元测试不允许走真实网络。
// 列顺序/标签与 engineering_change.yaml 的 ui_view_config.list.columns 保持一致。
vi.spyOn(metaService, 'getUiMeta').mockResolvedValue({
  list: {
    columns: [
      { field: 'change_no', label: '变更单号' },
      { field: 'title', label: '标题' },
      { field: 'status', label: '状态' },
      { field: 'item_no', label: '物料' },
      { field: 'project_no', label: '项目' },
      { field: 'effective_date', label: '生效日' },
      { field: 'is_auto_apply', label: '自动应用' },
      { field: 'line_count', label: '明细数' },
      { field: 'created_at', label: '创建时间' }
    ],
    actions: [],
    filters: []
  }
})

const router = createRouter({
  history: createMemoryHistory(),
  routes: [
    { path: '/', component: { template: '<div />' } },
    {
      path: '/master-data/engineering-change',
      name: 'engineering-change',
      component: { template: '<div />' }
    },
    {
      path: '/master-data/engineering-change/diff',
      name: 'engineering-change-diff',
      component: { template: '<div />' }
    },
    {
      path: '/master-data/engineering-change/:id',
      name: 'engineering-change-detail',
      component: { template: '<div />' }
    }
  ]
})

const ITEMS = [
  {
    id: 11,
    change_no: 'EC-202611-0001',
    title: '工程 BOM 改版',
    status: 'draft',
    item_id: 101,
    item_no: 'FG-101',
    item_name: '总成十号',
    project_id: 7,
    project_no: 'P-10',
    project_name: '项目十',
    effective_date: '2026-11-20',
    line_count: 3,
    created_at: '2026-11-03 10:00:00'
  },
  {
    id: 12,
    change_no: 'EC-202611-0002',
    title: '新增替代料',
    status: 'in_review',
    item_id: 102,
    project_id: null,
    effective_date: '2026-11-25',
    line_count: 1,
    created_at: '2026-11-03 11:00:00'
  }
]

function mountPage() {
  return mount(EngineeringChangeListPage, {
    global: { plugins: [router], stubs: { MetaListTableHeader: true } }
  })
}

// [M2 2026-12-13] MetaListPage → useMenuPermissions.loadMenuPermissions 会等待
// authStore.sessionReady（未就绪时轮询上限 5s），单测无应用启动流程，必须手动置位。
function prepareAuthStore() {
  const auth = useAuthStore()
  auth.sessionReady = true
  auth.user = null
}

describe('EngineeringChangeListPage', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    prepareAuthStore()
    vi.clearAllMocks()
  })

  it('渲染列表列与状态标签', async () => {
    mocks.listChanges.mockResolvedValue({
      success: true,
      data: { items: ITEMS, total: 2, page: 1, page_size: 20 }
    })

    const w = mountPage()
    await flushPromises()

    expect(mocks.listChanges).toHaveBeenCalledTimes(1)
    expect(mocks.listChanges).toHaveBeenCalledWith({ page: 1, page_size: 20 })

    expect(w.findAll('[data-test="ec-row-no"]').length).toBe(2)
    expect(w.text()).toContain('EC-202611-0001')
    expect(w.text()).toContain('工程 BOM 改版')
    expect(w.text()).toContain('草稿')
    expect(w.text()).toContain('评审中')
    expect(w.text()).toContain('2026-11-20')
    expect(w.text()).toContain('FG-101 总成十号')
    expect(w.text()).toContain('P-10 项目十')
    expect(w.text()).toContain('102')
  })

  it('状态筛选带上 status 并重置到第一页', async () => {
    mocks.listChanges.mockResolvedValue({
      success: true,
      data: { items: [ITEMS[0]], total: 1, page: 1, page_size: 20 }
    })

    const w = mountPage()
    await flushPromises()

    const selects = w.findAllComponents({ name: 'ElSelect' })
    expect(selects.length).toBeGreaterThan(0)
    selects[0].vm.$emit('update:modelValue', 'draft')
    await w.find('[data-test="ec-search"]').trigger('click')
    await flushPromises()

    expect(mocks.listChanges).toHaveBeenLastCalledWith({
      page: 1,
      page_size: 20,
      status: 'draft'
    })
  })

  it('点击行进入详情路由', async () => {
    mocks.listChanges.mockResolvedValue({
      success: true,
      data: { items: ITEMS, total: 2, page: 1, page_size: 20 }
    })

    const w = mountPage()
    await flushPromises()

    const table = w.findAllComponents({ name: 'ElTable' })[0]
    table.vm.$emit('row-click', ITEMS[0])
    await flushPromises()

    expect(router.currentRoute.value.name).toBe('engineering-change-detail')
    expect(router.currentRoute.value.params.id).toBe('11')
  })

  it('新建入口跳转差异预览', async () => {
    mocks.listChanges.mockResolvedValue({ success: true, data: { items: [], total: 0 } })

    const w = mountPage()
    await flushPromises()

    await w.find('[data-test="ec-create"]').trigger('click')
    await flushPromises()

    expect(router.currentRoute.value.name).toBe('engineering-change-diff')
  })

  it('接口失败时展示错误并清空列表', async () => {
    mocks.listChanges.mockResolvedValue({ success: false, message: '无权限查看工程变更单' })

    const w = mountPage()
    await flushPromises()

    expect(w.find('[data-test="ec-list-error"]').exists()).toBe(true)
    expect(w.text()).toContain('无权限查看工程变更单')
    expect(w.findAll('[data-test="ec-row-no"]').length).toBe(0)
  })
})
