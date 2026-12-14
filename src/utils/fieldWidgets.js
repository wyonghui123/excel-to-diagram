/**
 * 字段控件映射唯一所在地（FE-L0）。
 *
 * 两层，词汇表不同，**不得合并**：
 *   · 控件层：YAML 字段类型 / 编辑类型 → Element Plus 控件名（el-*），
 *     供 ObjectPageField（详情表单）与 InlineEditCell（行内编辑）使用；
 *   · 语义层：字段类型 / ui widget → MetaForm 控件 type（text/number/...），
 *     供 metaResourceService.toFormControls、jobParams.schemaToFields 使用。
 *
 * 此前 ObjectPageField 与 InlineEditCell 各持一份 ELEMENT_PLUS_WIDGET_MAP 与类型表，
 * 新增类型要多处同步，且 `number` 只在编辑类型侧被映射为 el-input-number
 * （详情侧的 YAML 类型里没有 number，只有 integer/float）。
 * 两张表刻意分开保留该差异，不做「顺手补别名」的合并。
 */

import {
  ElInput,
  ElInputNumber,
  ElSelect,
  ElDatePicker,
  ElSwitch,
  ElRadioGroup,
  ElCheckbox
} from 'element-plus'

/** 控件层：el-* → 组件引用（两份原表的并集；el-radio-group 仅详情表单可达） */
const WIDGET_COMPONENTS = {
  'el-input': ElInput,
  'el-input-number': ElInputNumber,
  'el-select': ElSelect,
  'el-date-picker': ElDatePicker,
  'el-switch': ElSwitch,
  'el-radio-group': ElRadioGroup,
  'el-checkbox': ElCheckbox
}

/** el-* 名称 → 组件；取不到回落到 ElInput（与原两处实现一致） */
export function resolveWidgetComponent(widgetName) {
  return WIDGET_COMPONENTS[widgetName] || ElInput
}

/** 字段类型（YAML type）→ el-*；键集与默认值沿用 ObjectPageField._mapFieldTypeToWidget */
const FIELD_TYPE_WIDGETS = {
  string: 'el-input',
  text: 'el-input',
  integer: 'el-input-number',
  float: 'el-input-number',
  boolean: 'el-switch',
  date: 'el-date-picker',
  datetime: 'el-date-picker',
  json: 'el-input'
}

/** 编辑类型（inferFieldEditConfig.type）→ el-*；键集与默认值沿用 InlineEditCell.typeMap */
const EDIT_TYPE_WIDGETS = {
  text: 'el-input',
  number: 'el-input-number',
  switch: 'el-switch',
  checkbox: 'el-checkbox',
  select: 'el-select',
  date: 'el-date-picker',
  datetime: 'el-date-picker'
}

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
 * YAML 字段类型 → el-* 控件名。
 * @param {string|undefined|null} fieldType YAML `type`（string/integer/float/boolean/date/datetime/json…）
 * @returns {string} el-* 控件名（未知类型回落 el-input）
 */
export function resolveWidgetByFieldType(fieldType) {
  const key = String(fieldType == null ? '' : fieldType).toLowerCase()
  return FIELD_TYPE_WIDGETS[key] || 'el-input'
}

/**
 * 编辑类型 → el-* 控件名。
 * @param {string|undefined|null} editType `inferFieldEditConfig` 产出的 type
 *   （text/number/switch/checkbox/select/date/datetime…）
 * @returns {string} el-* 控件名（未知类型回落 el-input）
 */
export function resolveWidgetByEditType(editType) {
  return EDIT_TYPE_WIDGETS[editType] || 'el-input'
}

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
