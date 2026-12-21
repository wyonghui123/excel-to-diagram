import { describe, it, expect } from 'vitest'
import { buildDetailSections } from '../detailSections'
import {
  buildSectionProps,
  resolveSectionComponent,
  MAIN_CONTENT_SECTION_TYPES
} from '@/components/business/ObjectPage/sectionRegistry'
import RemoteTableSection from '@/components/business/RemoteTableSection/RemoteTableSection.vue'
import ReadonlyAggregateSection from '@/components/business/ReadonlyAggregateSection/ReadonlyAggregateSection.vue'
import RemoteHierarchyTree from '@/components/business/RemoteHierarchyTree/RemoteHierarchyTree.vue'

function baseCtx(overrides = {}) {
  return {
    entityMeta: {
      fields: [],
      associations: [],
      ui_view_config: {
        detail: {
          attachments: { enabled: false },
          tabs: [
            {
              id: 'roles',
              label: '角色分派',
              type: 'remote_table',
              endpoint: '/api/v1/orgs/{id}/role-assignments',
              query: { org_id: '{id}' },
              params_from_context: { as_of: 'as_of' },
              row_key: 'id',
              columns: [{ field: 'role_code', label: '角色' }],
              empty_text: '暂无角色分派',
              actions: [{ key: 'end', label: '结束', action: 'demo.end', input_fields: [{ field: 'effective_to', type: 'date' }] }],
              readonly: false
            },
            {
              id: 'permission_preview',
              label: '权限预览',
              type: 'readonly_aggregate',
              endpoint: '/api/v1/orgs/{id}/permission-config',
              params_from_context: { as_of: 'as_of' },
              trace_spec: { trace_key: 'source_trace', path_key: 'security_path' }
            }
          ]
        }
      }
    },
    effectiveMode: 'view',
    id: 42,
    internalEditing: false,
    data: {},
    hasAuditAspect: false,
    isSystemField: () => false,
    authStore: { hasPermission: () => true },
    ...overrides
  }
}

describe('detailSections remote_table（OM-UI-P0）', () => {
  it('解析 remote_table 声明（含 direct 与 props 兜底两种来源）', () => {
    const sections = buildDetailSections(baseCtx())
    const roles = sections.find((s) => s.key === 'roles')
    expect(roles).toBeTruthy()
    expect(roles.type).toBe('remote_table')
    expect(roles.label).toBe('角色分派')
    expect(roles.props).toMatchObject({
      endpoint: '/api/v1/orgs/{id}/role-assignments',
      query: { org_id: '{id}' },
      paramsFromContext: { as_of: 'as_of' },
      rowKey: 'id',
      columns: [{ field: 'role_code', label: '角色' }],
      emptyText: '暂无角色分派',
      actions: [{ key: 'end', label: '结束', action: 'demo.end', input_fields: [{ field: 'effective_to', type: 'date' }] }],
      readonly: false
    })
  })

  it('loader 把 remote_table 字段收进 props 时仍正确解析', () => {
    const ctx = baseCtx()
    ctx.entityMeta.ui_view_config.detail.tabs = [{
      id: 'roles',
      label: '角色分派',
      type: 'remote_table',
      props: {
        // endpoint 为既有 dataclass 字段；其余由 loader 收口到 props
        endpoint: '/api/v1/orgs/{id}/role-assignments',
        query: { org_id: '{id}' },
        params_from_context: { as_of: 'as_of' },
        row_key: 'id',
        columns: [{ field: 'role_code', label: '角色' }],
        empty_text: '暂无角色分派'
      }
    }]
    const roles = buildDetailSections(ctx).find((s) => s.key === 'roles')
    expect(roles.type).toBe('remote_table')
    expect(roles.props.query).toEqual({ org_id: '{id}' })
    expect(roles.props.paramsFromContext).toEqual({ as_of: 'as_of' })
    expect(roles.props.emptyText).toBe('暂无角色分派')
  })

  it('readonly_aggregate 透传 params_from_context', () => {
    const sections = buildDetailSections(baseCtx())
    const preview = sections.find((s) => s.key === 'permission_preview')
    expect(preview.type).toBe('readonly_aggregate')
    expect(preview.props.endpoint).toBe('/api/v1/orgs/42/permission-config')
    expect(preview.props.paramsFromContext).toEqual({ as_of: 'as_of' })
    expect(preview.props.traceSpec).toEqual({ trace_key: 'source_trace', path_key: 'security_path' })
  })

  it('readonly_aggregate 未声明 trace_spec 时不注入 traceSpec', () => {
    const ctx = baseCtx()
    delete ctx.entityMeta.ui_view_config.detail.tabs[1].trace_spec
    const preview = buildDetailSections(ctx).find((s) => s.key === 'permission_preview')
    expect(preview.props).not.toHaveProperty('traceSpec')
  })
})

describe('sectionRegistry remote_table 注册', () => {
  it('注册组件与 props 白名单', () => {
    expect(MAIN_CONTENT_SECTION_TYPES).toContain('remote_table')
    const section = { type: 'remote_table', key: 'roles', props: { endpoint: '/x' } }
    expect(resolveSectionComponent(section)).toBe(RemoteTableSection)
    expect(resolveSectionComponent({ type: 'readonly_aggregate' })).toBe(ReadonlyAggregateSection)
    const props = buildSectionProps(section, {
      objectType: 'org',
      objectId: 42,
      formData: { code: 'HQ' },
      fieldDefs: {},
      editing: false,
      valueHelpFieldKeys: [],
      enumFieldKeys: [],
      cardSize: 'sm',
      formRenderKey: 1,
      isCascadeField: () => false,
      getCascadeParent: () => null,
      uiConfig: null,
      parentObjectType: '',
      resolveEndpoint: (s) => s.props.endpoint,
      handlers: { onRefresh: () => {} }
    })
    expect(props.section).toBe(section)
    expect(props.objectType).toBe('org')
    expect(props.objectId).toBe(42)
    expect(props.parentData).toEqual({ code: 'HQ' })
    expect(typeof props.onRefresh).toBe('function')
  })

  it('readonly_aggregate 未声明 paramsFromContext 时 prop 集合不变', () => {
    const props = buildSectionProps(
      { type: 'readonly_aggregate', props: { fetchFn: null } },
      { resolveEndpoint: () => '/api/v2/aggregate/po', handlers: {} }
    )
    expect(Object.keys(props).sort()).toEqual(['endpoint', 'fetchFn'])
  })
})

describe('detailSections remote_tree（OM-UI-P2 只读树分区）', () => {
  function treeCtx(tab) {
    const ctx = baseCtx()
    ctx.entityMeta.ui_view_config.detail.tabs = [tab]
    return ctx
  }

  it('解析 remote_tree 声明并插值 {id}，只读不可勾选', () => {
    const ctx = treeCtx({
      id: 'version_tree',
      label: '版本树（只读）',
      type: 'remote_tree',
      endpoint: '/api/v1/demo/hierarchy/nodes',
      query: { version_id: '{id}', view: 'security' },
      params_from_context: { as_of: 'as_of' },
      node_id_field: 'id',
      label_field: 'name',
      code_field: 'code',
      parent_field: 'parent_id',
      root_param: 'root_id',
      empty_text: '暂无节点'
    })
    const section = buildDetailSections(ctx).find((s) => s.key === 'version_tree')
    expect(section.type).toBe('remote_tree')
    expect(section.props).toMatchObject({
      scopeKey: 'version_tree',
      readonly: true,
      selectable: false,
      paramsFromContext: { as_of: 'as_of' }
    })
    expect(section.props.source).toEqual({
      treeEndpoint: '/api/v1/demo/hierarchy/nodes',
      method: 'get',
      queryParams: { version_id: '42', view: 'security' },
      nodeIdField: 'id',
      labelField: 'name',
      codeField: 'code',
      parentField: 'parent_id',
      searchParam: '',
      rootParam: 'root_id',
      searchPlaceholder: '',
      emptyText: '暂无节点'
    })
  })

  it('remote_tree 节点映射到 RemoteHierarchyTree，props 白名单稳定', () => {
    expect(MAIN_CONTENT_SECTION_TYPES).toContain('remote_tree')
    const section = {
      type: 'remote_tree',
      key: 'version_tree',
      props: {
        source: { treeEndpoint: '/x' },
        scopeKey: 'version_tree',
        readonly: true,
        selectable: false,
        paramsFromContext: { as_of: 'as_of' }
      }
    }
    expect(resolveSectionComponent(section)).toBe(RemoteHierarchyTree)
    const props = buildSectionProps(section, {
      handlers: {},
      resolveEndpoint: () => '/x'
    })
    expect(props).toEqual({
      source: { treeEndpoint: '/x' },
      params: {},
      scopeKey: 'version_tree',
      readonly: true,
      selectable: false,
      paramsFromContext: { as_of: 'as_of' }
    })
  })
})
