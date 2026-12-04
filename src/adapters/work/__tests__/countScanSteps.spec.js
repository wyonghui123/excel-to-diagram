import { describe, expect, it } from 'vitest'
import { countScanSteps } from '@/adapters/work/countScanSteps'

const work = {
  item: { code: 'ITEM900', barcode: '690000000001' },
  from_location: { code: 'LOC7' },
  batch: { batch_no: 'B001' }
}

describe('countScanSteps - 盘点扫码步骤', () => {
  it('按库位 → 物料 → 批次顺序生成步骤', () => {
    const steps = countScanSteps(work, {
      location: { required: true, role: 'from' },
      item: { required: true },
      batch: { required: true }
    })
    expect(steps.map(step => step.key)).toEqual([
      'location_code', 'item_code', 'batch_no'
    ])
  })

  it('库位匹配忽略大小写与空白', () => {
    const [location] = countScanSteps(work, {
      location: { required: true, role: 'from' }
    })
    expect(location.expected).toBe('LOC7')
    expect(location.match(' loc7 ')).toBe(true)
    expect(location.match('LOC9')).toBe(false)
  })

  it('物料兼容条码与编码', () => {
    const [, item] = countScanSteps(work, {
      location: { required: true, role: 'from' },
      item: { required: true }
    })
    expect(item.match('690000000001')).toBe(true)
    expect(item.match('item900')).toBe(true)
    expect(item.match('ITEM901')).toBe(false)
  })

  it('盘点行无批次时不生成批次步骤', () => {
    const steps = countScanSteps(
      { ...work, batch: null },
      { location: { required: true }, item: { required: true },
        batch: { required: false } }
    )
    expect(steps.map(step => step.key)).toEqual(['location_code', 'item_code'])
  })

  it('无物料时返回空步骤', () => {
    expect(countScanSteps({}, { item: { required: true } })).toEqual([])
  })
})