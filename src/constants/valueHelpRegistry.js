/**
 * 值帮助 selector 唯一注册表（FR-015 / T5）
 *
 * 单一真源：`target_bo → selector`。页面 / 表单不再自行在多个 selector 之间选择，
 * 统一由本表解析；`ValueHelpField` 与 `MetaForm` 只消费解析结果。
 *
 * selector 取值：
 *  - `value_help` 标准值帮助（ValueHelpField；内部按 presentation.result_type 渲染
 *                 dropdown / dialog / inline）
 *  - `bo_dual`    BO 双模式选择器（BoSelectorDualMode；列表 + 编码，支持跨域引用）
 *
 * 未登记的 target_bo 默认走 `value_help`；若字段显式声明了特殊 selector（如
 * `dual_mode: true`）但 target_bo 未登记，开发/测试环境直接报错，避免页面悄悄自选。
 */

export const VALUE_HELP_SELECTOR = Object.freeze({
  VALUE_HELP: 'value_help',
  BO_DUAL: 'bo_dual'
})

/**
 * selector 注册表：仅登记需要非默认 selector 的 target_bo。
 * 新增特殊 selector 时在此登记，不要在页面里判断 target_bo。
 */
const SELECTOR_REGISTRY = Object.freeze({
  // 跨域 BO 引用：列表 + 编码双模式
  business_object: VALUE_HELP_SELECTOR.BO_DUAL
})

/** 默认 selector（未登记 target_bo 的取值） */
export const DEFAULT_VALUE_HELP_SELECTOR = VALUE_HELP_SELECTOR.VALUE_HELP

/**
 * 判断 target_bo 是否已在注册表中登记。
 * @param {string} targetBo
 * @returns {boolean}
 */
export function isRegisteredValueHelpTarget(targetBo) {
  return Boolean(targetBo) && Object.prototype.hasOwnProperty.call(SELECTOR_REGISTRY, targetBo)
}

/**
 * 解析 target_bo 对应的 selector。
 *
 * @param {string} targetBo - 值帮助来源业务对象
 * @param {Object} [options]
 * @param {boolean} [options.requireRegistered=false] - 为 true 时表示字段显式请求了
 *   非默认 selector；若 target_bo 未登记，开发/测试环境抛错，生产环境告警并回落默认。
 * @returns {string} VALUE_HELP_SELECTOR 中的取值
 */
export function resolveValueHelpSelector(targetBo, { requireRegistered = false } = {}) {
  if (isRegisteredValueHelpTarget(targetBo)) {
    return SELECTOR_REGISTRY[targetBo]
  }

  if (requireRegistered && targetBo) {
    const message = `[valueHelpRegistry] 未登记的 target_bo: "${targetBo}"，请在 src/constants/valueHelpRegistry.js 登记 selector`
    if (typeof import.meta !== 'undefined' && (import.meta.env?.DEV || import.meta.env?.MODE === 'test')) {
      throw new Error(message)
    }
    console.warn(message)
  }

  return DEFAULT_VALUE_HELP_SELECTOR
}