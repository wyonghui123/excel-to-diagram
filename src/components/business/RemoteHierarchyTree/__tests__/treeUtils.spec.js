import { describe, it, expect } from 'vitest'
import {
  normalizeTreeNodes,
  collectAllKeys,
  collectDescendantIds,
  collectExpandableKeys,
  buildScopePayload,
  extractTreeNodes,
  splitEndpoint,
  interpolateParams,
  SOURCE_MODE_LABELS
} from '../treeUtils'

describe('treeUtils', () => {
  it('normalizeTreeNodes: 嵌套 children 保留并归一化 id/label/code', () => {
    const result = normalizeTreeNodes([
      {
        id: 1,
        name: '总部',
        code: 'HQ',
        node_type: 'legal_entity',
        badges: [{ label: '法人', type: 'primary' }],
        children: [{ id: 2, name: '研发部', code: 'RD' }]
      }
    ])
    expect(result).toHaveLength(1)
    expect(result[0]).toMatchObject({
      id: 1, originalId: 1, label: '总部', code: 'HQ', node_type: 'legal_entity'
    })
    expect(result[0].children[0]).toMatchObject({ id: 2, label: '研发部', code: 'RD' })
  })

  it('normalizeTreeNodes: 扁平列表按 parent_field 组树，悬空父视为根', () => {
    const result = normalizeTreeNodes([
      { id: 1, name: 'A' },
      { id: 2, name: 'B', parent_id: 1 },
      { id: 3, name: 'C', parent_id: 999 }
    ], { parentField: 'parent_id' })
    const roots = result.map((n) => n.name).sort()
    expect(roots).toEqual(['A', 'C'])
    const a = result.find((n) => n.id === 1)
    expect(a.children.map((n) => n.id)).toEqual([2])
  })

  it('normalizeTreeNodes: 自定义 node_id_field/label_field/code_field', () => {
    const result = normalizeTreeNodes([
      { org_id: 10, org_name: '演示', org_code: 'DEMO' }
    ], { nodeIdField: 'org_id', labelField: 'org_name', codeField: 'org_code' })
    expect(result[0]).toMatchObject({ id: 10, label: '演示', code: 'DEMO' })
  })

  it('collectAllKeys / collectDescendantIds / collectExpandableKeys', () => {
    const tree = [{
      id: 1,
      children: [{ id: 2, children: [{ id: 3 }] }, { id: 4 }]
    }]
    expect(collectAllKeys(tree)).toEqual([1, 2, 3, 4])
    expect(collectDescendantIds(tree[0]).sort()).toEqual([2, 3, 4])
    expect(collectExpandableKeys(tree, [1])).toEqual([1])
    expect(collectExpandableKeys(tree, [2])).toEqual([2])
  })

  it('buildScopePayload 同时携带旧动态键与统一键', () => {
    expect(buildScopePayload('org_unit', [1], [1, 2])).toEqual({
      scopeKey: 'org_unit',
      selectedIds: [1],
      effectiveIds: [1, 2],
      orgUnitIds: [1],
      effectiveOrgUnitIds: [1, 2]
    })
    expect(buildScopePayload('security', [5], [5])).toEqual({
      scopeKey: 'security',
      selectedIds: [5],
      effectiveIds: [5],
      securityIds: [5],
      effectiveSecurityIds: [5]
    })
  })

  it('extractTreeNodes 兼容 data.nodes / data 数组 / items', () => {
    expect(extractTreeNodes({ success: true, data: { nodes: [{ id: 1 }], source_mode: 'new' } }).nodes)
      .toHaveLength(1)
    expect(extractTreeNodes({ data: [{ id: 1 }] }).nodes).toHaveLength(1)
    expect(extractTreeNodes({ data: { items: [{ id: 1 }] } }).nodes).toHaveLength(1)
    expect(extractTreeNodes(null).nodes).toEqual([])
  })

  it('splitEndpoint 拆出 v1/v2/root 版本前缀', () => {
    expect(splitEndpoint('/api/v1/org/tree')).toEqual({ version: 'v1', path: '/org/tree' })
    expect(splitEndpoint('/api/v2/action/x')).toEqual({ version: 'v2', path: '/action/x' })
    expect(splitEndpoint('/api/holds')).toEqual({ version: 'root', path: '/holds' })
    expect(splitEndpoint('/org/tree')).toEqual({ version: 'v1', path: '/org/tree' })
  })

  it('interpolateParams 替换 {id} 与父行字段占位符', () => {
    expect(interpolateParams({ id: '{id}', org: '{org_id}' }, 7, { org_id: 3 }))
      .toEqual({ id: '7', org: '3' })
    expect(interpolateParams({ a: '{missing}' }, 7, {})).toEqual({ a: '' })
  })

  it('SOURCE_MODE_LABELS 仅声明兼容投影/发布版本/混合来源', () => {
    expect(SOURCE_MODE_LABELS).toEqual({
      new: '发布版本', legacy: '兼容投影', mixed: '混合来源'
    })
  })
})
