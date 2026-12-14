import { describe, it, expect } from 'vitest'
import { payloadFieldToFormField, toMetaFormFields } from '../payloadSchemaFields'

// 与 meta/migrations/v486 的 HR_EMPLOYMENT_CERT 逐项对齐
const CERT_FIELDS = [
  {
    key: 'purpose', label: '用途', type: 'enum',
    required: true, enum_type: 'cert_purpose',
    allow_other: true, other_key: 'purpose_note'
  },
  {
    key: 'purpose_note', label: '用途说明', type: 'string',
    max_length: 64,
    required_when: { field: 'purpose', eq: 'other' }
  },
  { key: 'recipient', label: '接收单位', type: 'string', max_length: 128 },
  { key: 'language', label: '语言', type: 'enum', enum: ['zh', 'en'], default: 'zh' }
]

const PURPOSE_OPTIONS = [
  { value: 'housing_fund', label: '公积金' },
  { value: 'visa', label: '签证' },
  { value: 'other', label: '其他' }
]

describe('payloadSchemaFields（F13-5a 纯映射）', () => {
  it('enum_type → select，options 来自 resolveOptions', () => {
    const [purpose] = toMetaFormFields([CERT_FIELDS[0]], {
      resolveOptions: () => PURPOSE_OPTIONS
    })
    expect(purpose.type).toBe('select')
    expect(purpose.options).toEqual(PURPOSE_OPTIONS)
    expect(purpose.required).toBe(true)
  })

  it('inline enum（language）→ select 且默认值透传', () => {
    const [, , , language] = toMetaFormFields(CERT_FIELDS, {
      resolveOptions: (field) => (field.enum || []).map((v) => ({ value: v, label: v }))
    })
    expect(language.type).toBe('select')
    expect(language.options).toHaveLength(2)
    expect(language.defaultValue).toBe('zh')
  })

  it('required_when {field,eq} → required_when + visible_when {field,equals}', () => {
    const note = payloadFieldToFormField(CERT_FIELDS[1])
    expect(note.required_when).toEqual({ field: 'purpose', equals: 'other' })
    expect(note.visible_when).toEqual({ field: 'purpose', equals: 'other' })
    // 与页面原 isFieldRequired 一致：条件必填也先显示 *
    expect(note.required).toBe(true)
    expect(note.maxlength).toBe(64)
  })

  it('无 required_when 的字符串字段保持常显常可输', () => {
    const recipient = payloadFieldToFormField(CERT_FIELDS[2])
    expect(recipient.visible_when).toBeUndefined()
    expect(recipient.required_when).toBeUndefined()
    expect(recipient.type).toBe('text')
  })

  it('date / bool / ref / text 的类型映射', () => {
    expect(payloadFieldToFormField({ key: 'd', type: 'date' }).type).toBe('date')
    expect(payloadFieldToFormField({ key: 't', type: 'datetime' }).type).toBe('date')
    expect(payloadFieldToFormField({ key: 'b', type: 'bool' }).type).toBe('switch')
    expect(payloadFieldToFormField({ key: 'r', type: 'ref' }).type).toBe('select')
    expect(payloadFieldToFormField({ key: 'x', type: 'text' }).type).toBe('textarea')
    expect(payloadFieldToFormField({ key: 's', type: 'string' }).type).toBe('text')
  })

  it('bool 未声明默认值时初始为 false（对齐 initPayload）', () => {
    const boolField = payloadFieldToFormField({ key: 'agree', type: 'bool' })
    expect(boolField.defaultValue).toBe(false)
    const withDefault = payloadFieldToFormField({ key: 'agree', type: 'bool', default: true })
    expect(withDefault.defaultValue).toBe(true)
  })

  it('未知 type 回落 text；pattern 透传', () => {
    expect(payloadFieldToFormField({ key: 'w', type: 'weird' }).type).toBe('text')
    const evidence = payloadFieldToFormField({
      key: 'evidence_ref', type: 'string', pattern: '^attachments/'
    })
    expect(evidence.pattern).toBe('^attachments/')
  })

  it('select 无 options 时为空数组，allow_other 不自行追加（由 resolveOptions 负责）', () => {
    const purpose = payloadFieldToFormField(CERT_FIELDS[0])
    expect(purpose.options).toEqual([])
    const passed = payloadFieldToFormField(CERT_FIELDS[0], { options: PURPOSE_OPTIONS })
    expect(passed.options).toEqual(PURPOSE_OPTIONS)
  })

  it('丢弃无 key 的脏数据，且不修改入参', () => {
    const fields = [...CERT_FIELDS, { label: '脏数据' }]
    const before = JSON.stringify(fields)
    const result = toMetaFormFields(fields)
    expect(result).toHaveLength(4)
    expect(JSON.stringify(fields)).toBe(before)
  })

  it('非数组输入返回空数组（不抛错）', () => {
    expect(toMetaFormFields(null)).toEqual([])
    expect(toMetaFormFields(undefined)).toEqual([])
    expect(toMetaFormFields({ fields: [] })).toEqual([])
  })
})
