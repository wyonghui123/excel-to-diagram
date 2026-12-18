/**
 * ConditionRuleBuilder 操作符 + 字段类型 helpers
 *
 * [v26 2026-08-26] 抽取自 ConditionRuleDialog.vue (v24/v25)
 *
 * 行业对照（v24 深度研究）:
 *   - Salesforce Filter: "Operators are not interchangeable across field types"
 *   - AWS IAM Condition: 严格按 field type 限定
 *   - Tableau Filter: 每种数据类型对应不同 filter card
 *
 * Field × Operator 矩阵:
 *   - integer/float/decimal:  =, ≠, >, <, ≥, ≤, 在列表中, 不在列表中
 *   - datetime/date/timestamp: =, ≠, 晚于, 早于, 不早于, 不晚于  (无 IN — 时间多值无业务语义)
 *   - boolean:                  =, ≠  (Salesforce/Tableau 标准)
 *   - text (长文本):            包含, 不包含  (LIKE / NOT LIKE)
 *   - string (短文本) / enum:   包含, 等于, 不等于, 在列表中, 不在列表中
 */

export interface OperatorOption {
  value: string
  label: string
}

/**
 * 字段元数据 — 与后端 FieldMetadata 字段对齐
 */
export interface FieldMeta {
  db_column?: string
  field_type?: string
  is_business_key?: boolean
  is_enum?: boolean
  enum_values?: string[] | null
  enum_ref?: string | null
  is_foreign_key?: boolean
  relation_object?: string
  /** [B3 2026-11-13] 后端按 field_type 下发的合法算子白名单（有则以它为准） */
  allowed_operators?: string[]
}

/**
 * 规范算子 → UI 符号（前端只保留展示层符号映射，白名单以事实目录 / allowed_operators 为唯一真源）
 *
 * [spec-rule-model M6 2026-12-18] 删除本地「字段类型 × 算子」硬编码矩阵：
 * 下拉选项完全由后端 allowed_operators 驱动；本映射仅用于符号显示与归一。
 */
export const OPERATOR_SYMBOLS: Record<string, string> = {
  eq: '=',
  ne: '!=',
  gt: '>',
  ge: '>=',
  lt: '<',
  le: '<=',
  in: 'IN',
  not_in: 'NOT IN',
  between: 'BETWEEN',
  is_null: 'IS NULL',
  is_not_null: 'IS NOT NULL',
  like: 'LIKE',
  contains: 'CONTAINS',
}

export const OPERATOR_LABELS: Record<string, string> = {
  eq: '等于',
  ne: '不等',
  gt: '大于',
  ge: '大于等于',
  lt: '小于',
  le: '小于等于',
  in: '在列表中',
  not_in: '不在列表中',
  between: '介于',
  is_null: '为空',
  is_not_null: '不为空',
  like: '包含（模糊匹配）',
  contains: '包含',
}

/** 符号 / 别名 → 规范名（由 OPERATOR_SYMBOLS 派生，避免手抄第二份白名单） */
export const OP_ALIASES: Record<string, string> = (() => {
  const map: Record<string, string> = {}
  for (const [code, symbol] of Object.entries(OPERATOR_SYMBOLS)) {
    map[code.toLowerCase()] = code
    map[symbol.toLowerCase()] = code
    map[symbol.replace(/\s+/g, '_').toLowerCase()] = code
  }
  map['=='] = 'eq'
  map['<>'] = 'ne'
  return map
})()

/** 符号 / 别名 → 规范名；无法识别时原样返回 */
export function normalizeOp(op: unknown): string {
  const text = String(op ?? '').trim()
  if (!text) return ''
  return OP_ALIASES[text.toLowerCase()] ?? text
}

/**
 * 字段可用算子：以后端下发的 allowed_operators 为唯一真源
 *
 * [spec-rule-model M6 2026-12-18] 后端 `/rules/fact-catalog` 与字段元数据接口
 * 共用同一算子词表；前端不再复制字段类型矩阵，仅做符号/标签渲染。
 */
export function getOperatorOptions(
  _fieldType,
  allowedOperators?: string[] | null,
): OperatorOption[] {
  const source = Array.isArray(allowedOperators) && allowedOperators.length > 0
    ? allowedOperators
    : Object.keys(OPERATOR_SYMBOLS)
  const seen = new Set<string>()
  const options: OperatorOption[] = []
  for (const raw of source) {
    const canonical = normalizeOp(raw)
    const key = (canonical || String(raw)).toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    const symbol = OPERATOR_SYMBOLS[canonical]
    if (symbol) {
      options.push({ value: symbol, label: OPERATOR_LABELS[canonical] || symbol })
    } else {
      options.push({ value: String(raw), label: String(raw) })
    }
  }
  return options
}

/**
 * 业务主键字段判断（v18）
 *
 * - backend is_business_key=true → 是
 * - FK 字段（is_foreign_key + relation_object）→ 永远不是（v57）
 * - db_column 是 id / code / *_id / *_code → 视为业务主键候选（仅非 FK 兜底）
 */
export function isBusinessKeyField(fieldMeta) {
  if (!fieldMeta) return false
  if (fieldMeta.is_business_key) return true
  // [v57 2026-08-27] FK 字段绝不是业务主键 —— 必须走 relation picker。
  //   此前后缀启发式 (*_id / *_code) 把 service_module_id / version_id 等
  //   外键误判为业务主键，picker 错误回落到资源自身（业务对象树）。
  if (fieldMeta.is_foreign_key && fieldMeta.relation_object) return false
  const col = (fieldMeta.db_column || '').toLowerCase()
  return col === 'id' || col.endsWith('_id') || col.endsWith('_code')
}

/**
 * 字段类型 helper — 与 TableHeaderFilter / ConditionRuleDialog 同步
 */
export function isBooleanFieldType(ft) {
  return ['boolean', 'bool'].includes((ft || '').toLowerCase())
}

export function isDateFieldType(ft) {
  return ['date', 'datetime', 'timestamp'].includes((ft || '').toLowerCase())
}

export function isNumberFieldType(ft) {
  return ['integer', 'int', 'number', 'float', 'decimal'].includes((ft || '').toLowerCase())
}

/**
 * 值输入 placeholder
 *
 * @param operator 操作符（决定 placeholder 文案）
 * @param fieldType 字段类型（boolean 没有「多个值」提示）
 */
export function getRuleValuePlaceholder(rule) {
  const op = typeof rule === 'string' ? rule : rule.operator
  if (['IN', 'NOT IN'].includes(op)) {
    return '多个值用英文逗号分隔，如 1,2,3'
  }
  if (['LIKE', 'NOT LIKE'].includes(op)) {
    return '输入关键词（自动模糊匹配）'
  }
  return '值'
}

/**
 * boolean 字段值的选项（用于 AppSelect）
 *
 * value 用字符串 'true' / 'false'（与 picker/select 体系 string 形式一致）
 * 序列化时直接输出 true / false，不加引号（SQL 原生字面量）
 */
export const BOOLEAN_VALUE_OPTIONS = [
  { value: 'true', label: '是' },
  { value: 'false', label: '否' },
]