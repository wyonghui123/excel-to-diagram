import { describe, expect, it } from 'vitest'
import { serviceScanSteps } from '@/adapters/work/serviceScanSteps'

describe('serviceScanSteps - 服务扫码步骤', () => {
  it('服务作业无扫码校验项，始终返回空步骤', () => {
    expect(serviceScanSteps()).toEqual([])
    expect(serviceScanSteps({}, {})).toEqual([])
    expect(serviceScanSteps(
      { doc: { work_order_no: 'WO-1', operation_name: '维修' } },
      { equipment: { required: true } }
    )).toEqual([])
  })
})