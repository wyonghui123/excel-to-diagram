/**
 * 统一确认弹窗（F15-B1）。
 *
 * 背景：`ElMessageBox.confirm` 在取消时以 reject 结束，导致 20 个文件里
 * 重复出现「try { await confirm } catch { return }」四~五行的样板，且同一页面
 * 内按钮字（取消/返回）容易漂移。
 *
 * 本模块只做一件事：把「取消/关闭」归一为 `false`，把「确认」归一为 `true`。
 * 文案、按钮字、type 一律由调用方传入 —— 本模块不提供默认业务文案，
 * 以免把各页面的既有措辞（如「返回」「确定应用」）收敛掉。
 *
 * 分层：放在 `src/utils/**`（FE-L0），services / composables / views / components
 * 均可 import，不引入任何上层依赖。
 *
 * 用法：
 *   if (!(await confirmAction({ message: '确认删除该行吗？', title: '删除明细' }))) return
 */

import { ElMessageBox } from 'element-plus'

/**
 * 弹出确认框并返回是否确认。
 *
 * @param {Object} options
 * @param {string} options.message 正文（由调用方提供；本模块不做空值兜底，
 *   空文案仍会弹出空正文确认框，与 `ElMessageBox.confirm` 既有行为一致）
 * @param {string} [options.title] 标题，默认「确认操作」
 * @param {string} [options.confirmText] 确认按钮文字，默认「确定」
 * @param {string} [options.cancelText] 取消按钮文字，默认「取消」
 * @param {string} [options.type] 图标类型，默认 'warning'
 * @param {...*} [options.rest] 其余透传给 ElMessageBox 的选项（如 dangerouslyUseHTMLString）
 * @returns {Promise<boolean>} 确认 true；取消/关闭/异常 false
 */
export async function confirmAction({
  message,
  title = '确认操作',
  confirmText = '确定',
  cancelText = '取消',
  type = 'warning',
  ...rest
} = {}) {
  try {
    await ElMessageBox.confirm(message, title, {
      confirmButtonText: confirmText,
      cancelButtonText: cancelText,
      type,
      ...rest
    })
    return true
  } catch (error) {
    return false
  }
}
