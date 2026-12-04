/**
 * MetaForm 控件类型唯一注册表（FE-L0）。
 *
 * 「字段类型 / ui-meta widget → MetaForm 控件 type」的归一化只允许走这里。
 * 此前 metaResourceService.toFormControls、jobParams.schemaToFields 各写一套
 * if 链，新增类型需要多处同步；MetaForm 自身只渲染下列 type：
 *   text | password | number | textarea | select | switch | checkbox | date | value_help
 */

/** 数值类字段别名：统一渲染为 number（格式化由字段类型另行分派）。 */
const NUMBER_WIDGETS = new Set([
  'number',
  'integer',
  'float',
  'decimal',
  'money',
  'amount',
  'qty',
  'quantity',
  'percent',
  'rate',
  'uom',
])

/**
 * 归一化字段类型 → MetaForm 控件 type。
 *
 * 优先级（与 MetaForm 模板的 v-if 顺序一致）：
 *   switch > select(显式/有 options) > textarea > password > number > text
 *
 * @param {string|undefined|null} widget 字段类型或 ui widget
 * @param {{ hasOptions?: boolean }} [options] 是否存在候选项
 * @returns {string} META_FORM_TYPES 之一
 */
export function resolveFormFieldType(widget, { hasOptions = false } = {}) {
  const type = String(widget == null ? '' : widget).toLowerCase()
  if (type === 'switch' || type === 'boolean' || type === 'bool') return 'switch'
  if (type === 'select' || type === 'enum' || hasOptions) return 'select'
  if (type === 'textarea') return 'textarea'
  if (type === 'password' || type === 'secret') return 'password'
  if (NUMBER_WIDGETS.has(type)) return 'number'
  return 'text'
}