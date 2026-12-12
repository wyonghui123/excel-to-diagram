/**
 * 自助门户视图描述换算（[HCM P1 T14]）。
 *
 * 列 / 详情分区描述由后端从对象 YAML `ui_view_config` 派生后下发
 * （`list_columns` / `detail_facets` / `*_columns`），前端只做纯展示换算：
 *   - 标签与颜色取自描述里的 `enum_values`（YAML 为唯一真源），前端不维护枚举字典
 *   - 关联列优先取 `display_field`（如 catalog_item_id → catalog_name）
 */
import { resolveEnumTagType } from '@/utils/enumColor'

function normalize(value) {
  return value === null || value === undefined ? '' : String(value).toLowerCase()
}

/** 描述里是否带枚举项（带枚举的列/字段统一渲染为 el-tag） */
export function hasOptions(descriptor) {
  return Array.isArray(descriptor?.enum_values) && descriptor.enum_values.length > 0
}

export function findOption(descriptor, value) {
  if (!hasOptions(descriptor)) return null
  const key = normalize(value)
  return descriptor.enum_values.find((item) => normalize(item?.value) === key) || null
}

/** 单元格取原始值：关联列优先取 display_field，缺失时回落外键值 */
export function cellValue(row, descriptor) {
  if (!row || !descriptor) return undefined
  const display = descriptor.display_field
  if (display && row[display] !== null && row[display] !== undefined && row[display] !== '') {
    return row[display]
  }
  return row[descriptor.field]
}

/** 单元格展示文本（枚举标签由调用方走 enumLabel） */
export function formatCell(row, descriptor) {
  const value = cellValue(row, descriptor)
  if (value === null || value === undefined || value === '') return '-'
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (typeof value === 'object') return JSON.stringify(value)
  const text = String(value)
  if (/^\d{4}-\d{2}-\d{2}T/.test(text)) {
    return text.replace('T', ' ').replace(/\.\d+/, '').slice(0, 19)
  }
  return text
}

export function enumLabel(descriptor, value) {
  return findOption(descriptor, value)?.label || ''
}

export function enumTagType(descriptor, value) {
  return resolveEnumTagType(findOption(descriptor, value)?.color)
}

/** 列宽：YAML 写 'auto' 或缺省时交给 el-table 自适应 */
export function columnWidth(descriptor) {
  const width = parseInt(descriptor?.width, 10)
  return Number.isFinite(width) && width > 0 ? width : undefined
}