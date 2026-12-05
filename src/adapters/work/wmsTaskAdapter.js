/**
 * wmsTaskAdapter - WMS 作业域适配器。
 *
 * 只承载 WMS 的字段映射与提交载荷形状；通用层（components/work-exec、
 * composables）不得出现 WMS 字段名。异常类型与 capabilities 一律以服务端为准。
 */
import { resolveProvider } from './stepProviders'
import { resolveResultEntry } from './resultEntryProviders'

export const WMS_STATUS_LABELS = {
  ready: '待处理',
  claimed: '已接单',
  in_progress: '进行中',
  blocked: '异常',
  done: '已完成',
  cancelled: '已取消'
}

function fmt(value) {
  return value === null || value === undefined ? '—' : value
}

export const wmsTaskAdapter = {
  id: 'wms',
  domain: 'wms',
  scopes: [
    { value: 'pool', label: '可抢' },
    { value: 'mine', label: '我的' },
    { value: 'exceptions', label: '待处理' }
  ],
  statusLabels: WMS_STATUS_LABELS,

  taskIdOf: item => item.task_id || item.id,
  statusOf: task => task.status,

  /** 列表卡片视图（键名固定，供 WorkTaskCard 渲染）。 */
  cardView(item) {
    return {
      code: item.code || item.task_id,
      title: item.title,
      priority: { text: item.priority || '—', level: String(item.priority || '').toLowerCase() },
      meta: [
        {
          left: `${item.item_code || '—'} ${item.item_name || ''}`.trim(),
          right: WMS_STATUS_LABELS[item.status] || item.status,
          rightClass: 'task-card__status'
        },
        {
          left: `${item.from_location_code || '—'} → ${item.to_location_code || '—'}`,
          right: item.batch_no ? `批次 ${item.batch_no}` : ''
        }
      ],
      qty: {
        parts: [
          { label: '计划', value: fmt(item.qty_planned) },
          { label: '已确认', value: fmt(item.qty_confirmed) },
          { label: '剩余', value: fmt(item.qty_remaining) }
        ],
        unit: item.uom_code || ''
      }
    }
  },

  /** 步骤由 execution.mobile_profile 选择；未知 profile 返回空列表（fail-closed）。 */
  buildSteps: ({ work, scanTargets, execution } = {}) => {
    const provider = resolveProvider(execution?.mobile_profile)
    return provider ? provider(work, scanTargets) : []
  },

  /** 下一步提示文案：派生自步骤机当前步，不另建步骤顺序。 */
  nextStepHint({ currentStep = null, steps = [], evidence = {}, resultEntry = null } = {}) {
    const finishText = resolveResultEntry(resultEntry?.kind)?.finishText || '核对数量后确认'
    if (!steps.length) return finishText
    const done = steps.filter(step => {
      if (!step.repeat) return !!evidence[step.key]
      const list = evidence[step.listKey || `${step.key}_list`]
      if (Array.isArray(list)) return list.length >= (Number(step.requiredCount) || 1)
      return !!evidence[step.key]
    }).length
    if (!currentStep) return `扫码完成（${done}/${steps.length}），${finishText}`
    if (currentStep.repeat) {
      const list = evidence[currentStep.listKey || `${currentStep.key}_list`]
      const collected = Array.isArray(list) ? list.length : (evidence[currentStep.key] ? 1 : 0)
      return `下一步：${currentStep.title}（已扫 ${collected}/${Number(currentStep.requiredCount) || 1}）`
    }
    return `下一步：${currentStep.title}（${done}/${steps.length}）`
  },

  /**
   * 确认载荷形状：单行数量 + 扫码证据。
   * - 资产作业无数量，行数量传 0。
   * - 结果型（result_entry.kind 为 conclusion / completion）零行，附结果字段。
   */
  buildConfirmPayload({
    evidence = {}, form = {}, clientToken = '', exception = null, assetAction = '',
    resultEntry = null, result = null, resultEvidence = []
  } = {}) {
    const scanEvidence = {}
    Object.entries(evidence).forEach(([k, v]) => { if (v) scanEvidence[k] = v })
    const isResultOnly = !!resolveResultEntry(resultEntry?.kind)
    const payload = {
      client_token: clientToken,
      lines: isResultOnly ? [] : [{ seq: 1, qty: assetAction ? 0 : Number(form.qty) }],
      scan_evidence: scanEvidence
    }
    if (isResultOnly) {
      if (result?.conclusion) payload.conclusion = result.conclusion
      if (result?.note) payload.note = result.note
    }
    const media = (Array.isArray(resultEvidence) ? resultEvidence : [])
      .filter(item => item && (item.file || item.attachment_id))
      .map((item) => {
        const ref = { kind: item.kind, captured_at: item.captured_at }
        if (item.file) ref.file = item.file
        if (item.attachment_id) ref.attachment_id = item.attachment_id
        return ref
      })
    if (media.length) payload.evidence = media
    if (exception && exception.type) payload.exception = exception
    return payload
  }
}

export default wmsTaskAdapter
