import { describe, expect, it } from 'vitest'
import { resolveProvider, STEP_PROVIDERS } from '@/adapters/work/stepProviders'
import { acceptanceScanSteps } from '@/adapters/work/acceptanceScanSteps'
import { assetScanSteps } from '@/adapters/work/assetScanSteps'
import { countScanSteps } from '@/adapters/work/countScanSteps'
import { defaultScanSteps } from '@/adapters/work/defaultScanSteps'
import { serviceScanSteps } from '@/adapters/work/serviceScanSteps'

describe('stepProviders.resolveProvider', () => {
  it('已注册的 wms_default 返回步骤构建函数', () => {
    expect(resolveProvider('wms_default')).toBe(defaultScanSteps)
    expect(STEP_PROVIDERS.wms_default).toBe(defaultScanSteps)
  })

  it('已注册的 asset_default 返回资产步骤构建函数', () => {
    expect(resolveProvider('asset_default')).toBe(assetScanSteps)
    expect(STEP_PROVIDERS.asset_default).toBe(assetScanSteps)
  })

  it('已注册的 count_default 返回盘点步骤构建函数', () => {
    expect(resolveProvider('count_default')).toBe(countScanSteps)
    expect(STEP_PROVIDERS.count_default).toBe(countScanSteps)
  })

  it('已注册的 acceptance_default 返回验收步骤构建函数', () => {
    expect(resolveProvider('acceptance_default')).toBe(acceptanceScanSteps)
    expect(STEP_PROVIDERS.acceptance_default).toBe(acceptanceScanSteps)
  })

  it('已注册的 service_default 返回空步骤构建函数', () => {
    expect(resolveProvider('service_default')).toBe(serviceScanSteps)
    expect(STEP_PROVIDERS.service_default).toBe(serviceScanSteps)
  })

  it('未知 / 缺失 profile 一律返回 null（fail-closed）', () => {
    expect(resolveProvider('none')).toBeNull()
    expect(resolveProvider('bogus_profile')).toBeNull()
    expect(resolveProvider(undefined)).toBeNull()
    expect(resolveProvider(null)).toBeNull()
    expect(resolveProvider('')).toBeNull()
  })
})