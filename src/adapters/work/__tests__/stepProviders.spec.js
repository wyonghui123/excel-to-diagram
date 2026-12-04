import { describe, expect, it } from 'vitest'
import { resolveProvider, STEP_PROVIDERS } from '@/adapters/work/stepProviders'
import { assetScanSteps } from '@/adapters/work/assetScanSteps'
import { defaultScanSteps } from '@/adapters/work/defaultScanSteps'

describe('stepProviders.resolveProvider', () => {
  it('已注册的 wms_default 返回步骤构建函数', () => {
    expect(resolveProvider('wms_default')).toBe(defaultScanSteps)
    expect(STEP_PROVIDERS.wms_default).toBe(defaultScanSteps)
  })

  it('已注册的 asset_default 返回资产步骤构建函数', () => {
    expect(resolveProvider('asset_default')).toBe(assetScanSteps)
    expect(STEP_PROVIDERS.asset_default).toBe(assetScanSteps)
  })

  it('未知 / 缺失 profile 一律返回 null（fail-closed）', () => {
    expect(resolveProvider('none')).toBeNull()
    expect(resolveProvider('bogus_profile')).toBeNull()
    expect(resolveProvider(undefined)).toBeNull()
    expect(resolveProvider(null)).toBeNull()
    expect(resolveProvider('')).toBeNull()
  })
})