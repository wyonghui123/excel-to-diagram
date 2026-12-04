import { afterEach, describe, expect, it } from 'vitest'
import { defaultScanSteps } from '@/adapters/work/defaultScanSteps'
import { rfFlags } from '@/config/rfFlags'

const work = {
  item: { code: 'ITEM900', barcode: '690000000001' },
  from_location: { code: 'LOC7' },
  batch: { batch_no: 'B001' },
  qty_remaining: 3,
  qty_planned: 10
}

const scanTargets = {
  location: { required: true, role: 'from' },
  item: { required: true },
  batch: { required: true },
  serial: { required: true, label: '扫描机身序列号' },
  handling_unit: { required: false }
}

afterEach(() => { rfFlags.serialScanMode = 'per_item' })

describe('defaultScanSteps - 序列号步骤', () => {
  it('物料后追加逐件序列号步骤，件数取剩余量', () => {
    const steps = defaultScanSteps(work, scanTargets)
    expect(steps.map(step => step.key)).toEqual([
      'location_code', 'item_code', 'serial_no', 'batch_no'
    ])
    const serial = steps.find(step => step.key === 'serial_no')
    expect(serial.repeat).toBe(true)
    expect(serial.requiredCount).toBe(3)
    expect(serial.listKey).toBe('serial_no_list')
    expect(serial.title).toBe('扫描机身序列号')
  })

  it('剩余量缺失时回落计划量，至少 1 件', () => {
    const steps = defaultScanSteps(
      { ...work, qty_remaining: null, qty_planned: 5 }, scanTargets
    )
    expect(steps.find(step => step.key === 'serial_no').requiredCount).toBe(5)
    const fallback = defaultScanSteps(
      { ...work, qty_remaining: 0, qty_planned: 0 }, scanTargets
    )
    expect(fallback.find(step => step.key === 'serial_no').requiredCount).toBe(1)
  })

  it('serial.required=false 时不生成步骤', () => {
    const steps = defaultScanSteps(work, {
      ...scanTargets, serial: { required: false }
    })
    expect(steps.some(step => step.key === 'serial_no')).toBe(false)
  })

  it('serialScanMode=none 时不生成步骤', () => {
    rfFlags.serialScanMode = 'none'
    const steps = defaultScanSteps(work, scanTargets)
    expect(steps.some(step => step.key === 'serial_no')).toBe(false)
  })

  it('序列号步骤只要求非空值', () => {
    const serial = defaultScanSteps(work, scanTargets)
      .find(step => step.key === 'serial_no')
    expect(serial.match('  SN-001  ')).toBe(true)
    expect(serial.match('   ')).toBe(false)
  })

  it('无物料时返回空步骤', () => {
    expect(defaultScanSteps({}, scanTargets)).toEqual([])
  })
})