/**
 * payload_schema.fields → MetaForm fields 适配器（F13-5a）。
 *
 * 事实来源：后端目录项的 payload_schema（唯一真源，见
 * meta/migrations/v486__hcm_self_service_portal_p1.py 的 PAYLOAD_SCHEMAS）。
 * 本模块只做**纯映射**：不发请求、不读写表单状态、不决定文案；
 * 页面接线（把 RequestCreateView 的分支模板换成 MetaForm）在 F13-5b，需视觉确认。
 *
 * 语义对照（与 RequestCreateView 现有实现逐项对齐）：
 *   type enum / enum_type / ref → select（options 由 resolveOptions 提供）
 *   type date / datetime        → date
 *   type bool                   → switch（缺省 defaultValue=false，对齐 initPayload）
 *   type text                   → textarea
 *   其余（string 等）           → text
 *   required_when {field, eq}   → required_when + visible_when {field, equals}
 *                                  （现状：不满足条件时字段不可见且不必填）
 *   default                     → defaultValue
 *   max_length / pattern        → maxlength / pattern（MetaForm 目前不消费，供 5b 决定）
 *
 * `allow_other` 的「其他」选项由调用方的 resolveOptions 追加（与
 * RequestCreateView.enumOptions 同义），本模块不猜测枚举全量。
 */

const TYPE_TO_CONTROL = {
  enum: 'select',
  enum_type: 'select',
  ref: 'select',
  date: 'date',
  datetime: 'date',
  bool: 'switch',
  text: 'textarea',
  string: 'text'
}

/**
 * 单字段映射。
 *
 * @param {Object} field payload_schema.fields[i]
 * @param {{ options?: Array<{value: *, label: string}> }} [ctx] 该字段的候选项（select 用）
 * @returns {Object} MetaForm field（key/label/type/required/options/defaultValue/visible_when…）
 */
export function payloadFieldToFormField(field, { options } = {}) {
  const source = field || {}
  const control = TYPE_TO_CONTROL[String(source.type || 'string').toLowerCase()] || 'text'
  const result = {
    key: source.key,
    label: source.label,
    type: control
  }

  if (control === 'select') {
    result.options = Array.isArray(options) ? options : []
  }
  if (control === 'switch' && source.default === undefined) {
    // 对齐 initPayload：bool 字段未声明默认值时初始为 false
    result.defaultValue = false
  }
  if (source.default !== undefined) {
    result.defaultValue = source.default
  }
  if (source.required || (source.required_when && source.required_when.field)) {
    // 与 RequestCreateView 原 isFieldRequired 一致：声明了条件必填就先显示 *，
    // 真正的「何时必填」由 required_when 在提交校验时判定
    result.required = true
  }
  if (source.required_when && source.required_when.field) {
    const condition = {
      field: source.required_when.field,
      equals: source.required_when.eq
    }
    result.required_when = { ...condition }
    // 现状：条件不满足时该字段整块隐藏（RequestCreateView.isFieldVisible）
    result.visible_when = { ...condition }
  }
  if (source.max_length) {
    result.maxlength = source.max_length
  }
  if (source.pattern) {
    result.pattern = source.pattern
  }
  return result
}

/**
 * 整表映射。
 *
 * @param {Array<Object>} fields payload_schema.fields
 * @param {{ resolveOptions?: (field: Object) => Array<{value: *, label: string}>|undefined }} [options]
 * @returns {Array<Object>} MetaForm fields（无 key 的脏数据被丢弃，保持入参不变）
 */
export function toMetaFormFields(fields, { resolveOptions } = {}) {
  if (!Array.isArray(fields)) return []
  return fields
    .filter((field) => field && field.key)
    .map((field) => payloadFieldToFormField(field, {
      options: typeof resolveOptions === 'function' ? resolveOptions(field) : undefined
    }))
}
