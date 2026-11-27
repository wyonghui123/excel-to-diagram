/**
 * useScanGun - 键盘楔入（Keyboard Wedge）扫码缓冲。
 *
 * 手持扫描枪默认以「字符逐个 keydown + Enter 结尾」注入输入法之外的事件。
 * 判定一次扫码结束的唯一信号是 Enter；字符间间隔超过 maxGapMs 则丢弃旧缓冲，
 * 避免人工慢速键入被误判成一次扫码。
 *
 * 本文件只做纯逻辑（可单测），DOM 绑定交给 ScanInput.vue。
 */

export const DEFAULT_SCAN_OPTIONS = {
  minLength: 3,
  maxGapMs: 120,
  maxLength: 128
}

/**
 * 创建扫码字符串装配器（纯函数式状态机）。
 * @param {{minLength?:number,maxGapMs?:number,maxLength?:number}} [options]
 * @returns {{push:(key:string, now?:number)=>string|null, reset:()=>void,
 *            getBuffer:()=>string, size:()=>number}}
 */
export function createScanAssembler(options = {}) {
  const cfg = { ...DEFAULT_SCAN_OPTIONS, ...options }
  let buffer = ''
  let lastAt = 0

  function reset() {
    buffer = ''
    lastAt = 0
  }

  /**
   * 喂入一个按键。返回完成后的扫码值（Enter 且长度达标），否则 null。
   * @param {string} key event.key
   * @param {number} [now] 注入时间戳（测试用）
   */
  function push(key, now = Date.now()) {
    if (typeof key !== 'string' || key === '') return null
    if (now - lastAt > cfg.maxGapMs) buffer = ''
    lastAt = now
    if (key === 'Enter' || key === '\n') {
      const value = buffer
      buffer = ''
      return value.length >= cfg.minLength ? value : null
    }
    if (key.length === 1) {
      buffer = (buffer + key).slice(-cfg.maxLength)
    }
    return null
  }

  return {
    push,
    reset,
    getBuffer: () => buffer,
    size: () => buffer.length
  }
}

/** 扫码枪控制器：暂停/恢复 + 缓冲长度 + 完成回调（纯逻辑，可单测）。 */
function createGunController(assembler, onScan) {
  const state = { active: true, lastScanAt: 0 }
  const bufferLength = { value: 0 }
  function reset() {
    assembler.reset()
    bufferLength.value = 0
  }
  function pushKey(key) {
    if (!state.active) return null
    const value = assembler.push(key)
    bufferLength.value = assembler.size()
    if (!value) return null
    state.lastScanAt = Date.now()
    if (typeof onScan === 'function') onScan(value)
    return value
  }
  return {
    bufferLength,
    pushKey,
    reset,
    get active() { return state.active },
    get lastScanAt() { return state.lastScanAt },
    pause() { state.active = false; reset() },
    resume() { state.active = true }
  }
}

/**
 * 扫码组合式：纯逻辑 + 暂停/恢复（暂停期间硬件事件不进入缓冲）。
 * @param {{onScan?:(value:string)=>void, enabled?:boolean,
 *          minLength?:number,maxGapMs?:number,maxLength?:number}} [options]
 */
export function useScanGun(options = {}) {
  const { onScan, enabled = true, ...rest } = options
  const gun = createGunController(createScanAssembler(rest), onScan)
  if (!enabled) gun.pause()
  return {
    get active() { return gun.active },
    bufferLength: gun.bufferLength,
    get lastScanAt() { return gun.lastScanAt },
    pushKey: gun.pushKey,
    reset: gun.reset,
    pause: gun.pause,
    resume: gun.resume
  }
}

export default useScanGun
