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
 * [spec-rule-model §14.1] 字段类型 × 算子能力、symbol / label / 别名
 * 由后端 owner (`rule_predicate`) 生成的 baseline 与 `/rules/operators`
 * 运行期 catalog 驱动；本模块不再手写业务算表白名单。
 */

import {
  GENERATED_OPERATOR_CATALOG,
  type OperatorCatalogItem,
  type OperatorCatalogPayload,
} from './operatorCatalog.generated'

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

/** 规范算子 → UI 符号/标签（运行期由 catalog 重建的视图对象） */
export const OPERATOR_SYMBOLS: Record<string, string> = {}
export const OPERATOR_LABELS: Record<string, string> = {}
/** 符号 / 别名 → 规范名（运行期由 catalog aliases 重建） */
export const OP_ALIASES: Record<string, string> = {}
/** 字段类型 → 规范算子（元数据派生，仅用于 allowed_operators 缺失时兜底） */
const FIELD_TYPE_OPERATORS: Record<string, string[]> = {}

function replaceRecord(target: Record<string, string>, source: Record<string, string>) {
  Object.keys(target).forEach((key) => { delete target[key] })
  Object.assign(target, source)
}

function applyOperatorCatalog(payload: Partial<OperatorCatalogPayload> | null | undefined) {
  const items: OperatorCatalogItem[] = (
    payload && Array.isArray(payload.operators)) ? payload.operators : []
  if (items.length) {
    const symbols: Record<string, string> = {}
    const labels: Record<string, string> = {}
    const aliases: Record<string, string> = {}
    for (const item of items) {
      const code = String(item?.code || '').trim()
      if (!code) continue
      const symbol = String(item?.symbol || code)
      symbols[code] = symbol
      labels[code] = String(item?.label || symbol)
      const allAliases = [code, symbol, ...(Array.isArray(item.aliases) ? item.aliases : [])]
      for (const alias of allAliases) {
        const text = String(alias ?? '').trim()
        if (!text) continue
        aliases[text.toLowerCase()] = code
        aliases[text.replace(/\s+/g, '_').toLowerCase()] = code
      }
    }
    replaceRecord(OPERATOR_SYMBOLS, symbols)
    replaceRecord(OPERATOR_LABELS, labels)
    replaceRecord(OP_ALIASES, aliases)
  }
  const fieldTypes = payload?.field_type_operators
  if (fieldTypes && typeof fieldTypes === 'object') {
    Object.keys(FIELD_TYPE_OPERATORS).forEach((key) => { delete FIELD_TYPE_OPERATORS[key] })
    for (const [key, values] of Object.entries(fieldTypes)) {
      if (Array.isArray(values)) FIELD_TYPE_OPERATORS[String(key).toLowerCase()] = values.map(String)
    }
  }
}

/**
 * 注入后端 `/rules/operators` / fact-catalog 下发的算子元数据。
 * 运行期收到最新 catalog 后原地更新导出对象，所有已引用它的视图自动生效。
 */
export function setOperatorCatalog(
  catalog:
    | Partial<OperatorCatalogPayload>
    | { operator_catalog?: OperatorCatalogItem[]; field_type_operators?: Record<string, string[]> }
    | null
    | undefined,
) {
  if (!catalog) return
  const raw = catalog as Record<string, any>
  const items = Array.isArray(raw.operators)
    ? raw.operators
    : (Array.isArray(raw.operator_catalog) ? raw.operator_catalog : [])
  applyOperatorCatalog({
    operators: items,
    field_type_operators: raw.field_type_operators,
  })
}

applyOperatorCatalog(GENERATED_OPERATOR_CATALOG)

/** 符号 / 别名 → 规范名；无法识别时原样返回 */
export function normalizeOp(op: unknown): string {
  const text = String(op ?? '').trim()
  if (!text) return ''
  return OP_ALIASES[text.toLowerCase()] ?? text
}

/**
 * 字段可用算子：优先使用后端下发的 allowed_operators；
 * 缺失时按同一元数据派生的字段类型矩阵兜底，不再手写算子白名单。
 */
export function getOperatorOptions(
  fieldType?: string | null,
  allowedOperators?: string[] | null,
): OperatorOption[] {
  let source: string[]
  if (Array.isArray(allowedOperators) && allowedOperators.length > 0) {
    source = allowedOperators
  } else {
    const ft = String(fieldType || 'string').trim().toLowerCase()
    source = FIELD_TYPE_OPERATORS[ft]
      || FIELD_TYPE_OPERATORS.string
      || Object.keys(OPERATOR_SYMBOLS)
  }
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