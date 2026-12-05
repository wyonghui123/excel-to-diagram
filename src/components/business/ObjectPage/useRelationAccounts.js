import { ref, computed, watch } from 'vue'
import boService from '@/services/meta/boService'
import metaService from '@/services/meta/metaService'
import { can } from '@/services/domain/P02/permissionService'
import { normalizeQueryItems } from './associationHelpers'

/**
 * [拆分 2026-12-05] AssociationSection 客户档案 / 供应商档案（relation_accounts）子域逻辑。
 * 纯搬移自组件 script setup，行为不变。
 */
export function useRelationAccounts({
  props,
  emit,
  message,
  authStore
}) {
  // [档案分区 2026-10-22] 客户档案 / 供应商档案分区（挂在 party_relation 详情页）。
  //   走自定义取数器而非平台关联端点：associationFilters 把过滤列写死
  //   `{父对象类型}_id`，本分区父对象是 party_relation ⇒ 会得 `party_relation_id`，
  //   而两个档案表的列名是 `relation_id`。列名不匹配时后端忽略该条件返回全量
  //   ⇒ 一个关系详情页会列出所有人的档案。故此处按 relation_id 精确查。
  const isRelationAccounts = computed(() => {
    return props.section.customFetcher === 'relation_accounts'
  })

  const hasRealObjectId = computed(() => {
    const id = props.objectId
    if (id == null || id === '' || id === 'new') return false
    const numId = Number(id)
    return !isNaN(numId) && numId > 0
  })

  // [B 2026-10-23] 1:1 明细面判定：档案与关系是 UNIQUE 关系，一条关系最多一条档案。
  //   为 true 时渲染内联字段组表单（新建/编辑/保存），不渲染集合表格。
  const isSingletonAccount = computed(() => {
    return isRelationAccounts.value && props.section.cardinality === 'one'
  })

  // 分区所属对象：section.association 由 DetailPage 下发（customer_account / vendor_account）
  const relationAccountObjectType = computed(() => {
    return props.section.association || props.section.assocName || ''
  })

  const isCustomerAccountSection = computed(() => {
    return relationAccountObjectType.value === 'customer_account'
  })

  // 空态文案：两个分区恒渲染（不按父行 role 隐藏 —— role 可编辑，隐藏会让改完 role
  // 后该侧分区立刻消失、用户失去入口），故不匹配的一侧只会显示「暂无档案」。
  const emptyRelationAccountText = computed(() => '暂无档案')

  const relationAccountsData = ref([])
  const relationAccountsLoading = ref(false)
  let _relationAccountsVersion = 0

  async function loadRelationAccounts() {
    if (!hasRealObjectId.value || !relationAccountObjectType.value) {
      relationAccountsData.value = []
      relationAccountsLoading.value = false
      return
    }
    const version = ++_relationAccountsVersion
    relationAccountsLoading.value = true
    try {
      const res = await boService.query(relationAccountObjectType.value, {
        relation_id: props.objectId,
        page_size: 50
      })
      if (version !== _relationAccountsVersion) return
      relationAccountsData.value = normalizeQueryItems(res)
      // 1:1 明细面的只读展示也依赖字段元（label / options），故与取数一并加载
      if (isSingletonAccount.value) {
        loadRelationAccountFieldDefs().catch(e => {
          console.error('[AssociationSection] 档案字段加载失败:', e)
        })
      }
    } catch (e) {
      if (version !== _relationAccountsVersion) return
      console.error('[AssociationSection] loadRelationAccounts 失败:', e)
      relationAccountsData.value = []
    } finally {
      if (version === _relationAccountsVersion) {
        relationAccountsLoading.value = false
      }
    }
  }

  const relationAccountFormVisible = ref(false)
  const relationAccountEntityData = ref(null)
  const relationAccountSaving = ref(false)
  const relationAccountFieldDefs = ref(null)

  // 工具条：从 section.actions 取 create，按 action.permission 做显隐（与往来关系分区同源）
  const relationAccountToolbarActions = computed(() => {
    if (!hasRealObjectId.value) return []
    const create = (props.section.actions || []).find(
      a => (typeof a === 'string' ? a : (a.key || a.id)) === 'create'
    )
    if (!create) return []
    const perm = typeof create === 'string' ? null : create.permission
    if (perm && !can(null, { permission: perm, authStore })) return []
    return [{
      key: 'create',
      label: (typeof create === 'string' ? null : create.label) || '新建档案',
      variant: (typeof create === 'string' ? null : create.variant) || 'primary'
    }]
  })

  // 字段元取自档案对象真实 ui-config（避免手写字段与 schema 漂移，同往来关系分区口径）。
  // relation_id 不进表单：本分区恒 1:1，创建时必填且由入口预绑，用户无从选择。
  async function loadRelationAccountFieldDefs() {
    if (relationAccountFieldDefs.value) return relationAccountFieldDefs.value
    const objectType = relationAccountObjectType.value
    const res = await metaService.getUIConfig(objectType)
    if (!res?.success) throw new Error(res?.message || '加载档案字段失败')
    const formSections = res.data?.ui_view_config?.form?.sections || []
    const order = []
    for (const s of formSections) {
      if (Array.isArray(s.fields) && s.fields.length) { order.push(...s.fields); continue }
      for (const c of (s.columns || [])) {
        if (Array.isArray(c.fields)) order.push(...c.fields)
      }
    }
    const all = res.data?.fields || []
    const byId = new Map(all.map(f => [f.id, f]))
    relationAccountFieldDefs.value = (order.length ? order : all.map(f => f.id))
      .map(id => byId.get(id))
      .filter(f => f && f.id !== 'relation_id')
      .map(f => {
        const hasOptions = !!(f.enum_values?.length || f.options?.length)
        return {
          key: f.id,
          label: f.name || f.id,
          // MetaForm 只认 text / number / textarea / select 等控件类型，不认 schema 的
          // 'string'（落不到任何分支 ⇒ 只渲染 label、没有输入框）⇒ 归一化为 text。
          type: hasOptions ? 'select' : (f.type === 'string' ? 'text' : (f.type || 'text')),
          required: f.required === true,
          defaultValue: f.default ?? undefined,
          options: hasOptions
            ? (f.enum_values || f.options).map(o => ({
                label: o.label,
                value: o.value,
                // [风格 2026-10-23] 只读态要拿 color 渲 el-tag，与 DetailSection.getEnumTagType 同源
                color: o.color || o.tagType || o.tag_type || ''
              }))
            : undefined,
          placeholder: f.ui?.placeholder || ''
        }
      })
    return relationAccountFieldDefs.value
  }

  const relationAccountDialogTitle = computed(() => {
    const base = isCustomerAccountSection.value ? '客户档案' : '供应商档案'
    return relationAccountEntityData.value?.id ? `编辑${base}` : `新建${base}`
  })

  const relationAccountMeta = computed(() => ({
    label: isCustomerAccountSection.value ? '客户档案' : '供应商档案',
    fields: relationAccountFieldDefs.value || []
  }))

  async function handleRelationAccountToolbar() {
    try {
      await loadRelationAccountFieldDefs()
    } catch (e) {
      message.error(e?.message || '加载档案字段失败')
      return
    }
    // 预绑 relation_id：本分区是 1:1 明细面，父 id 由所在分区唯一决定
    relationAccountEntityData.value = { relation_id: props.objectId }
    relationAccountFormVisible.value = true
  }

  async function handleRelationAccountRowAction(row) {
    try {
      await loadRelationAccountFieldDefs()
    } catch (e) {
      message.error(e?.message || '加载档案字段失败')
      return
    }
    relationAccountEntityData.value = { ...row }
    relationAccountFormVisible.value = true
  }

  function handleRelationAccountDialogClose() {
    relationAccountFormVisible.value = false
    relationAccountEntityData.value = null
  }

  async function handleRelationAccountSave(formData) {
    const objectType = relationAccountObjectType.value
    relationAccountSaving.value = true
    try {
      // MetaDialog 创建态会把每个未设值字段初始化为 ''，直接提交会让后端把
      // 可空字段当 '' 解析（同往来关系分区 L703-710 的处理）。
      const payload = {}
      for (const [k, v] of Object.entries(formData || {})) {
        if (v === '' || v === null || v === undefined) continue
        payload[k] = v
      }
      // 不信任前端传来的 relation_id：恒取当前所在关系，杜绝跨关系改挂
      payload.relation_id = props.objectId
      const isEdit = !!relationAccountEntityData.value?.id
      const res = isEdit
        ? await boService.update(objectType, relationAccountEntityData.value.id, payload)
        : await boService.create(objectType, payload)
      if (!res?.success) throw new Error(res?.message || '保存失败')
      message.success(isEdit ? '档案已更新' : '档案已创建')
      relationAccountFormVisible.value = false
      relationAccountEntityData.value = null
      await loadRelationAccounts()
      emit('refresh')
    } catch (e) {
      message.error(e?.message || '保存档案失败')
    } finally {
      relationAccountSaving.value = false
    }
  }

  // ── [B 2026-10-23] 1:1 明细面：内联字段组表单 ─────────────────────────
  // 形态依据：DB 层 relation_id UNIQUE ⇒ 0..1 条；表格无法表达 1:1 语义。
  const relationAccountFields = computed(() => relationAccountFieldDefs.value || [])

  const singletonRecord = computed(() => relationAccountsData.value[0] || null)
  const singletonEditing = ref(false)
  const singletonDraft = ref({})
  const singletonSaving = ref(false)

  // 按字段元取显示值：有 options（枚举/字典）则映射为中文标签，否则原值
  function singletonDisplayValue(field, row) {
    const raw = row?.[field?.key]
    if (raw === undefined || raw === null || raw === '') return '—'
    const opt = (field.options || []).find(o => String(o.value) === String(raw))
    return opt ? opt.label : String(raw)
  }

  // 空值判定：供只读态套用灰色占位样式（与 DetailSection.ds-value--empty 同口径）
  function singletonIsEmpty(field, row) {
    const raw = row?.[field?.key]
    return raw === undefined || raw === null || raw === ''
  }

  // 枚举字段且有值 ⇒ 渲 el-tag（否则渲纯文本，与详情其他分区的枚举呈现不一致）
  function singletonIsEnumFilled(field, row) {
    return !!field.options?.length && !singletonIsEmpty(field, row)
  }

  // tag 配色取自 enum_values.color；未配色的枚举回退 info，避免默认灰底与普通文本混淆
  function singletonTagType(field, row) {
    const raw = row?.[field?.key]
    const opt = (field.options || []).find(o => String(o.value) === String(raw))
    return opt?.color || 'info'
  }

  async function startSingletonCreate() {
    try {
      await loadRelationAccountFieldDefs()
    } catch (e) {
      message.error(e?.message || '加载档案字段失败')
      return
    }
    singletonDraft.value = {}
    singletonEditing.value = true
  }

  async function startSingletonEdit() {
    try {
      await loadRelationAccountFieldDefs()
    } catch (e) {
      message.error(e?.message || '加载档案字段失败')
      return
    }
    const src = singletonRecord.value || {}
    const draft = {}
    for (const f of relationAccountFields.value) draft[f.key] = src[f.key] ?? ''
    singletonDraft.value = draft
    singletonEditing.value = true
  }

  function cancelSingletonEdit() {
    singletonEditing.value = false
    singletonDraft.value = {}
  }

  async function saveSingleton() {
    const objectType = relationAccountObjectType.value
    if (!objectType) return
    singletonSaving.value = true
    try {
      // 空串/空值不提交，避免后端把可空字段解析成 ''（与抽屉保存同口径）
      const payload = {}
      for (const [k, v] of Object.entries(singletonDraft.value || {})) {
        if (v === '' || v === null || v === undefined) continue
        payload[k] = v
      }
      // 不信任前端：relation_id 恒取当前所在关系，杜绝跨关系改挂
      payload.relation_id = props.objectId
      const current = singletonRecord.value
      const res = current
        ? await boService.update(objectType, current.id, payload)
        : await boService.create(objectType, payload)
      if (!res?.success) throw new Error(res?.message || '保存失败')
      message.success(current ? '档案已更新' : '档案已创建')
      singletonEditing.value = false
      singletonDraft.value = {}
      await loadRelationAccounts()
      emit('refresh')
    } catch (e) {
      message.error(e?.message || '保存档案失败')
    } finally {
      singletonSaving.value = false
    }
  }

  watch(() => props.objectId, (newVal, oldVal) => {
    // 父对象切换时退出编辑态，防止把 A 关系的草稿写到 B 关系
    singletonEditing.value = false
    singletonDraft.value = {}
    if (newVal === oldVal) return
    loadRelationAccounts()
  }, { immediate: true })

  return {
    isSingletonAccount,
    relationAccountsData,
    relationAccountsLoading,
    loadRelationAccounts,
    emptyRelationAccountText,
    relationAccountToolbarActions,
    relationAccountFormVisible,
    relationAccountEntityData,
    relationAccountSaving,
    relationAccountFields,
    relationAccountMeta,
    relationAccountDialogTitle,
    handleRelationAccountToolbar,
    handleRelationAccountRowAction,
    handleRelationAccountDialogClose,
    handleRelationAccountSave,
    singletonRecord,
    singletonEditing,
    singletonDraft,
    singletonSaving,
    singletonDisplayValue,
    singletonIsEmpty,
    singletonIsEnumFilled,
    singletonTagType,
    startSingletonCreate,
    startSingletonEdit,
    cancelSingletonEdit,
    saveSingleton
  }
}