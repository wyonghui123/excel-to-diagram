import { describe, expect, it } from 'vitest'
import { assetScanSteps } from '@/adapters/work/assetScanSteps'

const work = {
  item: { code: 'EQ-D1', barcode: 'AST-0001' },
  from_location: { code: 'LOC7' },
  to_location: { code: 'LOC9' }
}

describe('assetScanSteps - 资产作业扫码步骤', () => {
  it('有目标库位时先扫目标库位，再扫资产标签', () => {
    const steps = assetScanSteps(work, {
      location: { required: true, role: 'to' },
      asset: { required: true }
    })
    expect(steps.map(step => step.key)).toEqual(['location_code', 'asset_code'])
    expect(steps[0].expected).toBe('LOC9')
    expect(steps[0].match(' loc9 ')).toBe(true)
    expect(steps[0].match('LOC7')).toBe(false)
  })

  it('无目标库位时只保留资产标签步骤', () => {
    const steps = assetScanSteps(work, {
      location: { required: false },
      asset: { required: true }
    })
    expect(steps.map(step => step.key)).toEqual(['asset_code'])
  })

  it('资产标签兼容条码与编码', () => {
    const [asset] = assetScanSteps(work, { asset: { required: true } })
    expect(asset.expected).toBe('AST-0001')
    expect(asset.match('ast-0001')).toBe(true)
    expect(asset.match('EQ-D1')).toBe(true)
    expect(asset.match('NOPE')).toBe(false)
  })

  it('无物料时返回空步骤', () => {
    expect(assetScanSteps({}, { asset: { required: true } })).toEqual([])
  })
})