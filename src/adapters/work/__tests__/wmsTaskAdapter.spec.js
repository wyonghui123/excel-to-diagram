import { describe, expect, it } from 'vitest'
import { wmsTaskAdapter } from '@/adapters/work/wmsTaskAdapter'

const work = {
  item: { code: 'ITEM-1', barcode: 'BC-1', name: '物料一' },
  from_location: { code: 'LOC-1' },
  to_location: { code: 'LOC-2' },
  batch: { batch_no: 'B-1' },
  handling_unit: { hu_no: 'HU-1' }
}

const scanTargets = {
  location: { required: true, role: 'from' },
  item: { required: true },
  batch: { required: true },
  handling_unit: { required: true }
}

const execution = { mobile_profile: 'wms_default' }

describe('wmsTaskAdapter.buildSteps', () => {
  it('按 scan_targets 生成库位 → 物料 → 批次 → 容器', () => {
    const steps = wmsTaskAdapter.buildSteps({ work, scanTargets, execution })
    expect(steps.map(s => s.key)).toEqual(['location_code', 'item_code', 'batch_no', 'hu_no'])
  })

  it('仅按 required 生成可选步骤', () => {
    const steps = wmsTaskAdapter.buildSteps({
      work,
      scanTargets: { location: { required: true, role: 'from' }, item: { required: true } },
      execution
    })
    expect(steps.map(s => s.key)).toEqual(['location_code', 'item_code'])
  })

  it('无物料时返回空步骤', () => {
    expect(wmsTaskAdapter.buildSteps({ work: {}, scanTargets, execution })).toEqual([])
  })

  it('未知 / 缺失 mobile_profile 时 fail-closed 返回空步骤', () => {
    expect(wmsTaskAdapter.buildSteps({ work, scanTargets, execution: { mobile_profile: 'none' } }))
      .toEqual([])
    expect(wmsTaskAdapter.buildSteps({ work, scanTargets, execution: {} })).toEqual([])
    expect(wmsTaskAdapter.buildSteps({ work, scanTargets })).toEqual([])
  })

  it('本地匹配忽略大小写，且支持物料条码/编码', () => {
    const steps = wmsTaskAdapter.buildSteps({ work, scanTargets, execution })
    const byKey = Object.fromEntries(steps.map(s => [s.key, s]))
    expect(byKey.location_code.match('loc-1')).toBe(true)
    expect(byKey.item_code.match('bc-1')).toBe(true)
    expect(byKey.item_code.match('item-1')).toBe(true)
    expect(byKey.item_code.match('other')).toBe(false)
  })
})

describe('wmsTaskAdapter.buildConfirmPayload', () => {
  it('单行数量 + 扫码证据，过滤空证据', () => {
    const payload = wmsTaskAdapter.buildConfirmPayload({
      evidence: { location_code: 'LOC-1', item_code: '' },
      form: { qty: '3' },
      clientToken: 'token-1'
    })
    expect(payload).toEqual({
      client_token: 'token-1',
      lines: [{ seq: 1, qty: 3 }],
      scan_evidence: { location_code: 'LOC-1' }
    })
  })

  it('短拣异常随确认载荷上报', () => {
    const payload = wmsTaskAdapter.buildConfirmPayload({
      evidence: { location_code: 'LOC-1' },
      form: { qty: '2' },
      clientToken: 'token-1',
      exception: { type: 'short_pick', resolution: 'manual_review' }
    })
    expect(payload.exception).toEqual({ type: 'short_pick', resolution: 'manual_review' })
  })

  it('无异常时不带 exception 字段', () => {
    const payload = wmsTaskAdapter.buildConfirmPayload({ evidence: {}, form: { qty: '1' } })
    expect(payload).not.toHaveProperty('exception')
  })

  it('资产作业可不填数量，qty 固定为 0', () => {
    const payload = wmsTaskAdapter.buildConfirmPayload({
      evidence: { location_code: 'LOC9', asset_code: 'AST-0001' },
      form: { qty: '' },
      clientToken: 'asset-1',
      assetAction: 'move'
    })
    expect(payload.lines).toEqual([{ seq: 1, qty: 0 }])
    expect(payload.scan_evidence).toEqual({
      location_code: 'LOC9', asset_code: 'AST-0001'
    })
  })

  it('结论型结果零行，携带结论与备注', () => {
    const payload = wmsTaskAdapter.buildConfirmPayload({
      evidence: { equipment_code: 'EQ-0007' },
      form: { qty: '' },
      clientToken: 'accept-1',
      resultEntry: { kind: 'conclusion', field: 'conclusion' },
      result: { conclusion: 'CONDITIONAL', note: '需复验' }
    })
    expect(payload).toEqual({
      client_token: 'accept-1',
      lines: [],
      scan_evidence: { equipment_code: 'EQ-0007' },
      conclusion: 'CONDITIONAL',
      note: '需复验'
    })
  })

  it('结论型结果空备注不写入 note', () => {
    const payload = wmsTaskAdapter.buildConfirmPayload({
      evidence: {},
      clientToken: 'accept-2',
      resultEntry: { kind: 'conclusion' },
      result: { conclusion: 'PASS', note: '' }
    })
    expect(payload.lines).toEqual([])
    expect(payload.conclusion).toBe('PASS')
    expect(payload).not.toHaveProperty('note')
  })

  it('完成型结果零行，仅携带可选备注', () => {
    const payload = wmsTaskAdapter.buildConfirmPayload({
      evidence: {},
      clientToken: 'svc-1',
      resultEntry: { kind: 'completion', note_field: 'note' },
      result: { note: '已更换滤芯' }
    })
    expect(payload).toEqual({
      client_token: 'svc-1',
      lines: [],
      scan_evidence: {},
      note: '已更换滤芯'
    })
  })

  it('完成型结果空备注不写入 note', () => {
    const payload = wmsTaskAdapter.buildConfirmPayload({
      evidence: {},
      clientToken: 'svc-2',
      resultEntry: { kind: 'completion' },
      result: { note: '' }
    })
    expect(payload.lines).toEqual([])
    expect(payload).not.toHaveProperty('note')
  })

  it('结果证据随载荷上报，只保留 file / attachment_id 引用', () => {
    const file = { name: 'photo.jpg' }
    const payload = wmsTaskAdapter.buildConfirmPayload({
      evidence: {},
      clientToken: 'svc-3',
      resultEntry: { kind: 'completion' },
      result: { note: '' },
      resultEvidence: [
        { kind: 'signature', file, captured_at: '2026-12-05T10:00:00Z' },
        { kind: 'photo', attachment_id: 9, captured_at: '2026-12-05T10:01:00Z' },
        { kind: 'photo' }
      ]
    })
    expect(payload.evidence).toEqual([
      { kind: 'signature', captured_at: '2026-12-05T10:00:00Z', file },
      { kind: 'photo', captured_at: '2026-12-05T10:01:00Z', attachment_id: 9 }
    ])
  })

  it('无证据时不写入 evidence 字段', () => {
    const payload = wmsTaskAdapter.buildConfirmPayload({
      evidence: {}, clientToken: 'svc-4', resultEvidence: []
    })
    expect(payload).not.toHaveProperty('evidence')
  })
})

describe('wmsTaskAdapter.nextStepHint', () => {
  const steps = [
    { key: 'location_code', title: '扫库位' },
    { key: 'item_code', title: '扫物料' }
  ]

  it('未完成时提示当前步与进度', () => {
    expect(wmsTaskAdapter.nextStepHint({
      currentStep: steps[0], steps, evidence: {}
    })).toBe('下一步：扫库位（0/2）')
  })

  it('部分完成时进度递增', () => {
    expect(wmsTaskAdapter.nextStepHint({
      currentStep: steps[1], steps, evidence: { location_code: 'LOC-1' }
    })).toBe('下一步：扫物料（1/2）')
  })

  it('完成后提示核对数量', () => {
    expect(wmsTaskAdapter.nextStepHint({
      currentStep: null, steps, evidence: { location_code: 'LOC-1', item_code: 'I-1' }
    })).toBe('扫码完成（2/2），核对数量后确认')
  })

  it('无步骤时直接提示核对数量', () => {
    expect(wmsTaskAdapter.nextStepHint({ currentStep: null, steps: [], evidence: {} }))
      .toBe('核对数量后确认')
  })

  it('结论型结果提示选择验收结论', () => {
    const resultEntry = { kind: 'conclusion' }
    expect(wmsTaskAdapter.nextStepHint({
      currentStep: null, steps: [], evidence: {}, resultEntry
    })).toBe('请选择验收结论')
    expect(wmsTaskAdapter.nextStepHint({
      currentStep: null, steps, evidence: { location_code: 'LOC-1' }, resultEntry
    })).toBe('扫码完成（1/2），请选择验收结论')
  })

  it('完成型结果提示填写完成备注', () => {
    const resultEntry = { kind: 'completion' }
    expect(wmsTaskAdapter.nextStepHint({
      currentStep: null, steps: [], evidence: {}, resultEntry
    })).toBe('填写完成备注（可选）')
  })
})

describe('wmsTaskAdapter.cardView', () => {
  it('把 WMS 字段映射为通用卡片视图', () => {
    const view = wmsTaskAdapter.cardView({
      task_id: 'T-1',
      code: 'C-1',
      title: '上架任务',
      priority: 'P0',
      status: 'done',
      item_code: 'ITEM-1',
      item_name: '物料一',
      from_location_code: 'LOC-1',
      to_location_code: 'LOC-2',
      batch_no: 'B-1',
      qty_planned: 5,
      qty_confirmed: 2,
      qty_remaining: 3,
      uom_code: 'EA'
    })
    expect(view.code).toBe('C-1')
    expect(view.priority).toEqual({ text: 'P0', level: 'p0' })
    expect(view.meta[0]).toMatchObject({ left: 'ITEM-1 物料一', right: '已完成', rightClass: 'task-card__status' })
    expect(view.meta[1].left).toBe('LOC-1 → LOC-2')
    expect(view.meta[1].right).toBe('批次 B-1')
    expect(view.qty.parts.map(p => p.value)).toEqual([5, 2, 3])
    expect(view.qty.unit).toBe('EA')
  })
})
