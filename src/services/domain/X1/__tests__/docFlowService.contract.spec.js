import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import {
  fetchEffectiveRules,
  fetchSources,
  runSimulate,
} from '@/services/domain/X1/docFlowService'

function makeResponse(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  }
}

describe('docFlowService 通用契约方法 [S9-5 U2-01]', () => {
  const originalFetch = global.fetch

  beforeEach(() => {
    setActivePinia(createPinia())
    global.fetch = vi.fn()
  })

  afterEach(() => {
    global.fetch = originalFetch
  })

  it('fetchEffectiveRules 原样透传查询参数并解包 data', async () => {
    global.fetch.mockResolvedValue(makeResponse(200, {
      success: true,
      data: { rules: [{ rule_id: 'r1', rule_permissions: { source_read: true } }], total: 1 },
    }))

    const res = await fetchEffectiveRules({ source_bo: 'sales_order', target_bo: 'outbound' })

    expect(global.fetch).toHaveBeenCalledTimes(1)
    const [url, init] = global.fetch.mock.calls[0]
    expect(url).toBe('/api/v2/doc-flow/rules/effective?source_bo=sales_order&target_bo=outbound')
    expect(init.method).toBe('GET')
    expect(res).toEqual({
      rules: [{ rule_id: 'r1', rule_permissions: { source_read: true } }],
      total: 1,
    })
  })

  it('fetchSources 只透传 rule_id + payload（不追加、不改写业务字段）', async () => {
    const payload = {
      mode: 'append',
      page: 2,
      page_size: 10,
      filters: { status: 'open' },
      target_bo: 'sales_order',
      target_id: 7,
    }
    global.fetch.mockResolvedValue(makeResponse(200, {
      success: true,
      data: { items: [], total: 0, page: 2, page_size: 10 },
    }))

    const res = await fetchSources('rule-append', payload)

    const [url, init] = global.fetch.mock.calls[0]
    expect(url).toBe('/api/v2/doc-flow/sources/query')
    expect(init.method).toBe('POST')
    expect(JSON.parse(init.body)).toEqual({ rule_id: 'rule-append', ...payload })
    expect(res.page).toBe(2)
  })

  it('runSimulate 透传 payload 到只读试算端点', async () => {
    global.fetch.mockResolvedValue(makeResponse(200, {
      success: true,
      data: { groups: [], summary: { total: 0 }, previews: [] },
    }))

    const payload = { rule_id: 'r1', mode: 'push', source_ids: [1, 2] }
    const res = await runSimulate(payload)

    const [url, init] = global.fetch.mock.calls[0]
    expect(url).toBe('/api/v2/doc-flow/rules/simulate')
    expect(init.method).toBe('POST')
    expect(JSON.parse(init.body)).toEqual(payload)
    expect(res.summary).toEqual({ total: 0 })
  })

  it('403 业务失败：抛错并带 code/status/fixHint/details（httpClient 透传 fix_hint）', async () => {
    global.fetch.mockResolvedValue(makeResponse(403, {
      success: false,
      message: '无权执行该单据流操作',
      code: 'DOC_FLOW_FORBIDDEN',
      fix_hint: '请联系管理员为当前角色授予单据流权限',
      details: { required_permission: 'doc_flow:read' },
    }))

    await expect(fetchEffectiveRules({ target_bo: 'sales_order' })).rejects.toMatchObject({
      message: '无权执行该单据流操作',
      code: 'DOC_FLOW_FORBIDDEN',
      status: 403,
      fixHint: '请联系管理员为当前角色授予单据流权限',
      details: { required_permission: 'doc_flow:read' },
    })
  })
})
