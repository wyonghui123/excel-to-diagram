/**
 * RF 能力开关（构建期常量）。
 *
 * 当前不建参数服务：默认全关，灰度前保持常量；
 * 后续下沉控制参数时只改本文件，调用方不感知来源。
 */
export const rfFlags = {
  /** 相机扫码入口；默认关闭。 */
  cameraScanEnabled: false,
  /** 序列号扫码模式：per_item（逐件扫码）| none（不生成步骤）；默认逐件。 */
  serialScanMode: 'per_item'
}

/**
 * 相机扫码是否可用：开关 + 安全上下文 + BarcodeDetector + getUserMedia 全部满足。
 * 任一条件缺失返回 false（入口隐藏，不降级为其它解码库）。
 */
export function isCameraScanAvailable(options = {}) {
  const flag = options.flag === undefined ? rfFlags.cameraScanEnabled : options.flag
  if (!flag) return false
  const win = options.window || (typeof window !== 'undefined' ? window : null)
  if (!win || win.isSecureContext !== true) return false
  if (typeof win.BarcodeDetector !== 'function') return false
  return !!win.navigator?.mediaDevices?.getUserMedia
}