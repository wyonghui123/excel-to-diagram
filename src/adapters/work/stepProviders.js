/**
 * 移动端步骤模板注册表（P0-2）。
 *
 * 单一事实：步骤由 `work.execution.mobile_profile` 选择，前端不再维护 kind 白名单。
 * 未知 / 缺失 profile 一律 fail-closed（resolveProvider 返回 null，页面禁用确认）。
 *
 * 新增模板 = 在此注册一个 provider，不改执行页与执行内核。
 */
import { defaultScanSteps } from './defaultScanSteps'
import { assetScanSteps } from './assetScanSteps'
import { countScanSteps } from './countScanSteps'
import { acceptanceScanSteps } from './acceptanceScanSteps'
import { serviceScanSteps } from './serviceScanSteps'

export const STEP_PROVIDERS = {
  wms_default: defaultScanSteps,
  count_default: countScanSteps,
  asset_default: assetScanSteps,
  acceptance_default: acceptanceScanSteps,
  service_default: serviceScanSteps
}

/** @returns {Function|null} 命中返回 provider，未知 profile 返回 null。 */
export function resolveProvider(profile) {
  const fn = STEP_PROVIDERS[profile]
  return typeof fn === 'function' ? fn : null
}

export default { STEP_PROVIDERS, resolveProvider }