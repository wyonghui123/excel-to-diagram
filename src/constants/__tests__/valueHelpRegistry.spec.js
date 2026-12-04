import { describe, it, expect } from 'vitest'
import {
  VALUE_HELP_SELECTOR,
  DEFAULT_VALUE_HELP_SELECTOR,
  isRegisteredValueHelpTarget,
  resolveValueHelpSelector
} from '@/constants/valueHelpRegistry'

describe('valueHelpRegistry - target_bo → selector 唯一注册表', () => {
  it('已登记的 business_object 解析为 bo_dual', () => {
    expect(resolveValueHelpSelector('business_object')).toBe(VALUE_HELP_SELECTOR.BO_DUAL)
  })

  it('未登记的 target_bo 回落默认 selector', () => {
    expect(resolveValueHelpSelector('item')).toBe(DEFAULT_VALUE_HELP_SELECTOR)
    expect(resolveValueHelpSelector('')).toBe(DEFAULT_VALUE_HELP_SELECTOR)
    expect(resolveValueHelpSelector(undefined)).toBe(DEFAULT_VALUE_HELP_SELECTOR)
  })

  it('isRegisteredValueHelpTarget 只认已登记 target_bo', () => {
    expect(isRegisteredValueHelpTarget('business_object')).toBe(true)
    expect(isRegisteredValueHelpTarget('unknown_bo')).toBe(false)
    expect(isRegisteredValueHelpTarget('')).toBe(false)
  })

  it('显式请求特殊 selector 且 target_bo 未登记时开发/测试期报错', () => {
    expect(() => resolveValueHelpSelector('unknown_bo', { requireRegistered: true }))
      .toThrow(/未登记的 target_bo/)
  })

  it('已登记 target_bo 显式请求时不报错', () => {
    expect(resolveValueHelpSelector('business_object', { requireRegistered: true }))
      .toBe(VALUE_HELP_SELECTOR.BO_DUAL)
  })
})