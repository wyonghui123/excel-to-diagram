/**
 * useRfPreferences - RF 本地作业偏好（熟练度模式 + 反馈通道 + 连续作业）。
 *
 * 存储键：`rf:prefs:{user}`；单一读取函数，声音/震动不各存 key。
 * 默认：guided + 声音开 + 震动开 + 不自动抢下一单；身份缺失时仅本会话内存态。
 */
import { computed, reactive } from 'vue'
import { useAuthStore } from '@/stores/authStore'

const KEY_PREFIX = 'rf:prefs:'
const MODES = ['guided', 'fast']
const DEFAULTS = { mode: 'guided', sound: true, vibrate: true, autoNext: false }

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

function normalize(raw) {
  const source = raw && typeof raw === 'object' ? raw : {}
  return {
    mode: MODES.includes(source.mode) ? source.mode : DEFAULTS.mode,
    sound: typeof source.sound === 'boolean' ? source.sound : DEFAULTS.sound,
    vibrate: typeof source.vibrate === 'boolean' ? source.vibrate : DEFAULTS.vibrate,
    autoNext: typeof source.autoNext === 'boolean' ? source.autoNext : DEFAULTS.autoNext
  }
}

/**
 * @param {{user?:string,storage?:object}} [options] 测试注入用；生产不传。
 */
/* eslint-disable max-lines-per-function -- 偏好的读取/持久化共享同一组闭包，拆分会引入参数透传 */
export function useRfPreferences(options = {}) {
  const storage = resolveStorage(options.storage)
  const user = resolveUser(options)
  const key = user ? `${KEY_PREFIX}${user}` : ''

  function read() {
    if (!key) return { ...DEFAULTS }
    try {
      const raw = storage.getItem(key)
      return raw ? normalize(JSON.parse(raw)) : { ...DEFAULTS }
    } catch {
      return { ...DEFAULTS }
    }
  }

  const state = reactive(read())

  function persist() {
    if (!key) return false
    try {
      storage.setItem(key, JSON.stringify({
        mode: state.mode,
        sound: state.sound,
        vibrate: state.vibrate,
        autoNext: state.autoNext
      }))
      return true
    } catch {
      return false
    }
  }

  const mode = computed(() => state.mode)
  const sound = computed(() => state.sound)
  const vibrate = computed(() => state.vibrate)
  const autoNext = computed(() => state.autoNext)

  function setMode(value) {
    if (!MODES.includes(value)) return false
    state.mode = value
    persist()
    return true
  }

  function setSound(value) {
    state.sound = Boolean(value)
    persist()
    return state.sound
  }

  function setVibrate(value) {
    state.vibrate = Boolean(value)
    persist()
    return state.vibrate
  }

  function setAutoNext(value) {
    state.autoNext = Boolean(value)
    persist()
    return state.autoNext
  }

  return { mode, sound, vibrate, autoNext, setMode, setSound, setVibrate, setAutoNext }
}