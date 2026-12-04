/**
 * 枚举缓存共享容器（FE-L0 平台工具）
 *
 * 背景：图表能力包（src/platform/diagram）后续要作为技术平台基础工具，
 * 不能反向依赖 services 层。枚举数据的写入方仍是 enumService，
 * 图表侧只读同一份缓存；按需加载器由应用入口注册。
 *
 * 约定：
 *  - enumService._cache 指向本 Map（写入方）
 *  - 图表 tooltip 只读本 Map（读取方）
 *  - main.js 调 registerEnumLoader 注册加载器，保证任意路由可拉取
 */
export const enumCache = new Map()

let enumLoader = null

/** 注册枚举加载器（由应用入口调用；测试环境可不注册） */
export function registerEnumLoader(loader) {
  enumLoader = typeof loader === 'function' ? loader : null
}

/** 按需加载枚举选项；未注册加载器时返回 null，调用方保持原有兜底逻辑 */
export function loadEnumOptions(typeId, options) {
  if (!enumLoader) return Promise.resolve(null)
  return Promise.resolve(enumLoader(typeId, options))
}