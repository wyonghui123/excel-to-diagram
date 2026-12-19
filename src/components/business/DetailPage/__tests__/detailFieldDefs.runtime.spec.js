import { describe, it, expect } from 'vitest'
import { buildDetailFieldDefs } from '../detailFieldDefs'

function metaWithParent() {
  return {
    fields: [
      { id: 'name', name: '名称', type: 'text' },
      { id: 'parent_id', name: '上级组织', type: 'integer' },
      { id: 'description', name: '说明', type: 'text' }
    ]
  }
}

describe('detailFieldDefs runtime readonly policy', () => {
  it('未注入运行时策略时保持原行为', () => {
    const defs = buildDetailFieldDefs({
      entityMeta: metaWithParent(), effectiveMode: 'edit', id: 1
    })
    expect(defs.parent_id.readonly).toBe(false)
    expect(defs.parent_id.readonlyHint).toBe('')
  })

  it('绑定开关命中时字段只读并透传提示', () => {
    const defs = buildDetailFieldDefs({
      entityMeta: metaWithParent(),
      effectiveMode: 'edit',
      id: 1,
      runtimeReadonly: { parent_id: '上级变更请通过「发起调整」提交组织调整单' }
    })
    expect(defs.parent_id.readonly).toBe(true)
    expect(defs.parent_id.editable).toBe(false)
    expect(defs.parent_id.readonlyHint).toBe('上级变更请通过「发起调整」提交组织调整单')
    expect(defs.name.readonly).toBe(false)
    expect(defs.description.readonly).toBe(false)
  })

  it('策略为 false 的一侧不生效', () => {
    const defs = buildDetailFieldDefs({
      entityMeta: metaWithParent(),
      effectiveMode: 'edit',
      id: 1,
      runtimeReadonly: { parent_id: false }
    })
    expect(defs.parent_id.readonly).toBe(false)
  })

  it('runtimeHints 提供开关关闭时的兼容提示：可编辑但展示 hint', () => {
    const defs = buildDetailFieldDefs({
      entityMeta: metaWithParent(),
      effectiveMode: 'edit',
      id: 1,
      runtimeHints: { parent_id: '兼容期直接修改上级将记入审计日志' }
    })
    expect(defs.parent_id.readonly).toBe(false)
    expect(defs.parent_id.editable).toBe(true)
    expect(defs.parent_id.readonlyHint).toBe('兼容期直接修改上级将记入审计日志')
    // 已只读字段的 readonlyHint 优先于 runtimeHints
    const defs2 = buildDetailFieldDefs({
      entityMeta: metaWithParent(),
      effectiveMode: 'edit',
      id: 1,
      runtimeReadonly: { parent_id: '开关开启只读提示' },
      runtimeHints: { parent_id: '关闭态提示' }
    })
    expect(defs2.parent_id.readonlyHint).toBe('开关开启只读提示')
  })
})
