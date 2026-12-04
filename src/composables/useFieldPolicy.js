/**
 * useFieldPolicy - 统一字段策略 Hook
 * 
 * 提供字段级别的策略评估能力，与后端 FieldPolicyEngine 规则一致。
 * 
 * 功能：
 * 1. editable 映射 - 返回字段可编辑性
 * 2. visible 映射 - 返回字段可见性
 * 3. 动态策略 - 支持基于 row/action 的条件判断
 */

import { ref, computed } from 'vue'
import { apiV2 } from '@/utils/httpClient'

/* eslint-disable max-lines-per-function -- 组合式函数集中暴露字段策略 API，行数超限为既有结构 */

/**
 * 系统字段集合 - 这些字段始终不可编辑和不可见
 */
const SYSTEM_FIELDS = new Set([
  'id', '_id', 'type', 'tenant_id',
  'created_at', 'updated_at', 'created_by', 'updated_by',
  'created_date', 'updated_date', 'created_user', 'updated_user',
  'is_system', 'system_flag', 'readonly'
])

/**
 * 检查是否是系统字段
 * @param {string} fieldId - 字段标识
 * @returns {boolean}
 */
function isSystemField(fieldId) {
  return SYSTEM_FIELDS.has(fieldId?.toLowerCase())
}

/**
 * useFieldPolicy Hook
 * 
 * @param {Ref} metaConfig - 元数据配置（仅用于 business_key / 条件必填兜底展示）
 * @returns {Object} - 策略工具函数和计算属性
 */
export function useFieldPolicy(metaConfig) {
  /**
   * 后端字段策略 API 返回结果（read / update 上下文）
   * 结构: { field_name: { editable, visible, required, conditional_required }, ... } 或 null
   *
   * [T4 2026-12-04] 只读 / 可见 / 必填的唯一判定源是后端 FieldPolicyEngine。
   * 前端不再本地推断 semantics.readonly_always / ui.editable / required；
   * 未加载时返回保守默认（可见、非必填、按调用方 mutability 判断可编辑）。
   */
  const fieldPolicies = ref(null)

  /**
   * [T4 2026-12-04] create 上下文字段策略。
   * 新增行不能复用 read 上下文（immutable / business_key 在 read 下为只读，
   * 但新建时应可录入），因此单独加载 create 策略。
   */
  const createPolicies = ref(null)

  /**
   * [DECORATIVE] [NEW] v1.2 / FR-4.5: 条件必填映射表
   * 结构: { field_id: [{condition, message, severity}, ...] }
   * 来源: fieldPolicies API 响应中的 conditional_required 数组
   */
  const requiredMap = ref({})

  function _extractConditionalRequired(data) {
    const map = {}
    for (const [fieldId, policy] of Object.entries(data)) {
      if (policy.conditional_required?.length) {
        map[fieldId] = policy.conditional_required
      }
    }
    return map
  }

  /**
   * 从后端字段策略 API 加载策略评估结果
   * @param {string} objectType - 对象类型
   * @param {string} context - 上下文 (read|create|update)
   * @param {string} mutability - 可变性 (locked|extensible|fullEditable)
   * @returns {Promise<boolean>} 是否加载成功
   */
  async function loadFieldPolicies(objectType, context, mutability) {
    const isCreate = context === 'create'
    const query = [
      context ? `context=${context}` : '',
      mutability ? `mutability=${mutability}` : ''
    ].filter(Boolean).join('&')
    const path = `/meta/${objectType}/field-policies${query ? '?' + query : ''}`
    try {
      const result = await apiV2.get(path)
      if (result.success && result.data) {
        if (isCreate) {
          createPolicies.value = result.data
        } else {
          fieldPolicies.value = result.data
          // [DECORATIVE] [NEW] v1.2 / FR-4.5: 提取 conditional_required 到 requiredMap
          requiredMap.value = _extractConditionalRequired(result.data)
        }
        return true
      }
      if (isCreate) createPolicies.value = null
      else fieldPolicies.value = null
      return false
    } catch {
      if (isCreate) createPolicies.value = null
      else fieldPolicies.value = null
      return false
    }
  }

  /**
   * editableMap - 字段可编辑性映射（read / update 上下文）
   * [T4 2026-12-04] 仅消费后端 API 结果，不再本地推断。
   */
  const editableMap = computed(() => {
    const map = {}
    for (const [fieldId, policy] of Object.entries(fieldPolicies.value || {})) {
      map[fieldId] = policy.editable === true
    }
    return map
  })
  
  /**
   * visibleMap - 字段可见性映射
   * [T4 2026-12-04] 仅消费后端 API 结果，不再本地推断。
   */
  const visibleMap = computed(() => {
    const map = {}
    for (const [fieldId, policy] of Object.entries(fieldPolicies.value || {})) {
      map[fieldId] = policy.visible === true
    }
    return map
  })
  
  /**
   * immutableMap - 不可变字段映射
   * [T4 2026-12-04] 仅消费后端 API 结果（read 上下文 editable=false）。
   */
  const immutableMap = computed(() => {
    const map = {}
    for (const [fieldId, policy] of Object.entries(fieldPolicies.value || {})) {
      map[fieldId] = policy.editable === false
    }
    return map
  })
  
  /**
   * readonlyAlwaysMap - 始终只读字段映射
   * [T4 2026-12-04] 仅消费后端 API 结果（read 上下文 editable=false 且 visible=true）。
   */
  const readonlyAlwaysMap = computed(() => {
    const map = {}
    for (const [fieldId, policy] of Object.entries(fieldPolicies.value || {})) {
      map[fieldId] = policy.editable === false && policy.visible === true
    }
    return map
  })
  
  /**
   * businessKeyMap - 业务主键字段映射
   * 业务主键在创建时可编辑，创建后只读（与 immutable 行为一致）
   */
  const businessKeyMap = computed(() => {
    const map = {}
    
    if (!metaConfig.value?.fields) {
      return map
    }
    
    for (const field of metaConfig.value.fields) {
      const fieldId = field.id || field.key
      const semantics = field.semantics || {}
      map[fieldId] = semantics.business_key === true
    }
    
    return map
  })
  
  /**
   * 判断单个字段是否可编辑
   *
   * [T4 2026-12-04] 判定权归后端 FieldPolicyEngine：
   * - 新增行使用 create 上下文策略，已有行使用 read / update 上下文策略；
   * - 前端不再本地推断 readonly_always / immutable / business_key / ui.editable。
   * - 策略未加载时：系统字段不可编辑，其余按调用方 mutability 评估（默认可编辑）。
   *
   * @param {string} fieldId - 字段标识
   * @param {Object} row - 行数据（用于判断是否新行）
   * @param {string} mutability - 对象 mutability (locked/fullEditable/extensible)
   * @returns {boolean}
   */
  function isEditable(fieldId, row = null, mutability = null) {
    if (isSystemField(fieldId)) {
      return false
    }

    const source = isNewRowCheck(row) ? createPolicies.value : fieldPolicies.value
    const policy = source?.[fieldId]
    if (policy !== undefined) {
      return policy.editable === true
    }

    if (mutability) {
      return evaluateMutability(fieldId, row, mutability)
    }

    return true
  }
  
  /**
   * 判断字段是否可见
   * [T4 2026-12-04] 仅消费后端 API 结果。
   * @param {string} fieldId - 字段标识
   * @returns {boolean}
   */
  function isVisible(fieldId) {
    if (isSystemField(fieldId)) {
      return false
    }
    const policy = fieldPolicies.value?.[fieldId]
    if (policy !== undefined) {
      return policy.visible === true
    }
    return true
  }
  
  /**
   * 判断字段是否必填
   * [T4 2026-12-04] 仅消费后端 API 结果，删除本地 metaConfig 推断。
   * @param {string} fieldId - 字段标识
   * @returns {boolean}
   */
  function isRequired(fieldId) {
    const policy = fieldPolicies.value?.[fieldId]
    return policy !== undefined ? policy.required === true : false
  }

  /**
   * [DECORATIVE] [NEW] v1.3 / FR-6.3: 条件必填评估器
   * 用 new Function + with(row) 沙箱评估条件表达式
   * @param {string} condition - 条件表达式 (如 "domain_id is not None")
   * @param {Object} row - 行数据
   * @returns {boolean}
   */
  function evaluateCondition(condition, row) {
    if (!condition || !row) return false
    try {
      const fn = new Function('row', `with(row) { return !!((${condition}) || false); }`)
      return Boolean(fn({ ...row }))
    } catch {
      return false
    }
  }

  /**
   * [DECORATIVE] [NEW] v1.3 / FR-6.3: 基于 row 上下文的重载 isRequired
   * 先调基础 isRequired(fieldId)，再检查 conditional_required 条件是否满足。
   * @param {string} fieldId - 字段标识
   * @param {Object} row - 行数据（用于条件评估）
   * @returns {boolean}
   */
  function isRequiredByRow(fieldId, row = null) {
    if (isRequired(fieldId)) return true

    if (requiredMap.value && row) {
      const rules = requiredMap.value[fieldId]
      if (rules && Array.isArray(rules) && rules.length > 0) {
        for (const rule of rules) {
          if (rule.condition && evaluateCondition(rule.condition, row)) {
            return true
          }
        }
      }
    }

    if (metaConfig.value?.fields && row) {
      const field = metaConfig.value.fields.find(f => (f.id || f.key) === fieldId)
      if (field?.conditional_required) {
        // [T4 2026-12-04] 条件必填规则以 API 下发的 conditional_required 为准；
        // 本地声明仅在 API 未提供该字段时兜底（API 已加载则不读本地）。
        if (!fieldPolicies.value?.[fieldId]) {
          const rules = Array.isArray(field.conditional_required)
            ? field.conditional_required
            : [field.conditional_required]
          for (const rule of rules) {
            if (rule.condition && evaluateCondition(rule.condition, row)) {
              return true
            }
          }
        }
      }
    }

    return false
  }
  
  /**
   * 判断字段是否不可变
   * @param {string} fieldId - 字段标识
   * @returns {boolean}
   */
  function isImmutable(fieldId) {
    return immutableMap.value[fieldId] === true || isSystemField(fieldId)
  }
  
  /**
   * 评估 mutability 逻辑
   * 
   * @param {string} fieldId - 字段标识
   * @param {Object} row - 行数据
   * @param {string} mutability - mutability 值 (locked/fullEditable/extensible)
   * @returns {boolean}
   */
  function evaluateMutability(fieldId, row, mutability) {
    if (mutability === 'locked') {
      return false
    }
    
    if (mutability === 'fullEditable') {
      return true
    }
    
    if (mutability === 'extensible') {
      // extensible: 非系统字段可编辑
      if (isSystemField(fieldId)) {
        return false
      }
      
      // 检查 is_system 字段
      const isSystem = row?.is_system === true
      return !isSystem
    }
    
    return true
  }
  
  /**
   * 检查是否是新增行
   * @param {Object} row - 行数据
   * @returns {boolean}
   */
  function isNewRowCheck(row) {
    if (!row) return false
    const id = row.id
    return String(id).startsWith('__new_') || row._isNew === true
  }
  
  /**
   * 获取不可编辑字段列表
   * @param {string[]} fieldIds - 字段标识列表
   * @param {Object} row - 行数据
   * @param {string} mutability - mutability 值
   * @returns {string[]}
   */
  function getReadonlyFields(fieldIds, row = null, mutability = null) {
    return fieldIds.filter(id => !isEditable(id, row, mutability))
  }
  
  /**
   * 获取可编辑字段列表
   * @param {string[]} fieldIds - 字段标识列表
   * @param {Object} row - 行数据
   * @param {string} mutability - mutability 值
   * @returns {string[]}
   */
  function getEditableFields(fieldIds, row = null, mutability = null) {
    return fieldIds.filter(id => isEditable(id, row, mutability))
  }
  
  /**
   * 判断行是否可编辑
   * @param {Object} row - 行数据
   * @param {string} mutability - mutability 值
   * @param {string} action - 操作类型 (create/update/read)
   * @returns {boolean}
   */
  function isRowEditable(row, mutability = null, action = 'read') {
    if (!mutability) {
      return true
    }
    
    if (mutability === 'locked') {
      return false
    }
    
    if (mutability === 'fullEditable') {
      return true
    }
    
    if (mutability === 'extensible') {
      if (action === 'create') {
        return true
      }
      return !row?.is_system
    }
    
    return true
  }
  
  /**
   * [DECORATIVE] [NEW] v1.3 / FR-6.1: 字段策略是否已加载
   */
  const policiesLoaded = ref(false)

  /**
   * [DECORATIVE] [NEW] v1.3 / FR-6.1: 自动加载入口
   * 列表页 / 详情页 mount 时调用，激活后端 field-policies API
   * @param {string} objectType - 对象类型 (如 'user', 'role')
   * @param {string} context - 上下文 (read|create|update)
   * @param {string} mutability - 可变性 (locked|extensible|fullEditable)
   * @returns {Promise<boolean>}
   */
  async function autoLoad(objectType, context = 'read', mutability = null) {
    if (!objectType) return false
    policiesLoaded.value = false
    // [T4 2026-12-04] 同时加载 create 上下文策略，供新增行复用；避免 read 上下文锁死可录入字段。
    const loads = [loadFieldPolicies(objectType, context, mutability)]
    if (context !== 'create') {
      loads.push(loadFieldPolicies(objectType, 'create', mutability))
    }
    const [ok] = await Promise.all(loads)
    policiesLoaded.value = ok
    return ok
  }

  return {
    // 后端策略
    fieldPolicies,
    createPolicies,
    loadFieldPolicies,
    requiredMap,  // [DECORATIVE] [NEW] v1.2 / FR-4.5: 条件必填映射

    autoLoad,           // [DECORATIVE] [NEW] v1.3 / FR-6.1
    policiesLoaded,     // [DECORATIVE] [NEW] v1.3 / FR-6.1

    editableMap,
    visibleMap,
    immutableMap,
    readonlyAlwaysMap,
    businessKeyMap,
    
    isEditable,
    isVisible,
    isRequired,
    isImmutable,
    isNewRowCheck,
    isRowEditable,
    isRequiredByRow,     // [DECORATIVE] [NEW] v1.3 / FR-6.3
    evaluateCondition,   // [DECORATIVE] [NEW] v1.3 / FR-6.3 (供 MetaForm 独立复用)
    
    // 批量操作
    getEditableFields,
    getReadonlyFields,
    
    // 工具
    isSystemField,
    evaluateMutability
  }
}

export default useFieldPolicy
