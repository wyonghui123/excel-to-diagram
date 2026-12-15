import { describe, it, expect } from 'vitest'
import fs from 'fs'
import path from 'path'
import { resolveEnumTagType } from '../enumColor'

const SRC_ROOT = path.resolve(__dirname, '../..')
const read = (rel) => fs.readFileSync(path.join(SRC_ROOT, rel), 'utf8')

describe('enumColor 唯一映射（T2）', () => {
  it('标准色归一为 el-tag type', () => {
    expect(resolveEnumTagType('success')).toBe('success')
    expect(resolveEnumTagType('warning')).toBe('warning')
    expect(resolveEnumTagType('danger')).toBe('danger')
    expect(resolveEnumTagType('info')).toBe('info')
    expect(resolveEnumTagType('primary')).toBe('primary')
    expect(resolveEnumTagType('default')).toBe('info')
  })

  it('别名与大写输入归一', () => {
    expect(resolveEnumTagType('error')).toBe('danger')
    expect(resolveEnumTagType('red')).toBe('danger')
    expect(resolveEnumTagType('green')).toBe('success')
    expect(resolveEnumTagType('SUCCESS')).toBe('success')
  })

  it('未知色/空值返回空串，由调用方按场景回退', () => {
    expect(resolveEnumTagType('neon')).toBe('')
    expect(resolveEnumTagType('')).toBe('')
    expect(resolveEnumTagType(null)).toBe('')
  })

  it('EnumTag 与 MetaListPage 共用同一映射，不再各自维护 color→type', () => {
    // 列渲染逻辑已从 MetaListPage.vue 拆到 useMetaListColumns.js（列描述符下沉），
    // 断言随之指向真正持有映射的文件，避免守卫脱靶后形同虚设。
    expect(read('components/meta/EnumTag.vue')).toContain('@/utils/enumColor')
    expect(read('components/business/MetaListPage/useMetaListColumns.js')).toContain('@/utils/enumColor')
    expect(read('components/meta/EnumTag.vue')).not.toContain('COLOR_TO_TAG_TYPE')
    expect(read('components/business/MetaListPage/MetaListPage.vue')).not.toContain('TAG_TYPE_MAP')
    expect(read('components/business/MetaListPage/useMetaListColumns.js')).not.toContain('COLOR_TO_TAG_TYPE')
  })
})