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
})
