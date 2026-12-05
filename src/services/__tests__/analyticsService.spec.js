/**
 * analyticsService 单测：纯函数（层级请求/小计组装/CSV/格式化）+ API 封装路径
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'

vi.mock('@/utils/httpClient', () => ({
  apiV1: { get: vi.fn(), post: vi.fn() },
}))

import { apiV1 } from '@/utils/httpClient'
import {
  buildLevelQueries,
  composeRows,
  dateStamp,
  formatMetric,
  getMembers,
  getModel,
  normalizeOlapResponse,
  queryOlap,
  toCsv,
} from '@/services/integration/analyticsService'

describe('analyticsService', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  describe('buildLevelQueries', () => {
    it('空维度只有合计请求', () => {
      expect(buildLevelQueries([])).toEqual([[]])
    })

    it('维度数 + 1 个请求，最多 3 个维度', () => {
      expect(buildLevelQueries(['a', 'b'])).toEqual([[], ['a'], ['a', 'b']])
      expect(buildLevelQueries(['a', 'b', 'c', 'd'])).toHaveLength(4)
    })
  })

  describe('normalizeOlapResponse', () => {
    it('data 为数组时直接取 rows', () => {
      const out = normalizeOlapResponse({ success: true, data: [{ a: 1 }], meta: { truncated: true } })
      expect(out.ok).toBe(true)
      expect(out.rows).toEqual([{ a: 1 }])
      expect(out.meta.truncated).toBe(true)
    })

    it('data.rows 形式也可解包', () => {
      const out = normalizeOlapResponse({ success: true, data: { rows: [{ a: 2 }] } })
      expect(out.rows).toEqual([{ a: 2 }])
    })

    it('失败响应归一化错误码与 traceId', () => {
      const out = normalizeOlapResponse({
        success: false, code: 'TENANT_UNSAFE', message: '租户不安全', traceId: 't-1',
      })
      expect(out.ok).toBe(false)
      expect(out.error).toEqual({ code: 'TENANT_UNSAFE', message: '租户不安全', traceId: 't-1' })
    })
  })

  describe('composeRows', () => {
    it('小计行插在该组明细之后，总计不进表格', () => {
      const levels = [
        { dimensions: [], rows: [{ open_amount: 60 }] },
        { dimensions: ['basis'], rows: [{ basis: 'X', open_amount: 60 }] },
        {
          dimensions: ['basis', 'bucket'],
          rows: [
            { basis: 'X', bucket: 'b1', open_amount: 40 },
            { basis: 'X', bucket: 'b2', open_amount: 20 },
          ],
        },
      ]
      const out = composeRows(levels, ['basis', 'bucket'])
      expect(out.totals).toEqual({ open_amount: 60 })
      expect(out.rows.map((r) => [r.bucket ?? null, r.__type, r.__level])).toEqual([
        ['b1', 'detail', 2],
        ['b2', 'detail', 2],
        [null, 'subtotal', 1],
      ])
    })

    it('单维度不产生小计行', () => {
      const levels = [
        { dimensions: [], rows: [{ open_amount: 10 }] },
        { dimensions: ['basis'], rows: [{ basis: 'X', open_amount: 10 }] },
      ]
      const out = composeRows(levels, ['basis'])
      expect(out.rows).toHaveLength(1)
      expect(out.rows[0].__type).toBe('detail')
    })
  })

  describe('toCsv', () => {
    const dimensions = [{ id: 'basis', display_name: '口径' }]
    const measures = [{ id: 'open_amount', display_name: '未开票金额' }]

    it('首字节为 BOM，含小计行且不含合计行', () => {
      const csv = toCsv([
        { basis: 'X', open_amount: 40, __type: 'detail' },
        { basis: 'X', open_amount: 40, __type: 'subtotal' },
      ], dimensions, measures)
      expect(csv.charCodeAt(0)).toBe(0xfeff)
      const lines = csv.replace(/^\ufeff/, '').trim().split('\r\n')
      expect(lines).toHaveLength(3) // 表头 + 2 行
      expect(lines[1]).toBe('X,40')
      expect(lines[2]).toContain('小计·X')
      expect(csv).not.toContain('合计')
    })

    it('含逗号/引号时正确转义', () => {
      const csv = toCsv([{ basis: 'X,"Y"', open_amount: 1 }], dimensions, measures)
      expect(csv).toContain('"X,""Y"""')
    })
  })

  describe('formatMetric', () => {
    it('空值输出破折号', () => {
      expect(formatMetric(null)).toBe('—')
      expect(formatMetric('')).toBe('—')
    })

    it('按格式串千分位与小数位展示', () => {
      expect(formatMetric(12345.678, '#,##0.00')).toBe('12,345.68')
      expect(formatMetric(3, '#,##0')).toBe('3')
    })

    it('无格式串时原样输出', () => {
      expect(formatMetric(12.5)).toBe('12.5')
    })
  })

  describe('API 封装', () => {
    it('getModel 走 /stats/model，queryOlap 走 POST /stats/olap', () => {
      getModel('supplier_uninvoiced_line')
      expect(apiV1.get).toHaveBeenCalledWith('/stats/model/supplier_uninvoiced_line')

      queryOlap('supplier_uninvoiced_line', { dimensions: [], measures: ['open_amount'] })
      expect(apiV1.post).toHaveBeenCalledWith(
        '/stats/olap/supplier_uninvoiced_line',
        { dimensions: [], measures: ['open_amount'] }
      )
    })

    it('getMembers 把 filters 转成 filter_ 前缀查询参数', () => {
      getMembers('bo', 'basis', { filters: { basis: 'AP' }, search: 'a', limit: 50 })
      expect(apiV1.get).toHaveBeenCalledWith(
        '/stats/model/bo/dimensions/basis/members',
        { params: { filter_basis: 'AP', search: 'a', limit: 50 } }
      )
    })
  })

  it('dateStamp 输出 YYYYMMDD', () => {
    expect(dateStamp(new Date(2026, 10, 30))).toBe('20261130')
  })
})