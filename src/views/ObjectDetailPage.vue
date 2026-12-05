<template>
  <div class="object-detail-page" tabindex="-1" ref="pageRef">
    <div class="object-detail-page__content">
      <div class="odp-title-bar">
        <div class="odp-title-bar__left">
          <button class="odp-back-link" @click="handleClose">
            <AppIcon name="arrow-left" size="sm" />
            <span>返回</span>
          </button>
          <span class="odp-title-bar__sep"></span>
          <span class="odp-title-bar__title">{{ displayTitle }}</span>
        </div>
        <div class="odp-title-bar__right">
          <div
            v-if="(detailPageRef?.visibleActions || []).length > 0"
            class="odp-action-group"
          >
            <AppButton
              v-for="act in (detailPageRef?.visibleActions || [])"
              :key="act.key"
              :variant="act.variant || 'secondary'"
              size="sm"
              class="odp-action-btn"
              @click="detailPageRef?.handleObjectPageAction({ action: act })"
            >
              {{ act.label }}
            </AppButton>
          </div>
          <span
            v-if="(detailPageRef?.visibleActions || []).length > 0 && objectType && id && id !== 'new'"
            class="odp-group-sep"
            aria-hidden="true"
          ></span>
          <PrintPanel
            v-if="objectType && id && id !== 'new'"
            :object-type="objectType"
            :doc-id="id"
            :type-id="loadedRecord?.document_type_id"
          />
          <div
            v-if="objectType && id && id !== 'new'"
            class="odp-state-transitions"
          >
            <StateTransitionButtons
              :object-type="objectType"
              :object-id="id"
              size="small"
              @success="handleStateTransitionSuccess"
            />
          </div>
        </div>
      </div>

      <!-- [T11 2026-11-19] 统一交付时间线：节点与按钮全部来自后端契约 -->
      <div v-if="isDeliveryObject && id && id !== 'new'" class="odp-milestones">
        <MilestoneTimeline :object-type="objectType" :object-id="id" />
      </div>

      <!--
        [FIX 2026-06-18] v-if 用 detailPageEverMounted 标记，避免 app 顶部 tab 切走时 unmount
          原因：原本 v-if="objectType && (id || mode === 'add')" 会在 route 变化
          (objectType 变 undefined) 时 unmount DetailPage，再切回时 remount，
          丢失 internalEditing 等所有内部状态。
          修复：onMounted 设置 detailPageEverMounted=true，v-if 用这个标记；
          ObjectDetailPage 自身被 keep-alive 缓存，detailPageEverMounted 不会重置，
          因此切走再切回 DetailPage 不会被销毁。
      -->
      <DetailPage
        v-if="detailPageEverMounted"
        ref="detailPageRef"
        :key="detailPageMountKey"
        :object-type="objectType"
        :id="id || (mode === 'add' ? 'new' : null)"
        :mode="mode"
        :standalone="true"
        :hide-header="true"
        :status-field="statusField"
        :status-map="statusMap"
        :readonly="readonly"
        :show-delete="showDelete"
        :show-history="showHistory"
        @close="handleClose"
        @delete="handleDelete"
        @loaded="handleDataLoaded"
        @saved="handleSaved"
      >
        <!-- Role permission config panel -->
        <!-- [v44 FIX 2026-08-27] 传入 :editing 与角色整体编辑态联动
             根因：DetailPage internalEditing 已 expose（line 1584），但此处从未传递，
             导致「基本信息」等 section 可编辑，而权限面板永远 readonly -->
        <template #section-permissions="{ data }">
          <PermissionConfigPanel
            :permission-set-id="data?.id || id"
            :permission-set="data"
            :editing="detailPageRef?.internalEditing === true"
            :flush-on-exit="true"
            :show-ps-source="isNonPermissionSetObject"
            @saved="handleRefresh"
          />
        </template>

        <!-- 供应商寻源：谈判报价对比（仅 supplier_negotiation 生效） -->
        <template #section-bid_comparison="{ data }">
          <BidComparison
            v-if="objectType === 'supplier_negotiation' && id && id !== 'new'"
            :negotiation-id="Number(id)"
            :negotiation="data"
            @updated="handleRefresh"
          />
        </template>
      </DetailPage>

      <!-- 电子签署：按 scenes[].business_object 动态挂载，非签署 BO 不渲染 -->
      <SignatureRequestPanel
        v-if="detailPageEverMounted && objectType && id && id !== 'new'"
        :object-type="objectType"
        :object-id="id"
      />

      <div v-else-if="!detailPageEverMounted" class="odp-empty">
        <AppIcon name="warning" size="32" />
        <div class="odp-empty__title">缺少参数</div>
        <div class="odp-empty__desc">对象类型或ID无效</div>
        <AppButton variant="primary" size="sm" @click="handleClose">返回</AppButton>
      </div>
    </div>

    <Teleport to="body">
      <div v-if="showConfirmDialog" class="odp-confirm-overlay" @click.self="cancelClose">
        <div class="odp-confirm-dialog">
          <div class="odp-confirm-dialog__header">
            <AppIcon name="warning" size="20" class="odp-confirm-dialog__icon" />
            <span>关闭页面</span>
          </div>
          <div class="odp-confirm-dialog__body">
            当前页面有未保存的修改，确定要离开吗？
          </div>
          <div class="odp-confirm-dialog__footer">
            <button class="odp-btn odp-btn--secondary" @click="cancelClose">继续编辑</button>
            <button class="odp-btn odp-btn--primary" @click="confirmClose">离开</button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<script setup>
import { ref, computed, watch, provide, inject, onMounted, onUnmounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useTabStore } from '@/stores/tabStore'
import DetailPage from '@/components/business/DetailPage/DetailPage.vue'
import { AppButton, AppIcon } from '@/components/common'
import PermissionConfigPanel from '@/components/business/security/PermissionConfigPanel.vue'
import BidComparison from '@/components/business/ObjectPage/BidComparison.vue'
import StateTransitionButtons from '@/components/bo/StateTransitionButtons.vue'
import MilestoneTimeline from '@/components/bo/MilestoneTimeline.vue'
import PrintPanel from '@/components/print/PrintPanel.vue'
import SignatureRequestPanel from '@/views/signature/components/SignatureRequestPanel.vue'
import metaService from '@/services/meta/metaService'
import { resolveDetailPath } from '@/router/detailPathResolver'
import { objectTypeService } from '@/services/meta/objectTypeService'

defineOptions({ name: 'ObjectDetail' })
import { useFieldPolicy } from '@/composables/useFieldPolicy'  // [DECORATIVE] [NEW] v1.3 / FR-6.1

const emit = defineEmits(['refresh'])

const router = useRouter()
const route = useRoute()
const tabStore = useTabStore()
const pageRef = ref(null)
const detailPageRef = ref(null)

// [FIX BUG-V015b 2026-06-26] 注入 refreshCoordinator 用于保存后通知 list 刷新
// 原 BUG: GenericObjectList 没 provide, 所以这里 inject 是 null,
//        需要靠 window 事件总线兜底 (MetaListPage 监听 CustomEvent).
const coordinator = inject('refreshCoordinator', null)

// [FIX 2026-06-18] 关键修复：objectType/id 缓存上次的有效值
//   原因：app 顶部 tab 切走时，route.params.objectType/id 变 undefined，
//   切回时变回原值。如果直接用 computed 传给 DetailPage，watch 会把
//   "undefined → 'product'" 判断为"切到不同对象"，导致 internalEditing 重置。
//
//   修复：route 切走时 objectType 变 undefined 不向下传；用 lastValidObjectType
//   缓存上次的有效值，DetailPage 的 props 保持稳定，状态完整保留。
//   真正"切到不同对象"靠 effectiveObjectType !== lastValidObjectType 判断。
const rawObjectType = computed(() => route.params.objectType)
const rawId = computed(() => route.params.id)
const lastValidObjectType = ref(null)
const lastValidId = ref(null)
watch([rawObjectType, rawId], ([newType, newId]) => {
  // [BUG-V037 cherry-pick 2026-07-03] 跨对象切换时立即同步 lastValidObjectType
  //   例: /detail/user/123 → /detail/user_group?mode=add
  //     - rawId=undefined (URL 无 id 段), 当前 watch 不刷新 lastValidObjectType
  //     - 旧: objectType='user' (缓存), id='123' (缓存), 表现为显示"新建用户(123)"
  //   修复: rawObjectType 切到不同有效对象立即同步 lastValidObjectType;
  //         add 模式 (newId=undefined) 同时清空 lastValidId 防止 id 缓存污染;
  //         tab 切走 (newType=undefined) 不进任何分支, 保护缓存 (2026-06-18 v1 fix).
  //   来源: feat/annotation-category-filter @ 797edb8
  //   验证: Vue reactive simulation 49/49 通过
  if (newType && newType !== lastValidObjectType.value) {
    lastValidObjectType.value = newType
    if (!newId) lastValidId.value = null
  }
  if (newType && newId) {
    lastValidObjectType.value = newType
    lastValidId.value = newId
  }
}, { immediate: true })
const objectType = computed(() => lastValidObjectType.value || rawObjectType.value)
// [T11 2026-11-19] 统一交付对象 / 台账行显示里程碑时间线（后端派生）
const isDeliveryObject = computed(() =>
  ['delivery', 'delivery_ledger'].includes(objectType.value))
// [FIX v2b 2026-06-29] mode='add' 时强制 id='new' (而不是 lastValidId 缓存的 id)
//   例: 用户从 DEMOPROD (id=533) 详情回 list → 点"新建"
//     URL=/detail/product?mode=add, lastValidId='533' (详情缓存), rawId=undefined
//     旧 id = lastValidId.value || rawId.value = '533'
//     → DetailPage 收到 id='533', mode='add' → 进入"新建"模式但加载 533 数据 → 显示 DEMOPROD 预填 (错)
//   修复: queryMode='add' 时, id 必须是 'new' (告诉 DetailPage 这是新建)
//         id='new' → DetailPage 不 fetch 533 数据 → 表单空白 (对)
const id = computed(() => {
  if (rawMode.value === 'add') return 'new'
  return lastValidId.value || rawId.value
})
// [FIX 2026-06-18] mode 也需要缓存：add 模式下 route.query.mode='add'，
//   切走时 query 清空 → mode 退到 'view'，切回时又变 'add'，触发
//   DetailPage watch 的 "same object mode change" 分支走
//   `data.value = {}` 清空用户已填表单。
//   修复：用 lastValidMode 缓存，route 抖动时 mode 保持稳定。
const rawMode = computed(() => route.query.mode)
const lastValidMode = ref(null)
watch(rawMode, (newMode) => {
  if (newMode) {
    lastValidMode.value = newMode
  }
}, { immediate: true })
// [FIX v2 2026-06-29] 进有效 id 时强制 'view', 即使 lastValidMode='add' (新建失败场景)
// 例: 用户在 /detail/product?mode=add 失败 → 回 list → 进 DEMOPROD (id=533)
//   - lastValidMode='add' (新建缓存), rawMode=undefined (URL 无 ?mode=)
//   - 不强制 view → mode='add' → DetailPage 进入"新建"模式但有 id → 显示空表单 (错)
//   - 强制 view → mode='view' → DetailPage 正常加载 533 详情 (对)
const mode = computed(() => {
  const currentId = lastValidId.value || rawId.value
  const queryMode = rawMode.value
  if (currentId && currentId !== 'new' && !queryMode) {
    return 'view'
  }
  return lastValidMode.value || queryMode || 'view'
})
// [FIX 2026-06-29] detailPageMountKey 用 objectType+id+mode 派生, 切不同对象/模式时强制 remount DetailPage
//   之前用 ref(0) 常量, 配合 detailPageEverMounted=true, keep-alive + 永远同 key → DetailPage 永不重建
//   导致: 用户从 TTT01 失败回滚 → 进 DEMOPROD 详情 → 仍显示 TTT01 数据 (内部 data 缓存)
//   必须 refresh 才能看到 DEMOPROD
//   修复: key 包含 objectType+id+mode, 切不同对象/模式 → key 变 → Vue 强制重建 → 加载新 data
//   副作用: internalEditing 等状态会重置 (用户期望: 进新对象就该重置, 所以正确)
//   注意: route params 变化 (undefined → 有效 → undefined) 不会触发此 key 变 (因为 lastValid 缓存)
//         只在 newType&&newId 都有效时才更新 key, 切走不更新
//   [FIX v3 2026-06-29] key 加入 mode, 确保 view→add 切换时强制 remount
//     - 之前: DEMOPROD 详情 (product-533) → 新建 (product-533) 同 key → 组件复用 → 表单残留 DEMOPROD 数据
//     - 修复后: DEMOPROD 详情 (product-533-view) → 新建 (product-533-add) key 不同 → 强制重建 → 空白表单
const detailPageMountKey = computed(() => {
  const t = lastValidObjectType.value || rawObjectType.value
  const i = lastValidId.value || rawId.value
  if (!t || !i) return 0
  const m = mode.value
  return `${t}-${i}-${m}`
})
// [FIX 2026-06-18] 首次 mount 后设为 true，v-if 用这个标记
//   目的：ObjectDetailPage 被 keep-alive 缓存，detailPageEverMounted 不会重置，
//   保证切走再切回时 DetailPage 不被销毁
const detailPageEverMounted = ref(false)

const entityMeta = ref(null)

// [DECORATIVE] [NEW] v1.3 / FR-6.1: 字段策略
const { autoLoad: autoLoadPolicies } = useFieldPolicy(
  computed(() => entityMeta.value),
  computed(() => [])
)

const STATUS_FIELD_CANDIDATES = ['status', 'is_active', 'state', 'enabled', 'active']

const statusField = computed(() => {
  if (!entityMeta.value?.fields) return null
  for (const candidate of STATUS_FIELD_CANDIDATES) {
    const found = entityMeta.value.fields.find(f =>
      (f.id || f.name) === candidate || f.semantics?.status === true
    )
    if (found) return found.id || found.name
  }
  return null
})

const statusMap = computed(() => {
  if (!entityMeta.value?.fields || !statusField.value) {
    const defaultMap = {
      'active': { label: '启用', type: 'success' },
      'inactive': { label: '禁用', type: 'danger' },
      'pending': { label: '待审核', type: 'warning' }
    }
    return defaultMap
  }
  const field = entityMeta.value.fields.find(f => (f.id || f.name) === statusField.value)
  if (field?.enum_values?.length) {
    const map = {}
    field.enum_values.forEach(ev => {
      map[ev.value] = { label: ev.label || ev.name, type: ev.type || ev.style || 'default' }
    })
    return map
  }
  return {
    'active': { label: '启用', type: 'success' },
    'inactive': { label: '禁用', type: 'danger' },
    'pending': { label: '待审核', type: 'warning' }
  }
})

const readonly = computed(() => route.query.readonly === 'true')
const showDelete = computed(() => route.query.showDelete !== 'false')
const showHistory = computed(() => route.query.showHistory !== 'false')

// [Spec 21 PM 反馈 2026-09-12] 非 permission_set 对象（如 organization / role / user）的详情页
// 复用 PermissionConfigPanel 显示「权限预览」tab 时，应该显示「来源权限集」列：
//   - 这些场景是跨权限集聚合视图，列出每个资源/动作来自哪些权限集
//   - 让用户清楚「为什么这个角色能访问」/「这个组织的权限构成」
// permission_set 自己的详情页保持不显示（避免误读为可按权限集配置）
const isNonPermissionSetObject = computed(() => objectType.value !== 'permission_set')

const pageTitle = computed(() => {
  if (!objectType.value) return '对象详情'
  const metaName = entityMeta.value?.name || entityMeta.value?.label
  const displayName = metaName || objectTypeService.getLabel(objectType.value)
  if (mode.value === 'add') return `新建${displayName}`
  return `${displayName}详情`
})

const objectName = ref('')
// 打印接入点按 `(bo_code, header 类型)` 匹配；类型 id 来自详情数据 document_type_id
const loadedRecord = ref(null)
watch(() => id.value, () => { loadedRecord.value = null })
// [FIX 2026-06-29] mode='add' 时不拼接 objectName，避免从详情页切回新建时显示旧产品名
const displayTitle = computed(() => {
  if (mode.value === 'add') return pageTitle.value
  return objectName.value ? `${pageTitle.value} ${objectName.value}` : pageTitle.value
})

const dirty = ref(false)
const showConfirmDialog = ref(false)
let pendingCloseAction = null

provide('detailPageDirty', {
  isDirty: () => dirty.value,
  setDirty: (value) => { dirty.value = !!value }
})

function getPrimaryNameField() {
  if (entityMeta.value?.display_name_field) return entityMeta.value.display_name_field
  return null
}

function handleDataLoaded(data) {
  if (!data) return
  loadedRecord.value = data
  const primary = getPrimaryNameField()
  const nameFields = primary ? [primary] : ['name', 'username', 'title', 'code', 'label']
  for (const field of nameFields) {
    if (data[field]) {
      objectName.value = data[field]
      break
    }
  }
  updateTabLabel()
}

function handleSaved(savedData) {
  if (mode.value === 'add' && savedData?.id) {
    const listConfig = entityMeta.value?.ui_view_config?.list
    const newPath = resolveDetailPath(objectType.value, savedData.id, { detailPath: listConfig?.detail_path })
    const oldTabId = route.path
    tabStore.replaceTabId(oldTabId, newPath, newPath)

    // [FIX BUG-V015a 2026-06-26] 保存后从 add 模式切到 view 模式
    // 原 BUG:
    //   lastValidMode 缓存 'add' 模式,URL 从 /detail/product?mode=add 变 /detail/product/520 后,
    //   `route.query.mode` 不再有 'add',但 lastValidMode 仍是 'add' → mode 计算属性继续返回 'add'
    //   → DetailPage 仍然处于 internalEditing=true (表单态), 不重新 fetchData,
    //   "基本信息"区域显示空白空表单.
    // 修复:
    //   1) 重置 lastValidMode 为 'view', 让 mode 立刻退到 view 模式
    //   2) DetailPage 的 watch 会看到 mode 从 'add' 变 'view', 但 id 从 undefined 变 '520'
    //      → 进入 "newObject !== oldObject" 分支, 重新 fetchData 加载详情数据
    //   3) 详情页从"新建空表单"无缝切到"520 的浏览态"
    lastValidMode.value = 'view'
    lastValidId.value = savedData.id
    detailPageMountKey.value++  // 强制 remount DetailPage, 避免残留 add 模式的 form data

    // [FIX BUG-V015b 2026-06-26] 同步通知 list 刷新
    // 原 BUG:
    //   ObjectDetailPage 是独立全屏页面, 不在 MetaListPage 的 drawer 里.
    //   MetaListPage 缓存 + keep-alive, onActivated 不自动刷新 (SAP Fiori 风格).
    //   GenericObjectList 没 provide refreshCoordinator, 所以即使 boService.create
    //   调用 _coordinator?.refreshAll() 也是空操作.
    //   结果: 保存成功回到 list 后, 列表里看不到新增的数据 (需手动刷新整个浏览器).
    // 修复: 直接从 coordinator 列表里 trigger, 包含 GenericObjectList 的 MetaListPage.
    if (coordinator && typeof coordinator.refreshAll === 'function') {
      coordinator.refreshAll().catch(err => console.warn('[BUG-V015b] refreshAll failed:', err))
    } else {
      // 兼容路径: 从顶层 store / 全局事件总线触发
      try {
        window.dispatchEvent(new CustomEvent('excel-diagram:list-refresh', {
          detail: { objectType: objectType.value, action: 'create', id: savedData.id }
        }))
      } catch (e) {
        console.warn('[BUG-V015b] window event dispatch failed:', e)
      }
    }

    router.replace({ path: newPath }).catch(() => {})
  }
  // [FIX V015d 2026-07-10] edit 模式保存后也通知 list 刷新
  // 原 BUG:
  //   handleSaved 只在 mode === 'add' 分支里 dispatch 'excel-diagram:list-refresh' 事件.
  //   edit 模式保存后回到 list (e.g. 用户组编辑名称/描述), list 完全不知道要刷新,
  //   看到的还是缓存的旧数据. 必须手动 Ctrl+Shift+R 硬刷新整个浏览器才能看到变更.
  //   复现: /detail/user_group/<id> 改 name/description 保存 → 返回 list → 仍是旧值.
  // 修复: 移出 add 分支, edit/add 都 dispatch 事件 (action='update' | 'create').
  //       MetaListPage._windowEventHandler 已匹配 objectType, list 会 forceRefresh.
  //       add 分支仍保留 (因为有 coordinator.refreshAll() 兜底).
  try {
    window.dispatchEvent(new CustomEvent('excel-diagram:list-refresh', {
      detail: { objectType: objectType.value, action: mode.value === 'add' ? 'create' : 'update', id: savedData?.id }
    }))
  } catch (e) {
    console.warn('[BUG-V015d] window event dispatch failed:', e)
  }
}

function handleClose() {
  if (dirty.value) {
    pendingCloseAction = doClose
    showConfirmDialog.value = true
  } else {
    doClose()
  }
}

function confirmClose() {
  showConfirmDialog.value = false
  dirty.value = false
  if (pendingCloseAction) {
    pendingCloseAction()
    pendingCloseAction = null
  }
}

function cancelClose() {
  showConfirmDialog.value = false
  pendingCloseAction = null
}

function doClose() {
  const tabId = route.path
  const currentTab = tabStore.tabs.find(t => t.id === tabId)
  const sourceTabId = currentTab?.meta?.sourceTabId

  tabStore.closeTab(tabId)

  const remaining = tabStore.tabs
  if (remaining.length === 0) {
    router.push('/')
    return
  }

  if (sourceTabId) {
    const sourceTab = remaining.find(t => t.id === sourceTabId)
    if (sourceTab) {
      tabStore.switchTab(sourceTabId)
      router.push(sourceTab.path || sourceTab.id)
      return
    }
  }

  const activeTab = remaining.find(t => t.id === tabStore.activeTabId)
  if (activeTab) {
    router.push(activeTab.path || activeTab.id)
  } else if (remaining.length > 0) {
    const lastTab = remaining[remaining.length - 1]
    router.push(lastTab.path || lastTab.id)
  } else {
    router.push('/')
  }
}

function handleRefresh() {
  // [FIX 2026-06-18] PermissionConfigPanel saved 后强制 remount DetailPage
  //   用作 mount key，递增触发组件重建 (注意：必须用 :key 才生效)
  detailPageMountKey.value++
}

function handleDelete() {
  handleClose()
}

function handleStateTransitionSuccess({ newStatus, stateField }) {
  console.debug('[ObjectDetailPage] handleStateTransitionSuccess called', { newStatus, stateField }, 'detailPageRef:', !!detailPageRef.value)
  // 直接调用 DetailPage.handleRefresh，传入新状态
  // DetailPage 内部会直接更新 data.status = newStatus，无需 remount
  if (detailPageRef.value?.handleRefresh) {
    detailPageRef.value.handleRefresh({ newStatus, stateField })
  } else {
    console.warn('[ObjectDetailPage] detailPageRef.handleRefresh not available')
  }
}

function handleKeydown(e) {
  if (e.key === 'Escape') {
    handleClose()
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
  pageRef.value?.focus()
  loadEntityMeta()
  // [FIX 2026-06-18] 首次 mount 后设置 detailPageEverMounted=true
  //   之后 ObjectDetailPage 被 keep-alive 缓存，这个 ref 不会重置，
  //   保证切走再切回时 v-if=true，DetailPage 不被销毁
  detailPageEverMounted.value = true
})

onUnmounted(() => {
  window.removeEventListener('keydown', handleKeydown)
})

watch(objectType, () => {
  loadEntityMeta()
})

async function loadEntityMeta() {
  if (!objectType.value) return
  try {
    const result = await metaService.getUIConfig(objectType.value)
    if (result.success && result.data) {
      entityMeta.value = result.data
      updateTabLabel()
    } else {
      entityMeta.value = result.data || result
    }
  } catch (e) {
    console.warn('Failed to load entity meta for', objectType.value, e)
  }
  // [DECORATIVE] [NEW] v1.3 / FR-6.1: 激活 field-policies API
  if (objectType.value && autoLoadPolicies) {
    autoLoadPolicies(objectType.value, 'read').catch(e => {
      console.warn('[ObjectDetailPage] autoLoad field-policies failed:', e)
    })
  }
}

function updateTabLabel() {
  const tab = tabStore.tabs.find(t => t.id === route.path)
  if (!tab) return
  const newLabel = objectName.value ? `${pageTitle.value} ${objectName.value}` : pageTitle.value
  if (tab.label !== newLabel) {
    tabStore.updateTabLabel(tab.id, newLabel)
  }
}
</script>

<style scoped lang="scss">
.object-detail-page {
  height: 100%;
  display: flex;
  flex-direction: column;
  background-color: var(--color-bg-page);
  outline: none;
}

.object-detail-page__content {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.odp-milestones {
  padding: 8px var(--spacing-md) 0;
  flex-shrink: 0;
}

.odp-title-bar {
  display: flex;
  align-items: center;
  // 窄屏下标题与右侧动作按钮争宽会把标题压成单字竖排：允许换行，
  // 空间不足时右侧按钮组整体落到第二行（右对齐）。
  flex-wrap: wrap;
  row-gap: 8px;
  padding: 8px var(--spacing-md);
  flex-shrink: 0;

  &__left {
    display: flex;
    align-items: center;
    gap: 8px;
    // flex-basis 既决定标题的起始宽度，也是换行门槛：
    // 200 + 右侧按钮实测 214 > 容器可用宽度时触发换行。
    flex: 1 1 200px;
    min-width: 0;
  }

  &__sep {
    width: 1px;
    height: 14px;
    background: var(--color-border);
    flex-shrink: 0;
  }

  // 长名称（如「身份档案（对外）详情 深圳前海数科股份有限公司」）在窄屏下
  // 若允许换行会被 flex 压成单字竖排，故固定单行 + 省略号（同 PageShell）
  &__title {
    font-size: 14px;
    font-weight: 600;
    color: var(--color-text-primary);
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  &__right {
    display: flex;
    align-items: center;
    gap: 12px;
    // 换到第二行后仍按内容宽右对齐；动作按钮很多时允许内部再换行，避免溢出
    flex-wrap: wrap;
    row-gap: 8px;
    max-width: 100%;
    flex: 0 0 auto;
    margin-left: auto;
  }
}

/* [FIX 2026-09-13] group 化:
     1) odp-action-group (编辑/删除) 与 odp-state-transitions (停用/锁定/冻结)
        各包成独立 flex container, 组内 gap 8px (按钮紧凑)
     2) 中间用 odp-group-sep 1px×16px 竖线分隔, 加 margin: 0 8px
     3) odp-state-transitions 内部 button 强制跟 odp-action-btn 同 size/padding
*/
.odp-action-group {
  display: flex;
  align-items: center;
  gap: 8px;
}

.odp-state-transitions {
  display: flex;
  align-items: center;
}

.odp-state-transitions :deep(.state-transition-buttons) {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.odp-state-transitions :deep(.state-transition-buttons .el-button) {
  height: 24px;
  padding: 0 11px;
  font-size: 12px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: var(--el-border-radius-base);
}

.odp-state-transitions :deep(.state-transition-buttons .el-button + .el-button) {
  margin-left: 0;  /* 覆盖 Element Plus 默认 ml, 用 gap 完全控制 */
}

.odp-action-btn :deep(.el-button) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.odp-group-sep {
  display: inline-block;
  width: 2px;
  height: 22px;
  background: var(--color-border, #a1a1aa);
  border-radius: 1px;
  margin: 0 12px;
  flex-shrink: 0;
}

.odp-back-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 8px;
  font-size: 13px;
  color: var(--color-text-secondary);
  background: transparent;
  border: none;
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: all 0.15s ease;
  white-space: nowrap;
  flex-shrink: 0;

  &:hover {
    color: var(--color-primary);
    background: var(--color-bg-tertiary);
  }

  &:active {
    color: var(--color-primary-hover);
  }
}

.odp-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--spacing-sm);
  padding: 60px var(--spacing-lg);
  color: var(--color-text-secondary);

  &__title {
    font-size: 15px;
    font-weight: 600;
    color: var(--color-text-primary);
  }

  &__desc {
    font-size: 13px;
    color: var(--color-text-tertiary);
  }
}

.odp-confirm-overlay {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background: rgba(0, 0, 0, 0.45);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: var(--z-index-tour);
}

.odp-confirm-dialog {
  background: var(--color-bg-container);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-lg);
  min-width: 360px;
  max-width: 480px;
  overflow: hidden;

  &__header {
    display: flex;
    align-items: center;
    gap: var(--spacing-sm);
    padding: var(--spacing-md) var(--spacing-lg);
    font-size: 15px;
    font-weight: 600;
    color: var(--color-text-primary);
    border-bottom: 1px solid var(--color-border);
  }

  &__icon {
    color: var(--color-warning);
  }

  &__body {
    padding: var(--spacing-lg);
    font-size: 14px;
    color: var(--color-text-secondary);
    line-height: 1.6;
  }

  &__footer {
    display: flex;
    justify-content: flex-end;
    gap: var(--spacing-sm);
    padding: var(--spacing-sm) var(--spacing-lg) var(--spacing-md);
    border-top: 1px solid var(--color-border);
  }
}

.odp-btn {
  padding: 6px 16px;
  font-size: 13px;
  font-weight: 500;
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: all 0.15s ease;
  border: 1px solid transparent;

  &--secondary {
    color: var(--color-text-primary);
    background: var(--color-bg-tertiary);
    border-color: var(--color-border);

    &:hover {
      background: var(--color-bg-secondary);
    }
  }

  &--primary {
    color: #fff;
    background: var(--color-primary);
    &:hover {
      opacity: 0.9;
    }
  }
}
</style>
