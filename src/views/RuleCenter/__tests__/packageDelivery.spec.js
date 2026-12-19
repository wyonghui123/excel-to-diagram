import { describe, it, expect } from 'vitest'
import {
  formatJson,
  parseComponentKinds,
  parseJsonObject,
  summarizeExportResult,
  summarizePlanResult,
} from '../packageDelivery'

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
      disposition_counts: { insert: 2 },
      config_plan: { preview: { items: [{ entity: 'type_definition' }] } },
      manifest: { internal: true },
    })
    expect(planned.plan_hash).toBe('b'.repeat(64))
    expect(planned.approval_env).toBe('APPROVED_PACKAGE_INSTALL=1')
    expect(planned.disposition_counts).toEqual({ insert: 2 })
    expect(planned.items).toHaveLength(1)
    expect(planned.manifest).toBeUndefined()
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
