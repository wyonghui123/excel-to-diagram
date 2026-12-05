import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { useImportResults } from './useImportResults'
import { useCrudMessage } from '@/composables/useCrudMessage'
import { boService } from '@/services/meta/boService'
import { metaService } from '@/services/meta/metaService'
import { objectTypeService } from '@/services/meta/objectTypeService'

/**
 * 导入向导状态机：步骤切换 / 文件选择 / 预览校验 / 异步导入任务 / 最小化浮窗。
 * 仅负责状态与逻辑，模板交互元素由 ImportStep* 子组件渲染。
 */
export function useImportWizard(props, emit) {
  const message = useCrudMessage()

  const currentStep = ref(0)
  // [NEW v1.2.32 2026-06-25] 最小化模式: 弹窗隐藏, 右下角浮动卡片可恢复
  const isMinimized = ref(false)
  const selectedFile = ref(null)
  const fileList = ref([])
  // ON = upsert: 有则更新无则创建, OFF = skip: 有则跳过无则创建
  const createIfNotExists = ref(true)
  // [FIX 2026-07-10] UI 简化为: 仅 1 个开关, 默认 upsert
  //   OFF = skip (已存在则跳过, 不存在则创建) - 用户期望"导入新行"的行为
  //   之前 OFF = update_only (无则跳过), 容易让用户误以为找不到的就不会创建
  const conflictStrategy = computed(() => {
    return createIfNotExists.value ? 'upsert' : 'skip'
  })

  const previewing = ref(false)
  const previewResult = ref(null)
  const previewProgress = ref({ percent: 0, message: '\u6b63\u5728\u89e3\u6790\u6587\u4ef6...' })

  const importing = ref(false)
  const importResult = ref(null)
  const importProgress = ref(0)
  const currentTypeName = ref('')
  const currentIndex = ref(0)
  const totalTypes = ref(0)

  // [NEW 2026-11-14 FR-013] 导入任务可恢复：任务标识持久化到 localStorage，
  // 页面刷新/重开后凭 task_id（与后端 run_id 一一对应）重新拉取进度与结果。
  const IMPORT_TASK_KEY = 'import-dialog-active-task-v1'
  const IMPORT_TASK_TTL_MS = 24 * 3600 * 1000
  let pollToken = 0
  let pollFails = 0

  function saveActiveImport(task) {
    try {
      localStorage.setItem(IMPORT_TASK_KEY, JSON.stringify(task))
    } catch (e) {
      console.warn('[ImportDialog] 保存导入任务标识失败(非致命):', e)
    }
  }

  function loadActiveImport() {
    try {
      const raw = localStorage.getItem(IMPORT_TASK_KEY)
      return raw ? JSON.parse(raw) : null
    } catch {
      return null
    }
  }

  function clearActiveImport() {
    try {
      localStorage.removeItem(IMPORT_TASK_KEY)
    } catch {
      // ignore
    }
  }

  // [NEW v1.2.3 2026-06-17] 失败/告警明细分页
  const errorsPageSize = ref(10)
  const errorsCurrentPage = ref(1)
  const warningsPageSize = ref(10)
  const warningsCurrentPage = ref(1)

  // [NEW v1.2.3 2026-06-17] 失败/告警对象类型过滤
  // 点击统计表中的对象类型可过滤下方明细
  // null = 不过滤, 字符串 = object type id
  const filterType = ref(null)

  // [NEW v1.2.12 2026-06-19] Sheet 折叠面板: 默认展开第一个有问题的 sheet
  const activePreviewSheets = ref([])
  const activeImportSheets = ref([])

  const schema = ref(null)
  const loadingSchema = ref(false)

  // [NEW v1.2.3 2026-06-17] 对象类型 labels 映射 (id -> 中文名)
  // 来自 /api/v1/meta/objects API，props.objectTypeLabels 优先覆盖
  const objectTypeLabelsMap = ref({})

  // [REMOVED v1.2.12 2026-06-17] cascadeChain: 死代码
  // 原用于"选择导入层级" UI (v1.0.0 设计), 已被 sheet-grouped layout 替代
  // metaService.buildCascadeChain() 仍保留 (search_help 仍在用), 只在导入流程不再使用

  const {
    availableMultiTypes,
    selectedMultiTypes,
    objectTypeName,
    dialogTitle,
    totalPreviewRows,
    errorCount,
    hasValidationErrors,
    validationErrors,
    canImport,
    successCount,
    failedCount,
    totalSuccessCount,
    totalCreatedCount,
    totalUpdatedCount,
    totalDeletedCount,
    totalFailedCount,
    totalWarningCount,
    hasAnyFailure,
    hasAnyWarning,
    allWarnings,
    pagedErrors,
    pagedWarnings,
    filteredErrors,
    filteredWarnings,
    filterTypeName,
    getErrorTypeName,
    importResultsTable,
    previewSheetsCount,
    previewWarningCount,
    previewSheetGroups,
    totalSkippedCount,
    hasCascadeFailure,
    cascadeRootTypeName,
    cascadeRootFailed,
    cascadeDependentCount,
    cascadeDependentFailed,
    getTypeErrors,
    getTypeWarnings,
    allSuccesses,
    allSkipped,
    getTypeSuccesses,
    getTypeSkipped,
    COPY_HEADERS,
    escapeTSV,
    rowsToTSV,
    copyRowsToClipboard,
    operationLabel,
    operationTagType,
    handleTypeFilter,
    clearTypeFilter,
    progressColor
  } = useImportResults({
    props,
    schema,
    currentStep,
    previewResult,
    importResult,
    filterType,
    objectTypeLabelsMap,
    activePreviewSheets,
    activeImportSheets,
    importProgress,
    errorsPageSize,
    errorsCurrentPage,
    warningsPageSize,
    warningsCurrentPage,
    message
  })

  watch(() => props.visible, (newVal) => {
    if (newVal) {
      resetState()
      // [FR-013] schema 用于类型中文名映射，加载完再尝试恢复未完成任务
      loadSchema().then(maybeResumeImport)
    }
  })

  onMounted(() => {
    if (props.visible) {
      loadSchema().then(maybeResumeImport)
    }
  })

  onBeforeUnmount(() => {
    // 停止后台轮询链
    pollToken++
  })

  // [NEW 2026-11-14 FR-013] 恢复未完成的导入任务（对话框打开时）
  async function maybeResumeImport() {
    const saved = loadActiveImport()
    if (!saved?.taskId) return
    if (saved.objectType && props.objectType && saved.objectType !== props.objectType) return
    if (saved.startedAt && Date.now() - saved.startedAt > IMPORT_TASK_TTL_MS) {
      clearActiveImport()
      return
    }
    currentStep.value = 2
    importing.value = true
    importProgress.value = 0
    currentTypeName.value = ''
    currentIndex.value = 0
    totalTypes.value = props.multiTypeMode
      ? (saved.selectedTypes?.length || selectedMultiTypes.value.length)
      : 1
    pollImportProgress(saved.taskId)
  }

  async function loadSchema() {
    if (schema.value || loadingSchema.value) return

    loadingSchema.value = true
    try {
      const [schemaResult, labelsMap] = await Promise.all([
        metaService.getSchema(props.objectType),
        // [FIX v1.2.18k 2026-06-20] 用 objectTypeService (apiV1 /meta/objects) 取中文名
        // metaService._request 默认走 v2，/meta/objects 只在 v1 注册，会 404。
        objectTypeService.init().catch(() => ({}))
      ])

      if (schemaResult.success && schemaResult.data) {
        schema.value = schemaResult.data
      }

      // 合并 API labels + props 传入的 objectTypeLabels (props 优先)
      objectTypeLabelsMap.value = { ...(labelsMap || {}), ...(props.objectTypeLabels || {}) }
    } catch (e) {
      console.error('[ImportDialog] 加载 schema 失败:', e)
    } finally {
      loadingSchema.value = false
    }
  }

  function resetState() {
    // [FR-013] 让旧的轮询链失效，避免重置后仍被上一任务回写
    pollToken++
    pollFails = 0
    currentStep.value = 0
    selectedFile.value = null
    fileList.value = []
    selectedMultiTypes.value = props.objectTypes.filter(t => t && typeof t === 'string')
    previewing.value = false
    previewResult.value = null
    previewProgress.value = { percent: 0, message: '正在解析文件...' }
    importing.value = false
    importResult.value = null
    importProgress.value = 0
    currentTypeName.value = ''
    currentIndex.value = 0
    totalTypes.value = 0
    // [NEW v1.2.3 2026-06-17] 重置分页
    errorsCurrentPage.value = 1
    warningsCurrentPage.value = 1
    // [NEW v1.2.3 2026-06-17] 重置对象类型过滤
    filterType.value = null
  }

  function handleFileChange(file) {
    selectedFile.value = file.raw
    fileList.value = [file]
  }

  function handleFileRemove() {
    selectedFile.value = null
    fileList.value = []
  }

  function prevStep() {
    if (currentStep.value > 0) {
      currentStep.value--
    }
  }

  function nextStep() {
    if (currentStep.value < 3) {
      currentStep.value++
    }
  }

  async function startPreview() {
    if (!selectedFile.value) {
      message.warning('请选择要导入的文件')
      return
    }

    currentStep.value = 1
    previewing.value = true
    previewResult.value = null
    previewProgress.value = { percent: 10, message: '正在上传文件...' }

    let progressInterval = setInterval(() => {
      if (previewProgress.value.percent < 90) {
        previewProgress.value.percent = Math.min(90, previewProgress.value.percent + Math.floor(Math.random() * 10 + 2))
        previewProgress.value.message = '正在解析Excel文件...'
      }
    }, 300)

    try {
      const result = await boService.previewImport(props.objectType, selectedFile.value, {
        conflictStrategy: conflictStrategy.value,
        // [REMOVED v1.2.12] cascade_fields 死参数, 后端不使用
        // [FIX 2026-06-16 BMRD] preview 也必须传 context (version_id / product_id),
        // 否则后端 validate_sheets 不会跳过 product_code/version_code 必填验证
        version_id: props.context?.version_id,
        product_id: props.context?.product_id
      })

      clearInterval(progressInterval)
      previewProgress.value.percent = 100
      previewProgress.value.message = '解析完成'

      if (result.success) {
        previewResult.value = result.data
      } else {
        message.error('数据校验失败', result)
        currentStep.value = 0
      }
    } catch (e) {
      clearInterval(progressInterval)
      message.error('数据校验失败: ' + (e.message || '未知错误'), e)
      currentStep.value = 0
    } finally {
      previewing.value = false
    }
  }

  async function startImport() {
    // [FIX BUG-V039 2026-07-03] context 检查顺序修正 + 范围放宽
    // 原代码: 先切 currentStep=2 (第3步执行导入)，再检查 product_version context，
    //       → context 缺失时用户看到 "进度条 + toast 警告" 同时出现, 体验混乱
    //       → 且不论 multiTypeMode 一律强制要求 product_version context,
    //          但单类型导入后端可从 Excel 层级编码列反向解析 context,
    //          强制要求是过度约束 (与 BUG-V038 导出 "上下文信息 section"
    //          仅在 version_id 存在时展示 是同一个思路, 不应无 context 时强显)
    // 新行为:
    //   1. 检查放在 step 切换前: 缺失时直接 return, 不进入第 3 步
    //   2. 仅在 multiTypeMode=true (多个对象类型级联导入) 要求 product_version context
    //   3. 单类型模式 (multiTypeMode=false) 即使没有 product_version context 也能导入,
    //      后端从 Excel 的 product_code/version_code 列解析顶层
    const hasVersionCtx = Boolean(props.context?.version_id)
    const hasProductCtx = Boolean(props.context?.product_id)
    // 多类型模式 (multiTypeMode=true) 或 props.objectTypes.length > 1
    //   → 必须有至少一个 product_version context 才能锁定级联导入的顶层
    const requiresCtx = Boolean(props.multiTypeMode) ||
                        (Array.isArray(props.objectTypes) && props.objectTypes.length > 1)

    if (requiresCtx && !hasVersionCtx && !hasProductCtx) {
      message.warning(
        '导入多个对象类型时，请先在顶部导航栏选择产品/版本上下文（用于锁定级联导入的顶层范围）'
      )
      return  // 直接返回，保持在第 2 步 (preview) ，不进入第 3 步
    }

    currentStep.value = 2
    importing.value = true
    importResult.value = null
    importProgress.value = 0
    currentTypeName.value = ''
    currentIndex.value = 0
    // [FIX v1.2.12 2026-06-17] totalTypes: 多对象模式用选中数, 单对象模式 = 1
    totalTypes.value = props.multiTypeMode ? selectedMultiTypes.value.length : 1

    try {
      const response = await boService.importDataAsync(
        selectedFile.value,
        conflictStrategy.value,
        {
          version_id: props.context?.version_id,
          product_id: props.context?.product_id
          // [REMOVED v1.2.12] cascade_fields 死参数
        }
      )

      if (!response.success || !response.data?.task_id) {
        importResult.value = {
          success: false,
          errors: [{ message: response.message || '启动导入任务失败' }]
        }
        importing.value = false
        return
      }

      const taskId = response.data.task_id
      // [FR-013] 记住任务标识（run_id 与 task_id 一一对应），供刷新/重开恢复
      saveActiveImport({
        taskId,
        runId: response.data.run_id || null,
        objectType: props.objectType,
        multiTypeMode: Boolean(props.multiTypeMode),
        selectedTypes: [...selectedMultiTypes.value],
        startedAt: Date.now()
      })
      pollImportProgress(taskId)
    } catch (e) {
      importResult.value = {
        success: false,
        errors: [{ message: e.message || '未知错误' }]
      }
      importing.value = false
    }
  }

  async function pollImportProgress(taskId) {
    // [FR-013] 每轮轮询持有一个 token：重置/重新发起/卸载后旧链自动失效；
    //          连续失败 3 次即终止（旧实现 404 会每秒无限重试）。
    const token = ++pollToken
    pollFails = 0

    const schedule = (delay) => {
      if (token !== pollToken) return
      setTimeout(() => {
        if (token === pollToken) poll()
      }, delay)
    }

    const abortWithError = (msg) => {
      importing.value = false
      importResult.value = { success: false, errors: [{ message: msg }] }
      currentStep.value = 3
      // 不可恢复（连续失败）：清标识，避免每次打开对话框都重试同一失效任务
      clearActiveImport()
      message.error(msg)
    }

    const poll = async () => {
      if (token !== pollToken) return
      try {
        const statusRes = await boService.getImportStatus(taskId)
        if (token !== pollToken) return

        if (statusRes.success && statusRes.data) {
          pollFails = 0
          const data = statusRes.data
          importProgress.value = data.progress || 0
          currentTypeName.value = data.current_type_name || ''

          const field = schema.value?.fields?.find(f => f.id === data.current_type)
          currentTypeName.value = field?.name || data.current_type_name || ''

          // [FIX 2026-07-05 T-003] 防御: 跳过行级进度回调的类型级字段覆盖
          //   根因: backend _import_sheet 行级回调硬编码 total_types=0, current_index=0
          //         (L6325-6326 import_export_service.py) 会把外层正确的 1-5 覆盖为 0
          //   策略: total_types === 0 表示是行级进度, 不更新类型级字段
          if (data.total_types && data.total_types > 0) {
            currentIndex.value = data.current_index || 0
          }

          if (data.status === 'completed') {
            const hasErrors = data.result?.errors?.length > 0
            const resultSuccess = data.result?.success !== false && !hasErrors
            importResult.value = {
              success: resultSuccess,
              results: data.result?.results || {},
              errors: data.result?.errors || []
            }
            importing.value = false
            // [NEW v1.2.3 2026-06-17] 切到第 4 步展示详细结果
            currentStep.value = 3
            if (resultSuccess && successCount.value > 0) {
              message.success(`成功导入 ${successCount.value} 条数据`)
            } else if (hasErrors) {
              message.warning(`导入完成，但有 ${data.result.errors.length} 条错误`)
            }
            // [FIX BUG-V044 2026-07-04] importDataAsync 路径没清 list cache,
            //   用户关闭弹窗后 await loadList() 时 BOCrudService 的 query cache 还命中旧数据,
            //   list 显示过期, 必须 F5 整页刷新才看到新数据。
            //   修法: 异步 task 完成时主动清掉 list cache + 触发 coordinator 刷新。
            //   - 多对象模式 (multiTypeMode) 时, 同时清所有选中 types 的 cache
            //   - 单对象模式只清当前 objectType 的 cache
            try {
              if (props.multiTypeMode && selectedMultiTypes.value.length) {
                for (const t of selectedMultiTypes.value) {
                  boService.clearCache(t)
                }
              } else if (props.objectType) {
                boService.clearCache(props.objectType)
              }
            } catch (e) {
              console.warn('[ImportDialog] clearCache failed (non-fatal):', e)
            }
            // [FIX 2026-06-17] 不在此处 emit success，否则父组件会立刻关闭 dialog
            // 用户在第 4 步点"关闭"按钮时再 emit，让用户先看到完整结果
          } else if (data.status === 'failed') {
            importResult.value = {
              success: false,
              errors: [{ message: data.error || '导入失败' }]
            }
            importing.value = false
            currentStep.value = 3
            clearActiveImport()
            message.error(data.error || '导入失败')
          } else {
            schedule(1000)
          }
        } else {
          pollFails += 1
          if (pollFails >= 3) {
            abortWithError('无法获取导入进度，任务可能已过期，请到任务中心查看')
          } else {
            schedule(2000)
          }
        }
      } catch (e) {
        console.error('[ImportDialog] 轮询状态失败:', e)
        pollFails += 1
        if (pollFails >= 3) {
          abortWithError('获取导入进度失败，请稍后到任务中心查看结果')
        } else {
          schedule(2000)
        }
      }
    }

    poll()
  }

  async function downloadTemplate() {
    try {
      const { boService } = await import('@/services/meta/boService')
      const types = props.multiTypeMode && selectedMultiTypes.value.length > 0
        ? [...selectedMultiTypes.value]
        : [props.objectType]
      const result = await boService.downloadTemplate(types[0], { selected_types: types })
      if (result.success) {
        message.success('模板下载成功')
      } else {
        message.error('模板下载失败', result)
      }
    } catch (e) {
      message.error('模板下载失败: ' + e.message, e)
    }
  }

  // [NEW v1.2.32 2026-06-25] 最小化/恢复: 弹窗隐藏到右下角浮动卡片
  function handleDialogUpdate(val) {
    if (!val && isMinimized.value) return  // 最小化导致的隐藏, 不通知父组件
    emit('update:visible', val)
  }

  function minimizeDialog() {
    isMinimized.value = true
  }

  function restoreDialog() {
    isMinimized.value = false
  }

  // 最小化浮动卡片摘要
  // [FIX 2026-06-29] 之前用 importResult.value.totalSuccess/totalFailed 但后端不返这两个字段
  //   导致 mini-float 卡片始终显示 "0 成功 | 0 失败"
  //   修复: 与 dialog 内的 totalCreatedCount/totalFailedCount 一样, 用 Object.values(results).reduce()
  //   聚合各 object_type 的 created/updated/deleted/skipped/failed 真实数据
  const miniSummary = computed(() => {
    if (currentStep.value === 1 && previewResult.value) {
      const errs = previewResult.value.totalErrors ?? 0
      const warns = previewResult.value.totalWarnings ?? 0
      const rows = previewResult.value.totalRows ?? 0
      return { step: '数据校验', detail: `${rows} 行 | ${errs} 错误 | ${warns} 告警` }
    }
    // [FR-013] 导入中最小化：浮卡展示百分比与当前类型
    if (currentStep.value === 2 && importing.value) {
      const pct = Math.round(importProgress.value || 0)
      return {
        step: '导入中',
        detail: `${pct}%${currentTypeName.value ? ' | ' + currentTypeName.value : ' | 处理中...'}`
      }
    }
    // [FR-013] 结果步但无明细（如失败/取消）：浮卡明确展示终态，避免误显"处理中"
    if (currentStep.value === 3 && importResult.value && !importResult.value.results) {
      return {
        step: '导入结果',
        detail: importResult.value.success === false ? '导入失败' : '导入完成'
      }
    }
    if (currentStep.value === 3 && importResult.value?.results) {
      // [FIX] 用与 dialog 一致的 reduce 逻辑计算成功/失败
      //   success = created + updated
      //   failed = failed
      //   skipped = skipped (实际可能就是 0)
      const results = Object.values(importResult.value.results)
      const created = results.reduce((sum, r) => sum + (r.created || 0), 0)
      const updated = results.reduce((sum, r) => sum + (r.updated || 0), 0)
      const failed = results.reduce((sum, r) => sum + (r.failed || 0), 0)
      const skipped = results.reduce((sum, r) => sum + (r.skipped || 0), 0)
      const ok = created + updated
      return { step: '导入结果', detail: `${ok} 成功 | ${failed} 失败 | ${skipped} 跳过` }
    }
    return { step: '导入中', detail: '处理中...' }
  })

  function handleClose() {
    // [v1.2.32] 最小化导致的关闭, 不执行清理, 不通知父组件
    if (isMinimized.value) return
    // [NEW v1.2.3 2026-06-17] 第 4 步点"关闭"时通知父组件导入完成，让父组件刷新列表
    if (currentStep.value === 3 && importResult.value) {
      emit('success', importResult.value)
      // [FR-013] 结果已确认展示，清除可恢复任务标识
      clearActiveImport()
    }
    // [NEW v1.2.32 2026-06-25] 关闭时重置最小化状态
    isMinimized.value = false
    selectedFile.value = null
    // fileList 同时绑定到 el-upload 的 file-list, 置空即清空上传列表展示
    fileList.value = []
    emit('update:visible', false)
    emit('close')
  }

  return {
    // 向导状态
    currentStep,
    isMinimized,
    selectedFile,
    fileList,
    createIfNotExists,
    conflictStrategy,
    previewing,
    previewResult,
    previewProgress,
    importing,
    importResult,
    importProgress,
    currentTypeName,
    currentIndex,
    totalTypes,
    activePreviewSheets,
    activeImportSheets,
    // 结果聚合
    availableMultiTypes,
    selectedMultiTypes,
    objectTypeName,
    dialogTitle,
    totalPreviewRows,
    errorCount,
    hasValidationErrors,
    validationErrors,
    canImport,
    successCount,
    failedCount,
    totalSuccessCount,
    totalCreatedCount,
    totalUpdatedCount,
    totalDeletedCount,
    totalFailedCount,
    totalWarningCount,
    totalSkippedCount,
    hasAnyFailure,
    hasAnyWarning,
    allWarnings,
    pagedErrors,
    pagedWarnings,
    filteredErrors,
    filteredWarnings,
    filterTypeName,
    getErrorTypeName,
    importResultsTable,
    previewSheetsCount,
    previewWarningCount,
    previewSheetGroups,
    hasCascadeFailure,
    cascadeRootTypeName,
    cascadeRootFailed,
    cascadeDependentCount,
    cascadeDependentFailed,
    getTypeErrors,
    getTypeWarnings,
    allSuccesses,
    allSkipped,
    getTypeSuccesses,
    getTypeSkipped,
    COPY_HEADERS,
    escapeTSV,
    rowsToTSV,
    copyRowsToClipboard,
    operationLabel,
    operationTagType,
    handleTypeFilter,
    clearTypeFilter,
    progressColor,
    // 行为
    handleFileChange,
    handleFileRemove,
    prevStep,
    nextStep,
    startPreview,
    startImport,
    downloadTemplate,
    handleDialogUpdate,
    minimizeDialog,
    restoreDialog,
    miniSummary,
    handleClose
  }
}