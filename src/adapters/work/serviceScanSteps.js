/**
 * serviceScanSteps - 服务作业扫码步骤。
 *
 * 上门服务没有需要现场核对的编码（工时 / 里程 / 备件由桌面端补录），
 * 显式注册空步骤，避免 resolveProvider 缺省放行。
 */
export function serviceScanSteps() {
  return []
}