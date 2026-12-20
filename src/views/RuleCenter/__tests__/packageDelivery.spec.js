import { describe, it, expect } from 'vitest'
import {
  buildPreviewReport,
  extractResponseError,
  filterPreviewItems,
  formatJson,
  groupPreviewItems,
  parseComponentKinds,
  parseJsonObject,
  previewFilterOptions,
  previewKeyText,
  previewReportFileName,
  summarizeDeploymentDetail,
  summarizeExportResult,
  summarizePlanResult,
} from '../packageDelivery'

describe('extractResponseError', () => {
  it('提取接口错误消息；成功或无消息时返回兜底', () => {
    expect(extractResponseError(
      { success: false, message: '生成包导入计划失败' }, 'fallback',
    )).toBe('生成包导入计划失败')
    expect(extractResponseError({ success: false }, 'fallback')).toBe('fallback')
    expect(extractResponseError({ success: true, data: {} }, 'fallback')).toBe('')
    expect(extractResponseError(null, 'fallback')).toBe('')
  })
})

describe('parseJsonObject', () => {
  it('解析对象，拒绝空值 / 非对象 / 非法 JSON', () => {
    expect(parseJsonObject('{"package_code":"acme.cd4"}')).toEqual({
      package_code: 'acme.cd4',
    })
    expect(() => parseJsonObject('   ', 'manifest')).toThrow('manifest 不能为空')
    expect(() => parseJsonObject('[1,2]', 'manifest')).toThrow('manifest 必须是 JSON 对象')
    expect(() => parseJsonObject('{bad', 'manifest')).toThrow('manifest 不是合法 JSON')
  })
})

describe('parseComponentKinds', () => {
  it('按逗号/空白拆分并去空；空串返回 undefined', () => {
    expect(parseComponentKinds('type_dictionary, doc_conversion,')).toEqual([
      'type_dictionary',
      'doc_conversion',
    ])
    expect(parseComponentKinds('  ')).toBeUndefined()
    expect(parseComponentKinds(undefined)).toBeUndefined()
  })
})

describe('summarizeExportResult / summarizePlanResult', () => {
  it('只保留展示字段，不暴露 zip_base64 与内部 manifest', () => {
    const exported = summarizeExportResult({
      package_code: 'acme.cd4',
      version: '1.0.0',
      manifest_sha256: 'a'.repeat(64),
      zip_base64: 'eA==',
      components: [{ kind: 'type_dictionary', entity: 'type_definition', rows: 2 }],
    })
    expect(exported.has_zip).toBe(true)
    expect(exported.manifest_sha256).toBe('a'.repeat(64))
    expect(exported.zip_base64).toBeUndefined()
    expect(exported.components).toHaveLength(1)

    const planned = summarizePlanResult({
      plan_hash: 'b'.repeat(64),
      dry_run: true,
      write_count: 0,
      action: 'package-install',
      approval_env: 'APPROVED_PACKAGE_INSTALL=1',
      package_code: 'acme.cd4',
      version: '1.0.0',
      previous_version: '0.9.0',
      disposition_counts: { insert: 2 },
      config_plan: {
        preview: {
          report_hash: 'c'.repeat(64),
          items: [{ entity: 'type_definition' }],
        },
      },
      manifest: { internal: true },
    })
    expect(planned.plan_hash).toBe('b'.repeat(64))
    expect(planned.approval_env).toBe('APPROVED_PACKAGE_INSTALL=1')
    expect(planned.previous_version).toBe('0.9.0')
    expect(planned.report_hash).toBe('c'.repeat(64))
    expect(planned.disposition_counts).toEqual({ insert: 2 })
    expect(planned.items).toHaveLength(1)
    expect(planned.manifest).toBeUndefined()
  })

  it('plan 响应缺字段时给空态且不抛错', () => {
    const planned = summarizePlanResult({})
    expect(planned.items).toEqual([])
    expect(planned.disposition_counts).toEqual({})
    expect(planned.dry_run).toBeUndefined()
  })
})

const ITEMS = [
  {
    component: 'type_dictionary',
    entity: 'type_definition',
    key: ['SALES', 'ORDER'],
    predicted_disposition: 'insert',
    conflict_priority: 'none',
    review_status: 'unreviewed',
    requires_approval: false,
    changed_fields: ['name'],
    note: 'legacy_reference',
  },
  {
    component: 'type_dictionary',
    entity: 'type_definition',
    key: ['SALES', 'INVOICE'],
    predicted_disposition: 'preserve',
    conflict_priority: 'tenant_new',
    review_status: 'unreviewed',
    requires_approval: false,
    changed_fields: [],
  },
  {
    component: 'doc_conversion',
    entity: 'doc_flow_rule',
    key: ['ORDER', 'DELIVERY'],
    predicted_disposition: 'manual_merge',
    conflict_priority: 'both_modified',
    review_status: 'reviewed',
    requires_approval: false,
    changed_fields: ['filter_expr', 'field_mapping'],
  },
]

describe('升级预览筛选 / 分组 / 报告导出', () => {
  it('筛选项从 plan items 动态派生，不硬编码枚举', () => {
    expect(previewFilterOptions(ITEMS)).toEqual({
      entities: ['doc_flow_rule', 'type_definition'],
      dispositions: ['insert', 'manual_merge', 'preserve'],
      reviewStatuses: ['reviewed', 'unreviewed'],
    })
    expect(previewKeyText(['SALES', 'ORDER'])).toBe('SALES / ORDER')
    expect(previewKeyText('single')).toBe('single')
  })

  it('按 entity 分组统计处置数量', () => {
    expect(groupPreviewItems(ITEMS)).toEqual([
      { entity: 'doc_flow_rule', total: 1, by_disposition: { manual_merge: 1 } },
      {
        entity: 'type_definition',
        total: 2,
        by_disposition: { insert: 1, preserve: 1 },
      },
    ])
  })

  it('支持 entity / 处置 / 审阅状态 / 关键字组合筛选', () => {
    expect(filterPreviewItems(ITEMS, { entity: 'type_definition' })).toHaveLength(2)
    expect(filterPreviewItems(ITEMS, { disposition: 'preserve' })).toHaveLength(1)
    expect(filterPreviewItems(ITEMS, { reviewStatus: 'reviewed' })).toHaveLength(1)
    expect(filterPreviewItems(ITEMS, { keyword: 'invoice' })).toHaveLength(1)
    expect(filterPreviewItems(ITEMS, { keyword: 'filter_expr' })).toHaveLength(1)
    expect(filterPreviewItems(ITEMS, {
      entity: 'type_definition',
      disposition: 'insert',
    })).toHaveLength(1)
    expect(filterPreviewItems(ITEMS, { entity: 'unknown' })).toHaveLength(0)
  })

  it('导出报告直接透传 plan 响应字段，不重算 hash、不泄露内部 manifest', () => {
    const raw = {
      package_code: 'acme.cd4',
      version: '1.1.0',
      previous_version: '1.0.0',
      action: 'package-upgrade',
      approval_env: 'APPROVED_PACKAGE_UPGRADE=1',
      plan_hash: 'd'.repeat(64),
      dry_run: true,
      applied: false,
      write_count: 0,
      disposition_counts: { insert: 1, preserve: 1, manual_merge: 1 },
      manifest: { internal: true },
      baseline_manifest: { internal: true },
      config_plan: {
        preview: {
          report_hash: 'e'.repeat(64),
          summary: { total: 3 },
          items: ITEMS,
        },
      },
    }
    const report = buildPreviewReport(raw)
    expect(report.plan_hash).toBe('d'.repeat(64))
    expect(report.report_hash).toBe('e'.repeat(64))
    expect(report.preview_hash).toBeUndefined()
    expect(report.items).toHaveLength(3)
    expect(report.summary).toEqual({ total: 3 })
    expect(report.manifest).toBeUndefined()
    expect(report.baseline_manifest).toBeUndefined()
    expect(report.config_plan).toBeUndefined()
    expect(previewReportFileName(report)).toBe('acme.cd4-1.1.0-plan.json')
    expect(previewReportFileName({})).toBe('package-0-plan.json')
    expect(() => JSON.stringify(report)).not.toThrow()
  })

  it('空 plan 响应导出报告保持结构稳定', () => {
    const report = buildPreviewReport({})
    expect(report.items).toEqual([])
    expect(report.report_hash).toBe('')
    expect(report.plan_hash).toBe('')
    expect(report.approval_env).toBe('')
  })
})

describe('summarizeDeploymentDetail', () => {
  it('只读摘要保留组件结果与失败错误码', () => {
    const detail = summarizeDeploymentDetail({
      id: 7,
      package_code: 'acme.cd4',
      version: '1.1.0',
      status: 'partial',
      env: 'staging',
      tenant_id: 101,
      plan_hash: 'f'.repeat(64),
      operator: 'alice',
      components: [
        { component: 'type_dictionary', result: 'applied', rows: 3 },
        {
          component: 'rule_model',
          result: 'failed',
          rows: 0,
          code: 'PACKAGE_COMPONENT_APPLY_FAILED',
          message: '写入失败',
        },
      ],
    })
    expect(detail.id).toBe(7)
    expect(detail.status).toBe('partial')
    expect(detail.components).toEqual([
      { component: 'type_dictionary', result: 'applied', rows: 3, code: '', message: '' },
      {
        component: 'rule_model',
        result: 'failed',
        rows: 0,
        code: 'PACKAGE_COMPONENT_APPLY_FAILED',
        message: '写入失败',
      },
    ])
    expect(summarizeDeploymentDetail({}).components).toEqual([])
  })
})

describe('formatJson', () => {
  it('格式化对象；循环引用降级为字符串', () => {
    expect(formatJson({ ok: true })).toContain('"ok": true')
    const cyclic = {}
    cyclic.self = cyclic
    expect(typeof formatJson(cyclic)).toBe('string')
  })
})
