import { ref, computed, watch } from 'vue'

/**
 * [T14 拆分] ImportDialog 预览/导入结果展示逻辑（纯搬移自组件 script setup）。
 */
export function useImportResults({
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
}) {
  // ===== 原 645-1139 行内容逐字粘贴于此 =====
const availableMultiTypes = computed(() => {
  // [FIX v1.2.18 2026-06-20] 优先用 objectTypeLabelsMap (从 /meta/objects API 加载的中文名),
  // 兼容 props.objectTypeLabels (父组件传入), 最后 fallback 到 type id
  // 否则 annotation 等类型会显示原始 id 而不是 "备注信息"
  return props.objectTypes
    .filter(t => t && typeof t === 'string')
    .map(t => ({
      value: t,
      label: objectTypeLabelsMap.value?.[t] || props.objectTypeLabels?.[t] || t
    }))
})

const selectedMultiTypes = ref([])

const objectTypeName = computed(() => {
  if (!schema.value) return props.objectType

  const fields = schema.value.fields || []
  const field = fields.find(f => f.id === props.objectType)
  return field?.name || schema.value.name || props.objectType
})

// [REMOVED v1.2.12 2026-06-17] selectedCascadeFields: 死代码 (cascadeChain 已删)

const dialogTitle = computed(() => {
  const titles = ['\u5bfc\u5165\u6570\u636e', '\u6570\u636e\u6821\u9a8c',
    '\u6267\u884c\u5bfc\u5165', '\u5bfc\u5165\u7ed3\u679c']
  return titles[currentStep.value] || '导入数据'
})

const totalPreviewRows = computed(() => {
  if (!previewResult.value?.sheets) return 0
  return previewResult.value.sheets.reduce((sum, sheet) => sum + (sheet.row_count || sheet.rows || 0), 0)
})

const errorCount = computed(() => {
  const errors = previewResult.value?.validation?.errors ||
                  previewResult.value?.errors ||
                  []
  return errors.length
})

const hasValidationErrors = computed(() => errorCount.value > 0)

const validationErrors = computed(() => {
  const errors = previewResult.value?.validation?.errors ||
                  previewResult.value?.errors ||
                  []
  return errors.slice(0, 20).map((err, index) => ({
    row: err.row || err.line || index + 1,
    sheet: err.sheet || err.table || '-',
    field: err.field || err.column || '-',
    value: err.value || err.input || '-',
    message: err.error || err.message || String(err)
  }))
})

const canImport = computed(() => {
  return previewResult.value && totalPreviewRows.value > 0
})

const successCount = computed(() => {
  if (!importResult.value?.results) return 0
  let count = 0
  Object.values(importResult.value.results).forEach(r => {
    count += (r.success || r.created || r.updated || 0)
  })
  return count
})

const failedCount = computed(() => {
  if (!importResult.value?.results) return 0
  let count = 0
  Object.values(importResult.value.results).forEach(r => {
    count += (r.failed || 0)
  })
  return count
})

// [NEW v1.2.3 2026-06-17] 第四步统计 computed
const totalSuccessCount = computed(() => {
  if (!importResult.value?.results) return 0
  return Object.values(importResult.value.results).reduce((sum, r) => sum + (r.success || 0), 0)
})

const totalCreatedCount = computed(() => {
  if (!importResult.value?.results) return 0
  return Object.values(importResult.value.results).reduce((sum, r) => sum + (r.created || 0), 0)
})

const totalUpdatedCount = computed(() => {
  if (!importResult.value?.results) return 0
  return Object.values(importResult.value.results).reduce((sum, r) => sum + (r.updated || 0), 0)
})

const totalDeletedCount = computed(() => {
  if (!importResult.value?.results) return 0
  return Object.values(importResult.value.results).reduce((sum, r) => sum + (r.deleted || 0), 0)
})

const totalFailedCount = computed(() => {
  if (!importResult.value?.results) return 0
  return Object.values(importResult.value.results).reduce((sum, r) => sum + (r.failed || 0), 0)
})

const totalWarningCount = computed(() => {
  if (!importResult.value?.results) return 0
  return Object.values(importResult.value.results).reduce((sum, r) => sum + ((r.warnings || []).length), 0)
})

const hasAnyFailure = computed(() => totalFailedCount.value > 0)
const hasAnyWarning = computed(() => totalWarningCount.value > 0)

// 收集所有 warnings（按对象类型聚合）
const allWarnings = computed(() => {
  if (!importResult.value?.results) return []
  const result = []
  Object.entries(importResult.value.results).forEach(([type, r]) => {
    if (r.warnings && Array.isArray(r.warnings)) {
      r.warnings.forEach(w => result.push({ ...w, object_type: type }))
    }
  })
  return result
})

// [NEW v1.2.3 2026-06-17] 分页数据
const pagedErrors = computed(() => {
  const all = filteredErrors.value
  const start = (errorsCurrentPage.value - 1) * errorsPageSize.value
  return all.slice(start, start + errorsPageSize.value).map((e, i) => ({
    ...e,
    key: `err-${errorsCurrentPage.value}-${i}-${e.row || 0}-${e.object_type || ''}`
  }))
})

const pagedWarnings = computed(() => {
  const all = filteredWarnings.value
  const start = (warningsCurrentPage.value - 1) * warningsPageSize.value
  return all.slice(start, start + warningsPageSize.value).map((w, i) => ({
    ...w,
    key: `warn-${warningsCurrentPage.value}-${i}-${w.row || 0}-${w.object_type || ''}`
  }))
})

// [NEW v1.2.3 2026-06-17] 按对象类型过滤后的 errors / warnings
const filteredErrors = computed(() => {
  const all = importResult.value?.errors || []
  if (!filterType.value) return all
  return all.filter(e => e.object_type === filterType.value)
})

const filteredWarnings = computed(() => {
  if (!filterType.value) return allWarnings.value
  return allWarnings.value.filter(w => w.object_type === filterType.value)
})

// 过滤时自动回到第 1 页
watch(filterType, () => {
  errorsCurrentPage.value = 1
  warningsCurrentPage.value = 1
})

// 过滤模式下显示的类型名
const filterTypeName = computed(() => {
  if (!filterType.value) return ''
  return objectTypeLabelsMap.value?.[filterType.value]
    || props.objectTypeLabels?.[filterType.value]
    || filterType.value
})

// 错误对象类型名称映射 (失败明细)
// 优先用 objectTypeLabelsMap (从 /meta/objects API 加载), props 兜底
const getErrorTypeName = (ot) => {
  return objectTypeLabelsMap.value?.[ot] || props.objectTypeLabels?.[ot] || ot
}

const importResultsTable = computed(() => {
  if (!importResult.value?.results) return []
  // [FIX v1.2.18h 2026-06-20] 按 props.objectTypes 顺序排序 (hierarchy 顺序),
  // 而不是依赖 Object.entries 的字典序 (annotation 会排在第一, 颠倒顺序)
  const typeOrder = props.objectTypes || []
  const ordered = []
  // 先按 props.objectTypes 顺序填入
  for (const t of typeOrder) {
    if (importResult.value.results[t]) {
      ordered.push([t, importResult.value.results[t]])
    }
  }
  // 再填入未在 typeOrder 里的 (防御)
  for (const [t, r] of Object.entries(importResult.value.results)) {
    if (!typeOrder.includes(t)) {
      ordered.push([t, r])
    }
  }
  return ordered.map(([type, result]) => {
    // [FIX 2026-06-17] 用 objectTypeLabelsMap 拿中文名，schema.fields 是字段不是对象类型
    const displayName = objectTypeLabelsMap.value?.[type] || props.objectTypeLabels?.[type] || type
    // [FIX v1.2.18 2026-06-20] 成功数 = created + updated + deleted + skipped (移除独立 skip tab)
    const successCount = (result.created || 0) + (result.updated || 0) + (result.deleted || 0) + (result.skipped || 0)
    return {
      type: displayName,
      typeId: type,  // 保留 id 用于调试
      created: result.created || 0,
      updated: result.updated || 0,
      deleted: result.deleted || 0,
      skipped: result.skipped || 0,
      failed: result.failed || 0,
      successCount,
      warning: (result.warnings || []).length,
      // [FIX v1.2.18] 默认 tab: 优先失败 > 成功(含跳过) > 告警
      activeTab: (result.failed || 0) > 0 ? 'errors' : (successCount > 0 ? 'success' : (((result.warnings || []).length > 0) ? 'warnings' : 'success'))
    }
  })
})

// [NEW v1.2.12 2026-06-19] Step 2: 数据表数
const previewSheetsCount = computed(() => {
  return previewResult.value?.sheets?.length || 0
})

// [NEW v1.2.12 2026-06-19] Step 2: 告警数 (从 previewResult.validation.warnings 提取)
const previewWarningCount = computed(() => {
  const warnings = previewResult.value?.validation?.warnings ||
                    previewResult.value?.warnings ||
                    []
  return warnings.length
})

// [NEW v1.2.12 2026-06-19] Step 2: 按 Sheet 分组 (每个 sheet 含 errors/warnings 列表)
const previewSheetGroups = computed(() => {
  const sheets = previewResult.value?.sheets || []
  const allErrors = previewResult.value?.validation?.errors ||
                    previewResult.value?.errors ||
                    []
  const allWarnings = previewResult.value?.validation?.warnings ||
                      previewResult.value?.warnings ||
                      []
  // [FIX v1.2.18h 2026-06-20] 按 props.objectTypes (hierarchy 顺序) 排序 sheets,
  // 保证与 Excel sheet 顺序一致: domain → sub_domain → service_module → business_object → relationship → annotation
  const typeOrder = props.objectTypes || []
  const ordered = []
  for (const t of typeOrder) {
    const s = sheets.find(sheet => sheet.object_type === t)
    if (s) ordered.push(s)
  }
  for (const s of sheets) {
    if (!ordered.includes(s)) ordered.push(s)
  }
  return ordered.map(sheet => {
    const name = sheet.name || sheet.sheet || '-'
    const errors = allErrors.filter(e => (e.sheet || e.table) === name)
    const warnings = allWarnings.filter(w => (w.sheet || w.table) === name)
    return {
      name,
      rowCount: sheet.row_count || sheet.rows || 0,
      errorCount: errors.length,
      warningCount: warnings.length,
      errors: errors.map((err, i) => ({
        row: err.row || err.line || i + 1,
        // [FIX v1.2.18f] 操作模式字段 (来自后端 validation errors[].operation)
        operation: err.operation || '-',
        field: err.field || err.column || '-',
        value: err.value || err.input || '-',
        message: err.error || err.message || String(err)
      })),
      warnings: warnings.map((warn, i) => ({
        row: warn.row || warn.line || i + 1,
        operation: warn.operation || '-',
        field: warn.field || warn.column || '-',
        value: warn.value || warn.input || '-',
        message: warn.error || warn.message || String(warn)
      })),
      activeTab: errors.length > 0 ? 'errors' : (warnings.length > 0 ? 'warnings' : 'errors')
    }
  })
})

// [NEW v1.2.12 2026-06-19] Step 4: 跳过数 (累计)
const totalSkippedCount = computed(() => {
  if (!importResult.value?.results) return 0
  return Object.values(importResult.value.results).reduce((sum, r) => sum + (r.skipped || 0), 0)
})

// [NEW v1.2.12 2026-06-19] Step 4: 级联失败检测
// 场景: business_object 失败时, downstream (relationship/annotation) 也会失败
const hasCascadeFailure = computed(() => {
  const results = importResult.value?.results
  if (!results) return false
  const root = results.business_object
  if (!root || (root.failed || 0) === 0) return false
  // 检查下游对象类型 (relationship / annotation) 是否也全部失败
  const downstream = ['relationship', 'annotation']
  const failedDownstream = downstream.filter(t => {
    const r = results[t]
    return r && (r.failed || 0) > 0
  })
  return failedDownstream.length > 0
})

const cascadeRootTypeName = computed(() => {
  return objectTypeLabelsMap.value?.business_object || props.objectTypeLabels?.business_object || 'business_object'
})

const cascadeRootFailed = computed(() => {
  return importResult.value?.results?.business_object?.failed || 0
})

const cascadeDependentCount = computed(() => {
  const results = importResult.value?.results
  if (!results) return 0
  return ['relationship', 'annotation'].filter(t => {
    const r = results[t]
    return r && (r.failed || 0) > 0
  }).length
})

const cascadeDependentFailed = computed(() => {
  const results = importResult.value?.results
  if (!results) return 0
  return ['relationship', 'annotation'].reduce((sum, t) => {
    const r = results[t]
    return sum + (r?.failed || 0)
  }, 0)
})

// [NEW v1.2.12 2026-06-19] Step 4: 按对象类型获取 errors/warnings
function getTypeErrors(typeId) {
  return (importResult.value?.errors || []).filter(e => e.object_type === typeId)
}

function getTypeWarnings(typeId) {
  return allWarnings.value.filter(w => w.object_type === typeId)
}

// [NEW v1.2.13 2026-06-19] Step 4: 按对象类型获取成功/跳过的明细
// 成功 = created + updated + deleted (不包括 skipped)
const allSuccesses = computed(() => {
  if (!importResult.value?.results) return []
  const result = []
  Object.entries(importResult.value.results).forEach(([type, r]) => {
    // 从 importResult.successes 收集 (后端如果有)
    if (r.successes && Array.isArray(r.successes)) {
      r.successes.forEach(s => result.push({ ...s, object_type: type }))
    }
    // 或者从 errors/successes 区分
  })
  // 兜底: 如果没有 successes 列表, 不显示具体行
  return result
})

const allSkipped = computed(() => {
  if (!importResult.value?.results) return []
  const result = []
  Object.entries(importResult.value.results).forEach(([type, r]) => {
    if (r.skipped_items && Array.isArray(r.skipped_items)) {
      r.skipped_items.forEach(s => result.push({ ...s, object_type: type }))
    }
  })
  return result
})

function getTypeSuccesses(typeId) {
  return allSuccesses.value.filter(s => s.object_type === typeId)
}

function getTypeSkipped(typeId) {
  return allSkipped.value.filter(s => s.object_type === typeId)
}

// [NEW v1.2.12 2026-06-19] 默认展开第一个有问题的 sheet
watch(previewSheetGroups, (groups) => {
  if (groups.length > 0 && activePreviewSheets.value.length === 0) {
    const first = groups.find(g => g.errorCount > 0 || g.warningCount > 0) || groups[0]
    activePreviewSheets.value = [first.name]
  }
}, { immediate: true })

watch(importResultsTable, (rows) => {
  if (rows.length > 0 && activeImportSheets.value.length === 0) {
    const first = rows.find(r => r.failed > 0 || r.warning > 0) || rows[0]
    activeImportSheets.value = [first.typeId]
  }
}, { immediate: true })

// [NEW v1.2.31 2026-06-25] 一键复制明细到剪贴板 (TSV 格式, Excel 可直接粘贴)
const COPY_HEADERS = {
  previewError: [
    { prop: 'row', label: '行号' },
    { prop: 'field', label: '字段' },
    { prop: 'value', label: '值' },
    { prop: 'message', label: '错误信息' }
  ],
  previewWarning: [
    { prop: 'row', label: '行号' },
    { prop: 'field', label: '字段' },
    { prop: 'value', label: '值' },
    { prop: 'message', label: '告警信息' }
  ],
  importSuccess: [
    { prop: 'row', label: '行号' },
    { prop: 'operation', label: '操作' },
    { prop: 'code', label: '业务编码' },
    { prop: 'name', label: '名称' }
  ],
  importError: [
    { prop: 'row', label: '行号' },
    { prop: 'operation', label: '操作' },
    { prop: 'field', label: '字段' },
    { prop: 'message', label: '错误信息' }
  ],
  importWarning: [
    { prop: 'row', label: '行号' },
    { prop: 'operation', label: '操作' },
    { prop: 'field', label: '字段' },
    { prop: 'message', label: '告警信息' }
  ],
  importSkipped: [
    { prop: 'row', label: '行号' },
    { prop: 'operation', label: '操作' },
    { prop: 'code', label: '业务编码' },
    { prop: 'name', label: '名称' }
  ]
}

function escapeTSV(val) {
  const s = String(val ?? '')
  if (s.includes('\t') || s.includes('\n') || s.includes('"')) {
    return '"' + s.replace(/"/g, '""') + '"'
  }
  return s
}

function rowsToTSV(rows, headers) {
  const headerLine = headers.map(h => escapeTSV(h.label)).join('\t')
  const dataLines = rows.map(row =>
    headers.map(h => escapeTSV(row[h.prop])).join('\t')
  )
  return [headerLine, ...dataLines].join('\n')
}

async function copyRowsToClipboard(rows, headers) {
  if (!rows || rows.length === 0) return
  const tsv = rowsToTSV(rows, headers)
  try {
    await navigator.clipboard.writeText(tsv)
    message.success(`已复制 ${rows.length} 条记录到剪贴板，可粘贴到 Excel`)
  } catch {
    // fallback for non-secure contexts
    const textarea = document.createElement('textarea')
    textarea.value = tsv
    textarea.style.position = 'fixed'
    textarea.style.opacity = '0'
    document.body.appendChild(textarea)
    textarea.select()
    try {
      document.execCommand('copy')
      message.success(`已复制 ${rows.length} 条记录到剪贴板，可粘贴到 Excel`)
    } catch {
      message.error('复制失败，请手动选择表格内容复制')
    }
    document.body.removeChild(textarea)
  }
}

// 操作模式映射
function operationLabel(op) {
  const map = { create: '新增', update: '更新', delete: '删除', skip: '跳过', upsert: 'upsert' }
  return map[op] || (op || '-')
}

function operationTagType(op) {
  const map = { create: 'success', update: 'primary', delete: 'info', skip: 'warning', upsert: 'primary' }
  return map[op] || ''
}

// [NEW v1.2.3 2026-06-17] 切换对象类型过滤
function handleTypeFilter(row) {
  if (!row?.typeId) return
  // 同一行再次点击 = 取消过滤
  if (filterType.value === row.typeId) {
    filterType.value = null
  } else {
    filterType.value = row.typeId
  }
}

function clearTypeFilter() {
  filterType.value = null
}

const progressColor = computed(() => {
  if (importProgress.value < 50) return 'var(--yonyou-orange-600, #ea580c)'
  if (importProgress.value < 80) return 'var(--el-color-warning, #e6a23c)'
  return 'var(--el-color-success, #67c23a)'
})

  return {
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
  }
}
