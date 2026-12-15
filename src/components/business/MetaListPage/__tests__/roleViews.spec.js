/**
 * roleViews.spec.js - N3c-2 角色视图（页面层 + 工具栏）
 *
 * 覆盖：
 *   - 工具栏「角色视图」入口仅在 roleViews 非空时出现（未声明 variant_access ⇒ 无入口）；
 *   - 下拉选择 → 向上抛 `apply-role-view`，空命令归一化为 null（恢复默认视图）；
 *   - `applyRoleView` 顺序：setViewName（重载元数据）→ loadList → URL `?variant=` 写回；
 *   - `?view=` 专属呈现模式（table/board/calendar），旧 `?view=<角色变体名>` 仅一次性兼容读取；
 *   - 同名切换不重载，URL 仍保持该视图。
 *
 * 说明：这里用最小 harness 挂载 `useMetaListPage`，不渲染整页，
 * 避免把 MetaListPage 的其余分支耦合进本特性的回归网。
 */

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { defineComponent, ref, nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'
import { ElDropdown } from 'element-plus'
import { setupPinia } from '@/test/setup'

const holder = vi.hoisted(() => ({
  viewName: null,
  roleViews: null,
  setViewName: null,
  loadList: null,
  metaConfig: null,
  useMetaListCalls: null
}))

vi.mock('@/composables/useMetaList', () => ({
  useMetaList: (objectType, options) => {
    if (holder.useMetaListCalls) holder.useMetaListCalls.push({ objectType, options })
    return createMetaListMock(holder)
  }
}))

import { useMetaListPage } from '../useMetaListPage'
import MetaListToolbar from '../MetaListToolbar.vue'

const FUNCTION_PREFIX = /^(on|get|is|has|load|refresh|toggle|clear|start|finish|update|add|remove|save|cancel|enable|disable|set|batch|parse|navigate)/
const ARRAY_FIELD = /(?<![a-z])[a-z]*(s|ies|List|Options|Actions|Columns|Rows|Filters|Rules)$/
const SET_FIELD = /selectedIds$/

/**
 * 最小 useMetaList mock：既有用例（responsive）用 Proxy 兜底的同一策略，
 * 这里额外固定 viewName / roleViews / setViewName / loadList 以便断言。
 */
function createMetaListMock(box) {
  const defaults = {
    data: ref([]),
    loading: ref(false),
    visibleColumns: ref([]),
    columns: ref([]),
    pagination: ref({ current: 1, pageSize: 20, total: 0 }),
    selectionConfig: ref({ enabled: false, mode: 'multiple' }),
    paginationConfig: ref({ layout: 'total, prev, pager, next', pageSizes: [10, 20, 50] }),
    viewName: box.viewName,
    roleViews: box.roleViews,
    setViewName: box.setViewName,
    loadList: box.loadList,
    metaConfig: box.metaConfig
  }

  return new Proxy(defaults, {
    get(target, prop) {
      if (prop in target) return target[prop]
      if (typeof prop !== 'string') return undefined
      let value
      if (FUNCTION_PREFIX.test(prop)) value = vi.fn()
      else if (SET_FIELD.test(prop)) value = ref(new Set())
      else if (ARRAY_FIELD.test(prop)) value = ref([])
      else value = ref(undefined)
      target[prop] = value
      return value
    },
    has() {
      return true
    }
  })
}

function createTestRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: { template: '<div />' } },
      { path: '/notification-delivery', component: { template: '<div />' } },
      { path: '/:pathMatch(.*)*', component: { template: '<div />' } }
    ]
  })
}

/** 只挂载 useMetaListPage，不渲染整页 */
function mountHarness(router, propsOverride = {}) {
  const pinia = setupPinia()
  let state = null
  const Harness = defineComponent({
    props: {
      objectType: { type: String, default: 'notification_delivery' },
      options: { type: Object, default: () => ({}) },
      // 与 MetaListPage 的同名 prop 默认值保持一致
      initialFilters: { type: Object, default: () => ({}) },
      displayMode: { type: String, default: 'page' },
      viewName: { type: String, default: '' }
    },
    setup(props, { emit }) {
      state = useMetaListPage(props, emit, {
        // onMounted 会 registerHandler，需要一个可调用的 action store 桩
        useListActionStore: () => ({ registerHandler: vi.fn(() => () => {}) })
      })
      return { roleViews: state.roleViews }
    },
    template: '<div class="harness">{{ roleViews.length }}</div>'
  })
  const wrapper = mount(Harness, {
    props: propsOverride,
    global: { plugins: [pinia, router] }
  })
  return { wrapper, state }
}

function mountToolbar(props = {}) {
  return mount(MetaListToolbar, {
    props: {
      isPageMode: true,
      searchFields: [],
      primaryToolbarActions: [],
      secondaryToolbarActions: [],
      getFilteredToolbarActions: (list) => list || [],
      visibleBatchActions: [],
      navigableAssociations: [],
      hiddenFilterFields: [],
      ...props
    }
  })
}

describe('MetaListToolbar 角色视图入口（N3c-2）', () => {
  it('roleViews 为空时不渲染入口', () => {
    const wrapper = mountToolbar()
    expect(wrapper.find('[data-test="role-view-trigger"]').exists()).toBe(false)
  })

  it('roleViews 非空时渲染入口', () => {
    const wrapper = mountToolbar({
      roleViews: [{ name: 'ops_triage', roles: ['admin'], priority: 10 }]
    })
    const trigger = wrapper.find('[data-test="role-view-trigger"]')
    expect(trigger.exists()).toBe(true)
    expect(trigger.text()).toContain('角色视图')
  })

  it('选择变体时向上抛 apply-role-view，空命令归一化为 null', () => {
    const wrapper = mountToolbar({
      roleViews: [{ name: 'ops_triage', roles: ['admin'], priority: 10 }],
      currentViewName: 'ops_triage'
    })
    const dropdown = wrapper.findComponent(ElDropdown)

    dropdown.vm.$emit('command', 'ops_triage')
    dropdown.vm.$emit('command', '')

    expect(wrapper.emitted('apply-role-view')).toEqual([['ops_triage'], [null]])
  })
})

describe('applyRoleView 接线（N3c-2）', () => {
  let router

  beforeEach(() => {
    router = createTestRouter()
    holder.viewName = ref(null)
    holder.roleViews = ref([{ name: 'ops_triage', roles: ['admin'], priority: 10 }])
    holder.setViewName = vi.fn(async (name) => {
      holder.viewName.value = name || null
      return true
    })
    holder.loadList = vi.fn(async () => {})
    holder.metaConfig = ref(null)
    holder.useMetaListCalls = []
  })

  it('角色视图索引透出到页面状态', async () => {
    const { wrapper, state } = mountHarness(router)
    expect(state.roleViews.value.map(v => v.name)).toEqual(['ops_triage'])
    expect(wrapper.text()).toBe('1')
  })

  it('未声明 index 时页面侧为空（工具栏无入口）', async () => {
    holder.roleViews = ref([])
    const { wrapper, state } = mountHarness(router)
    expect(state.roleViews.value).toEqual([])
    expect(wrapper.text()).toBe('0')
  })

  it('切换视图：先重载元数据，再刷新列表，最后写回 URL ?variant=', async () => {
    const { state } = mountHarness(router)

    const changed = await state.applyRoleView('ops_triage')
    await flushPromises()

    expect(changed).toBe(true)
    expect(holder.setViewName).toHaveBeenCalledWith('ops_triage')
    expect(holder.loadList).toHaveBeenCalledTimes(1)
    expect(router.currentRoute.value.query.variant).toBe('ops_triage')
    expect(router.currentRoute.value.query.view).toBeUndefined()
  })

  it('角色视图与呈现模式互不覆盖：写 variant 不动 ?view=board', async () => {
    await router.replace({ query: { view: 'board', keep: '1' } })
    const { state } = mountHarness(router)

    const changed = await state.applyRoleView('ops_triage')
    await flushPromises()

    expect(changed).toBe(true)
    expect(router.currentRoute.value.query.variant).toBe('ops_triage')
    expect(router.currentRoute.value.query.view).toBe('board')
    expect(router.currentRoute.value.query.keep).toBe('1')
  })

  it('恢复默认视图：删除 URL 上的 variant 并刷新列表', async () => {
    holder.viewName = ref('ops_triage')
    const { state } = mountHarness(router)
    await router.replace({ query: { variant: 'ops_triage', keep: '1' } })

    const changed = await state.applyRoleView(null)
    await flushPromises()

    expect(changed).toBe(true)
    expect(holder.setViewName).toHaveBeenCalledWith(null)
    expect(holder.loadList).toHaveBeenCalledTimes(1)
    expect(router.currentRoute.value.query.variant).toBeUndefined()
    // 其它查询参数不能被写回动作清掉
    expect(router.currentRoute.value.query.keep).toBe('1')
  })

  it('旧链接兼容：切换角色视图时清理 ?view=<旧变体名>，但不清理呈现模式', async () => {
    holder.viewName = ref('ops_triage')
    const { state } = mountHarness(router)
    await router.replace({ query: { view: 'ops_triage' } })

    await state.applyRoleView(null)
    await flushPromises()
    expect(router.currentRoute.value.query.view).toBeUndefined()

    await router.replace({ query: { view: 'board' } })
    await state.applyRoleView('ops_triage')
    await flushPromises()
    expect(router.currentRoute.value.query.view).toBe('board')
    expect(router.currentRoute.value.query.variant).toBe('ops_triage')
  })

  it('同名切换不重载也不清 URL', async () => {
    holder.viewName = ref('ops_triage')
    const { state } = mountHarness(router)
    await router.replace({ query: { variant: 'ops_triage' } })

    const changed = await state.applyRoleView('ops_triage')

    expect(changed).toBe(false)
    expect(holder.setViewName).not.toHaveBeenCalled()
    expect(holder.loadList).not.toHaveBeenCalled()
    expect(router.currentRoute.value.query.variant).toBe('ops_triage')
  })
})

describe('深链视图读取与失效自愈（N3c-3）', () => {
  let router

  beforeEach(() => {
    router = createTestRouter()
    holder.viewName = ref(null)
    holder.roleViews = ref([{ name: 'ops_triage', roles: ['admin'], priority: 10 }])
    holder.setViewName = vi.fn(async (name) => {
      holder.viewName.value = name || null
      return true
    })
    holder.loadList = vi.fn(async () => {})
    holder.metaConfig = ref(null)
    holder.useMetaListCalls = []
  })

  it('URL ?variant= 作为首屏视图名传给 useMetaList', async () => {
    await router.push({ path: '/notification-delivery', query: { variant: 'ops_triage' } })

    mountHarness(router)

    expect(holder.useMetaListCalls).toHaveLength(1)
    expect(holder.useMetaListCalls[0].options.viewName).toBe('ops_triage')
  })

  it('旧链接兼容：?view=<角色变体名> 仍作为首屏视图名', async () => {
    await router.push({ path: '/notification-delivery', query: { view: 'ops_triage' } })

    mountHarness(router)

    expect(holder.useMetaListCalls[0].options.viewName).toBe('ops_triage')
  })

  it('?view=board 是呈现模式，不被当作角色视图名', async () => {
    await router.push({ path: '/notification-delivery', query: { view: 'board' } })

    mountHarness(router)

    expect(holder.useMetaListCalls[0].options.viewName).toBe(null)
  })

  it('props.viewName 显式传入时优先于 URL', async () => {
    await router.push({ path: '/notification-delivery', query: { variant: 'ops_triage' } })

    mountHarness(router, { viewName: 'prop_view' })

    expect(holder.useMetaListCalls[0].options.viewName).toBe('prop_view')
  })

  it('embedded / dialog 不读取 URL 的 variant/view', async () => {
    await router.push({ path: '/notification-delivery', query: { variant: 'ops_triage' } })

    mountHarness(router, { displayMode: 'embedded' })

    expect(holder.useMetaListCalls[0].options.viewName).toBe(null)
  })

  it('失效深链：effective_view 回落 default 时清理地址栏 variant，其余参数保留', async () => {
    await router.push({ path: '/notification-delivery', query: { variant: 'not_exist', keep: '1' } })
    mountHarness(router)

    holder.metaConfig.value = { meta: { effective_view: 'default' } }
    await nextTick()
    await flushPromises()

    expect(router.currentRoute.value.query.variant).toBeUndefined()
    expect(router.currentRoute.value.query.keep).toBe('1')
  })

  it('失效旧链接：清理 legacy ?view=，其余参数保留', async () => {
    await router.push({ path: '/notification-delivery', query: { view: 'not_exist', keep: '1' } })
    mountHarness(router)

    holder.metaConfig.value = { meta: { effective_view: 'default' } }
    await nextTick()
    await flushPromises()

    expect(router.currentRoute.value.query.view).toBeUndefined()
    expect(router.currentRoute.value.query.keep).toBe('1')
  })

  it('失效深链清理 variant 时保留呈现模式 ?view=board', async () => {
    await router.push({
      path: '/notification-delivery',
      query: { variant: 'not_exist', view: 'board' }
    })
    mountHarness(router)

    holder.metaConfig.value = { meta: { effective_view: 'default' } }
    await nextTick()
    await flushPromises()

    expect(router.currentRoute.value.query.variant).toBeUndefined()
    expect(router.currentRoute.value.query.view).toBe('board')
  })

  it('有效深链：effective_view 与 URL 一致时保留 variant', async () => {
    await router.push({ path: '/notification-delivery', query: { variant: 'ops_triage' } })
    mountHarness(router)

    holder.metaConfig.value = { meta: { effective_view: 'ops_triage' } }
    await nextTick()
    await flushPromises()

    expect(router.currentRoute.value.query.variant).toBe('ops_triage')
  })
})
