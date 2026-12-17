// [Skills 2026-12-17] 团队技能盘点视图契约测试（P1 T9）
import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'

vi.setConfig({ testTimeout: 45000 })

const apiMocks = vi.hoisted(() => ({
  getTeamOverview: vi.fn()
}))

vi.mock('@/utils/api', async (importOriginal) => {
  const actual = await importOriginal()
  return { ...actual, skillApi: apiMocks }
})

const PageShellStub = {
  template: '<div><slot name="title-bar-actions" /><slot /></div>'
}
const AppCardStub = {
  props: ['title'],
  template: '<section><slot /></section>'
}

describe('TeamSkillsView', () => {
  it('输入组织后加载团队技能覆盖与缺口', async () => {
    apiMocks.getTeamOverview.mockResolvedValue({
      success: true,
      data: {
        org_id: 9,
        items: [
          { skill_id: 1, skill_name: '焊接', required_by_roles: true, required_level: 3, holders: 4, avg_level: 2.5, gap_holders: 2 }
        ]
      }
    })
    const View = (await import('@/views/Skill/TeamSkillsView.vue')).default
    const wrapper = mount(View, {
      global: { stubs: { PageShell: PageShellStub, AppCard: AppCardStub } }
    })
    await flushPromises()
    // 未填组织 ID 不请求
    expect(apiMocks.getTeamOverview).not.toHaveBeenCalled()
    wrapper.vm.filters.org_id = 9
    await wrapper.vm.load()
    await flushPromises()
    expect(apiMocks.getTeamOverview).toHaveBeenCalledWith({ org_id: 9 })
    expect(wrapper.text()).toContain('焊接')
    expect(wrapper.text()).toContain('2.5')
  })
})
