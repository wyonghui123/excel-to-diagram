import { ref, computed, watch, inject, getCurrentInstance } from 'vue'
import { useMessage } from '@/composables/useMessage'
import { useCrudMessage } from '@/composables/useCrudMessage'
import { useVersionContext } from '@/composables/useVersionContext'
import { useFormCascade } from '@/composables/useCascadeSelect'
import metaService from '@/services/meta/metaService'
import boService from '@/services/meta/boService'
import { normalizeValidationErrors } from '@/utils/validationErrors'
import { useDetailPageView } from './useDetailPageView'
import { useHierarchyFieldSync } from './useDetailPageHierarchy'

// 详情页状态与业务行为：数据加载、编辑/保存/删除、业务动作、字段错误、字段派生。
// 生命周期（coordinator 注册、onActivated 状态保留）与 fetchData/handleRefresh
// 门面保留在 DetailPage.vue，以满足 L1-L3 稳定性约束。
// authStore 由 DetailPage.vue（B→X 冻结名单内）注入，避免 composable 直接 import stores。
export function useDetailPage(props, { emit, objectPageRef, authStore }) {
  const { selectedVersionId, selectedVersion } = useVersionContext()
  const message = useMessage()
  const crudMessage = useCrudMessage()

  // [OM-UI-P0 2026-12-19] 视图上下文只读判定（as_of 非今天 → 只读历史态）
  const hubViewContext = getCurrentInstance() ? inject('hubViewContext', null) : null
  const isViewReadonly = computed(() => hubViewContext?.readonly === true)

  // [FR-005] 字段级错误：后端 errors[] 按 field_id 归集后，经 provide 下发给
  //   ObjectPageField（避免 ObjectPage → Content → FieldGroupSection 逐层透传）。
  const fieldErrors = ref({})

  function applyValidationErrors(result) {
    const { fieldErrors: mapped } = normalizeValidationErrors(result)
    fieldErrors.value = mapped
  }

  function clearValidationErrors() {
    if (Object.keys(fieldErrors.value).length > 0) fieldErrors.value = {}
  }

  /**
   * 根据 httpStatus/result.code 把后端错误归类成更友好、更具体的中文消息
   *
   * 设计动机：
   *   原 `message.error(result.message || '保存失败')` 在 403 无 body.message 时
   *   会显示 `请求失败: 403` 这种用户看不懂的字符串。这里按统一错误码分类，
   *   让前端行为与 `useCrudMessage` 的设计目标一致：
   *     - 显式 401/403/404/422 → 显示对应的权限/资源/校验提示
   *     - 其余 → 透传 result.message 或 fallback
   *
   * 参考：`useMetaList.handleError` 内 [FIX 2026-06-08] 403 静默策略。
   *   列表加载场景下 403 不弹 toast (由页面绘制权限空态)，但保存/编辑场景下
   *   用户已经"主动操作"，必须告知结果，否则会和当前工单一样陷入"无声失败"。
   *
   * @param {object} result - boService.update/create 返回的 { success, message, code, httpStatus }
   * @param {string} fallback - 默认文案
   * @returns {string}
   */
  function resolveFailureMessage(result, fallback) {
    if (!result) return fallback
    const status = result.httpStatus
    const code = result.code

    if (status === 403 || code === 'FORBIDDEN' || code === 'ERR_403_FORBIDDEN') {
      return '您没有权限执行此操作，请联系管理员'
    }
    if (status === 401 || code === 'UNAUTHORIZED' || code === 'ERR_401_UNAUTHORIZED') {
      return '登录已过期，请重新登录后再试'
    }
    if (status === 404 || code === 'NOT_FOUND' || code === 'ERR_404_NOT_FOUND') {
      return '记录不存在或已被删除'
    }
    if (status === 422 || code === 'VALIDATION_ERROR' || code === 'ERR_422_VALIDATION') {
      return result.message || '提交的数据格式不正确'
    }
    // 其他情况：使用后端 message，没有则用兜底
    return result.message || fallback
  }

  const visible = computed({
    get: () => props.modelValue,
    set: (val) => emit('update:modelValue', val)
  })
  const loading = ref(false)
  const error = ref(null)
  const data = ref(null)

  const effectiveMode = computed(() => {
    if (props.createMode) return 'add'
    if (props.editMode) return 'edit'
    return props.mode
  })

  const internalEditing = ref(effectiveMode.value === 'add' || effectiveMode.value === 'edit')

  // [FR-005] 进入编辑态时清空上一轮字段错误，避免旧错误一直挂在输入框上。
  watch(internalEditing, (val) => {
    if (val) clearValidationErrors()
  })
  watch(isViewReadonly, (val) => {
    if (val) internalEditing.value = false
  })
  const saving = ref(false)

  const entityMeta = ref(null)
  // [R25 2026-07-24] 反向推导期间跳过级联清空
  //   syncDerivedHierarchyFields 更新 domain_id/sub_domain_id 时,
  //   watchParentChanges 误清空下游 service_module_id
  const isSyncingDerived = ref(false)
  const cascade = useFormCascade(
    computed(() => entityMeta.value),
    computed(() => data.value || {})
  )
  const metaLoaded = ref(false)

  // [FIX 2026-06-29] 用于 drawer 标题加对象名 (objectType + objectName 格式)
  const objectName = ref('')
  function updateObjectName(obj) {
    if (!obj) return
    const primary = entityMeta.value?.display_name_field
    const nameFields = primary ? [primary] : ['name', 'username', 'title', 'code', 'label']
    for (const f of nameFields) {
      if (obj[f]) {
        objectName.value = String(obj[f])
        return
      }
    }
    objectName.value = ''
  }

  async function loadEntityMeta() {
    if (!props.objectType) {
      console.warn('[DetailPage] [WARNING] loadEntityMeta: objectType 为空，跳过')
      metaLoaded.value = true
      return
    }
    if (metaLoaded.value) {
      return
    }
    try {
      const result = await metaService.getUIConfig(props.objectType)
      if (result.success) {
        entityMeta.value = result.data
        _applyFieldDefaults()
      } else {
        console.warn(`[DetailPage] [WARNING] getUIConfig 失败:`, result.message || '无消息')
      }
    } catch (e) {
      console.warn('[DetailPage] Failed to load entity meta:', e)
    } finally {
      metaLoaded.value = true
      // [FIX] 启动 FK 级联监听：父字段变化时清空下游 formData。
      // 工具函数 (useFormCascade.initialize -> clearAllDownstream) 已实现，
      // 但需要 entityMeta 加载完才有 cascade_select 配置可用。
      // 这里 fire-and-forget：watch 注册是同步的，inferParentFields 只在编辑模式有意义。
      if (entityMeta.value?.cascade_select?.length) {
        cascade.initialize(() => isSyncingDerived.value)
      }
    }
  }

  function _applyFieldDefaults() {
    const isAddMode = effectiveMode.value === 'add' || props.id === 'new'
    if (!isAddMode || !entityMeta.value?.fields) return
    if (!data.value) data.value = {}
    let changed = false
    // 先合并调用方传入的初始值（预填父外键等），再让字段 default 兜底，避免默认值覆盖显式初始值
    for (const [key, val] of Object.entries(props.initialData || {})) {
      if (val !== undefined && val !== null && val !== '' && data.value[key] === undefined) {
        data.value[key] = val
        changed = true
      }
    }
    for (const f of entityMeta.value.fields) {
      if (f.default !== undefined && f.default !== null && data.value[f.id] === undefined) {
        data.value[f.id] = f.default
        changed = true
      }
    }
    if (changed) {
      data.value = { ...data.value }
    }
  }

  const {
    ruleTraceConfig,
    docFlowMatched,
    drawerTitle,
    dataSubtitle,
    dataStatus,
    dataStatusType,
    computedFieldDefs,
    detailDescription,
    canEditRecord,
    computedSections,
    isSystemField
  } = useDetailPageView({
    props,
    authStore,
    entityMeta,
    effectiveMode,
    data,
    internalEditing,
    objectName
  })

  const { handleFieldUpdate, handleOutMapping, handleFieldDisplayUpdate } =
    useHierarchyFieldSync({ props, data, isSyncingDerived })

  watch(() => props.modelValue, (val) => {
    if (val) {
      loadEntityMeta()
    } else {
      internalEditing.value = false
    }
  })

  // [FIX 2026-06-18] watch 触发时**不再粗暴重置 internalEditing**
  //   原 BUG：当用户切到编辑态（internalEditing=true）→ app 顶部 tab 切走再切回，
  //   route 变化触发 watch，effectiveMode 仍是 'view'，导致 internalEditing 被重置为 false，
  //   详情页"刷新成浏览态"。
  //
  //   现在的策略（三态判断）：
  //     1) 首次 mount (immediate)：由 setup 里的 `ref(effectiveMode.value === 'add' || 'edit')`
  //        正确初始化 internalEditing；watch 只记录日志，不重置。
  //     2) 旧 objectType 有效 → 新 objectType 变 undefined/null：用户在 app 顶部 tab 切走，
  //        保留 internalEditing 等所有状态，等待切回。
  //     3) 新 objectType 有效 + 与旧 objectType 不同：切换到不同对象，重置 internalEditing。
  //     4) 同一对象 mode 变化：仅当 effectiveMode 变为 'add'/'edit' 时进入编辑态；
  //        变 'view' 时保留 internalEditing（让用户主动取消）。
  watch(() => [props.objectType, props.id, props.mode, props.createMode, props.editMode], (newVal, oldVal) => {
    // [FIX 2026-06-18] immediate 时 oldVal 是 undefined，不能解构成数组。
    //   旧代码 [oldObjectType, oldId, ...] = undefined 报
    //   "TypeError: undefined is not iterable (cannot read property Symbol(Symbol.iterator))"。
    //   改为先取 newVal，内部检查 oldVal。
    const [newObjectType, newId, newMode, newCreateMode, newEditMode] = newVal
    const isFirstRun = oldVal === undefined
    if (isFirstRun) {
      // 首次执行：setup 已正确初始化 internalEditing；onMounted 会处理数据加载
      // 这里什么都不做，避免覆盖 internalEditing 和重复 fetch
      console.debug('[DetailPage] watch (first run): internalEditing initialized by setup, will fetch in onMounted')
      return
    }
    const [oldObjectType, oldId, oldMode, oldCreateMode, oldEditMode] = oldVal
    {
      const oldValid = !!(oldObjectType && oldId)
      const newValid = !!(newObjectType && newId)

      // [FIX 2026-06-18] 记录 watch 触发前 data 引用，用于 add 模式保护
      const _dataBeforeWatch = data.value
      const _isAddRoute = effectiveMode.value === 'add' || newId === 'new'

      if (oldValid && !newValid) {
        // 场景：用户在 app 顶部 tab 切走 (route 变化导致 objectType/id 变 undefined)
        // → 保留所有状态，等待 onActivated 时恢复
        console.debug('[DetailPage] watch (route left): preserve state, internalEditing=', internalEditing.value, 'data keys:', _dataBeforeWatch ? Object.keys(_dataBeforeWatch).length : 0)
      } else if (newValid && (newObjectType !== oldObjectType || newId !== oldId)) {
        // [FIX 2026-06-22] 场景：切换到不同对象 → 视觉"无缝切换" + 修复"新 data 不拉"bug
        // 原代码 BUG:
        //   1) entityMeta=null → 字段定义瞬间清空 (UI 闪烁)
        //   2) watch 不调 fetchData + onMounted 不重跑 (keep-alive 缓存) + onActivated
        //      data!=null 不跑 → 新 objectType 的 data 永远不更新 (用户看到旧 data)
        // 新行为:
        //   1) metaLoaded=false → loadEntityMeta 强制重跑 (line 303 检查) → 拉新 meta
        //   2) **不**重置 entityMeta → 旧字段定义保留显示, 视觉上不闪
        //   3) **不**清空 data → 旧 data 保留 (loading 圈期间), 视觉上不闪
        //   4) loading=true + 显式 fetchData() 拉新 data (原代码没有这一步是 bug)
        // 视觉上: 用户看到的是 "旧页面 (loading 圈) → 新页面", 没有"清空一刹那"
        // 已知 trade-off: 100-300ms 内可见旧 fields + 旧 data, 视觉上像"卡住", 接受
        metaLoaded.value = false
        internalEditing.value = effectiveMode.value === 'add' || effectiveMode.value === 'edit'
        loading.value = true
        // 显式拉新 data（原代码不调，导致切到不同 objectType 时 data 不更新）
        // [FIX] data.value 暂不清空, 等 fetchData 完成再覆盖 → 视觉上保留旧 data (loading 圈)
        fetchObjectData()
        console.debug('[DetailPage] watch (new object, smooth-switch): metaLoaded=false, keep entityMeta+data, set loading=true, fetchData() called, internalEditing=', internalEditing.value, 'data keys:', _dataBeforeWatch ? Object.keys(_dataBeforeWatch).length : 0)
      } else {
        // 场景：同一对象 mode/createMode/editMode 变化
        //   - effectiveMode 变 'add'/'edit' → 进入编辑态
        //   - effectiveMode 变 'view' → 保留 internalEditing
        if (effectiveMode.value === 'add' || effectiveMode.value === 'edit') {
          internalEditing.value = true
        }
        console.debug('[DetailPage] watch (same object, mode change): internalEditing=', internalEditing.value, 'data keys:', _dataBeforeWatch ? Object.keys(_dataBeforeWatch).length : 0)
      }

      if (effectiveMode.value === 'add') {
        // [FIX 2026-06-18] add 模式保护：data 是用户已填的，**永远不应该**被 watch 清空。
        //   真正"add 模式初始化 data={}" 只在 onMounted 首次跑一次。
        //   之后所有 watch 触发（无论原因）都保留 data。
        //
        //   旧 BUG：切到 app 顶部 tab 再切回，data 会被清空。
        //   可能的触发源：
        //     1) props.mode 抖动（已用 lastValidMode 缓存，理论上不会）
        //     2) props.id 抖动（已用 lastValidId 缓存）
        //     3) 子组件/parent 的 watch 链式触发
        //     4) useVersionContext / useFormCascade 等 composable 的副作用
        //   不管原因是什么，add 模式下 data 必须是 user-managed，唯一清空点是 onMounted。
        //
        //   修复：检查"是否首次 mount + add 模式"：
        //     - 首次 mount: data 之前是 null（setup 初始化）→ 走 onMounted 的初始化
        //     - 后续 watch: data 已有用户输入 → 保留
        //
        //   简化判断：只有当 data 引用变了（或之前不是对象）才允许清空。
        //   这里用最稳的判断：data 已经初始化过（非 null），就不动它。
        if (data.value === null) {
          // 首次 add 模式（onMounted 还没跑，但 watch 立即触发）：初始化空 data
          data.value = {}
          if (selectedVersionId.value) {
            data.value.version_id = selectedVersionId.value
            data.value.version_id_display = selectedVersion.value?.name || ''
          }
          loading.value = false
          console.debug('[DetailPage] watch (add mode, first init): set data={}')
        } else {
          // add 模式 + data 已存在：保留用户输入
          console.debug('[DetailPage] watch (add mode, preserve): data keys=', Object.keys(data.value).length, '_dataBeforeWatch ref:', _dataBeforeWatch === data.value)
        }
      } else if (oldValid && newValid) {
        // 同一对象内的 mode 变化（如 view→edit）：不重新 fetch，避免丢失未保存编辑
        // 真正"切到不同对象"已经走 newValid && newObjectType!==oldObjectType 分支，会在 onMounted 后由 onActivated 刷新
      } else if (newValid) {
        // 从切走状态切回：重新 fetch 最新数据
        fetchObjectData()
      }
      if (newValid) {
        loadEntityMeta()
      }
    }
  }, { immediate: true })

  watch(selectedVersionId, () => {
    if ((effectiveMode.value === 'add' || props.id === 'new') && selectedVersionId.value && !data.value.version_id) {
      data.value.version_id = selectedVersionId.value
      data.value.version_id_display = selectedVersion.value?.name || ''
    }
  })

  async function fetchObjectData(options = {}) {
    if (props.mode === 'add' || props.id === 'new' || !props.id) {
      // [FIX 2026-06-18] add 模式保护：fetchData 永远不覆盖已有 data。
      //   原 BUG：watch 在某种情况下会触发 fetchData()（如切走切回），
      //   旧代码直接 data.value = {} 清空用户已填字段。
      //   修复：只有当 data 未初始化（null）时才清空。
      if (data.value === null) {
        data.value = {}
      } else {
        console.debug('[DetailPage] fetchData (add mode, preserve): data keys=', Object.keys(data.value).length)
      }
      loading.value = false
      return
    }

    loading.value = true
    error.value = null

    try {
      console.debug('[DetailPage] fetchData, objectType:', props.objectType, 'id:', props.id)
      const result = await boService.read(props.objectType, props.id, options)
      if (result.success) {
        data.value = result.data
        // [FIX 2026-06-29] 更新对象名 (用于 drawer 标题)
        updateObjectName(result.data)
        emit('loaded', result.data)
      } else {
        // [FIX 2026-06-14] 把 httpStatus/code 也带上, 让 403/404 等更明确
        //   之前只显示 result.message, 如果 server 返 403 body 没 message 就只有 "加载数据失败"
        const status = result.httpStatus
        const statusText = status ? ` [HTTP ${status}]` : ''
        const code = result.code ? ` (${result.code})` : ''
        const detailMsg = `${result.message || '加载数据失败'}${statusText}${code}`
        error.value = detailMsg
        // [FIX 2026-06-14] 同步触发右上角弹窗 (NotificationContainer)
        //   原因: drawer 的 inline dp-error 在某些 race (transition/keep-alive) 下可能不渲染,
        //   用户在 Network 看到 403 但 UI 静默. 弹窗是 Teleport 到 body, 必然可见.
        //   4s 比默认 3s 长一些, 让用户有时间阅读含 HTTP code 的消息.
        message.error(detailMsg, 4000)
      }
    } catch (e) {
      console.error('DetailPage fetchData error:', e)
      error.value = '加载详情数据失败，请稍后重试'
      message.loadFailed('详情')
    } finally {
      loading.value = false
    }
  }

  async function handleRefresh(payload = {}) {
    console.debug('[DetailPage] handleRefresh called, payload:', payload)

    const hasDirectUpdate = payload && payload.newStatus != null && payload.newStatus !== undefined && payload.stateField && data.value
    console.debug('[DetailPage] hasDirectUpdate:', hasDirectUpdate)

    if (hasDirectUpdate) {
      console.debug('[DetailPage] Updating status directly:', payload.stateField, '=', payload.newStatus)
      data.value = { ...data.value, [payload.stateField]: payload.newStatus }
      console.debug('[DetailPage] dataStatus after direct update:', dataStatus.value)
    } else {
      console.debug('[DetailPage] Fetching fresh data (forceRefresh)')
      await fetchObjectData({ forceRefresh: true })
      console.debug('[DetailPage] after fetchData, dataStatus:', dataStatus.value)
      // [OM-UI-P2 2026-12-19] 远程分区动作成功后联动刷新其他分区（主负责人/摘要等）
      if (payload && payload.refreshSections && objectPageRef.value?.refreshAllSections) {
        await objectPageRef.value.refreshAllSections()
      }
    }
  }

  function handleClose() {
    internalEditing.value = false
    emit('update:modelValue', false)
    emit('close')
  }

  function handleTabChange(tabKey) {
  }

  const businessActionDialog = ref({
    visible: false, action: null, fields: [], values: {}, error: '', resolve: null
  })

  function openBusinessActionInputs(action) {
    const fields = action.inputFields || []
    const values = {}
    fields.forEach(field => {
      if (field.default !== undefined) values[field.field] = field.default
    })
    return new Promise(resolve => {
      businessActionDialog.value = {
        visible: true, action, fields, values, error: '', resolve
      }
    })
  }

  function closeBusinessActionInputs(result) {
    const resolve = businessActionDialog.value.resolve
    businessActionDialog.value = {
      visible: false, action: null, fields: [], values: {}, error: '', resolve: null
    }
    resolve?.(result)
  }

  function confirmBusinessActionInputs() {
    const state = businessActionDialog.value
    const missing = (state.fields || []).find(
      field => field.required && !String(state.values[field.field] ?? '').trim()
    )
    if (missing) {
      state.error = `请填写${missing.label || missing.field}`
      return
    }
    closeBusinessActionInputs({ ...state.values })
  }

  // [P1 UI 2026-10-25] 子表自定义行操作（当前仅订单行 expand）
  const expandDialogState = ref(null)
  const returnDialogVisible = ref(false)

  function handleRowAction({ action, row } = {}) {
    if (action?.key === 'expand') {
      expandDialogState.value = { visible: true, row }
    }
  }

  function handleExpandSuccess() {
    expandDialogState.value = null
    handleRefresh()
  }

  async function handleSave() {
    if (isViewReadonly.value) {
      message.warning('当前为历史时点只读视图，不可执行写操作')
      return
    }
    saving.value = true
    try {
      const isCreate = effectiveMode.value === 'add' || props.id === 'new'

      let payload
      if (isCreate) {
        payload = {}
        const fieldDefs = computedFieldDefs.value
        for (const [key, value] of Object.entries(data.value)) {
          if (isSystemField(key)) continue
          // [FIX] 新建模式下：不过滤 readonly 字段，因为 parent_key/context_field 等
          // readonly_always 字段（如 version_id）在新建时必须提交。后端在 update 时
          // 才会做 readonly 校验。
          const def = fieldDefs[key]
          if (def?.immutable && !isCreate) continue
          if (key === 'can_delete' || key === 'relation_count') continue
          if (['version_name', 'domain_name', 'sub_domain_name', 'service_module_name'].includes(key)) continue
          payload[key] = value
        }
      } else {
        payload = {}
        const fieldDefs = computedFieldDefs.value
        for (const [key, value] of Object.entries(data.value)) {
          if (isSystemField(key)) continue
          const def = fieldDefs[key]
          if (def?.readonly || def?.immutable) continue
          if (!def?.editable) continue
          if (key === 'can_delete' || key === 'relation_count') continue
          payload[key] = value
        }
      }

      const hasChildChanges = objectPageRef.value?.hasChildUnsavedChanges?.()

      if (isCreate && hasChildChanges) {
        const children = objectPageRef.value.collectAllChildDraftCreates()
        const result = await boService.deepInsert(props.objectType, payload, children)

        if (result.success) {
          clearValidationErrors()
          crudMessage.created()
          internalEditing.value = false
          const savedData = result.data?.parent || result.data || {}
          data.value = savedData
          emit('saved', savedData)
          emit('created', savedData)
        } else {
          // [FR-005] 字段级错误落到对应输入框（message 仍保留汇总提示）
          applyValidationErrors(result)
          // [FIX 2026-06-14] 统一错误码 → 中文消息 (含 403 无权限场景),
          //   与 useCrudMessage 模型一致, 由 NotificationContainer 渲染 (z-index 9999, teleport to body),
          //   避免高 z-index modal/drawer 遮挡导致用户看不到反馈 (参见 PermissionConfigPanel 旧坑)。
          message.error(resolveFailureMessage(result, '创建失败'), 4000)
        }
        return
      }

      const result = isCreate
        ? await boService.create(props.objectType, payload)
        : await boService.update(props.objectType, props.id, payload)
      if (result.success) {
        clearValidationErrors()
        if (objectPageRef.value?.hasChildUnsavedChanges?.()) {
          try {
            await objectPageRef.value.saveAllChildMetaLists()
          } catch (childError) {
            console.error('[DetailPage] Child MetaList save error:', childError)
            message.warning('主要信息已保存，但部分关联数据保存失败，请刷新页面检查', 4000)
          }
        }

        // [FIX 2026-06-14] 改用 useCrudMessage 语义化反馈 (与 objectpage/useCrudMessage 一致)
        if (isCreate) {
          crudMessage.created()
        } else {
          crudMessage.saved()
        }
        internalEditing.value = false
        if (!isCreate && props.id) {
          try {
            const refreshResult = await boService.read(props.objectType, props.id, { forceRefresh: true })
            if (refreshResult.success && refreshResult.data) {
              data.value = refreshResult.data
              emit('saved', refreshResult.data)
            } else {
              data.value = result.data || data.value
              emit('saved', result.data)
            }
          } catch {
            data.value = result.data || data.value
            emit('saved', result.data)
          }
        } else {
          data.value = result.data || data.value
          emit('saved', result.data)
          if (isCreate) {
            emit('created', result.data)
          }
        }
      } else {
        // [FR-005] 校验失败时把 errors[] 映射到字段
        applyValidationErrors(result)
        // [FIX 2026-06-14] 同上, 走统一消息解析 (403 → "您没有权限执行此操作")
        message.error(resolveFailureMessage(result, isCreate ? '创建失败' : '保存失败'), 4000)
      }
    } catch (e) {
      console.error('[DetailPage] Save error:', e)
      // [FIX 2026-06-14] 兜底也用 useCrudMessage.error 提取 err.message (例如网络层抛出的 Error)
      crudMessage.error('保存请求失败', e)
    } finally {
      saving.value = false
    }
  }

  async function handleDelete() {
    if (isViewReadonly.value) {
      message.warning('当前为历史时点只读视图，不可执行写操作')
      return
    }
    try {
      const { ElMessageBox } = await import('element-plus')
      await ElMessageBox.confirm(
        '确定要删除此记录吗？此操作不可恢复。',
        '确认删除',
        { confirmButtonText: '确定删除', cancelButtonText: '取消', type: 'warning' }
      )

      const result = await boService.delete(props.objectType, props.id)
      if (result.success) {
        message.deleted('记录')
        emit('delete')
        handleClose()
      } else {
        message.error(result.message || '删除失败，请稍后重试')
      }
    } catch (e) {
      if (e !== 'cancel') {
        message.error('删除请求失败，请检查网络后重试')
      }
    }
  }

  // [v70 2026-08-28] 权限体检弹窗状态（角色 object validation action）
  const showAuditDialog = ref(false)

  return {
    visible,
    loading,
    error,
    data,
    effectiveMode,
    internalEditing,
    saving,
    entityMeta,
    cascade,
    metaLoaded,
    fieldErrors,
    selectedVersionId,
    selectedVersion,
    ruleTraceConfig,
    docFlowMatched,
    drawerTitle,
    dataSubtitle,
    dataStatus,
    dataStatusType,
    computedFieldDefs,
    detailDescription,
    canEditRecord,
    isViewReadonly,
    computedSections,
    authStore,
    message,
    handleFieldUpdate,
    handleOutMapping,
    handleFieldDisplayUpdate,
    fetchObjectData,
    handleRefresh,
    loadEntityMeta,
    handleClose,
    handleTabChange,
    handleRowAction,
    handleExpandSuccess,
    handleSave,
    handleDelete,
    businessActionDialog,
    openBusinessActionInputs,
    closeBusinessActionInputs,
    confirmBusinessActionInputs,
    expandDialogState,
    returnDialogVisible,
    showAuditDialog
  }
}