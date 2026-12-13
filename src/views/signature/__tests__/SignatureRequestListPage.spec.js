import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import { useAuthStore } from '@/stores/authStore'

// 换壳后每个用例都会挂载完整的 MetaListPage：不卸载会累积 watcher / resize 监听，
// 后续用例耗时逐例增长直至 5s 超时。
enableAutoUnmount(afterEach)

const mocks = vi.hoisted(() => ({
  listSignatureRequests: vi.fn(),
  listSignatureScenes: vi.fn(),
  runSignatureAction: vi.fn(),
  downloadSignatureEvidence: vi.fn()
}))

vi.mock('@/services/domain/D06/signatureService', () => ({
  listSignatureRequests: mocks.listSignatureRequests,
  listSignatureScenes: mocks.listSignatureScenes,
  runSignatureAction: mocks.runSignatureAction,
  downloadSignatureEvidence: mocks.downloadSignatureEvidence,
  default: {}
}))

import { metaService } from '@/services/meta/metaService'
// MetaListPage 内部仍会调 field-policies 等真实端点，单元测试必须隔离网络，
// 否则 ECONNRESET 会让用例挂到 5s 超时。
import { apiV1, apiV2 } from '@/utils/httpClient'

import SignatureRequestListPage from '../SignatureRequestListPage.vue'

vi.spyOn(apiV1, 'get').mockResolvedValue({ success: false, data: null })
vi.spyOn(apiV2, 'get').mockResolvedValue({ success: false, data: null })

// 列口径与 signature_request.yaml 的 ui_view_config.list.columns 一致
// （/ui-meta 下发的是 field/label/enum_values/badge_colors）。
const STATUS_OPTIONS = [
  { value: 'pending', label: '待签署', color: 'info' },
  { value: 'signed', label: '已签署', color: 'success' },
  { value: 'rejected', label: '已拒绝', color: 'danger' }
]
const ORIGIN_OPTIONS = [
  { value: 'manual', label: '手工发起', color: 'info' },
  { value: 'system', label: '系统触发', color: 'primary' }
]

vi.spyOn(metaService, 'getUiMeta').mockResolvedValue({
  label: '签署请求',
  list: {
    columns: [
      { field: 'request_no', label: '签署编号', width: 160 },
      { field: 'subject', label: '主题', width: 220 },
      { field: 'status', label: '状态', width: 100, enum_values: STATUS_OPTIONS },
      { field: 'scene', label: '场景', width: 120, enum_values: [] },
      { field: 'origin', label: '来源', width: 100, enum_values: ORIGIN_OPTIONS },
      { field: 'business_object_type', label: '业务类型', width: 120 },
      { field: 'business_object_id', label: '业务对象 ID', width: 110 },
      { field: 'requested_by', label: '发起人', width: 120 },
      { field: 'created_at', label: '创建时间', width: 160 },
      { field: 'completed_at', label: '完成时间', width: 160 }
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
      path: '/signature-requests',
      name: 'signature-requests',
      component: { template: '<div />' }
    },
    {
      path: '/signature-requests/create',
      name: 'signature-request-create',
      component: { template: '<div />' }
    },
    {
      path: '/signature-requests/:id',
      name: 'signature-request-detail',
      component: { template: '<div />' }
    }
  ]
})

const ITEMS = [
  {
    id: 21,
    request_no: 'SR-202612-0001',
    subject: '采购合同签署',
    status: 'pending',
    scene: 'purchase_contract',
    origin: 'manual',
    business_object_type: 'purchase_order',
    business_object_id: 3001,
    requested_by: '张三',
    created_at: '2026-12-01 09:20:00',
    completed_at: null,
    allowed_actions: [{ id: 'cancel', label: '撤回', style: 'danger' }]
  },
  {
    id: 22,
    request_no: 'SR-202612-0002',
    subject: '框架协议签署',
    status: 'signed',
    scene: 'framework_agreement',
    origin: 'system',
    business_object_type: 'supplier_contract',
    business_object_id: 3002,
    requested_by: '李四',
    created_at: '2026-12-02 10:20:00',
    completed_at: '2026-12-03 11:00:00',
    allowed_actions: []
  }
]

function mountPage() {
  return mount(SignatureRequestListPage, {
    global: { plugins: [router], stubs: { MetaListTableHeader: true } }
  })
}

// MetaListPage → useMenuPermissions.loadMenuPermissions 会等待 authStore.sessionReady
// （未就绪时轮询上限 5s），单测没有应用启动流程，必须手动置位。
function prepareAuthStore() {
  const auth = useAuthStore()
  auth.sessionReady = true
  auth.user = null
}

describe('SignatureRequestListPage', () => {
  beforeEach(async () => {
    setActivePinia(createPinia())
    prepareAuthStore()
    vi.clearAllMocks()
    mocks.listSignatureScenes.mockResolvedValue({
      success: true,
      data: { items: [{ code: 'purchase_contract', name: '采购合同签署' }] }
    })
    mocks.listSignatureRequests.mockResolvedValue({
      success: true,
      data: { items: ITEMS, total: 2 }
    })
    await router.push('/signature-requests')
    await router.isReady()
  })

  it('渲染列与状态徽标，首次请求为 offset 分页', async () => {
    const w = mountPage()
    await flushPromises()

    expect(mocks.listSignatureRequests).toHaveBeenCalledWith({ limit: 20, offset: 0 })
    expect(w.text()).toContain('SR-202612-0001')
    expect(w.text()).toContain('待签署')
    expect(w.text()).toContain('已签署')
    // 时间列保持原口径（yyyy-MM-dd HH:mm:ss），不被格式化成中文日期
    expect(w.text()).toContain('2026-12-01 09:20:00')
    // 行内动作按钮来自该行的 allowed_actions
    expect(w.find('.signature-action-bar').exists()).toBe(true)
    expect(w.text()).toContain('撤回')
  })

  it('筛选后回到第一页并把条件写入请求与 URL', async () => {
    const w = mountPage()
    await flushPromises()

    const selects = w.findAllComponents({ name: 'ElSelect' })
    selects[0].vm.$emit('update:modelValue', ['pending'])
    await flushPromises()
    await w.find('[data-test="sig-search"]').trigger('click')
    await flushPromises()

    expect(mocks.listSignatureRequests).toHaveBeenLastCalledWith({
      limit: 20,
      offset: 0,
      status: 'pending'
    })
    expect(router.currentRoute.value.query.status).toBe('pending')
  })

  it('URL 深链的页码用于首次加载并同步到分页器', async () => {
    await router.push('/signature-requests?status=signed&page=2')

    mountPage()
    await flushPromises()
    // 深链只打一次请求（页码在首次 fetch 内生效，不靠二次 loadList）
    expect(mocks.listSignatureRequests).toHaveBeenCalledTimes(1)
    expect(mocks.listSignatureRequests).toHaveBeenCalledWith({
      limit: 20,
      offset: 20,
      status: 'signed'
    })
  })

  it('点击行进入详情路由', async () => {
    const w = mountPage()
    await flushPromises()

    const table = w.findAllComponents({ name: 'ElTable' })[0]
    table.vm.$emit('row-click', ITEMS[0])
    await flushPromises()

    expect(router.currentRoute.value.name).toBe('signature-request-detail')
    expect(router.currentRoute.value.params.id).toBe('21')
  })

  it('行内动作调用后端动作接口并刷新列表', async () => {
    mocks.runSignatureAction.mockResolvedValue({ success: true, data: {} })

    const w = mountPage()
    await flushPromises()
    const callsBefore = mocks.listSignatureRequests.mock.calls.length

    await w.find('.signature-action-bar button').trigger('click')
    await flushPromises()

    expect(mocks.runSignatureAction).toHaveBeenCalledWith(21, 'cancel', {})
    expect(mocks.listSignatureRequests.mock.calls.length).toBe(callsBefore + 1)
  })

  it('接口失败时清空列表', async () => {
    mocks.listSignatureRequests.mockResolvedValue({
      success: false,
      message: '无权限查看签署请求'
    })

    const w = mountPage()
    await flushPromises()

    expect(w.text()).not.toContain('SR-202612-0001')
    expect(w.text()).toContain('暂无签署请求')
  })
})