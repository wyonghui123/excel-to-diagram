/**
 * useRfTerminalProfile - RF 终端形态（pda / tablet / desktop）。
 *
 * 判定优先级：本地覆盖 `rf:profile:{user}` > `capabilities.ui_profile` > 屏宽。
 * 屏宽阈值：< 600 pda，600–1023 tablet，>= 1024 desktop。
 * 旋转/缩放走 resize + orientationchange，200ms 去抖后重算；只做展示配置，不新增参数服务。
 */
import { computed, isRef, onMounted, onUnmounted, ref } from 'vue'
import { useAuthStore } from '@/stores/authStore'

const KEY_PREFIX = 'rf:profile:'
const DEBOUNCE_MS = 200
const PX_TABLET = 600
const PX_DESKTOP = 1024

export const RF_PROFILES = ['pda', 'tablet', 'desktop']
export const DEFAULT_RF_PROFILE = 'pda'

const memoryStorage = (() => {
  const map = new Map()
  return {
    getItem: key => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => { map.set(key, String(value)) },
    removeItem: (key) => { map.delete(key) }
  }
})()

function resolveStorage(custom) {
  if (custom) return custom
  try {
    const ls = globalThis.localStorage
    const probe = `${KEY_PREFIX}__probe__`
    ls.setItem(probe, '1')
    ls.removeItem(probe)
    return ls
  } catch {
    return memoryStorage
  }
}

function resolveUser(options) {
  if (options.user !== undefined) return options.user ? String(options.user) : ''
  try {
    const authStore = useAuthStore()
    const user = authStore.user?.user_id ?? authStore.user?.id ?? authStore.user?.username
    return user ? String(user) : ''
  } catch {
    return ''
  }
}

/** 屏宽 → Profile；非法宽度回落到默认 pda。 */
export function profileFromWidth(width) {
  const value = Number(width)
  if (!Number.isFinite(value) || value <= 0) return DEFAULT_RF_PROFILE
  if (value < PX_TABLET) return 'pda'
  if (value < PX_DESKTOP) return 'tablet'
  return 'desktop'
}

function asProfile(value) {
  return RF_PROFILES.includes(value) ? value : ''
}

/** capabilities 支持普通对象 / ref / getter，便于异步详情到达后自动重算。 */
function readBackendProfile(source) {
  if (!source) return ''
  let value = source
  if (typeof source === 'function') value = source()
  else if (isRef(source)) value = source.value
  return asProfile(value && value.ui_profile)
}

/**
 * @param {{user?:string, storage?:object, capabilities?:object|Function,
 *          target?:object, width?:Function, delay?:number}} [options]
 *   options 仅用于测试注入；生产不传。
 */
/* eslint-disable max-lines-per-function -- 判定/持久化/监听共享同一组闭包，拆分会引入参数透传 */
export function useRfTerminalProfile(options = {}) {
  const storage = resolveStorage(options.storage)
  const user = resolveUser(options)
  const key = user ? `${KEY_PREFIX}${user}` : ''
  const target = options.target || (typeof window !== 'undefined' ? window : null)
  const delay = Number.isFinite(options.delay) ? options.delay : DEBOUNCE_MS

  function readOverride() {
    if (!key) return ''
    try {
      return asProfile(storage.getItem(key))
    } catch {
      return ''
    }
  }

  function currentWidth() {
    if (typeof options.width === 'function') return options.width()
    return (target && (target.innerWidth || target.clientWidth)) || 0
  }

  const override = ref(readOverride())
  const width = ref(currentWidth())

  const profile = computed(() => asProfile(override.value)
    || readBackendProfile(options.capabilities)
    || profileFromWidth(width.value))

  let timer = null

  function apply() {
    width.value = currentWidth()
  }

  /** resize / 旋转后 200ms 内只算一次，避免拖动窗口时频繁重渲染。 */
  function schedule() {
    if (timer) clearTimeout(timer)
    timer = setTimeout(() => {
      timer = null
      apply()
    }, delay)
  }

  function setProfile(value) {
    const next = asProfile(value)
    if (!next) return false
    override.value = next
    if (key) {
      try { storage.setItem(key, next) } catch { /* 存储不可用保持内存态 */ }
    }
    return true
  }

  function clearOverride() {
    override.value = ''
    if (key) {
      try { storage.removeItem(key) } catch { /* 同上 */ }
    }
  }

  onMounted(() => {
    if (!target || !target.addEventListener) return
    target.addEventListener('resize', schedule)
    target.addEventListener('orientationchange', schedule)
  })

  onUnmounted(() => {
    if (target && target.removeEventListener) {
      target.removeEventListener('resize', schedule)
      target.removeEventListener('orientationchange', schedule)
    }
    if (timer) {
      clearTimeout(timer)
      timer = null
    }
  })

  return {
    profile,
    width,
    override,
    setProfile,
    clearOverride,
    refresh: apply
  }
}