import { describe, expect, it } from 'vitest'
import { acceptanceScanSteps } from '@/adapters/work/acceptanceScanSteps'

const work = {
  doc: {
    type: 'equipment_installation',
    id: 8601,
    equipment_no: 'EQ-0007',
    equipment_name: '立体库堆垛机'
  }
}

describe('acceptanceScanSteps - 验收扫码步骤', () => {
  it('scan_targets 要求设备时生成设备步骤', () => {
    const steps = acceptanceScanSteps(work, { equipment: { required: true } })
    expect(steps.map(step => step.key)).toEqual(['equipment_code'])
    expect(steps[0].expected).toBe('EQ-0007')
  })

  it('设备码匹配忽略大小写与空白', () => {
    const [equipment] = acceptanceScanSteps(work, {
      equipment: { required: true }
    })
    expect(equipment.match(' eq-0007 ')).toBe(true)
    expect(equipment.match('EQ-9999')).toBe(false)
  })

  it('scan_targets 未要求设备时返回空步骤', () => {
    expect(acceptanceScanSteps(work, {})).toEqual([])
    expect(acceptanceScanSteps(work, { equipment: { required: false } }))
      .toEqual([])
  })

  it('安装单缺失设备编号时不可匹配', () => {
    const [equipment] = acceptanceScanSteps(
      { doc: { type: 'equipment_installation', id: 1 } },
      { equipment: { required: true } })
    expect(equipment.expected).toBe('—')
    expect(equipment.match('EQ-0007')).toBe(false)
  })
})