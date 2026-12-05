<template>
  <MetaListPage
    v-if="objectType && hasRealObjectId"
    :ref="setMetaListRef"
    object-type="annotation"
    :display-mode="'embedded'"
    :columns-override="props.section.columns || null"
    :options="annotationOptions"
    :toolbar-actions-override="annotationToolbarActions"
    :enable-auto-crud="false"
    :enable-detail="false"
    :row-actions-override="annotationRowActions"
    @action="handleAnnotationAction($event)"
    @toolbar-action="handleToolbarAction($event)"
  />
  <MetaDialog
    :visible="annotationFormVisible"
    :meta="annotationMeta"
    :entity-data="annotationEntityData"
    :saving="annotationSaving"
    :z-index="9990"
    @close="handleAnnotationDialogClose"
    @save="handleAnnotationSave"
    @update:visible="annotationFormVisible = $event"
  />
</template>

<script setup>
/**
 * [拆分 2026-12-05] AssociationSection 的备注（annotation）分支。
 * 纯搬移自父组件，行为不变：列表取数 / 新增 / 编辑 / 删除 / 分类加载。
 */
import { ref, computed, shallowRef, inject, onMounted } from 'vue'
import MetaListPage from '../MetaListPage/MetaListPage.vue'
import MetaDialog from '../MetaDialog.vue'
import { CATEGORY_CONFIG } from '@/platform/diagram/annotation.js'
import * as annotationService from '@/services/meta/annotationService'
import EnumService from '@/services/meta/enumService'
import { useCrudMessage } from '@/composables/useCrudMessage'

const props = defineProps({
  section: {
    type: Object,
    required: true
  },
  objectType: {
    type: String,
    default: null
  },
  objectId: {
    type: [String, Number],
    default: null
  }
})

const emit = defineEmits(['refresh'])

const message = useCrudMessage()

const hasRealObjectId = computed(() => {
  const id = props.objectId
  if (id == null || id === '' || id === 'new') return false
  const numId = Number(id)
  return !isNaN(numId) && numId > 0
})

const registerMetaListRef = inject('registerMetaListRef', null)
const metaListRef = shallowRef(null)

function setMetaListRef(el) {
  if (el && metaListRef.value !== el) {
    metaListRef.value = el
    registerMetaListRef?.(props.section.key, el)
  }
}

const annotationFetcher = computed(() => {
  return async (queryParams) => {
    const { page = 1, pageSize = props.section.pageSize || 10 } = queryParams || {}
    try {
      const result = await annotationService.queryAnnotations({
        target_type: props.objectType,
        target_id: props.objectId,
        page,
        page_size: pageSize
      })
      if (result.success) {
        const data = result.data?.data || result.data || []
        const total = result.data?.total ?? result.total ?? data.length
        return { success: true, data: { items: Array.isArray(data) ? data : [], total } }
      }
      return { success: false, message: result.message || '获取备注失败', data: { items: [], total: 0 } }
    } catch (e) {
      console.error('[AssociationSection] Failed to fetch annotations:', e)
      return { success: false, message: e.message, data: { items: [], total: 0 } }
    }
  }
})

const annotationOptions = computed(() => ({
  autoLoad: true,
  pageSize: props.section.pageSize || 10,
  fetcher: annotationFetcher.value
}))

const annotationRowActions = computed(() => [
  { key: 'annotation-edit', label: '编辑', type: 'primary' },
  { key: 'annotation-delete', label: '删除', type: 'danger' }
])

const annotationToolbarActions = computed(() => {
  if (!hasRealObjectId.value) return []
  const hasCreateAction = props.section.actions?.some(a => (typeof a === 'string' ? a : a.key) === 'create')
  if (!hasCreateAction) return []
  return [{
    key: 'create',
    label: '添加备注',
    variant: 'primary'
  }]
})

function handleToolbarAction(action) {
  if (action.key === 'create') {
    handleAnnotationCreate()
  }
}

async function handleAnnotationAction({ action, row }) {
  const actionKey = action?.key || action
  try {
    if (actionKey === 'annotation-edit') {
      handleAnnotationEdit(row)
    } else if (actionKey === 'annotation-delete') {
      await handleAnnotationDelete(row)
    }
  } catch (e) {
    console.error('[AssociationSection] Annotation action failed:', e)
    message.error(e?.message || '关联操作失败', e)
  }
}

const defaultCategories = [
  { code: 'important', name: '重要' },
  { code: 'warning', name: '警告' },
  { code: 'info', name: '信息' },
  { code: 'tip', name: '提示' }
]

const annotationCategories = ref([...defaultCategories])
const annotationFormVisible = ref(false)
const annotationEditingId = ref(null)
const annotationEntityData = ref(null)
const annotationSaving = ref(false)

const annotationMeta = computed(() => ({
  label: '备注',
  fields: [
    {
      key: 'category',
      label: '分类',
      type: 'select',
      required: true,
      defaultValue: annotationCategories.value.length > 0 ? annotationCategories.value[0].code : '',
      options: annotationCategories.value.map(c => ({ label: c.name, value: c.code }))
    },
    {
      key: 'content',
      label: '内容',
      type: 'textarea',
      required: true,
      placeholder: '请输入备注内容...'
    }
  ]
}))

let categoriesLoaded = false

async function loadAnnotationCategories() {
  console.log('[AssociationSection] loadAnnotationCategories START')
  // [FIX 2026-06-29] 始终调用 API, 不依赖缓存
  //   之前: categoriesLoaded 模块级共享, 第一次失败后即使再打开也不会重试
  //   弹窗可能保持默认 4 个 (defaultCategories), 即使数据库有 6 个
  // [FIX-2 2026-06-29 v2] EnumService._extractValuesArray 递归找数组 (兼容双层包装)
  try {
    const items = await EnumService.loadOptions('annotation_category', {
      useHighSpeedEndpoint: false,
      cache: false,
      throwError: false
    })
    if (items && items.length > 0) {
      annotationCategories.value = items.map(item => {
        const config = CATEGORY_CONFIG[item.value]
        return {
          code: item.value,
          name: config ? config.label : item.label
        }
      })
      categoriesLoaded = true
    }
  } catch {
    // 失败时保持默认 4 个 (annotationCategories.value 初始化时已是 defaultCategories)
    categoriesLoaded = false
  }
}

async function handleAnnotationCreate() {
  await loadAnnotationCategories()
  annotationEditingId.value = null
  annotationEntityData.value = null
  annotationFormVisible.value = true
}

async function handleAnnotationEdit(row) {
  await loadAnnotationCategories()
  annotationEditingId.value = row.id
  annotationEntityData.value = {
    category: row.category || '',
    content: row.content || ''
  }
  annotationFormVisible.value = true
}

function handleAnnotationDialogClose() {
  annotationFormVisible.value = false
  annotationEditingId.value = null
  annotationEntityData.value = null
}

async function handleAnnotationSave(formData) {
  annotationSaving.value = true
  try {
    let result
    if (annotationEditingId.value) {
      result = await annotationService.updateAnnotation(annotationEditingId.value, {
        category: formData.category,
        content: formData.content
      })
    } else {
      result = await annotationService.createAnnotation({
        target_type: props.objectType,
        target_id: props.objectId,
        category: formData.category,
        content: formData.content
      })
    }
    if (!result.success) throw new Error(result.message)
    message.success(annotationEditingId.value ? '备注已更新' : '备注已添加')
    annotationFormVisible.value = false
    refresh()
    emit('refresh')
  } catch (e) {
    const backendMsg = e?.message || ''
    if (backendMsg && backendMsg !== 'undefined') {
      message.error(backendMsg)
    } else {
      message.saveFailed('备注')
    }
  } finally {
    annotationSaving.value = false
  }
}

async function handleAnnotationDelete(row) {
  const result = await annotationService.deleteAnnotation(row.id)
  if (result.success) {
    message.success('备注已删除')
    refresh()
  } else {
    const backendMsg = result?.message || ''
    if (backendMsg && backendMsg !== 'undefined') {
      message.error(backendMsg)
    } else {
      message.error('删除备注失败')
    }
  }
}

function refresh() {
  metaListRef.value?.refresh?.()
}

onMounted(() => {
  loadAnnotationCategories()
})

defineExpose({ refresh })
</script>