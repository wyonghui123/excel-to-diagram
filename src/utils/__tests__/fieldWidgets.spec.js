import { describe, it, expect } from 'vitest'
import { ElInput, ElInputNumber, ElSelect } from 'element-plus'
import {
  resolveWidgetComponent,
  resolveWidgetByFieldType,
  resolveWidgetByEditType,
  resolveFormFieldType
} from '../fieldWidgets'

describe('fieldWidgets 控件映射唯一入口（F13-2）', () => {
  it('控件表含 7 个 el-* 且未知回落 ElInput', () => {
    expect(resolveWidgetComponent('el-input')).toBe(ElInput)
    expect(resolveWidgetComponent('el-input-number')).toBe(ElInputNumber)
    expect(resolveWidgetComponent('el-select')).toBe(ElSelect)
    expect(resolveWidgetComponent('el-date-picker')).toBeTruthy()
    expect(resolveWidgetComponent('el-switch')).toBeTruthy()
    expect(resolveWidgetComponent('el-radio-group')).toBeTruthy()
    expect(resolveWidgetComponent('el-checkbox')).toBeTruthy()
    expect(resolveWidgetComponent('el-unknown')).toBe(ElInput)
    expect(resolveWidgetComponent(undefined)).toBe(ElInput)
  })

  it('YAML 字段类型映射与 ObjectPageField 原表逐键一致', () => {
    expect(resolveWidgetByFieldType('string')).toBe('el-input')
    expect(resolveWidgetByFieldType('text')).toBe('el-input')
    expect(resolveWidgetByFieldType('integer')).toBe('el-input-number')
    expect(resolveWidgetByFieldType('float')).toBe('el-input-number')
    expect(resolveWidgetByFieldType('boolean')).toBe('el-switch')
    expect(resolveWidgetByFieldType('date')).toBe('el-date-picker')
    expect(resolveWidgetByFieldType('datetime')).toBe('el-date-picker')
    expect(resolveWidgetByFieldType('json')).toBe('el-input')
  })

  it('字段类型大小写不敏感，未知/空值回落 el-input', () => {
    expect(resolveWidgetByFieldType('INTEGER')).toBe('el-input-number')
    expect(resolveWidgetByFieldType('Number')).toBe('el-input')
    expect(resolveWidgetByFieldType('')).toBe('el-input')
    expect(resolveWidgetByFieldType(null)).toBe('el-input')
  })

  it('编辑类型映射与 InlineEditCell 原 typeMap 逐键一致', () => {
    expect(resolveWidgetByEditType('text')).toBe('el-input')
    expect(resolveWidgetByEditType('number')).toBe('el-input-number')
    expect(resolveWidgetByEditType('switch')).toBe('el-switch')
    expect(resolveWidgetByEditType('checkbox')).toBe('el-checkbox')
    expect(resolveWidgetByEditType('select')).toBe('el-select')
    expect(resolveWidgetByEditType('date')).toBe('el-date-picker')
    expect(resolveWidgetByEditType('datetime')).toBe('el-date-picker')
    expect(resolveWidgetByEditType(undefined)).toBe('el-input')
  })

  it('number 在两条链路刻意不同：字段类型不认 number，编辑类型认', () => {
    expect(resolveWidgetByFieldType('number')).toBe('el-input')
    expect(resolveWidgetByEditType('number')).toBe('el-input-number')
  })

  it('MetaForm 语义层未受影响：switch/boolean/bool', () => {
    expect(resolveFormFieldType('switch')).toBe('switch')
    expect(resolveFormFieldType('boolean')).toBe('switch')
    expect(resolveFormFieldType('bool')).toBe('switch')
  })

  it('MetaForm 语义层：枚举/有选项 → select，textarea/password 直通', () => {
    expect(resolveFormFieldType('enum')).toBe('select')
    expect(resolveFormFieldType('select')).toBe('select')
    expect(resolveFormFieldType('anything', { hasOptions: true })).toBe('select')
    expect(resolveFormFieldType('textarea')).toBe('textarea')
    expect(resolveFormFieldType('secret')).toBe('password')
  })

  it('MetaForm 语义层：数值别名归一为 number，未知回落 text', () => {
    expect(resolveFormFieldType('integer')).toBe('number')
    expect(resolveFormFieldType('money')).toBe('number')
    expect(resolveFormFieldType('qty')).toBe('number')
    expect(resolveFormFieldType('percent')).toBe('number')
    expect(resolveFormFieldType('weird_widget')).toBe('text')
    expect(resolveFormFieldType(null)).toBe('text')
  })
})
