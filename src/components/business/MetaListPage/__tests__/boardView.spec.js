/**
 * [B2 §5.3 ②③ 2026-12-14] 看板视图（spec §6 A-3 / A-4 / A-5 / A-8 / A-10）
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const executeAction = vi.fn()
vi.mock('@/services/meta/boService', () => ({
  default: { executeAction: (...args) => executeAction(...args) }
}))

import MetaBoardView from '../MetaBoardView.vue'

const columns = [
  { value: 'APPLIED', label: '已投递' },
  { value: 'SCREENING', label: '筛选中' },
  { value: 'HIRED', label: '已入职' }
]

const cardFields = [
  { prop: 'candidate_id', label: '候选人' },
  { prop: 'applied_at', label: '投递时间' }
]

const move = { action: 'move_stage', field: 'to_stage', idField: 'application_ids' }

function _mount(overrides = {}) {
  return mount(MetaBoardView, {
    props: {
      objectType: 'job_application',
      columns,
      rows: [
        { id: 1, stage: 'APPLIED', candidate_id: '王**', applied_at: '2026-12-01' },
        { id: 2, stage: 'APPLIED', candidate_id: '李**', applied_at: '2026-12-02' },
        { id: 3, stage: 'SCREENING', candidate_id: '赵**', applied_at: '2026-12-03' }
      ],
      cardFields,
      groupField: 'stage',
      move,
      collapsed: [],
      total: 3,
      ...overrides
    }
  })
}

describe('MetaBoardView', () => {
  beforeEach(() => {
    executeAction.mockReset()
    executeAction.mockResolvedValue({ success: true })
  })

  it('列顺序取声明、计数与行数一致（A-3）', () => {
    const wrapper = _mount()
    const rendered = wrapper.findAll('[data-test="board-column"]')
    expect(rendered.map((node) => node.attributes('data-column')))
      .toEqual(['APPLIED', 'SCREENING', 'HIRED'])
    const counts = wrapper.findAll('[data-test="board-column-count"]').map((n) => n.text())
    expect(counts).toEqual(['2', '1', '0'])
    expect(wrapper.findAll('[data-test="board-card"]')).toHaveLength(3)
  })

  it('折叠列仅布局折叠，计数仍可见', () => {
    const wrapper = _mount({ collapsed: ['HIRED'] })
    expect(wrapper.findAll('[data-test="board-column"]')).toHaveLength(2)
    const collapsed = wrapper.find('[data-test="board-column-collapsed"]')
    expect(collapsed.attributes('data-column')).toBe('HIRED')
    expect(collapsed.text()).toContain('展开')
  })

  // [TESTFIX 2026-12-14] 拖拽两条用例要真实挂载 + 走完一次 async 动作，单跑约 0.6s；
  // 全量并行跑时（49 文件 / 795 用例）会被 CPU 争用拖到 5s 默认上限之外而假失败。
  // 只放宽这两条，其余用例保持默认上限以保留“真挂起”的发现能力。
  it('拖拽成功：调用既有动作 id 并局部更新分组字段（A-4）', async () => {
    const wrapper = _mount()
    const card = wrapper.find('[data-row-id="1"]')
    await card.trigger('dragstart')
    await wrapper.find('[data-column="SCREENING"]').trigger('drop')
    await flushPromises()

    expect(executeAction).toHaveBeenCalledWith(
      'job_application', 1, 'move_stage',
      { to_stage: 'SCREENING', application_ids: [1] })
    expect(wrapper.props('rows')[0].stage).toBe('SCREENING')
    expect(wrapper.emitted('move')[0][0]).toMatchObject({ to: 'SCREENING', success: true })
  }, 20000)

  it('动作失败：卡片回滚原位并抛失败事件（A-4）', async () => {
    executeAction.mockResolvedValue({ success: false, message: '阶段冲突' })
    const wrapper = _mount()
    const card = wrapper.find('[data-row-id="1"]')
    await card.trigger('dragstart')
    await wrapper.find('[data-column="SCREENING"]').trigger('drop')
    await flushPromises()

    expect(wrapper.props('rows')[0].stage).toBe('APPLIED')
    expect(wrapper.emitted('move')[0][0]).toMatchObject({ from: 'APPLIED', success: false })
  }, 20000)

  it('无障碍等价入口：卡片提供「移动到…」菜单（A-5）', () => {
    const wrapper = _mount()
    expect(wrapper.findAll('[data-test="board-move-menu"]')).toHaveLength(3)
  })

  it('后端 available_actions 禁用时不提供拖拽/菜单（B11）', () => {
    const wrapper = _mount({
      rows: [{ id: 1, stage: 'APPLIED', available_actions: { move_stage: { enabled: false } } }]
    })
    expect(wrapper.find('[data-row-id="1"]').attributes('draggable')).toBe('false')
    expect(wrapper.find('[data-test="board-move-menu"]').exists()).toBe(false)
  })

  it('数据被截断时提示收窄筛选（A-8）', () => {
    const wrapper = _mount({ total: 50 })
    const hint = wrapper.find('[data-test="board-truncated"]')
    expect(hint.exists()).toBe(true)
    expect(hint.text()).toContain('50')
  })

  it('卡片显示后端已掩码值，前端不再脱敏（A-10）', () => {
    const wrapper = _mount()
    expect(wrapper.text()).toContain('王**')
  })

  it('点击卡片向上抛 card-click（详情走同一入口）', async () => {
    const wrapper = _mount()
    await wrapper.find('[data-row-id="1"]').trigger('click')
    expect(wrapper.emitted('card-click')[0][0]).toMatchObject({ id: 1 })
  })
})
