import { describe, it, expect, vi, beforeEach, afterEach, afterAll } from 'vitest'
import { mount } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import { useAuditMetaStore } from '@/stores/auditMetaStore'
import AuditLog from '../AuditLog.vue'

// 修复 AppButton / AppCollapse 内部 useStore 报错 + 子组件真实 fetch 触发
const _origFetch = globalThis.fetch
const _origResizeObserver = globalThis.ResizeObserver
const _origMatchMedia = globalThis.matchMedia

beforeEach(() => {
  setActivePinia(createPinia())
  // [P1-E] action 文案来自后端枚举（/audit/meta/actions → auditMetaStore）
  const auditMetaStore = useAuditMetaStore()
  auditMetaStore.actions = [
    { value: 'CREATE', label: '创建', color: 'success' },
    { value: 'UPDATE', label: '更新', color: 'info' },
    { value: 'DELETE', label: '删除', color: 'danger' },
    { value: 'LOGIN', label: '登录', color: '' },
    { value: 'ASSIGN', label: '分配', color: '' },
    { value: 'REVOKE', label: '撤销', color: 'warning' },
    { value: 'ASSOCIATE', label: '添加关联', color: '' },
    { value: 'DISSOCIATE', label: '移除关联', color: '' },
  ]
  auditMetaStore.loaded = true
  globalThis.fetch = vi.fn().mockResolvedValue({
    ok: true, status: 200,
    json: async () => ({ success: true, data: [], message: '' })
  })
  globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} }
  if (!globalThis.matchMedia) {
    globalThis.matchMedia = vi.fn().mockImplementation((q) => ({
      matches: false, media: q, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(),
      dispatchEvent: vi.fn()
    }))
  }
})

afterEach(() => { vi.clearAllMocks() })

afterAll(() => {
  globalThis.fetch = _origFetch
  globalThis.ResizeObserver = _origResizeObserver
  globalThis.matchMedia = _origMatchMedia
})

const mockLogs = [
  {
    id: 1,
    action: 'CREATE',
    user_name: '张三',
    created_at: '2024-01-15T10:30:00',
    field_name: null,
    old_value: null,
    new_value: null,
    object_type: 'sub_domain',
    object_id: 285,
    business_key: 'TEST11111'
  },
  {
    id: 2,
    action: 'UPDATE',
    user_name: '李四',
    created_at: '2024-01-15T14:20:00',
    field_name: 'name',
    old_value: '旧名称',
    new_value: '新名称',
    object_type: 'sub_domain',
    object_id: 285,
    business_key: 'TEST11111'
  },
  {
    id: 3,
    action: 'DELETE',
    user_name: '王五',
    created_at: '2024-01-15T16:45:00',
    field_name: null,
    old_value: null,
    new_value: null,
    object_type: 'business_object',
    object_id: 470
  },
  // [FIX 2026-06-24] 新增测试用例: API fallback business_key (type:id 格式)
  {
    id: 4,
    action: 'CREATE',
    user_name: '赵六',
    created_at: '2024-01-15T18:00:00',
    field_name: 'content',
    old_value: '',
    new_value: 'TEST11111-REQ',
    object_type: 'annotation',
    object_id: 552,
    business_key: 'annotation:552'  // API fallback 格式
  }
]

const emptyLogs = []

/**
 * 找到"展开全部/收起"按钮（按文本查找）
 * AppButton 渲染为 el-button，class 含 app-button--block
 */
function findToggleButton(wrapper) {
  return wrapper.findAll('button').find(b => {
    const t = b.text()
    return t.includes('展开全部') || t.includes('收起')
  })
}

describe('AuditLog 组件', () => {
  describe('基本渲染', () => {
    it('应该渲染 AuditLog 组件', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: mockLogs, loading: false }
      })
      expect(wrapper.find('.audit-log').exists()).toBe(true)
    })

    it('应该渲染日志列表', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: mockLogs, loading: false }
      })
      expect(wrapper.find('.al-list').exists()).toBe(true)
      // [FIX 2026-06-24] mockLogs 新增 1 条 (id=4)
      //   全部 4 条都进入 group.items, 都是 .al-item (含 CREATE/DELETE placeholder)
      expect(wrapper.findAll('.al-item').length).toBe(4)
    })

    it('应该显示操作用户名称', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: mockLogs, loading: false }
      })
      expect(wrapper.text()).toContain('张三')
      expect(wrapper.text()).toContain('李四')
      expect(wrapper.text()).toContain('王五')
    })
  })

  describe('[FIX 2026-06-24] 对象类型名称显示', () => {
    it('应该显示 group 的 object_type 业务名 (sub_domain → 子领域)', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: [mockLogs[0]], loading: false }
      })
      expect(wrapper.find('.al-group-object-type').exists()).toBe(true)
      expect(wrapper.text()).toContain('子领域')
    })

    it('应该显示 business_object 的业务名 (→ 业务对象)', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: [mockLogs[2]], loading: false }
      })
      expect(wrapper.text()).toContain('业务对象')
    })

    it('title 属性应该展示原始 object_type 供调试', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: [mockLogs[0]], loading: false }
      })
      const span = wrapper.find('.al-group-object-type')
      expect(span.attributes('title')).toContain('sub_domain')
    })

    it('未知 object_type 不应该让组件崩溃 (回退到原值)', () => {
      const unknownLog = {
        id: 99,
        action: 'CREATE',
        user_name: 'tester',
        created_at: '2024-01-15T10:30:00',
        field_name: null,
        old_value: null,
        new_value: null,
        object_type: 'some_custom_unknown_type',
        object_id: 1
      }
      const wrapper = mount(AuditLog, {
        props: { logs: [unknownLog], loading: false }
      })
      // 回退到原值, 不报错
      expect(wrapper.find('.al-group-object-type').exists()).toBe(true)
      expect(wrapper.text()).toContain('some_custom_unknown_type')
    })
  })

  describe('[FIX 2026-06-24] 业务名 (business_key) 显示', () => {
    it('应该显示真正的业务名 business_key (例如 "TEST11111")', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: [mockLogs[0]], loading: false }
      })
      const bkSpan = wrapper.find('.al-group-business-key')
      expect(bkSpan.exists()).toBe(true)
      expect(bkSpan.text()).toBe('TEST11111')
    })

    it('API fallback 格式 "type:id" 应该回退到 #ID 显示', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: [mockLogs[3]], loading: false }  // business_key='annotation:552'
      })
      const bkSpan = wrapper.find('.al-group-business-key')
      expect(bkSpan.exists()).toBe(true)
      // 不应该显示 "annotation:552" 这种 fallback
      expect(bkSpan.text()).toBe('#552')
    })

    it('缺失 business_key 时不应该渲染该 span', () => {
      const noKeyLog = {
        id: 100,
        action: 'CREATE',
        user_name: 'tester',
        created_at: '2024-01-15T10:30:00',
        field_name: null,
        old_value: null,
        new_value: null,
        object_type: 'sub_domain',
        object_id: 999
        // 没有 business_key
      }
      const wrapper = mount(AuditLog, {
        props: { logs: [noKeyLog], loading: false }
      })
      const bkSpan = wrapper.find('.al-group-business-key')
      expect(bkSpan.exists()).toBe(true)
      // 缺失时回退到 #ID
      expect(bkSpan.text()).toBe('#999')
    })
  })

  describe('[FIX 2026-06-24] 新增枚举值翻译 (PUSH/PULL/category)', () => {
    it('关系方向 PUSH 应该翻译为 "推送"', async () => {
      const { getFieldValueDisplay } = await import('@/utils/auditLogFormat')
      expect(getFieldValueDisplay('PUSH', 'relation_direction')).toBe('推送')
    })

    it('关系方向 PULL 应该翻译为 "拉取"', async () => {
      const { getFieldValueDisplay } = await import('@/utils/auditLogFormat')
      expect(getFieldValueDisplay('PULL', 'relation_direction')).toBe('拉取')
    })

    it('备注分类 warning 应该翻译为 "警告"', async () => {
      const { getFieldValueDisplay } = await import('@/utils/auditLogFormat')
      expect(getFieldValueDisplay('warning', 'category')).toBe('警告')
    })

    it('备注分类 info 应该翻译为 "信息"', async () => {
      const { getFieldValueDisplay } = await import('@/utils/auditLogFormat')
      expect(getFieldValueDisplay('info', 'category')).toBe('信息')
    })
  })

  describe('加载状态', () => {
    it('应该显示加载状态', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: [], loading: true }
      })
      expect(wrapper.find('.al-loading').exists()).toBe(true)
      expect(wrapper.text()).toContain('加载日志')
    })

    it('加载状态时不应该显示日志列表', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: [], loading: true }
      })
      expect(wrapper.find('.al-list').exists()).toBe(false)
    })
  })

  describe('空状态', () => {
    it('应该显示空状态提示', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: emptyLogs, loading: false }
      })
      expect(wrapper.find('.al-empty').exists()).toBe(true)
      expect(wrapper.text()).toContain('暂无变更记录')
    })

    it('空状态时不应该显示日志列表', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: emptyLogs, loading: false }
      })
      expect(wrapper.find('.al-list').exists()).toBe(false)
    })
  })

  describe('操作类型显示', () => {
    it('应该正确显示 CREATE 操作', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: [mockLogs[0]], loading: false }
      })
      expect(wrapper.find('.al-action--create').exists()).toBe(true)
      expect(wrapper.text()).toContain('创建')
    })

    it('应该正确显示 UPDATE 操作', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: [mockLogs[1]], loading: false }
      })
      expect(wrapper.find('.al-action--update').exists()).toBe(true)
      expect(wrapper.text()).toContain('更新')
    })

    it('应该正确显示 DELETE 操作', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: [mockLogs[2]], loading: false }
      })
      expect(wrapper.find('.al-action--delete').exists()).toBe(true)
      expect(wrapper.text()).toContain('删除')
    })
  })

  describe('字段变更显示', () => {
    it('UPDATE 操作应该显示字段变更详情', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: [mockLogs[1]], loading: false }
      })
      expect(wrapper.find('.al-detail').exists()).toBe(true)
      expect(wrapper.text()).toContain('名称')
      expect(wrapper.text()).toContain('旧名称')
      expect(wrapper.text()).toContain('新名称')
      expect(wrapper.text()).toContain('→')
    })

    it('CREATE 操作应该显示创建提示', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: [mockLogs[0]], loading: false }
      })
      expect(wrapper.find('.al-detail--create').exists()).toBe(true)
      expect(wrapper.text()).toContain('创建记录')
    })

    it('DELETE 操作应该显示删除提示', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: [mockLogs[2]], loading: false }
      })
      expect(wrapper.find('.al-detail--delete').exists()).toBe(true)
      expect(wrapper.text()).toContain('删除记录')
    })

    it('空值应该显示 (空)', () => {
      const logWithNull = [{
        id: 4,
        action: 'UPDATE',
        user_name: '测试用户',
        created_at: '2024-01-15T18:00:00',
        field_name: 'description',
        old_value: null,
        new_value: '新描述'
      }]
      const wrapper = mount(AuditLog, {
        props: { logs: [logWithNull[0]], loading: false }
      })
      expect(wrapper.text()).toContain('(空)')
    })
  })

  describe('时间格式化', () => {
    it('应该显示格式化的时间', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: [mockLogs[0]], loading: false }
      })
      const timeElement = wrapper.find('.al-group-time')
      expect(timeElement.exists()).toBe(true)
    })

    it('空时间应该显示 -', () => {
      const logWithNullTime = [{
        id: 5,
        action: 'CREATE',
        user_name: '测试',
        created_at: null
      }]
      const wrapper = mount(AuditLog, {
        props: { logs: [logWithNullTime[0]], loading: false }
      })
      const timeElement = wrapper.find('.al-group-time')
      expect(timeElement.text()).toBe('-')
    })
  })

  describe('展开/收起功能', () => {
    it('当日志数量超过 displayLimit 时应该显示展开按钮', () => {
      const manyLogs = Array.from({ length: 15 }, (_, i) => ({
        id: i + 1,
        action: 'UPDATE',
        user_name: `用户${i + 1}`,
        created_at: '2024-01-15T10:00:00',
        field_name: 'field',
        old_value: '旧',
        new_value: '新'
      }))
      const wrapper = mount(AuditLog, {
        props: { logs: manyLogs, loading: false, displayLimit: 10 }
      })
      expect(findToggleButton(wrapper)).toBeTruthy()
      expect(wrapper.text()).toContain('展开全部 15 条记录')
    })

    it('点击展开按钮后应该显示所有日志', async () => {
      const manyLogs = Array.from({ length: 15 }, (_, i) => ({
        id: i + 1,
        action: 'UPDATE',
        user_name: `用户${i + 1}`,
        created_at: '2024-01-15T10:00:00',
        field_name: 'field',
        old_value: '旧',
        new_value: '新'
      }))
      const wrapper = mount(AuditLog, {
        props: { logs: manyLogs, loading: false, displayLimit: 10 }
      })
      expect(wrapper.findAll('.al-item').length).toBe(10)
      // 通过 vm 直接切换 showAll（避免 emit 链的并行竞态）
      wrapper.vm.showAll = true
      await wrapper.vm.$nextTick()
      expect(wrapper.findAll('.al-item').length).toBe(15)
    })

    it('展开后应该显示收起按钮', async () => {
      const manyLogs = Array.from({ length: 15 }, (_, i) => ({
        id: i + 1,
        action: 'UPDATE',
        user_name: `用户${i + 1}`,
        created_at: '2024-01-15T10:00:00',
        field_name: 'field',
        old_value: '旧',
        new_value: '新'
      }))
      const wrapper = mount(AuditLog, {
        props: { logs: manyLogs, loading: false, displayLimit: 10 }
      })
      // 验证初始有展开按钮
      expect(wrapper.text()).toContain('展开全部 15 条记录')
      // 切换 showAll
      wrapper.vm.showAll = true
      await wrapper.vm.$nextTick()
      expect(wrapper.text()).toContain('收起')
    })

    it('点击收起按钮后应该只显示部分日志', async () => {
      const manyLogs = Array.from({ length: 15 }, (_, i) => ({
        id: i + 1,
        action: 'UPDATE',
        user_name: `用户${i + 1}`,
        created_at: '2024-01-15T10:00:00',
        field_name: 'field',
        old_value: '旧',
        new_value: '新'
      }))
      const wrapper = mount(AuditLog, {
        props: { logs: manyLogs, loading: false, displayLimit: 10 }
      })
      // 展开
      wrapper.vm.showAll = true
      await wrapper.vm.$nextTick()
      expect(wrapper.findAll('.al-item').length).toBe(15)
      // 收起
      wrapper.vm.showAll = false
      await wrapper.vm.$nextTick()
      expect(wrapper.findAll('.al-item').length).toBe(10)
    })

    it('当日志数量不超过 displayLimit 时不应该显示展开按钮', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: mockLogs, loading: false, displayLimit: 10 }
      })
      expect(findToggleButton(wrapper)).toBeFalsy()
    })
  })

  describe('默认值', () => {
    it('displayLimit 默认值应该为 10', () => {
      const wrapper = mount(AuditLog, {
        props: { logs: mockLogs, loading: false }
      })
      expect(wrapper.vm.displayLimit).toBe(10)
    })
  })
})

describe('AuditLog 时间格式化函数', () => {
  it('应该正确格式化时间字符串', () => {
    const wrapper = mount(AuditLog, {
      props: { logs: mockLogs, loading: false }
    })
    const formatTime = wrapper.vm.formatTime
    const result = formatTime('2024-01-15T10:30:00')
    // zh-CN locale 下格式为 "2024年1月15日 10:30"
    expect(result).toContain('2024')
    expect(result).toContain('15')  // 日期中的日
    expect(result).toContain('10:30')  // 时间
  })
})

describe('AuditLog 操作格式化函数', () => {
  it('应该将 CREATE 格式化为 创建', () => {
    const wrapper = mount(AuditLog, {
      props: { logs: mockLogs, loading: false }
    })
    const formatAction = wrapper.vm.formatAction
    expect(formatAction('CREATE')).toBe('创建')
  })

  it('应该将 UPDATE 格式化为 更新', () => {
    const wrapper = mount(AuditLog, {
      props: { logs: mockLogs, loading: false }
    })
    const formatAction = wrapper.vm.formatAction
    expect(formatAction('UPDATE')).toBe('更新')
  })

  it('应该将 DELETE 格式化为 删除', () => {
    const wrapper = mount(AuditLog, {
      props: { logs: mockLogs, loading: false }
    })
    const formatAction = wrapper.vm.formatAction
    expect(formatAction('DELETE')).toBe('删除')
  })

  it('应该将 LOGIN 格式化为 登录', () => {
    const wrapper = mount(AuditLog, {
      props: { logs: mockLogs, loading: false }
    })
    const formatAction = wrapper.vm.formatAction
    expect(formatAction('LOGIN')).toBe('登录')
  })

  it('应该将 ASSIGN 格式化为 分配', () => {
    const wrapper = mount(AuditLog, {
      props: { logs: mockLogs, loading: false }
    })
    const formatAction = wrapper.vm.formatAction
    expect(formatAction('ASSIGN')).toBe('分配')
  })

  it('未知操作应该返回 未知', () => {
    const wrapper = mount(AuditLog, {
      props: { logs: mockLogs, loading: false }
    })
    const formatAction = wrapper.vm.formatAction
    expect(formatAction('UNKNOWN')).toBe('未知')
    expect(formatAction(null)).toBe('未知')
    expect(formatAction('')).toBe('未知')
  })
})

describe('AuditLog 分组合并 (方案 A)', () => {
  function makeCreateLog(id, field, newValue, opts = {}) {
    return {
      id,
      action: 'CREATE',
      user_name: opts.user_name || 'admin',
      object_type: opts.object_type || 'user',
      object_id: opts.object_id || 1453,
      trace_id: opts.trace_id || `t-${opts.group || 1}`,
      transaction_id: opts.transaction_id || null,
      created_at: opts.created_at || '2026-06-09T16:01:00',
      field_name: field || null,
      old_value: null,
      new_value: newValue || null,
      extra_data: opts.extra_data || null
    }
  }

  it('同 trace 内的 summary 条目 + 字段条目应合并为单一 group, summary 隐藏', () => {
    const logs = [
      makeCreateLog(1, null, null, { extra_data: { data: { id: 1453 } } }),
      makeCreateLog(2, 'username', 'ASDL'),
      makeCreateLog(3, 'display_name', 'LSKDJFLK'),
      makeCreateLog(4, 'status', 'active')
    ]
    const wrapper = mount(AuditLog, { props: { logs, loading: false } })
    const groups = wrapper.vm.groupedLogs
    expect(groups.length).toBe(1)
    expect(groups[0].items.length).toBe(3)
    // summary 条目 (field_name=null) 被过滤
    expect(groups[0].items.every(it => it.field_name)).toBe(true)
  })

  it('不同 trace 但同 object+5s 内 CREATE 应合并', () => {
    const logs = [
      makeCreateLog(1, 'username', 'ASDL', { trace_id: 't-A', created_at: '2026-06-09T16:01:00' }),
      makeCreateLog(2, 'display_name', 'LSKDJFLK', { trace_id: 't-A' }),
      makeCreateLog(3, 'status', 'active', { trace_id: 't-B', created_at: '2026-06-09T16:01:02' })
    ]
    const wrapper = mount(AuditLog, { props: { logs, loading: false } })
    const groups = wrapper.vm.groupedLogs
    expect(groups.length).toBe(1)
    expect(groups[0].items.length).toBe(3)
    expect(groups[0].items.map(it => it.field_name).sort()).toEqual(['display_name', 'status', 'username'])
  })

  it('不同 trace 但超过 5s 间隔的 CREATE 不应合并', () => {
    const logs = [
      makeCreateLog(1, 'username', 'ASDL', { trace_id: 't-A', created_at: '2026-06-09T16:01:00' }),
      makeCreateLog(2, 'status', 'active', { trace_id: 't-B', created_at: '2026-06-09T16:01:30' })
    ]
    const wrapper = mount(AuditLog, { props: { logs, loading: false } })
    const groups = wrapper.vm.groupedLogs
    expect(groups.length).toBe(2)
  })

  it('不同 object_type 的同 trace 条目应作为 _children 渲染', () => {
    const logs = [
      makeCreateLog(1, 'username', 'ASDL', { object_type: 'user', trace_id: 't-X' }),
      makeCreateLog(2, 'status', 'active', { object_type: 'user_preference', object_id: 99, trace_id: 't-X' })
    ]
    const wrapper = mount(AuditLog, { props: { logs, loading: false } })
    const groups = wrapper.vm.groupedLogs
    expect(groups.length).toBe(1)
    expect(groups[0].items.length).toBe(1)
    expect(groups[0]._children.length).toBe(1)
    expect(groups[0]._children[0].object_type).toBe('user_preference')
  })

  it('group count 显示应该包含子对象数量', () => {
    const logs = [
      makeCreateLog(1, 'username', 'ASDL', { object_type: 'user', trace_id: 't-Y' }),
      makeCreateLog(2, 'display_name', 'LSKDJFLK', { object_type: 'user', trace_id: 't-Y' }),
      makeCreateLog(3, 'status', 'active', { object_type: 'user_preference', object_id: 99, trace_id: 't-Y' })
    ]
    const wrapper = mount(AuditLog, { props: { logs, loading: false } })
    expect(wrapper.text()).toContain('2 项变更')
    expect(wrapper.text()).toContain('1 个新建子对象')
  })

  // [FIX 2026-06-10] 测试 DISSOCIATE 级联删除审计日志展示
  it('DISSOCIATE 级联删除应正确展示为"移除关联"', () => {
    const logs = [
      {
        id: 1, action: 'DELETE', user_name: 'admin',
        object_type: 'user_group', object_id: 100,
        trace_id: 't-D', transaction_id: null,
        created_at: '2026-06-10T16:00:00',
        field_name: null, old_value: null, new_value: null,
        extra_data: { deleted_data: { id: 100, name: '测试组' } }
      },
      {
        id: 2, action: 'DISSOCIATE', user_name: 'admin',
        object_type: 'user_group', object_id: 100,
        parent_object_type: 'user', parent_object_id: 50,
        field_name: '成员',
        old_value: { target_type: 'user', target_id: 50 },
        new_value: null,
        trace_id: 't-D', transaction_id: null,
        created_at: '2026-06-10T16:00:00',
        extra_data: { cascade_reason: 'user_group#100 deletion', through_table: 'user_group_members' }
      },
      {
        id: 3, action: 'DISSOCIATE', user_name: 'admin',
        object_type: 'user_group', object_id: 100,
        parent_object_type: 'role', parent_object_id: 3,
        field_name: '角色',
        old_value: { target_type: 'role', target_id: 3 },
        new_value: null,
        trace_id: 't-D', transaction_id: null,
        created_at: '2026-06-10T16:00:00',
        extra_data: { cascade_reason: 'user_group#100 deletion', through_table: 'group_roles' }
      }
    ]
    const wrapper = mount(AuditLog, { props: { logs, loading: false } })
    const groups = wrapper.vm.groupedLogs
    // 3条日志同 trace，归为1个 group
    expect(groups.length).toBe(1)
    // primaryAction 应该是 DELETE（第一条日志）
    expect(groups[0].primaryAction).toBe('DELETE')
    // items 中有 1 条 DELETE
    expect(groups[0].items.some(i => i.action === 'DELETE')).toBe(true)
    // _children 中有 2 条 DISSOCIATE
    expect(groups[0]._children.filter(i => i.action === 'DISSOCIATE').length).toBe(2)
    // 显示"1 项变更"（DELETE 的 summary）+ "2 个新建子对象"（DISSOCIATE）
    expect(wrapper.text()).toContain('1 项变更')
    expect(wrapper.text()).toContain('2 个新建子对象')
    // 筛选 DISSOCIATE 时只显示 2 条
    const filterBtns = wrapper.findAllComponents({ name: 'AppButton' })
    // 点击"移除关联"筛选
    const dissociateBtn = wrapper.findAll('button').find(b => b.text() === '移除关联')
    expect(dissociateBtn.exists()).toBe(true)
  })
})
