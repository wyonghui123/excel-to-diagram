/**
 * 图表能力包 - 纯语法工具入口（无 Vue / 无 DOM 依赖）
 *
 * 供 services / 非 UI 代码消费，避免引用 index.js 时被组件与渲染库拖入。
 * 约束同 index.js：不得 import views / stores / services / router。
 */
export {
  getArrowSyntax,
  sanitizeLabel,
} from '@/platform/diagram/mermaid/syntax/_shared/arrowHelper.js'