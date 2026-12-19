import { describe, it, expect } from 'vitest'
import {
  normalizeColumns,
  normalizeRemoteActions,
  resolveActionParams,
  buildRemoteTableRequest,
  extractRemoteRows,
  formatRemoteCell
} from '../remoteTableUtils'
import {
  buildParamsFromContext,
  readViewContextValue,
  isActionBlockedInReadonly
} from '@/utils/viewContextParams'

describe('remoteTableUtils', () => {
  const viewContext = {
    asOf: '2026-12-01',
    includeHistory: true
  }

  it('normalizeColumns 过滤无 field 列并归一化属性', () => {
    expect(normalizeColumns([
      { field: 'role_code', label: '角色', width: 120, align: 'center' },
      { label: '无字段' },
      null,
      'x'
    ])).toEqual([
      { field: 'role_code', label: '角色', width: 120, minWidth: undefined, align: 'center', type: 'text' }
    ])
  })

  it('buildRemoteTableRequest 合并固定 query、上下文参数与占位符替换', () => {
    const request = buildRemoteTableRequest({
      endpoint: '/api/v1/orgs/{id}/roles',
      query: { org_id: '{id}', kind: '{kind}' },
      paramsFromContext: { as_of: 'as_of', include_history: 'include_history' },
      objectId: 12,
      parentData: { kind: 'legal' },
      viewContext
    })
    expect(request).toEqual({
      endpoint: '/api/v1/orgs/12/roles',
      params: { org_id: '12', kind: 'legal', as_of: '2026-12-01', include_history: '1' }
    })
  })

  it('未声明 params_from_context 时 ins 接口参数不追加日期', () => {
    const request = buildRemoteTableRequest({
      endpoint: '/api/v1/demo/{id}/list',
      query: { id: '{id}' },
      paramsFromContext: null,
      objectId: 5,
      viewContext
    })
    expect(request.params).toEqual({ id: '5' })
  })

  it('extractRemoteRows 兼容数组与 items/rows/records', () => {
    expect(extractRemoteRows({ success: true, data: { items: [{ id: 1 }], total: 9 } }))
      .toEqual({ rows: [{ id: 1 }], total: 9 })
    expect(extractRemoteRows({ data: [{ id: 1 }] })).toEqual({ rows: [{ id: 1 }], total: 1 })
    expect(extractRemoteRows({ data: { rows: [{ id: 2 }] } }).rows).toEqual([{ id: 2 }])
    expect(extractRemoteRows(null)).toEqual({ rows: [], total: 0 })
  })

  it('formatRemoteCell 处理空值/对象/数组', () => {
    expect(formatRemoteCell(null)).toBe('')
    expect(formatRemoteCell(undefined)).toBe('')
    expect(formatRemoteCell('x')).toBe('x')
    expect(formatRemoteCell([1, 2])).toBe('1、2')
    expect(formatRemoteCell({ a: 1 })).toBe('{"a":1}')
  })

  it('normalizeRemoteActions 归一化行/区动作声明，过滤无 action 项', () => {
    const actions = normalizeRemoteActions([
      { action: 'demo.assign', label: '分派', scope: 'section', params: { org_id: '{id}' }, input_fields: [{ field: 'x' }] },
      { key: 'end', action: 'demo.end', type: 'danger', confirm_message: '确认结束？', visible_when: "status == 'active'" },
      { label: '无 action' },
      null
    ])
    expect(actions).toHaveLength(2)
    expect(actions[0]).toMatchObject({
      key: 'demo.assign', action: 'demo.assign', label: '分派', scope: 'section',
      inputFields: [{ field: 'x' }], params: { org_id: '{id}' }
    })
    expect(actions[1]).toMatchObject({
      key: 'end', action: 'demo.end', scope: 'row', variant: 'danger',
      confirmMessage: '确认结束？', visibleWhen: "status == 'active'", inputFields: []
    })
  })

  it('resolveActionParams 按 row/parent/objectId 替换占位符', () => {
    const params = resolveActionParams(
      { org_id: '{id}', role: '{role_code}', parent: '{code}', id: '{id}' },
      { row: { id: 501, role_code: 'manager' }, objectId: 12, parentData: { code: 'HQ' } }
    )
    // 纯占位符保留原值类型（数字 id 仍为数字），混合文本仍为字符串
    expect(params).toEqual({ org_id: 501, role: 'manager', parent: 'HQ', id: 501 })
    expect(resolveActionParams({ org_id: '{id}' }, { objectId: 7 }))
      .toEqual({ org_id: 7 })
    expect(resolveActionParams({ label: 'org-{id}-{code}' }, { objectId: 7, parentData: { code: 'HQ' } }))
      .toEqual({ label: 'org-7-HQ' })
  })
})

describe('viewContextParams', () => {
  it('readViewContextValue 仅支持白名单键', () => {
    expect(readViewContextValue({ asOf: '2026-12-19', includeHistory: false }, 'as_of')).toBe('2026-12-19')
    expect(readViewContextValue({ asOf: '2026-12-19', includeHistory: false }, 'include_history')).toBe('0')
    expect(readViewContextValue({ asOf: '2026-12-19' }, 'other')).toBeUndefined()
    expect(readViewContextValue(null, 'as_of')).toBeUndefined()
  })

  it('buildParamsFromContext 映射后端参数名并跳过空值', () => {
    expect(buildParamsFromContext(
      { effective_at: 'as_of', history: 'include_history' },
      { asOf: '2026-12-19', includeHistory: true }
    )).toEqual({ effective_at: '2026-12-19', history: '1' })
    expect(buildParamsFromContext({ x: 'as_of' }, { asOf: '' })).toEqual({})
    expect(buildParamsFromContext(null, { asOf: '2026-12-19' })).toEqual({})
  })

  it('isActionBlockedInReadonly 放行查看/导出类动作，拦截写动作', () => {
    expect(isActionBlockedInReadonly({ key: 'export' })).toBe(false)
    expect(isActionBlockedInReadonly({ key: 'detail' })).toBe(false)
    expect(isActionBlockedInReadonly({ key: 'view_record' })).toBe(false)
    expect(isActionBlockedInReadonly({ key: 'create' })).toBe(true)
    expect(isActionBlockedInReadonly({ action: 'org_role_assignment.assign' })).toBe(true)
    expect(isActionBlockedInReadonly({})).toBe(true)
  })
})
