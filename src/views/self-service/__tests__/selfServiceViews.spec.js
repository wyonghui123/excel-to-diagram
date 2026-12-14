// 覆盖矩阵 #28：RequestCreateView 按 payload_schema 渲染；VerifyView 三态。
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const routerMocks = vi.hoisted(() => ({
  replace: vi.fn(),
  back: vi.fn()
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {}, params: {} }),
  useRouter: () => routerMocks
}))

vi.mock('@/composables/useMessage', () => ({
  useMessage: () => ({ success: vi.fn(), error: vi.fn() })
}))

const apiMocks = vi.hoisted(() => ({
  listCatalog: vi.fn(),
  getProfile: vi.fn(),
  listQualifications: vi.fn(),
  createRequest: vi.fn(),
  verifyDocument: vi.fn()
}))

vi.mock('@/utils/api', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    selfServiceApi: {
      listCatalog: apiMocks.listCatalog,
      getProfile: apiMocks.getProfile,
      listQualifications: apiMocks.listQualifications,
      createRequest: apiMocks.createRequest
    },
    publicVerifyApi: { verifyDocument: apiMocks.verifyDocument }
  }
})

const PageShellStub = {
  template: '<div><slot name="title-bar-actions" /><slot /></div>'
}
const AppCardStub = {
  props: ['title'],
  template: '<section><slot /></section>'
}

const mountOptions = {
  global: {
    stubs: { PageShell: PageShellStub, AppCard: AppCardStub }
  }
}

function schemaCatalog() {
  return {
    success: true,
    data: {
      items: [
        {
          code: 'HR_EMPLOYMENT_CERT',
          name: '在职证明',
          payload_schema: {
            fields: [
              {
                key: 'cert_purpose',
                label: '证明用途',
                type: 'enum',
                enum: ['visa', 'rental'],
                required: true
              },
              {
                key: 'custom_note_xyz',
                label: '自定义补充说明',
                type: 'string',
                max_length: 50
              },
              {
                key: 'start_date',
                label: '证明起始日期',
                type: 'date'
              }
            ]
          }
        }
      ]
    }
  }
}

function labels(wrapper) {
  // [F13-5b-1] payload 段改由 MetaForm 渲染，标签类名为 .mf-label；
  // 顶部固定字段仍是 el-form-item
  return wrapper
    .findAll('.el-form-item__label, .mf-label')
    .map((node) => node.text().replace(/\s*\*$/, ''))
}

describe('RequestCreateView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    apiMocks.getProfile.mockResolvedValue({ success: true, data: {} })
    apiMocks.listQualifications.mockResolvedValue({
      success: true,
      data: { items: [] }
    })
  })

  it('按 payload_schema 渲染字段，不写死字段常量', async () => {
    apiMocks.listCatalog.mockResolvedValue(schemaCatalog())

    const View = (await import('@/views/self-service/RequestCreateView.vue'))
      .default
    const wrapper = mount(View, mountOptions)
    await flushPromises()

    const rendered = labels(wrapper)
    expect(rendered).toContain('证明用途')
    expect(rendered).toContain('自定义补充说明')
    expect(rendered).toContain('证明起始日期')
    // schema 未声明的字段不出现（旧硬编码 key 已全部下沉到后端）
    expect(rendered).not.toContain('申请事由')
    expect(rendered).not.toContain('备注')
  }, 20000)

  it('payload_schema 为空时不渲染证明信息区块', async () => {
    apiMocks.listCatalog.mockResolvedValue({
      success: true,
      data: {
        items: [
          {
            code: 'HR_PROFILE_CHANGE',
            name: '信息变更',
            payload_schema: { fields: [] }
          }
        ]
      }
    })

    const View = (await import('@/views/self-service/RequestCreateView.vue'))
      .default
    const wrapper = mount(View, mountOptions)
    await flushPromises()

    expect(wrapper.text()).not.toContain('证明信息')
    expect(labels(wrapper)).not.toContain('证明用途')
  }, 20000)
})

describe('VerifyView', () => {
  async function mountView() {
    const View = (await import('@/views/self-service/VerifyView.vue')).default
    return mount(View, mountOptions)
  }

  async function verifyCode(wrapper, code = 'ABCD1234EFGH5678') {
    await wrapper.find('.verify-search input').setValue(code)
    await wrapper.find('.verify-search button').trigger('click')
    await flushPromises()
  }

  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('valid：展示标签与白名单字段', async () => {
    apiMocks.verifyDocument.mockResolvedValue({
      success: true,
      httpStatus: 200,
      data: {
        result: 'valid',
        document_type: '在职证明',
        issue_date: '2026-12-01',
        issuer: '示例科技有限公司'
      }
    })

    const wrapper = await mountView()
    await verifyCode(wrapper)

    expect(wrapper.text()).toContain('有效')
    expect(wrapper.find('.verify-fields').exists()).toBe(true)
    expect(wrapper.text()).toContain('在职证明')
    expect(wrapper.text()).toContain('示例科技有限公司')
  })

  it('expired：展示已过期与提示语', async () => {
    apiMocks.verifyDocument.mockResolvedValue({
      success: true,
      httpStatus: 200,
      data: { result: 'expired', document_type: '在职证明' }
    })

    const wrapper = await mountView()
    await verifyCode(wrapper)

    expect(wrapper.text()).toContain('已过期')
    expect(wrapper.text()).toContain('该文书已超出有效期')
  })

  it('invalid：判定无效且不展示字段明细', async () => {
    apiMocks.verifyDocument.mockResolvedValue({
      success: true,
      httpStatus: 200,
      data: { result: 'invalid' }
    })

    const wrapper = await mountView()
    await verifyCode(wrapper)

    expect(wrapper.text()).toContain('无效')
    expect(wrapper.find('.verify-fields').exists()).toBe(false)
  })

  it('not_found：404 映射为未找到', async () => {
    apiMocks.verifyDocument.mockResolvedValue({
      success: false,
      httpStatus: 404,
      message: 'not found'
    })

    const wrapper = await mountView()
    await verifyCode(wrapper)

    expect(wrapper.text()).toContain('未找到')
    expect(wrapper.text()).toContain('未查询到对应文书')
  })
})