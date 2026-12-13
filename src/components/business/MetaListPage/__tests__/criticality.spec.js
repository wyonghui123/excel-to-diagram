/**
 * [13.10 B2 2026-12-13] 列级条件告警样式（criticality）单测
 *
 * 零回归的核心断言：生产 YAML 无 criticality 声明时，映射为空、类名恒为 ''，
 * 表格 DOM 与接线前完全一致；只有声明且条件命中才产生类名。
 */
import { describe, it, expect } from 'vitest'
import {
  buildCriticalityMap,
  resolveCellClassName
} from '../useMetaListColumns'
import { evalCondition } from '@/utils/conditionDict'
import { evalCondition as legacyEvalCondition } from '@/services/meta/metaResourceService'

const col = (prop, criticality) => ({ prop, criticality })

describe('criticality / buildCriticalityMap', () => {
  it('无声明时返回空 Map（零开销路径）', () => {
    expect(buildCriticalityMap(undefined).size).toBe(0)
    expect(buildCriticalityMap([col('status', null), col('code')]).size).toBe(0)
  })

  it('忽略缺 when / 缺 style 的半截声明', () => {
    const map = buildCriticalityMap([
      col('a', { when: { field: 'a', equals: 1 } }),
      col('b', { style: 'danger' })
    ])
    expect(map.size).toBe(0)
  })

  it('合法声明按 prop 建索引', () => {
    const map = buildCriticalityMap([
      col('qty', { when: { field: 'qty', equals: 0 }, style: 'danger' }),
      col('code', { when: { field: 'code', not_empty: true }, style: 'muted' })
    ])
    expect(map.size).toBe(2)
    expect(map.get('qty').style).toBe('danger')
  })
})

describe('criticality / resolveCellClassName', () => {
  const map = buildCriticalityMap([
    col('qty', { when: { field: 'qty', equals: 0 }, style: 'danger' }),
    col('status', { when: { field: 'status', in: ['failed', 'late'] }, style: 'warning' })
  ])

  it('未声明列 / 非表格列返回空串', () => {
    expect(resolveCellClassName(map, { qty: 0 }, { property: 'name' })).toBe('')
    expect(resolveCellClassName(map, { qty: 0 }, undefined)).toBe('')
  })

  it('条件命中返回对应类名', () => {
    expect(resolveCellClassName(map, { qty: 0 }, { property: 'qty' }))
      .toBe('cell-criticality-danger')
    expect(resolveCellClassName(map, { status: 'late' }, { property: 'status' }))
      .toBe('cell-criticality-warning')
  })

  it('条件未命中不加类名', () => {
    expect(resolveCellClassName(map, { qty: 5 }, { property: 'qty' })).toBe('')
    expect(resolveCellClassName(map, { status: 'done' }, { property: 'status' })).toBe('')
  })

  it('空 Map 下任意入参都返回空串', () => {
    const empty = buildCriticalityMap([])
    expect(resolveCellClassName(empty, { qty: 0 }, { property: 'qty' })).toBe('')
  })
})

describe('conditionDict / evalCondition 与 metaResourceService 再导出等价', () => {
  it('同一函数引用（抽取后既有调用点语义不变）', () => {
    expect(evalCondition).toBe(legacyEvalCondition)
  })

  it('fail-open：非对象 / 无 field / 未知算子均视为成立', () => {
    expect(evalCondition(null, {})).toBe(true)
    expect(evalCondition({ in: ['a'] }, {})).toBe(true)
    expect(evalCondition({ field: 'x', unknown: 1 }, { x: 1 })).toBe(true)
  })
})