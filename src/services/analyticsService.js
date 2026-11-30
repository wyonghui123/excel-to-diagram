/**
 * 分析看板服务（Analytics Board）
 *
 * 后端（meta/api/stats_api.py，M0 已加固）：
 *   GET  /api/v1/stats/model/<object_type>                              分析模型（维度/度量）
 *   POST /api/v1/stats/olap/<object_type>                               OLAP 聚合
 *   POST /api/v1/stats/olap/<object_type>/drill-down                    下钻
 *   POST /api/v1/stats/olap/<object_type>/roll-up                       上卷
 *   GET  /api/v1/stats/model/<object_type>/dimensions/<dim>/members     维度成员
 *
 * 约定：
 * - 响应信封 { success, data, meta? }，错误为 { success:false, code, message, traceId }
 * - 合计 = 空维度单请求（dimensions: []）；KPI 由合计行派生，不额外请求
 * - 本文件同时提供纯函数（composeRows / toCsv / formatMetric），便于单测
 */
import { apiV1 } from '@/utils/httpClient'

const MAX_DIMENSIONS = 3

function basePath(objectType) {
  return `/stats/olap/${encodeURIComponent(objectType)}`
}

/** 分析模型（维度、度量、层级） */
export function getModel(objectType) {
  return apiV1.get(`/stats/model/${encodeURIComponent(objectType)}`)
}

/** 执行 OLAP 聚合 */
export function queryOlap(objectType, payload = {}) {
  return apiV1.post(basePath(objectType), payload)
}

/** 下钻：current_dimensions + drill_dimension */
export function drillDown(objectType, payload = {}) {
  return apiV1.post(`${basePath(objectType)}/drill-down`, payload)
}

/** 上卷 */
export function rollUp(objectType, payload = {}) {
  return apiV1.post(`${basePath(objectType)}/roll-up`, payload)
}

/** 维度成员（filters 会转成 filter_<dimension_id> 查询参数） */
export function getMembers(objectType, dimensionId, { filters = {}, search = '', limit = 100 } = {}) {
  const params = {}
  Object.entries(filters || {}).forEach(([key, value]) => {
    if (value === '' || value === null || value === undefined) return
    params[`filter_${key}`] = value
  })
  if (search) params.search = search
  if (limit) params.limit = limit
  return apiV1.get(
    `/stats/model/${encodeURIComponent(objectType)}/dimensions/${encodeURIComponent(dimensionId)}/members`,
    { params }
  )
}

/**
 * 归一化 OLAP 响应
 * @returns {{ok:boolean, rows:Array, meta:object, error:null|{code:string,message:string,traceId:string}}}
 */
export function normalizeOlapResponse(res) {
  if (!res || res.success === false) {
    return {
      ok: false,
      rows: [],
      meta: {},
      error: {
        code: res?.code || res?.errorCode || 'QUERY_FAILED',
        message: res?.message || '分析数据加载失败',
        traceId: res?.traceId || res?.requestId || '',
      },
    }
  }
  const data = res.data
  const rows = Array.isArray(data) ? data : (Array.isArray(data?.rows) ? data.rows : [])
  return { ok: true, rows, meta: res.meta || {}, error: null }
}

/**
 * 请求层级：合计（空维度）→ 一级前缀 → … → 全维度
 * 请求数 = 维度数 + 1
 */
export function buildLevelQueries(dimensions = []) {
  const dims = dimensions.slice(0, MAX_DIMENSIONS)
  const levels = [[]]
  for (let i = 1; i <= dims.length; i += 1) levels.push(dims.slice(0, i))
  return levels
}

/** 层级小计查找键（用不可见分隔符，避免值里出现的普通分隔符冲突） */
function prefixKey(values) {
  return values.map((v) => String(v)).join('\u0001')
}

/**
 * 组装「明细 + 层级小计」行
 * @param {Array<{dimensions:string[], rows:Array}>} levels 与 buildLevelQueries 顺序一致
 * @param {string[]} dimensions 全维度 id 顺序
 * @returns {{rows:Array, totals:object|null}}
 */
export function composeRows(levels = [], dimensions = []) {
  const totalsRows = levels[0]?.rows || []
  const totals = totalsRows[0] || null
  const fullRows = levels[levels.length - 1]?.rows || []
  const dims = dimensions.slice(0, MAX_DIMENSIONS)

  // 前缀小计表：level i 的 dimensions 前缀长度 i（i>=1）
  const subtotalMaps = new Map()
  levels.forEach((level, index) => {
    if (index === 0 || index === levels.length - 1) return
    const map = new Map()
    for (const row of level.rows || []) {
      map.set(prefixKey(level.dimensions.map((d) => row[d])), row)
    }
    subtotalMaps.set(index, map)
  })

  const out = []
  function walk(rows, depth) {
    if (depth === dims.length) {
      rows.forEach((row) => out.push({ ...row, __level: depth, __type: 'detail' }))
      return
    }
    const groups = new Map()
    for (const row of rows) {
      const key = String(row[dims[depth]])
      if (!groups.has(key)) groups.set(key, [])
      groups.get(key).push(row)
    }
    for (const group of groups.values()) {
      walk(group, depth + 1)
      // 该组（前缀长度 depth+1）的小计：自身已是最细粒度层时不产生小计
      if (depth + 1 < dims.length && group.length) {
        const key = prefixKey(dims.slice(0, depth + 1).map((d) => group[0][d]))
        const sub = subtotalMaps.get(depth + 1)?.get(key)
        if (sub) out.push({ ...sub, __level: depth + 1, __type: 'subtotal' })
      }
    }
  }
  walk(fullRows, 0)

  return { rows: out, totals }
}

/** 数字格式化（仅展示）：支持 "#,##0.00" 这类格式串 */
export function formatMetric(value, format = '') {
  if (value === null || value === undefined || value === '') return '—'
  const num = Number(value)
  if (Number.isNaN(num)) return String(value)
  if (!format) return String(value)
  const decimals = ((format.split('.')[1] || '').replace(/[^0#]/g, '')).length
  return num.toLocaleString('zh-CN', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
    useGrouping: format.includes(','),
  })
}

function csvCell(value) {
  if (value === null || value === undefined) return ''
  const text = String(value)
  return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text
}

/**
 * 结果集 → CSV（UTF-8 BOM，含小计行、不含合计行）
 * @param {Array} rows 含 __type 标记的行
 * @param {Array<{id:string, display_name?:string}>} dimensions
 * @param {Array<{id:string, display_name?:string}>} measures
 */
export function toCsv(rows = [], dimensions = [], measures = []) {
  const columns = [...dimensions, ...measures]
  const header = columns.map((c) => c.display_name || c.id)
  const lines = [header.map(csvCell).join(',')]
  for (const row of rows) {
    const cells = columns.map((column, index) => {
      const raw = row[column.id]
      // 小计行在首列标注，避免导出后与明细混淆
      if (index === 0 && row.__type === 'subtotal' && raw !== null && raw !== undefined && raw !== '') {
        return csvCell(`小计·${raw}`)
      }
      return csvCell(raw)
    })
    lines.push(cells.join(','))
  }
  return `\ufeff${lines.join('\r\n')}\r\n`
}

/** YYYYMMDD（导出文件名用） */
export function dateStamp(date = new Date()) {
  const pad = (n) => String(n).padStart(2, '0')
  return `${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(date.getDate())}`
}