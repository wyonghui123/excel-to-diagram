/**
 * resourceStats.spec.js - 资源页指标条声明选择器（N1a）
 *
 * 契约：未声明 metrics / 数据缺失 ⇒ 返回空，调用方回落历史硬编码；
 *       card 按声明顺序、hint 用 " · " 连接且保留 suffix。
 */
import { describe, it, expect } from 'vitest'
import { pickCardMetrics, buildHintText } from '@/utils/resourceStats'

const DATA = { total: 12, retryable: 3, retry_exhausted: 0, avg_latency_ms: 5 }

const METRICS = [
  { key: 'retry_exhausted', label: '重试耗尽', placement: 'card', title: '终态' },
  { key: 'total', label: '共', placement: 'hint', suffix: ' 条' },
  { key: 'retryable', label: '可重试', placement: 'hint', suffix: ' 条' },
  { key: 'avg_latency_ms', label: '平均投递耗时', placement: 'hint', suffix: 'ms' },
]

describe('pickCardMetrics', () => {
  it('未声明或形态非法返回空（触发历史渲染回落）', () => {
    expect(pickCardMetrics(undefined, DATA)).toEqual([])
    expect(pickCardMetrics(null, DATA)).toEqual([])
    expect(pickCardMetrics({}, DATA)).toEqual([])
    expect(pickCardMetrics(METRICS, null)).toEqual([])
  })

  it('只取 card（placement 缺省视为 card）并按声明顺序', () => {
    const metrics = [
      { key: 'total', label: '共' },
      ...METRICS,
    ]
    const cards = pickCardMetrics(metrics, DATA)
    expect(cards.map(m => m.key)).toEqual(['total', 'retry_exhausted'])
  })

  it('数据缺少该键的指标不渲染，0 仍渲染', () => {
    const cards = pickCardMetrics(METRICS, { retry_exhausted: 0 })
    expect(cards.map(m => m.key)).toEqual(['retry_exhausted'])
  })
})

describe('buildHintText', () => {
  it('按声明顺序用 " · " 连接，并带 suffix', () => {
    expect(buildHintText(METRICS, DATA))
      .toBe('共 12 条 · 可重试 3 条 · 平均投递耗时 5ms')
  })

  it('null / undefined 的指标跳过，不产生空段', () => {
    expect(buildHintText(METRICS, { total: 1, retryable: null })).toBe('共 1 条')
  })

  it('未声明或数据缺失返回空串', () => {
    expect(buildHintText(undefined, DATA)).toBe('')
    expect(buildHintText(METRICS, null)).toBe('')
    expect(buildHintText(METRICS, {})).toBe('')
  })
})
