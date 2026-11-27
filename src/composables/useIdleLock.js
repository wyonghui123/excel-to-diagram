/**
 * useIdleLock - 无操作自动锁定（默认 5 分钟）。
 *
 * 锁定后覆盖半透明遮罩并要求「长按/点击解锁」，不清 token、不跳登录：
 * 现场设备共享，目的是防止离手误操作，而不是重新认证。
 */
import { onMounted, onUnmounted, ref } from 'vue'

const ACTIVITY_EVENTS = ['pointerdown', 'keydown', 'touchstart', 'scroll']

/** 计时器：idleMs 内无活动即置 locked。 */
function createIdleTimer(idleMs, enabled, locked) {
  let timer = null
  function clear() {
    if (timer) {
      clearTimeout(timer)
      timer = null
    }
  }
  function schedule() {
    clear()
    if (!enabled.value || locked.value) return
    timer = setTimeout(() => { locked.value = true }, idleMs)
  }
  return { clear, schedule }
}

/** 锁定状态机（与 DOM 生命周期解耦，便于阅读与复用）。 */
function createIdleController(idleMs) {
  const enabled = ref(true)
  const locked = ref(false)
  const timer = createIdleTimer(idleMs, enabled, locked)
  function bump() {
    if (!locked.value) timer.schedule()
  }
  function lock() {
    locked.value = true
    timer.clear()
  }
  function unlock() {
    locked.value = false
    timer.schedule()
  }
  function setEnabled(value) {
    enabled.value = !!value
    if (!enabled.value) {
      timer.clear()
      locked.value = false
      return
    }
    timer.schedule()
  }
  return Object.assign({ locked, enabled, bump, lock, unlock, setEnabled }, timer)
}

function bindActivity(bump) {
  onMounted(() => {
    ACTIVITY_EVENTS.forEach(name => window.addEventListener(name, bump, { passive: true }))
  })
  onUnmounted(() => {
    ACTIVITY_EVENTS.forEach(name => window.removeEventListener(name, bump))
  })
}

export function useIdleLock(options = {}) {
  const idleMs = options.idleMs || 5 * 60 * 1000
  const ctrl = createIdleController(idleMs)
  ctrl.enabled.value = options.enabled !== false
  bindActivity(ctrl.bump)

  onMounted(ctrl.schedule)
  onUnmounted(ctrl.clear)

  return {
    locked: ctrl.locked,
    enabled: ctrl.enabled,
    lock: ctrl.lock,
    unlock: ctrl.unlock,
    setEnabled: ctrl.setEnabled,
    bump: ctrl.bump
  }
}

export default useIdleLock
