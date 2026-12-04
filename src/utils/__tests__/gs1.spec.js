import { describe, expect, it } from 'vitest'
import { parseGs1 } from '@/utils/gs1'

const GS = '\x1D'

describe('parseGs1', () => {
  it('括号形式解析 GTIN/批次/效期/数量', () => {
    expect(parseGs1('(01)06901234567892(10)B2026(17)261231(30)10')).toEqual({
      gtin: '06901234567892',
      batch: 'B2026',
      expiry: '261231',
      qty: '10'
    })
  })

  it('原始 FNC1 形式解析', () => {
    const raw = `01${'06901234567892'}${GS}10B2026${GS}17261231${GS}3010`
    expect(parseGs1(raw)).toEqual({
      gtin: '06901234567892',
      batch: 'B2026',
      expiry: '261231',
      qty: '10'
    })
  })

  it('定长 AI 连写（无 FNC1）与变长尾段', () => {
    const raw = `010690123456789217261231${GS}10ABC`
    expect(parseGs1(raw)).toEqual({
      gtin: '06901234567892',
      expiry: '261231',
      batch: 'ABC'
    })
  })

  it('识别 SSCC 与序列号', () => {
    expect(parseGs1('(00)123456789012345678(21)SN001')).toEqual({
      sscc: '123456789012345678',
      serial: 'SN001'
    })
  })

  it('未识别到任一 AI 返回 null', () => {
    expect(parseGs1('ABC123')).toBeNull()
    expect(parseGs1('(99)XYZ')).toBeNull()
    expect(parseGs1('')).toBeNull()
    expect(parseGs1(null)).toBeNull()
    expect(parseGs1(undefined)).toBeNull()
  })

  it('部分识别时保留已解析字段，忽略未知 AI', () => {
    expect(parseGs1('(99)XYZ(10)B1')).toEqual({ batch: 'B1' })
  })

  it('非 GS1 的普通条码原样交由调用方处理', () => {
    expect(parseGs1('LOC-A-01')).toBeNull()
  })
})