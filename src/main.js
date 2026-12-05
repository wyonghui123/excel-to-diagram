import { createApp } from 'vue'
import { createPinia } from 'pinia'
import { createPersistedState } from 'pinia-plugin-persistedstate'
import router from './router'
import { setOnUnauthorized } from './utils/api'
import { useAuthStore } from './stores/authStore'
// [P1-A 2026-07-25] 启动时预加载审计日志 action 元数据 (单一事实源: 后端 enum_values)
import { useAuditMetaStore } from './stores/auditMetaStore'
import { objectTypeService } from '@/services/meta/objectTypeService'
import EnumService from '@/services/meta/enumService'
import { registerEnumLoader } from './utils/enumCache'
import { logger } from './utils/logger'

// [FR-004] 移除 Element Plus 全量注册,改用 unplugin-vue-components 按需导入
//   - 旧的 import 'element-plus' + app.use(ElementPlus) 会强制打包全量组件
//   - vite.config.js 已配置 AutoImport + Components + ElementPlusResolver 自动按需
//   - zhCn locale 通过 App.vue 中的 <el-config-provider :locale="zhCn"> 注入
// import ElementPlus from 'element-plus'
// import 'element-plus/theme-chalk/index.css'
// [FR-008] Element Plus locale: 改用 ESM 按需路径 (vs dist/locale 全量)
//   - element-plus/es/locale/lang/zh-cn 只包含中文 locale 数据
//   - element-plus/dist/locale/zh-cn.mjs 包含所有 locale 的聚合导出
//   - ESM 路径让 Vite tree-shake 未使用的 locale
import zhCn from 'element-plus/es/locale/lang/zh-cn'

// [FR-011] 统一样式入口 (合并原 6 个样式文件)
//   顺序敏感: tokens-yonyou → variables → element-variables → yon-ep → meta-table
//             → element-plus-overrides → app style
import './styles/index.scss'

import App from './App.vue'

// [平台化 2026-12-04] 注册枚举加载器：图表能力包（src/platform/diagram）只读
// utils/enumCache，不直接依赖 services 层；此处保证任意路由下枚举可按需加载。
registerEnumLoader((typeId, options) => EnumService.loadOptions(typeId, options))

const app = createApp(App)
const pinia = createPinia()
// [FR-006] Pinia 持久化策略: opt-in 模式
//   - auto: false 全局禁用自动持久化,各 store 需显式声明 persist
//   - 各 store 使用 persist: { pick: [...] } 白名单持久化字段
//   - 避免误持久化: authStore (安全) / notificationStore (瞬态) / diagramConfigStore (大对象)
pinia.use(createPersistedState({
  storage: localStorage,
  key: prefix => 'app-' + prefix,
  auto: false,
}))

app.use(pinia)
app.use(router)

// [DBG 2026-09-04] 浏览器 console 全局黑名单 (logger.js [DEBUG] [httpClient] 应用层高频 dedup
//   在产线刷屏 ~15 条/会话). 仅在产线 (无 ?mode=debug) 时按首参前缀静默, debug 模式透传.
//   与 _dbgLog/_dbgTrace 一致: 产线静默, 排查者调 window.__consoleBuffer.getLogs() 取全量.
//   同时代理 console.debug/info — logger.js 调 console.debug, 单代理 console.log 漏掉.
;(function installConsoleProxy() {
  const isDebug = new URLSearchParams(window.location.search).get('mode') === 'debug'
  // 黑名单: 首参文本前缀命中则 buffer-only (产线); debug 模式透传
  const QUIET_PREFIXES = ['[DEBUG] [httpClient]', '[DEBUG] [Router]']
  const buffer = []
  const MAX = 300
  window.__consoleBuffer = { getLogs: (n = 80) => buffer.slice(-n).reverse() }
  const wrap = (orig) => function(...args) {
    const first = args[0]
    const isQuiet = typeof first === 'string' && QUIET_PREFIXES.some(p => first.startsWith(p))
    if (isDebug || !isQuiet) {
      orig.apply(console, args)
    } else {
      // 静默: 仅入 buffer (供后续排查)
      const text = args.map(a => typeof a === 'string' ? a : (() => { try { return JSON.stringify(a) } catch (e) { return String(a) } })()).join(' ')
      buffer.push({ time: Date.now(), text })
      if (buffer.length > MAX) buffer.splice(0, buffer.length - MAX)
    }
  }
  console.log = wrap(console.log)
  console.debug = wrap(console.debug)
  console.info = wrap(console.info)
})()

// [FR-015] setOnUnauthorized 提前注册 (在任何 HTTP 请求之前)
//   - 旧位置在 L79,太晚: loadFromCookie 等初始化请求可能触发 401 但回调未就绪
setOnUnauthorized(() => {
  if (window.location.pathname !== '/') {
    window.location.href = '/?reason=unauthorized'
  }
})

app.config.errorHandler = (err, instance, info) => {
  const componentName = instance?.$?.type?.__name
    || instance?.$?.type?.name
    || 'unknown'
  const errorPayload = {
    type: 'vue:error',
    message: err?.message || String(err),
    stack: err?.stack?.substring(0, 500) || '',
    component: componentName,
    info: info || '',
    timestamp: Date.now()
  }
  window.__appErrors = window.__appErrors || []
  window.__appErrors.push(errorPayload)
  // [FR-001] 替换 console.error → logger.error
  // logger.error 会在生产环境自动 sendBeacon 上报
  logger.error('[AppError]', componentName, errorPayload.message, err)
}

window.addEventListener('unhandledrejection', (event) => {
  const errorPayload = {
    type: 'vue:unhandledrejection',
    message: event.reason?.message || String(event.reason),
    stack: event.reason?.stack?.substring(0, 500) || '',
    timestamp: Date.now()
  }
  window.__appErrors = window.__appErrors || []
  window.__appErrors.push(errorPayload)
  // [FR-001] 替换 console.error → logger.error
  logger.error('[UnhandledRejection]', errorPayload.message, event.reason)
})

window.__pinia = pinia

// [FR-004] 将 zhCn 暴露给 App.vue (ElConfigProvider 需要 locale prop)
// [FR-015] provide 在 mount 之前 (App.vue inject 才能拿到)
// [BMRD 2026-06-14] E34: 改为响应式, 允许运行时切换 locale
import { useLocale } from '@/composables/useLocale'
const { elementPlusLocale: epLocale } = useLocale()
app.provide('elementPlusLocale', epLocale)

// [FR-015] await session restore before mount
//   - 旧实现未 await,app.mount 时 session 可能未恢复,导致闪现登录页
//   - 使用 .then() 而非 top-level await (构建目标不支持 es2022)
const authStore = useAuthStore()
authStore.loadFromCookie('restore').then(() => {
  app.mount('#app')
  // [P1-A 2026-07-25] 应用启动后异步预加载审计日志 action 元数据
  //   - 不阻塞 mount, 失败静默降级到本地 ACTION_LABELS fallback
  //   - 后续 audit log 页面打开时可直接读 store, 无需等待
  //   - 仅登录后才拉取 (避免未登录用户无意义请求 /audit/meta/actions 401)
  if (authStore.isLoggedIn) {
    const auditMetaStore = useAuditMetaStore()
    auditMetaStore.loadActions().catch(e => {
      logger.warn('[main] auditMetaStore.loadActions failed (will use local fallback):', e)
    })
    // [FIX 2026-10-11] 预加载对象类型中文名 (/meta/objects)
    //   此前 init() 仅在 detail 路由触发 (router.beforeEach isDetailRoute 分支),
    //   列表页抽屉标题 / ValueHelp 弹窗标题因 labels 为空走了英文 fallback
    //   (Item Group详情 / 选择item_group)。不阻塞 mount, 失败静默降级。
    objectTypeService.init().catch(e => {
      logger.warn('[main] objectTypeService.init failed (will fallback to humanized labels):', e)
    })
  }
})
