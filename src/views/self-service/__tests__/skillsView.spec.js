// [Skills 2026-12-17] 我的技能视图契约测试
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.setConfig({ testTimeout: 45000 })

const routerMocks = vi.hoisted(() => ({ push: vi.fn() }))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: {}, query: {} }),
  useRouter: () => routerMocks
}))

vi.mock('@/composables/useMessage', () => ({
  useMessage: () => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() })
}))

const apiMocks = vi.hoisted(() => ({
  listMySkills: vi.fn(),
  declareMySkill: vi.fn(),
  updateMySkill: vi.fn(),
  withdrawMySkill: vi.fn(),
  addMySkillEvidence: vi.fn(),
  submitMySkill: vi.fn(),
  getMySkillGaps: vi.fn(),
  searchMySkillOptions: vi.fn()
}))

vi.mock('@/utils/api', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    selfServiceApi: apiMocks
  }
})

const PageShellStub = {
  template: '<div><slot name="title-bar-actions" /><slot /></div>'
}
const AppCardStub = {
  props: ['title'],
  template: '<section><slot /></section>'
}
const DialogStub = {
  props: ['modelValue'],
  template: '<div v-if="modelValue"><slot /><slot name="footer" /></div>'
}
const mountOptions = {
  global: {
    stubs: {
      PageShell: PageShellStub,
      AppCard: AppCardStub,
      ElDialog: DialogStub
    }
  }
}

describe('SkillsView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    apiMocks.listMySkills.mockResolvedValue({
      success: true,
      data: {
        items: [
          {
            id: 1,
            skill_id: 1,
            skill_code: 'WELD',
            skill_name: '焊接',
            level: 2,
            acquired_date: '2026-01-01',
            expiry_date: '2027-01-01',
            verification_status: 'not_verified',
            confidence: 0.8,
            evidences: [
              { id: 9, title: '焊工证', evidence_level: 3, status: 'accepted' }
            ]
          },
          {
            id: 2,
            skill_id: 2,
            skill_code: 'FORK',
            skill_name: '叉车',
            level: 3,
            acquired_date: '2026-02-01',
            verification_status: 'verified',
            confidence: 1,
            evidences: []
          }
        ]
      }
    })
    apiMocks.getMySkillGaps.mockResolvedValue({
      success: true,
      data: {
        items: [
          {
            skill_id: 3,
            skill_name: '高空作业',
            required_level: 3,
            actual_level: null,
            gap: 3,
            status: 'missing',
            is_critical: true,
            blocking: true
          }
        ],
        summary: { total: 1, met: 0, missing: 1, insufficient: 0, blocking: 1 }
      }
    })
  })

  it('列出本人技能与证据、展示待核验差异并加载差距', async () => {
    const View = (await import('@/views/self-service/SkillsView.vue')).default
    const wrapper = mount(View, mountOptions)
    await flushPromises()

    expect(apiMocks.listMySkills).toHaveBeenCalled()
    expect(apiMocks.getMySkillGaps).toHaveBeenCalled()
    expect(wrapper.text()).toContain('申报技能')
    expect(wrapper.text()).toContain('焊接')
    expect(wrapper.text()).toContain('焊工证')
    expect(wrapper.text()).toContain('叉车')
    // 未核验行展示编辑/添加证据/提交核验；已核验行无编辑
    const buttons = wrapper.findAll('button').map((btn) => btn.text())
    expect(buttons.filter((text) => text.includes('编辑')).length).toBe(1)
    expect(buttons.filter((text) => text.includes('添加证据')).length).toBe(1)
    expect(buttons.filter((text) => text.includes('提交核验')).length).toBe(1)
    expect(wrapper.text()).toContain('高空作业')
    expect(wrapper.text()).toContain('未核验')
    expect(wrapper.text()).toContain('缺失')
  })
})
