/**
 * resultEntryProviders - 结果录入契约的渲染 / 校验策略注册表。
 *
 * 只按后端下发的 result_entry.kind 选择策略；未知 kind 返回 null（fail-closed），
 * 页面据此不生成结论按钮组，也不走零行提交。
 */
export const RESULT_ENTRY_PROVIDERS = {
  /** 结论型（验收）：结论按钮组 + 备注（部分结论必填备注）。 */
  conclusion: {
    finishText: '请选择验收结论',
    resultOf: ({ form = {} } = {}) => ({
      conclusion: form.conclusion,
      note: String(form.note ?? '').trim()
    }),
    canSubmit: ({ form = {}, entry = null } = {}) => {
      if (!form?.conclusion) return false
      const required = (entry?.note_required_for || []).includes(form.conclusion)
      return !required || !!String(form.note || '').trim()
    }
  },
  /** 完成型（服务）：零行 + 可选备注。 */
  completion: {
    finishText: '填写完成备注（可选）',
    resultOf: ({ form = {} } = {}) => ({ note: String(form.note ?? '').trim() }),
    canSubmit: () => true
  }
}

/** 未知 / 缺失 kind 返回 null，调用方必须显式处理（fail-closed）。 */
export function resolveResultEntry(kind) {
  return (kind && RESULT_ENTRY_PROVIDERS[kind]) || null
}