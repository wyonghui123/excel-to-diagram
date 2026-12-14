/**
 * [B2 §5.3 ②③ 2026-12-14] 视图切换与 URL 深链（spec §6 A-1 / A-7）
 */
import { describe, it, expect, vi } from 'vitest'
import { ref } from 'vue'
import { mount } from '@vue/test-utils'
import { useListViewMode } from '@/composables/useListViewMode'
import { currentAnchor } from '@/services/meta/listViewService'
import MetaListViewSwitcher from '../MetaListViewSwitcher.vue'

function _metaConfig(views) {
  return ref({ list: views === undefined ? {} : { views } })
}

const boardViews = {
  default: 'board',
  enabled: ['table', 'board', 'calendar'],
  board: { group_field: 'stage', card_fields: [], collapsed_columns: [] },
  calendar: { date_field: 'scheduled_start', filter_fields: [] }
}

function _mountMode({ views = boardViews, query = {} } = {}) {
  const router = { replace: vi.fn(() => Promise.resolve()) }
  const route = { query }
  return { router, route, mode: useListViewMode({ metaConfig: _metaConfig(views), route, router }) }
}

describe('useListViewMode', () => {
  it('未声明 views ⇒ 恒 table，setView 不写 URL（A-1）', () => {
    const { mode, router } = _mountMode({ views: null })
    expect(mode.hasViews.value).toBe(false)
    expect(mode.currentView.value).toBe('table')
    mode.setView('board')
    expect(router.replace).not.toHaveBeenCalled()
  })

  it('URL ?view= 恢复视图；非法值回落 default（A-7）', () => {
    expect(_mountMode({ query: { view: 'calendar' } }).mode.currentView.value).toBe('calendar')
    expect(_mountMode({ query: { view: 'gantt' } }).mode.currentView.value).toBe('board')
    expect(_mountMode({ query: {} }).mode.currentView.value).toBe('board')
  })

  it('切换视图写回 URL 且保留既有参数', () => {
    const { mode, router } = _mountMode({ query: { anchor: '2026-12', filters: 'x' } })
    mode.setView('table')
    expect(router.replace).toHaveBeenCalledWith({
      query: { anchor: '2026-12', filters: 'x', view: 'table' }
    })
  })

  it('?anchor= 归一化：合法保留、非法回落当前月', () => {
    expect(_mountMode({ query: { anchor: '2026-12' } }).mode.anchor.value).toBe('2026-12')
    expect(_mountMode({ query: { anchor: 'oops' } }).mode.anchor.value).toBe(currentAnchor())
    const { mode, router } = _mountMode({ query: { view: 'calendar' } })
    mode.setAnchor('2026-11-30')
    expect(router.replace).toHaveBeenCalledWith({
      query: { view: 'calendar', anchor: '2026-11' }
    })
  })

  it('embedded（urlSync=false）不读不写路由，状态留在本地', () => {
    const router = { replace: vi.fn() }
    const mode = useListViewMode({
      metaConfig: _metaConfig(boardViews), urlSync: false, route: { query: {} }, router
    })
    expect(mode.currentView.value).toBe('board')
    mode.setView('calendar')
    expect(mode.currentView.value).toBe('calendar')
    expect(router.replace).not.toHaveBeenCalled()
  })
})

describe('MetaListViewSwitcher', () => {
  it('单模式不渲染（未声明 views 零 DOM 变化）', () => {
    const wrapper = mount(MetaListViewSwitcher, {
      props: { modes: ['table'], modelValue: 'table' }
    })
    expect(wrapper.find('[data-test="list-view-switcher"]').exists()).toBe(false)
  })

  it('多模式渲染 Display As 并向上抛出切换', async () => {
    const wrapper = mount(MetaListViewSwitcher, {
      props: { modes: ['table', 'board', 'calendar'], modelValue: 'table' }
    })
    expect(wrapper.find('[data-test="list-view-switcher"]').text()).toContain('Display As')
    expect(wrapper.find('[data-test="list-view-mode-board"]').exists()).toBe(true)
    const group = wrapper.findComponent({ name: 'ElRadioGroup' })
    group.vm.$emit('update:modelValue', 'board')
    expect(wrapper.emitted('update:modelValue')[0]).toEqual(['board'])
  })
})
