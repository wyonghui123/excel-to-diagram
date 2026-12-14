/**
 * cellRenderers.spec.js - 单元格渲染器注册表（N2）
 *
 * 契约：未声明 / 未命中 ⇒ resolve 返回 null（组件走原分支）；
 *       展示辅助只做格式化，不取数。
 */
import { describe, it, expect } from 'vitest'
import {
  badgeType,
  enumLabel,
  formatDateTime,
  formatMoney,
  formatPercent,
  listCellRenderers,
  progressPercent,
  registerCellRenderer,
  resolveCellRenderer,
  resolveCellRendererFor,
} from '@/components/business/MetaListPage/cellRenderers'

describe('cellRenderers 注册表', () => {
  it('内置 5 个渲染器', () => {
    expect(listCellRenderers().sort()).toEqual(
      ['datetime', 'money', 'percent', 'progress', 'status'],
    )
  })

  it('未声明 / 未命中返回 null，命中返回组件', () => {
    expect(resolveCellRenderer('')).toBeNull()
    expect(resolveCellRenderer(undefined)).toBeNull()
    expect(resolveCellRenderer('not_exist')).toBeNull()
    expect(resolveCellRenderer('status')).toBeTruthy()
  })

  it('可注册自定义渲染器，非法入参被拒', () => {
    const custom = { render: () => null }
    expect(registerCellRenderer('custom_x', custom)).toBe(true)
    expect(resolveCellRenderer('custom_x')).toBe(custom)
    expect(registerCellRenderer('', custom)).toBe(false)
    expect(registerCellRenderer('bad', 'string')).toBe(false)
  })

  it('闸门关闭时一律返回 null（复用方零影响）', () => {
    const column = { renderer: 'status' }
    expect(resolveCellRendererFor(column, false)).toBeNull()
    expect(resolveCellRendererFor(column, undefined)).toBeNull()
  })

  it('闸门开启时按列声明解析，未知 id / 非字符串仍返回 null', () => {
    expect(resolveCellRendererFor({ renderer: 'status' }, true)).toBeTruthy()
    expect(resolveCellRendererFor({ renderer: 'not_exist' }, true)).toBeNull()
    expect(resolveCellRendererFor({ renderer: 1 }, true)).toBeNull()
    expect(resolveCellRendererFor(null, true)).toBeNull()
  })
})

describe('展示辅助', () => {
  const column = {
    enum_values: [{ value: 'draft', label: '草稿' }],
    badge_colors: { draft: 'info' },
  }

  it('enumLabel 命中枚举取中文，未命中回退原值', () => {
    expect(enumLabel(column, 'draft')).toBe('草稿')
    expect(enumLabel(column, 'other')).toBe('other')
    expect(enumLabel(column, null)).toBe('-')
  })

  it('badgeType 命中 badge_colors，缺省 primary', () => {
    expect(badgeType(column, 'draft')).toBe('info')
    expect(badgeType(column, 'other')).toBe('primary')
  })

  it('金额 / 百分比 / 进度百分比按选项格式化', () => {
    expect(formatMoney(1234.5)).toBe('1,234.50')
    expect(formatMoney(1234.5, { prefix: '¥', digits: 0 })).toBe('¥1,235')
    expect(formatMoney(null)).toBe('-')
    expect(formatPercent(0.256)).toBe('25.6%')
    expect(formatPercent(25.6, { raw: true })).toBe('25.6%')
    expect(progressPercent(30)).toBe(30)
    expect(progressPercent(150)).toBe(100)
    expect(progressPercent(0.5, { ratio: true })).toBe(50)
  })

  it('日期时间格式化，非法值原样返回', () => {
    expect(formatDateTime('2026-12-14 09:05:00')).toBe('2026-12-14 09:05')
    expect(formatDateTime('not-a-date')).toBe('not-a-date')
    expect(formatDateTime('')).toBe('-')
  })
})
