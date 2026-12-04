/**
 * useFieldPolicy.spec.js - 字段策略 Composable 测试
 *
 * [T4 2026-12-04] 只读 / 可见 / 必填的判定权归后端 FieldPolicyEngine。
 * 本测试锁定前端契约：仅消费 field-policies API（read + create 双上下文），
 * 不再根据 metaConfig.semantics / ui.editable 本地推断。
 */

/* eslint-disable max-lines-per-function -- 测试 describe 块按场景分组，可读性 > 单函数行数 */

import { describe, it, expect, vi, beforeEach } from 'vitest'
import { ref, nextTick } from 'vue'

vi.mock('@/utils/httpClient', () => ({ apiV2: { get: vi.fn() } }))

import { apiV2 } from '@/utils/httpClient'
import { useFieldPolicy } from '@/composables/useFieldPolicy'

const READ_POLICIES = {
  name: { editable: true, visible: true, required: true },
  code: { editable: false, visible: true, required: false },
  version_id: { editable: false, visible: true, required: true },
  secret: { editable: true, visible: false, required: false },
  domain_id: {
    editable: true,
    visible: true,
    required: false,
    conditional_required: [{ condition: 'country_id != null' }]
  }
}

const CREATE_POLICIES = {
  ...READ_POLICIES,
  code: { editable: true, visible: true, required: true },
  version_id: { editable: false, visible: true, required: true }
}

function mockPolicies(read = READ_POLICIES, create = CREATE_POLICIES) {
  apiV2.get.mockImplementation(path =>
    Promise.resolve({
      success: true,
      data: path.includes('context=create') ? create : read
    })
  )
}

function createMetaConfig(fields = []) {
  return ref({ fields })
}

describe('useFieldPolicy', () => {
  beforeEach(() => {
    apiV2.get.mockReset()
  })

  describe('isSystemField', () => {
    it('识别系统字段（大小写不敏感、null 安全）', () => {
      const { isSystemField } = useFieldPolicy(createMetaConfig())
      expect(isSystemField('id')).toBe(true)
      expect(isSystemField('Created_At')).toBe(true)
      expect(isSystemField('username')).toBe(false)
      expect(isSystemField(null)).toBe(false)
      expect(isSystemField(undefined)).toBe(false)
    })
  })

  describe('loadFieldPolicies / autoLoad', () => {
    it('read 与 create 分别落到独立缓存', async () => {
      mockPolicies()
      const { loadFieldPolicies, fieldPolicies, createPolicies } = useFieldPolicy(createMetaConfig())

      await loadFieldPolicies('work_order', 'read')
      expect(fieldPolicies.value).toEqual(READ_POLICIES)
      expect(createPolicies.value).toBe(null)

      await loadFieldPolicies('work_order', 'create')
      expect(createPolicies.value).toEqual(CREATE_POLICIES)
    })

    it('autoLoad 同时加载 read 与 create 上下文', async () => {
      mockPolicies()
      const { autoLoad, policiesLoaded, fieldPolicies, createPolicies } = useFieldPolicy(createMetaConfig())

      const ok = await autoLoad('work_order', 'read')

      expect(ok).toBe(true)
      expect(policiesLoaded.value).toBe(true)
      expect(fieldPolicies.value).toEqual(READ_POLICIES)
      expect(createPolicies.value).toEqual(CREATE_POLICIES)
      expect(apiV2.get).toHaveBeenCalledTimes(2)
    })

    it('API 失败时缓存清空且返回 false', async () => {
      apiV2.get.mockResolvedValue({ success: false })
      const { loadFieldPolicies, fieldPolicies, createPolicies } = useFieldPolicy(createMetaConfig())

      const ok = await loadFieldPolicies('work_order', 'read')
      expect(ok).toBe(false)
      expect(fieldPolicies.value).toBe(null)
      expect(createPolicies.value).toBe(null)
    })
  })

  describe('策略映射（仅消费 API）', () => {
    it('未加载时映射为空，不本地推断', () => {
      const metaConfig = createMetaConfig([
        { id: 'name', required: true, ui: { editable: false } },
        { id: 'id' }
      ])
      const { editableMap, visibleMap } = useFieldPolicy(metaConfig)

      expect(editableMap.value).toEqual({})
      expect(visibleMap.value).toEqual({})
    })

    it('editableMap / visibleMap / immutableMap / readonlyAlwaysMap 与 API 一致', async () => {
      mockPolicies()
      const { loadFieldPolicies, editableMap, visibleMap, immutableMap, readonlyAlwaysMap } =
        useFieldPolicy(createMetaConfig())

      await loadFieldPolicies('work_order', 'read')

      expect(editableMap.value).toEqual({
        name: true,
        code: false,
        version_id: false,
        secret: true,
        domain_id: true
      })
      expect(visibleMap.value.code).toBe(true)
      expect(visibleMap.value.secret).toBe(false)
      expect(immutableMap.value.code).toBe(true)
      expect(immutableMap.value.name).toBe(false)
      expect(readonlyAlwaysMap.value.version_id).toBe(true)
      expect(readonlyAlwaysMap.value.code).toBe(true)
    })
  })

  describe('isEditable（后端唯一判定）', () => {
    it('已有行使用 read 上下文策略', async () => {
      mockPolicies()
      const { loadFieldPolicies, isEditable } = useFieldPolicy(createMetaConfig())
      await loadFieldPolicies('work_order', 'read')

      expect(isEditable('name', { id: 1 })).toBe(true)
      expect(isEditable('code', { id: 1 })).toBe(false)
      expect(isEditable('version_id', { id: 1 })).toBe(false)
    })

    it('新增行使用 create 上下文策略（immutable 可录入，readonly_always 仍锁定）', async () => {
      mockPolicies()
      const { autoLoad, isEditable } = useFieldPolicy(createMetaConfig())
      await autoLoad('work_order', 'read')

      expect(isEditable('code', { id: '__new_1' })).toBe(true)
      expect(isEditable('code', { id: '__new_1', _isNew: true })).toBe(true)
      expect(isEditable('version_id', { id: '__new_1' })).toBe(false)
    })

    it('系统字段始终不可编辑', async () => {
      mockPolicies()
      const { autoLoad, isEditable } = useFieldPolicy(createMetaConfig())
      await autoLoad('work_order', 'read')
      expect(isEditable('created_at', { id: 1 })).toBe(false)
      expect(isEditable('created_at', { id: '__new_1' })).toBe(false)
    })

    it('策略未加载时按 mutability 评估，默认放行', () => {
      const { isEditable } = useFieldPolicy(createMetaConfig())
      expect(isEditable('name', { id: 1 }, 'locked')).toBe(false)
      expect(isEditable('name', { id: 1 }, 'fullEditable')).toBe(true)
      expect(isEditable('name', { id: 1 })).toBe(true)
    })
  })

  describe('isVisible / isRequired', () => {
    it('可见性只消费 API（含 ui 隐藏字段）', async () => {
      mockPolicies()
      const { loadFieldPolicies, isVisible } = useFieldPolicy(createMetaConfig())
      await loadFieldPolicies('work_order', 'read')

      expect(isVisible('secret')).toBe(false)
      expect(isVisible('name')).toBe(true)
      expect(isVisible('id')).toBe(false)
      expect(isVisible('unmapped')).toBe(true)
    })

    it('必填只消费 API，未加载时返回 false', async () => {
      const { isRequired } = useFieldPolicy(createMetaConfig([{ id: 'name', required: true }]))
      expect(isRequired('name')).toBe(false)

      mockPolicies()
      const { loadFieldPolicies, isRequired: requiredLoaded } = useFieldPolicy(createMetaConfig())
      await loadFieldPolicies('work_order', 'read')
      expect(requiredLoaded('name')).toBe(true)
      expect(requiredLoaded('code')).toBe(false)
    })

    it('条件必填来自 API conditional_required', async () => {
      mockPolicies()
      const { loadFieldPolicies, isRequiredByRow } = useFieldPolicy(createMetaConfig())
      await loadFieldPolicies('work_order', 'read')
      await nextTick()

      expect(isRequiredByRow('domain_id', { id: 1, country_id: 'CN' })).toBe(true)
      expect(isRequiredByRow('domain_id', { id: 1 })).toBe(false)
    })
  })

  describe('工具函数', () => {
    it('evaluateMutability 三档', () => {
      const { evaluateMutability } = useFieldPolicy(createMetaConfig())
      expect(evaluateMutability('name', {}, 'locked')).toBe(false)
      expect(evaluateMutability('name', {}, 'fullEditable')).toBe(true)
      expect(evaluateMutability('name', {}, 'extensible')).toBe(true)
      expect(evaluateMutability('name', { is_system: true }, 'extensible')).toBe(false)
    })

    it('isNewRowCheck 识别 __new_ 与 _isNew', () => {
      const { isNewRowCheck } = useFieldPolicy(createMetaConfig())
      expect(isNewRowCheck({ id: '__new_1' })).toBe(true)
      expect(isNewRowCheck({ id: 1, _isNew: true })).toBe(true)
      expect(isNewRowCheck({ id: 1 })).toBe(false)
      expect(isNewRowCheck(null)).toBe(false)
    })

    it('getEditableFields / getReadonlyFields / isRowEditable', async () => {
      mockPolicies()
      const { autoLoad, getEditableFields, getReadonlyFields, isRowEditable } =
        useFieldPolicy(createMetaConfig())
      await autoLoad('work_order', 'read')

      expect(getEditableFields(['name', 'code'], { id: 1 })).toEqual(['name'])
      expect(getReadonlyFields(['name', 'code'], { id: 1 })).toEqual(['code'])
      expect(isRowEditable({}, 'locked')).toBe(false)
      expect(isRowEditable({}, 'fullEditable')).toBe(true)
    })

    it('isImmutable 基于 API 与系统字段', async () => {
      mockPolicies()
      const { loadFieldPolicies, isImmutable } = useFieldPolicy(createMetaConfig())
      await loadFieldPolicies('work_order', 'read')
      expect(isImmutable('code')).toBe(true)
      expect(isImmutable('name')).toBe(false)
      expect(isImmutable('id')).toBe(true)
    })
  })
})