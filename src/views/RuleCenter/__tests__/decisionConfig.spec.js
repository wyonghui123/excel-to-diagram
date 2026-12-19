import { describe, it, expect } from 'vitest'
import {
  buildCustomizationContext,
  buildDecisionDefinitionPayload,
  buildDecisionTablePayload,
  buildDecisionVariantPayload,
  normalizeDecisionDependencies,
  normalizeDecisionTableEntries,
  parseJsonField,
} from '../decisionConfig'

const baseForm = {
  name: '费用限额校验',
  object_id: 'contract_obligation',
  decision_type: 'validation',
  hit_policy: 'first',
  version: 'v1',
  effective_from: '',
  effective_to: '',
  description: '',
  source_kind: 'decision_table',
  source_table_code: 'expense_limit_table',
  source_object_id: '',
  source_rule_type: '',
  source_rule_key_prefix: '',
  owner: '',
}

describe('parseJsonField', () => {
  it('解析 JSON / 空值返回空串 / 非法 JSON 抛错', () => {
    expect(parseJsonField('{"field":"amount"}', 'x')).toEqual({ field: 'amount' })
    expect(parseJsonField('  ', 'x')).toBe('')
    expect(() => parseJsonField('{bad', 'cond')).toThrow('cond: JSON 格式错误')
  })
})

describe('normalizeDecisionTableEntries', () => {
  it('空详情生成默认一行，DB 字段优先保留 condition_json/output_json', () => {
    const rows = normalizeDecisionTableEntries({})
    expect(rows).toHaveLength(1)
    expect(rows[0]).toMatchObject({ seq: 1, enabled: true })

    const fromDetail = normalizeDecisionTableEntries({
      entries: [{
        seq: 2,
        condition: { field: 'amount', op: 'ge', value: 100 },
        output: { severity: 'error', message: 'over' },
        enabled: 1,
      }],
    })
    expect(fromDetail[0].seq).toBe(2)
    expect(JSON.parse(fromDetail[0].condition_json)).toEqual(
      { field: 'amount', op: 'ge', value: 100 })
    expect(fromDetail[0].enabled).toBe(true)
  })
})

describe('buildDecisionTablePayload', () => {
  it('解析 condition_json/output_json 并标准化 seq/enabled', () => {
    const payload = buildDecisionTablePayload(
      { rule_key: 'decision_table:expense_limit_table' },
      baseForm,
      [{
        seq: 0,
        condition_json: '{"field":"amount","op":"ge","value":100}',
        output_json: '{"severity":"error","message":"over"}',
        enabled: true,
      }],
    )
    expect(payload.rule_key).toBe('decision_table:expense_limit_table')
    expect(payload.object_id).toBe('contract_obligation')
    expect(payload.entries[0]).toMatchObject({
      seq: 1,
      enabled: true,
      condition_json: { field: 'amount', op: 'ge', value: 100 },
      output_json: { severity: 'error', message: 'over' },
    })
  })

  it('非法 JSON 抛出带行列定位的错误', () => {
    expect(() => buildDecisionTablePayload(
      { rule_key: 'decision_table:x' }, baseForm,
      [{ seq: 1, condition_json: '{bad', output_json: '{}' }],
    )).toThrow('entries[0].condition_json')
  })
})

describe('normalizeDecisionDependencies / buildDecisionDefinitionPayload', () => {
  it('依赖顺序标准化并构造发布 payload', () => {
    const deps = normalizeDecisionDependencies({
      dependencies: [{ depends_on_key: 'approval.base', seq: 0 }],
    })
    expect(deps[0]).toEqual({ seq: 1, depends_on_key: 'approval.base' })

    const payload = buildDecisionDefinitionPayload(
      { rule_key: 'decision_definition:approval.expense_threshold' },
      baseForm,
      [{ seq: 2, depends_on_key: 'approval.base' }],
    )
    expect(payload).toMatchObject({
      rule_key: 'decision_definition:approval.expense_threshold',
      source_kind: 'decision_table',
      source_table_code: 'expense_limit_table',
      dependencies: [{ seq: 2, depends_on_key: 'approval.base' }],
    })
  })
})

describe('buildDecisionVariantPayload / buildCustomizationContext', () => {
  it('构造决策变体 payload（priority 默认 0、空作用域清理、轴由 metadata 派生）', () => {
    const axes = [
      { axis: 'org_id', scope_column: 'scope_org_id' },
      { axis: 'document_type', scope_column: 'scope_document_type' },
      { axis: 'role_code', scope_column: 'scope_role_code' },
    ]
    const payload = buildDecisionVariantPayload(
      { rule_key: 'decision_variant:org_limit' },
      {
        name: '组织定制',
        target_type: 'decision_table',
        base_key: 'base_table',
        variant_key: 'variant_table',
        scope_org_id: '10',
        scope_document_type: '',
        scope_role_code: null,
        priority: '',
        effective_from: '2026-01-01T00:00:00',
        effective_to: '',
        version: 'v1',
      },
      axes,
    )
    expect(payload).toMatchObject({
      rule_key: 'decision_variant:org_limit',
      target_type: 'decision_table',
      base_key: 'base_table',
      variant_key: 'variant_table',
      scope_org_id: '10',
      scope_document_type: '',
      scope_role_code: '',
      priority: 0,
    })
    expect(() => buildDecisionVariantPayload(
      { rule_key: 'decision_variant:x' },
      { priority: 'abc', target_type: 'decision_table' },
      axes,
    )).toThrow('priority')
  })

  it('新增/变更轴时 payload 自动跟随 decision_meta.customization.axes', () => {
    const payload = buildDecisionVariantPayload(
      { rule_key: 'decision_variant:dynamic' },
      {
        name: '动态轴',
        target_type: 'decision_table',
        base_key: 'base_table',
        variant_key: 'variant_table',
        priority: 5,
      },
      [
        { axis: 'org_id', scope_column: 'scope_org_id' },
        { axis: 'region', scope_column: 'scope_region' },
      ],
      { scope_org_id: '10', scope_region: 'east' },
    )
    expect(payload.scope_org_id).toBe('10')
    expect(payload.scope_region).toBe('east')
    expect(payload).not.toHaveProperty('scope_document_type')
    expect(payload).not.toHaveProperty('scope_role_code')
  })

  it('由 decision_meta.customization.axes 动态构造上下文，空值返回 null', () => {
    const axes = [
      { axis: 'org_id', id: 'org_id' },
      { axis: 'role_code', id: 'role_code' },
    ]
    expect(buildCustomizationContext(axes, {})).toBeNull()
    expect(buildCustomizationContext(axes, {
      org_id: ' 10 ',
      role_code: '',
      effective_at: '2026-01-01T00:00:00',
    })).toEqual({
      org_id: '10',
      effective_at: '2026-01-01T00:00:00',
    })
    // M9d-1：控制参数额外维度（line_type_id / item_group_id）按 extraKeys 透传
    expect(buildCustomizationContext(axes, {
      org_id: '10',
      line_type_id: 'LT',
      item_group_id: '2',
    }, ['line_type_id', 'item_group_id'])).toEqual({
      org_id: '10',
      line_type_id: 'LT',
      item_group_id: '2',
    })
  })
})
