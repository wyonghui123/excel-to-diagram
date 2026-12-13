/**
 * 封闭条件文法求值器（单层 {field, in|equals|not_empty}）。
 *
 * [13.10 B2/B1 2026-12-13] 从 metaResourceService 抽出，供列表单元格样式、
 * 字段级条件（visible/readonly/required）共用；metaResourceService 保留同名
 * 再导出，既有调用点与测试无需改动。
 *
 * 语义（逐字保留原实现）：
 *  - 非对象/缺 field → true（fail-open：不认识的声明一律按"生效"处理）；
 *  - `in` 用字符串比较（0/1 与 true/false 也能对上）；
 *  - `equals` 先严格相等，再字符串相等；当前值 null/undefined 时不等；
 *  - `not_empty` 判 null/undefined/'' 三种空值；
 *  - 无法识别的算子 → true。
 */
export function evalCondition(condition, row) {
  if (!condition || typeof condition !== 'object') return true
  const field = condition.field
  if (!field) return true
  const current = row ? row[field] : undefined
  if (Array.isArray(condition.in)) {
    return condition.in.map((item) => String(item)).includes(String(current))
  }
  if (Object.prototype.hasOwnProperty.call(condition, 'equals')) {
    if (current === condition.equals) return true
    if (current === null || current === undefined) return false
    return String(current) === String(condition.equals)
  }
  if (Object.prototype.hasOwnProperty.call(condition, 'not_empty')) {
    const empty = current === null || current === undefined || current === ''
    return condition.not_empty ? !empty : empty
  }
  return true
}