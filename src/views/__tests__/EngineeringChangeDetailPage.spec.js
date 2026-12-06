import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

const mocks = vi.hoisted(() => ({
  getChange: vi.fn(),
  getImpact: vi.fn(),
  submitChange: vi.fn(),
  approveChange: vi.fn(),
  rejectChange: vi.fn(),
  cancelChange: vi.fn(),
  applyChange: vi.fn(),
  setAutoApply: vi.fn()
}))

vi.mock('@/services/domain/D06/engineeringChangeService', () => ({
  getChange: mocks.getChange,
  getImpact: mocks.getImpact,
  submitChange: mocks.submitChange,
  approveChange: mocks.approveChange,
  rejectChange: mocks.rejectChange,
  cancelChange: mocks.cancelChange,
  applyChange: mocks.applyChange,
  setAutoApply: mocks.setAutoApply,
  default: mocks
}))

// [T13-9 2026-11-13] 枚举改为后端 batch 下发后，单元测试禁止走真实网络：
// 之前未 mock 导致 getEnum 重试超时，onMounted 的 await 阻塞详情与影响预览加载。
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
    const fixtures = {
      engineering_change_type: [
        { value: 'new', label: '首次工程 BOM', color: 'primary' },
        { value: 'revise', label: '改版', color: 'primary' },
        { value: 'obsolete', label: '停用', color: 'warning' }
      ],
      diff_line_type: [
        { value: 'add', label: '新增', color: 'success' },
        { value: 'modify', label: '修改', color: 'warning' },
        { value: 'remove', label: '移除', color: 'danger' }
      ]
    }
    const out = {}
    for (const n of names || []) out[n] = fixtures[n] || []
    return out
  })
}))

import { useAuthStore } from '@/stores/authStore'
import EngineeringChangeDetailPage from '../EngineeringChangeDetailPage.vue'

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
      path: '/master-data/engineering-change/:id',
      name: 'engineering-change-detail',
      component: { template: '<div />' }
    }
  ]
})

const BASE_CHANGE = {
  id: 21,
  change_no: 'EC-202611-0009',
  title: '工程 BOM 改版',
  change_type: 'revise',
  status: 'draft',
  effective_date: '2026-11-20',
  project_id: 7,
  item_id: 101,
  target_structure_id: 55,
  reason: '因工艺调整更新用量',
  created_at: '2026-11-03 10:00:00',
  created_by: 'admin',
  applied_at: null,
  applied_by: null,
  lines: [
    {
      id: 1,
      line_no: 1,
      line_type: 'add',
      component_item_id: 201,
      match_key: '201||',
      old_qty_per: null,
      new_qty_per: 2,
      target_structure_id: 55,
      source_structure_id: 66,
      note: ''
    },
    {
      id: 2,
      line_no: 2,
      line_type: 'modify',
      component_item_id: 202,
      match_key: '202||',
      old_qty_per: 1,
      new_qty_per: 3,
      target_structure_id: 55,
      source_structure_id: 66,
      note: ''
    },
    {
      id: 3,
      line_no: 3,
      line_type: 'remove',
      component_item_id: 203,
      match_key: '203||',
      old_qty_per: 1,
      new_qty_per: null,
      target_structure_id: 55,
      source_structure_id: null,
      note: ''
    }
  ]
}

const IMPACT = {
  change_id: 21,
  affected_component_item_ids: [201, 202, 203],
  parent_structures: [
    {
      structure_id: 71,
      item_id: 301,
      usage: 'production',
      revision: 'B',
      status: 'active',
      structure_line_id: 711,
      line_no: 2,
      component_item_id: 202,
      qty_per: 1
    }
  ],
  work_orders: [
    {
      work_order_id: 81,
      work_order_no: 'WO-202611-0001',
      status: 'Released',
      created_at: '2026-11-02 09:00:00',
      components: [{ component_item_id: 202, qty_required: 4 }]
    }
  ],
  impacts: {
    parent_structures: { key: 'parent_structures', label: '父项结构', order: 1, items: [], count: 0, truncated: false },
    work_orders: { key: 'work_orders', label: '在途工单', order: 2, items: [], count: 0, truncated: false },
    purchase_order_lines: {
      key: 'purchase_order_lines',
      label: '未结采购行',
      order: 3,
      items: [{ order_no: 'PO-202612-0001', line_no: '1', item_id: 202, qty: 6, requested_date: '2026-12-20', status: 'open' }],
      count: 1,
      truncated: false
    },
    work_definition_requirements: {
      key: 'work_definition_requirements',
      label: '备件需求',
      order: 4,
      items: [{ code: 'WD-ROUTER', item_id: 202, operation_seq: 10, qty_per: 1 }],
      count: 1,
      truncated: false
    },
    inventory_balances: {
      key: 'inventory_balances',
      label: '库存余额',
      order: 5,
      items: [{ item_id: 202, qty_on_hand: 12, qty_reserved: 2 }],
      count: 1,
      truncated: true
    }
  },
  read_only: true
}

function setPermissions(permissions) {
  const authStore = useAuthStore()
  authStore.$patch({ user: { user_id: 1, username: 'tester', permissions } })
  return authStore
}

async function mountPage(status = 'draft', permissions = null) {
  mocks.getChange.mockResolvedValue({
    success: true,
    data: { ...BASE_CHANGE, status }
  })
  mocks.getImpact.mockResolvedValue({ success: true, data: IMPACT })

  setPermissions(
    permissions || [
      'engineering_change:engineering_change_view',
      'engineering_change:engineering_change_create',
      'engineering_change:engineering_change_approve',
      'engineering_change:engineering_change_apply'
    ]
  )

  await router.push('/master-data/engineering-change/21')
  const w = mount(EngineeringChangeDetailPage, { global: { plugins: [router] } })
  await flushPromises()
  return w
}

describe('EngineeringChangeDetailPage', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
  })

  it('渲染头信息与明细色标', async () => {
    const w = await mountPage('draft')

    expect(w.text()).toContain('EC-202611-0009')
    expect(w.text()).toContain('因工艺调整更新用量')
    expect(w.text()).toContain('2026-11-20')
    expect(w.findAll('[data-test="ec-line-type"]').length).toBe(3)
    expect(w.text()).toContain('新增')
    expect(w.text()).toContain('修改')
    expect(w.text()).toContain('移除')
  })

  it('draft + create 权限：显示提交/取消，隐藏批准/驳回/应用', async () => {
    const w = await mountPage('draft')

    expect(w.find('[data-test="ec-action-submit"]').exists()).toBe(true)
    expect(w.find('[data-test="ec-action-cancel"]').exists()).toBe(true)
    expect(w.find('[data-test="ec-action-approve"]').exists()).toBe(false)
    expect(w.find('[data-test="ec-action-reject"]').exists()).toBe(false)
    expect(w.find('[data-test="ec-action-apply"]').exists()).toBe(false)
  })

  it('in_review + approve 权限：显示批准/驳回/取消，隐藏提交/应用', async () => {
    const w = await mountPage('in_review')

    expect(w.find('[data-test="ec-action-approve"]').exists()).toBe(true)
    expect(w.find('[data-test="ec-action-reject"]').exists()).toBe(true)
    expect(w.find('[data-test="ec-action-cancel"]').exists()).toBe(true)
    expect(w.find('[data-test="ec-action-submit"]').exists()).toBe(false)
    expect(w.find('[data-test="ec-action-apply"]').exists()).toBe(false)
  })

  it('approved + apply 权限：显示应用/取消，隐藏提交/批准/驳回', async () => {
    const w = await mountPage('approved')

    expect(w.find('[data-test="ec-action-apply"]').exists()).toBe(true)
    expect(w.find('[data-test="ec-action-cancel"]').exists()).toBe(true)
    expect(w.find('[data-test="ec-action-submit"]').exists()).toBe(false)
    expect(w.find('[data-test="ec-action-approve"]').exists()).toBe(false)
    expect(w.find('[data-test="ec-action-reject"]').exists()).toBe(false)
  })

  it('无 approve 权限时 in_review 不显示批准/驳回', async () => {
    const w = await mountPage('in_review', [
      'engineering_change:engineering_change_view',
      'engineering_change:engineering_change_create'
    ])

    expect(w.find('[data-test="ec-action-approve"]').exists()).toBe(false)
    expect(w.find('[data-test="ec-action-reject"]').exists()).toBe(false)
    expect(w.find('[data-test="ec-action-cancel"]').exists()).toBe(true)
  })

  it('approved + apply 权限：可切换到期自动应用并调用专用端点', async () => {
    mocks.setAutoApply.mockResolvedValue({
      success: true,
      data: { ...BASE_CHANGE, status: 'approved', is_auto_apply: 1 }
    })
    const w = await mountPage('approved')

    const toggle = w.find('[data-test="ec-auto-apply-switch"]')
    expect(toggle.exists()).toBe(true)
    expect(toggle.classes()).not.toContain('is-disabled')

    await toggle.trigger('click')
    await flushPromises()

    expect(mocks.setAutoApply).toHaveBeenCalledWith('21', true)
  })

  it('applied 终态：自动应用开关只读', async () => {
    const w = await mountPage('applied')

    const toggle = w.find('[data-test="ec-auto-apply-switch"]')
    expect(toggle.exists()).toBe(true)
    expect(toggle.classes()).toContain('is-disabled')
  })

  it('无 apply 权限时自动应用开关只读', async () => {
    const w = await mountPage('approved', [
      'engineering_change:engineering_change_view',
      'engineering_change:engineering_change_create'
    ])

    expect(w.find('[data-test="ec-auto-apply-switch"]').classes()).toContain('is-disabled')
  })

  it('影响预览为只读：展示父项结构与在途工单且不触发写接口', async () => {
    const w = await mountPage('draft')

    expect(mocks.getImpact).toHaveBeenCalledWith('21')
    expect(w.find('[data-test="ec-impact-readonly"]').exists()).toBe(true)
    expect(w.text()).toContain('受影响父项结构')
    expect(w.text()).toContain('在途工单')
    expect(w.text()).toContain('WO-202611-0001')
    expect(w.text()).toContain('301')

    expect(mocks.applyChange).not.toHaveBeenCalled()
    expect(mocks.submitChange).not.toHaveBeenCalled()
    expect(mocks.approveChange).not.toHaveBeenCalled()
    expect(mocks.cancelChange).not.toHaveBeenCalled()
    expect(mocks.rejectChange).not.toHaveBeenCalled()
  })

  it('影响预览按 impacts 注册表渲染扩展段（只读）', async () => {
    const w = await mountPage('draft')

    expect(w.text()).toContain('未结采购行')
    expect(w.text()).toContain('备件需求')
    expect(w.text()).toContain('库存余额')
    expect(w.find('[data-test="ec-impact-purchase_order_lines-table"]').exists()).toBe(true)
    expect(w.text()).toContain('PO-202612-0001')
    expect(w.text()).toContain('WD-ROUTER')
    expect(w.text()).toContain('已截断')

    expect(mocks.applyChange).not.toHaveBeenCalled()
    expect(mocks.setAutoApply).not.toHaveBeenCalled()
  })
})
