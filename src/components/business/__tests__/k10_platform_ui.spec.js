/**
 * K10 平台 UI 能力契约（前端）
 *
 * 覆盖 tasks.md K10d：
 *   1. DetailPage 按 available_actions 过滤动作 + 富入参
 *   2. MetaResourcePage dialog_fields 子集
 *   3. 任务分区（RelatedTasksSection）读模型
 *   4. 关系分区（ObjectRelationsSection）读模型
 *   5. 审批任务 approve_permission 回退 + 上下文对象
 *
 * 组件行为用 mount 验证；纯模板接线沿用项目既有「源文件契约」写法
 * （参考 DetailPage/__tests__/detail_page_l1_l3.spec.js）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import fs from 'fs'
import path from 'path'
import { flushPromises, mount } from '@vue/test-utils'

const httpMocks = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
const navigateToDetail = vi.hoisted(() => vi.fn())

vi.mock('@/utils/httpClient', () => {
  const makeNamespace = () => ({
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
  })
  return {
    apiRoot: makeNamespace(),
    apiV1: makeNamespace(),
    apiV2: {
      get: httpMocks.get,
      post: httpMocks.post,
      put: vi.fn(),
      delete: vi.fn(),
    },
  }
})

vi.mock('@/components/task/TaskDetailDrawer.vue', () => ({
  default: {
    name: 'TaskDetailDrawer',
    props: ['visible', 'taskId'],
    template: '<div class="tdd-stub" />',
  },
}))

vi.mock('@/composables/useNavigation', () => ({
  useNavigation: () => ({ navigateToDetail }),
}))

import RelatedTasksSection from '@/components/business/ObjectPage/RelatedTasksSection.vue'
import ObjectRelationsSection from '@/components/business/ObjectPage/ObjectRelationsSection.vue'

const SRC = path.resolve(process.cwd(), 'src')

function readSrc(relativePath) {
  return fs.readFileSync(path.join(SRC, relativePath), 'utf8')
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('DetailPage 动作可用性（K10a）', () => {
  const src = readSrc('components/business/DetailPage/DetailPage.vue')
  // [T14] 详情分区/排序装配已抽到 detailSections.js，源文件契约同步读取新模块
  const sectionsSrc = readSrc('components/business/DetailPage/detailSections.js')

  it('合并后端 available_actions 并过滤 enabled=false', () => {
    expect(src).toMatch(/data\.value\?\.available_actions/)
    expect(src).toMatch(/entry\.enabled\s*!==\s*false/)
  })

  it('动态 input_fields 优先于 YAML 声明', () => {
    expect(src).toMatch(/Array\.isArray\(entry\.input_fields\)/)
  })

  it('业务动作同时携带 source_doc_id 与 id', () => {
    expect(src).toMatch(/source_doc_id:\s*props\.id/)
    expect(src).toMatch(/\n\s*id:\s*props\.id/)
  })

  it('入参弹窗支持日期与数字控件', () => {
    expect(src).toMatch(/field\.type\s*===\s*'date'/)
    expect(src).toMatch(/field\.type\s*===\s*'number'/)
  })

  it('tabs / facets 透传任务与关系分区配置', () => {
    expect(sectionsSrc).toMatch(/tasksConfig:\s*tab\.tasks_config/)
    expect(sectionsSrc).toMatch(/relationConfig:\s*tab\.relation_config/)
  })

  it('支持 order 统一排序（detail.tabs 与 child_sections）', () => {
    expect(sectionsSrc).toMatch(/sectionOrder\[tab\.id\]/)
    expect(sectionsSrc).toMatch(/sectionOrder\[cs\.child_object\]/)
  })
})

describe('MetaResourcePage dialog_fields（K10b）', () => {
  const src = readSrc('components/business/MetaResourcePage.vue')

  it('按动作声明的 dialog_fields 过滤表单字段', () => {
    expect(src).toMatch(/dialog\.action\?\.dialog_fields/)
    expect(src).toMatch(/field\.key \|\| field\.id \|\| field\.field/)
  })

  it('表单渲染 / 打开 / 提交共用同一字段子集', () => {
    const hits = src.match(/dialogMetaFields\(\)/g) || []
    expect(hits.length).toBeGreaterThanOrEqual(3)
  })
})

describe('AssociationSection 分区分派（K10b）', () => {
  const src = readSrc('components/business/ObjectPage/AssociationSection.vue')

  it('按 customFetcher 分派任务 / 关系分区', () => {
    expect(src).toMatch(/customFetcher\s*===\s*'related_tasks'/)
    expect(src).toMatch(/customFetcher\s*===\s*'object_relations'/)
    expect(src).toMatch(/<RelatedTasksSection/)
    expect(src).toMatch(/<ObjectRelationsSection/)
  })
})

describe('RelatedTasksSection 任务分区', () => {
  it('按对象类型/ID 请求通用读模型并渲染', async () => {
    httpMocks.get.mockResolvedValue({
      success: true,
      data: {
        items: [
          { id: 1, code: 'T-HEAD', title: '案例任务', type: 'corrective', status: 'pending', is_head: true },
          { id: 2, code: 'T-CHILD', title: '动作审批', type: 'approval', status: 'approval_pending', is_head: false },
        ],
        total: 2,
      },
    })

    const wrapper = mount(RelatedTasksSection, {
      props: { objectType: 'case', objectId: 1 },
    })
    await flushPromises()

    expect(httpMocks.get).toHaveBeenCalledWith(
      '/bo/case/1/related-tasks',
      { params: { status: undefined } },
    )
    const state = wrapper.vm.$.setupState
    expect(state.items).toHaveLength(2)
    expect(state.total).toBe(2)
  })

  it('状态筛选变化后重载并透传 status', async () => {
    httpMocks.get.mockResolvedValue({ success: true, data: { items: [], total: 0 } })

    const wrapper = mount(RelatedTasksSection, {
      props: { objectType: 'case', objectId: 1 },
    })
    await flushPromises()

    const state = wrapper.vm.$.setupState
    state.statusFilter = 'pending'
    await state.load()
    await flushPromises()

    expect(httpMocks.get).toHaveBeenLastCalledWith(
      '/bo/case/1/related-tasks',
      { params: { status: 'pending' } },
    )
  })
})

describe('ObjectRelationsSection 关系分区', () => {
  it('按对象类型/ID 请求关系分组并支持跳转', async () => {
    httpMocks.get.mockResolvedValue({
      success: true,
      data: {
        groups: [
          {
            key: 'source',
            label: '来源对象',
            items: [
              {
                relation: 'source',
                relation_label: '来源',
                ref: { object_type: 'delivery', object_id: 9, label: '交货单', display_name: 'DN-001' },
              },
            ],
          },
        ],
      },
    })

    const wrapper = mount(ObjectRelationsSection, {
      props: { objectType: 'case', objectId: 1 },
    })
    await flushPromises()

    expect(httpMocks.get).toHaveBeenCalledWith('/bo/case/1/relations')
    const state = wrapper.vm.$.setupState
    expect(state.groups).toHaveLength(1)
    expect(state.groups[0].items[0].ref.display_name).toBe('DN-001')

    state.openRef(state.groups[0].items[0].ref)
    expect(navigateToDetail).toHaveBeenCalledWith('delivery', 9)
  })
})

describe('TaskDetailDrawer 审批权限与上下文对象（K10a）', () => {
  const src = readSrc('components/task/TaskDetailDrawer.vue')

  it('审批权限优先任务冻结值，回退 {bo}:approve', () => {
    expect(src).toMatch(/task\.value\?\.inputs\?\.approve_permission/)
    expect(src).toMatch(/`\$\{docRefType\.value\}:approve`/)
  })

  it('上下文对象从 inputs.context_object 读取并可跳转', () => {
    expect(src).toMatch(/inputs\?\.context_object/)
    expect(src).toMatch(/resolveDetailPath\(ref\.object_type, ref\.object_id\)/)
  })
})
