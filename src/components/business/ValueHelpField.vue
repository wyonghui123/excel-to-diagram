<template>
  <div class="value-help-field">
    <template v-if="resultType === 'dropdown'">
      <!-- 单选：使用 filterable 确保 el-select 正确显示选中项的 label
           [FIX 2026-08-30] 单选加 remote + remote-method，与多选行为一致。
           原因: 纯 filterable 是"本地过滤"已加载 options，而打开下拉时仅预加载前
           page_size(200) 条 (id asc)。当目标记录不在前 200 条 (如 orgs 表 200+ 行,
           "供应链云" id=8326) 时，输入搜索词永远查不到 (不发 API 请求)。
           加 remote 后: 输入触发 handleRemoteSearch → 后端 search 命中任意记录。 -->
      <el-select
        v-if="!isMultiple"
        v-model="internalValue"
        filterable
        remote
        :remote-method="handleRemoteSearch"
        :loading="loading"
        :disabled="disabled || !bindingSatisfied"
        :placeholder="placeholder"
        :clearable="true"
        style="width: 100%"
        @update:model-value="handleSelectChange"
        @visible-change="handleDropdownVisible"
      >
        <el-option
          v-for="opt in optionsList"
          :key="opt.value"
          :label="opt.display"
          :value="opt.value"
        />
      </el-select>
      <!-- 多选 -->
      <el-select
        v-else
        v-model="internalValue"
        multiple
        filterable
        remote
        :remote-method="handleRemoteSearch"
        :loading="loading"
        :disabled="disabled || !bindingSatisfied"
        :placeholder="placeholder"
        :clearable="true"
        :collapse-tags="true"
        :collapse-tags-tooltip="true"
        style="width: 100%"
        @update:model-value="handleSelectChange"
        @visible-change="handleDropdownVisible"
      >
        <el-option
          v-for="opt in optionsList"
          :key="opt.value"
          :label="opt.display"
          :value="opt.value"
        />
      </el-select>
    </template>

    <template v-else-if="resultType === 'dialog'">
      <!-- [R21 2026-07-24] tree 模式且层级维度: tooltip 展示完整祖先路径 -->
      <!--   业务背景: service_module 详情页只读态显示"编码 - 名称" -->
      <!--   hover 时显示 "产品 > 版本 > 领域 > 子领域" 提供层级上下文 -->
      <el-tooltip
        v-if="displayMode === 'tree' && hasAncestorPath"
        :content="ancestorPath"
        placement="top"
        :show-after="300"
      >
        <el-input
          :model-value="displayValue"
          :disabled="disabled"
          :placeholder="placeholder"
          readonly
          @click="handleDialogOpen"
          style="width: 100%"
        >
          <template #suffix>
            <el-icon class="vh-search-icon" @click="handleDialogOpen">
              <Search />
            </el-icon>
          </template>
        </el-input>
      </el-tooltip>
      <el-input
        v-else
        :model-value="displayValue"
        :disabled="disabled"
        :placeholder="placeholder"
        readonly
        @click="handleDialogOpen"
        style="width: 100%"
      >
        <template #suffix>
          <el-icon class="vh-search-icon" @click="handleDialogOpen">
            <Search />
          </el-icon>
        </template>
      </el-input>
      <SearchHelpDialog
        v-model:visible="dialogVisible"
        :value-help-config="valueHelpConfig"
        :multiple="isMultiple"
        :selected-value="modelValue"
        :tree-filter-params="treeFilterParams"
        :exclude-ids="excludeIds"
        @confirm="handleDialogConfirm"
      />
    </template>

    <template v-else-if="resultType === 'inline'">
      <el-autocomplete
        :model-value="displayValue"
        :fetch-suggestions="handleAutocomplete"
        :disabled="disabled || !bindingSatisfied"
        :placeholder="placeholder"
        :trigger-on-focus="minSearchLength === 0"
        @select="handleAutocompleteSelect"
        @input="handleAutocompleteInput"
        style="width: 100%"
        popper-class="vh-autocomplete-popper"
      />
    </template>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, nextTick, getCurrentInstance } from 'vue'
import { Search } from '@element-plus/icons-vue'
import { useValueHelp } from '@/composables/useValueHelp'
import { injectVersionContext } from '@/composables/useVersionContext'
import SearchHelpDialog from './SearchHelpDialog.vue'
import { resolveValueHelpSelector, VALUE_HELP_SELECTOR } from '@/constants/valueHelpRegistry'

const props = defineProps({
  modelValue: { type: [String, Number, Array], default: '' },
  valueHelpConfig: { type: Object, required: true },
  disabled: { type: Boolean, default: false },
  placeholder: { type: String, default: '请选择' },
  formValues: { type: Object, default: () => ({}) },
  fieldKey: { type: String, default: '' },
})

const emit = defineEmits(['update:modelValue', 'update:displayValue', 'change', 'out-mapping'])

const instance = getCurrentInstance()

const dialogVisible = ref(false)

const {
  optionsList,
  loading,
  displayValue,
  ancestorPath,
  loadOptions,
  loadOptionsDebounced,
  resolveDisplay,
  validateInput,
  getFilterParams,
  isBindingSatisfied,
  outMappings,
  applyOutMappings,
  saveRecentItem,
} = useValueHelp(props.valueHelpConfig)

const resultType = computed(() => {
  return props.valueHelpConfig?.presentation?.result_type || 'dropdown'
})

// [T5 2026-12-04] 值帮助 selector 唯一真源在 valueHelpRegistry，ValueHelpField 只消费。
// target_bo 解析为 bo_dual 时应由 MetaForm 的注册表分支渲染 BoSelectorDualMode；
// 若仍走到 ValueHelpField，说明调用方绕过了注册表，开发期提示。
const valueHelpSelector = computed(() =>
  resolveValueHelpSelector(props.valueHelpConfig?.source?.target_bo)
)

onMounted(() => {
  if (import.meta.env?.DEV && valueHelpSelector.value === VALUE_HELP_SELECTOR.BO_DUAL) {
    console.warn(
      `[ValueHelpField] target_bo="${props.valueHelpConfig?.source?.target_bo}" 解析为 bo_dual，应经 valueHelpRegistry 选择 selector`
    )
  }
})

// [R21 2026-07-24] tree 模式标识 (用于 tooltip 是否启用)
const displayMode = computed(() => {
  return props.valueHelpConfig?.presentation?.display_mode || ''
})

// [R21 2026-07-24] 是否有祖先路径可展示
//   仅层级维度 (service_module/sub_domain/domain/version/business_object) 且有值时为 true
const hasAncestorPath = computed(() => {
  return Boolean(ancestorPath.value && ancestorPath.value.trim())
})

const isMultiple = computed(() => {
  return props.valueHelpConfig?.behavior?.multiple === true
})

const minSearchLength = computed(() => {
  return props.valueHelpConfig?.behavior?.min_search_length || 0
})

const bindingSatisfied = computed(() => {
  return isBindingSatisfied(props.formValues)
})

// [R21 2026-07-24] tree 模式: 注入版本上下文
//   业务对象模型 context.field = version_id, 版本由全局 useVersionContext 确定
//   优先取 formValues.version_id (表单已填), fallback 到全局版本上下文
const versionCtx = injectVersionContext()
const treeFilterParams = computed(() => {
  const versionId = props.formValues?.version_id ?? versionCtx?.selectedVersionId?.value
  return versionId ? { version_id: versionId } : {}
})

// [FIX 2026-09-05 父组织树状 SearchHelp] 自引用层级防环:
// behavior.exclude_self=true (元数据显式声明, 如 org.parent_id) 时,
// 编辑态把当前记录 id 传给 SearchHelpDialog, 由通用树剪掉 自身+全部子孙。
// 注意: 不能无条件传 formValues.id — manager_id(user 引用) 等跨表引用会误伤同数字 id 的目标记录。
const excludeIds = computed(() => {
  if (props.valueHelpConfig?.behavior?.exclude_self !== true) return []
  const selfId = props.formValues?.id
  return (selfId != null && selfId !== '') ? [Number(selfId)] : []
})

// 关键：先设 null，等 onMounted 后 el-option 渲染完成再设真实值
// 这样 el-select 才能找到匹配的 option 并显示 label
const internalValue = ref(null)

onMounted(async () => {
  // [FIX] 关键：先 await 加载 options，再设 internalValue
  // 这样 el-select 第一次接收 modelValue 时，options 已经在 el-option 中渲染，
  // 能立即匹配到对应 option 并显示 label。
  if (bindingSatisfied.value) {
    const filters = getFilterParams(props.formValues)
    await loadOptions('', { filters, pageSize: 200 })
  }
  await nextTick()
  if (props.modelValue != null && props.modelValue !== '' &&
      !(Array.isArray(props.modelValue) && props.modelValue.length === 0)) {
    internalValue.value = props.modelValue
    // [FIX 2026-06-16] 编辑态预填场景，modelValue 是初始值。
    // 上面 watch(() => props.modelValue) 不带 immediate，不会主动 resolve。
    // 如果 modelValue 对应的 option 不在 optionsList 里（比如 cascade_select 把
    // domain 列表按 version_id=764 过滤了，但 formData 里 source_domain_id=1
    // 属于其他 version），el-select 找不到 option → fallback 显示 "1"。
    // 主动调一次 resolveDisplay，让后端按 value 直接查 id=1 的 name 并填 displayValue。
    resolveDisplay(props.modelValue)
  }
})

watch(() => props.modelValue, (val) => {
  internalValue.value = val
})

// optionsList 异步更新后，重新触发 el-select 匹配
// [FIX] 使用 silentReset 标志，避免在强制重置时不必要地 emit 给父组件
// （原来 set null → set 15 会被父组件捕获，导致 formData 短暂变 null）
let silentReset = false
watch(optionsList, async () => {
  if (internalValue.value != null && internalValue.value !== '') {
    const val = internalValue.value
    silentReset = true
    internalValue.value = null
    await nextTick()
    internalValue.value = val
    await nextTick()
    silentReset = false
  }
}, { deep: true })

watch(() => props.modelValue, (val) => {
  const isEmpty = val === null || val === undefined || val === '' ||
                  (Array.isArray(val) && val.length === 0)
  if (!isEmpty) {
    resolveDisplay(val)
  } else {
    displayValue.value = ''
  }
})

watch(() => {
  const bindings = props.valueHelpConfig?.behavior?.parameter_bindings || []
  return bindings
    .filter(b => b.local_field)
    .map(b => `${b.local_field}=${props.formValues[b.local_field]}`)
    .join('|')
}, async (newKey, oldKey) => {
  if (newKey !== oldKey) {
    optionsList.value = []
    const bindings = props.valueHelpConfig?.behavior?.parameter_bindings || []
    const hasRequiredBinding = bindings.some(b => b.required && b.local_field)
    if (hasRequiredBinding && props.modelValue !== null && props.modelValue !== '' && props.modelValue !== undefined) {
      // [OM-UI-P1] 父字段变化后旧子值可能不再合法：先清空，由新候选集重新选择
      emit('update:modelValue', null)
      emit('update:displayValue', '')
      emit('change', null)
    }
    if (bindingSatisfied.value) {
      const filters = getFilterParams(props.formValues)
      await loadOptions('', { filters })
    }
  }
})

function handleDropdownVisible(visible) {
  if (!visible) return
  if (!bindingSatisfied.value) return
  // dropdown 打开时立即（不防抖）预加载 options，让本地 filterable 有数据可搜
  // 注意：onMounted 时已经预加载，但 dropdown 打开时再保险一次（如 binding 后到时）
  if (optionsList.value.length === 0) {
    const filters = getFilterParams(props.formValues)
    loadOptions('', { filters, pageSize: 200 })
  }
}

function handleRemoteSearch(search) {
  // 远程搜索：用户输入时调用 loadOptions
  if (!bindingSatisfied.value) return
  const filters = getFilterParams(props.formValues)
  loadOptionsDebounced(search, { filters, pageSize: 200 })
}

async function handleSelectChange(val) {
  // [FIX] silentReset 期间的变更不 emit 给父组件（options 异步加载后的强制重置）
  if (silentReset) return
  // 关键：先 await resolveDisplay 获取 display text，然后一起 emit
  // 避免在 formData 变化导致 ValueHelpField 重新挂载后再 emit
  const safeEmit = (event, payload) => {
    if (instance && instance.emit) {
      instance.emit(event, payload)
    } else {
      emit(event, payload)
    }
  }
  // 计算 displayText（不依赖异步）
  let displayText = ''
  if (Array.isArray(val)) {
    displayText = optionsList.value
      .filter(opt => val.includes(opt.value))
      .map(opt => opt.display)
      .join(', ')
  } else {
    const opt = optionsList.value.find(o => o.value === val)
    displayText = opt?.display || ''
    // 同步调用 resolveDisplay 让 optionsList 包含新 option（不 await）
    // 这样即使 VH 被重建，新 VH 也会通过 initial_options 拿到新 display
    if (val != null && val !== '') {
      resolveDisplay(val)
    }
  }
  // 一次 emit 完毕（modelValue + displayValue）
  safeEmit('update:modelValue', val)
  safeEmit('update:displayValue', displayText)
  // 保存到 recent
  if (Array.isArray(val)) {
    val.forEach(v => {
      const opt = optionsList.value.find(o => o.value === v)
      if (opt) saveRecentItem(opt)
    })
  } else {
    const opt = optionsList.value.find(o => o.value === val)
    if (opt) {
      saveRecentItem(opt)
      if (outMappings.value.length > 0) {
        const updates = applyOutMappings(opt, props.formValues)
        if (Object.keys(updates).length > 0) {
          safeEmit('out-mapping', updates)
        }
      }
    }
  }
  safeEmit('change', val)
}

function handleDialogOpen() {
  if (!props.disabled) {
    dialogVisible.value = true
  }
}

function handleDialogConfirm(selection) {
  console.debug('[VHF handleDialogConfirm] selection=', selection, 'outMappings.length=', outMappings.value.length)
  if (isMultiple.value) {
    const values = selection.map(s => s.value)
    emit('update:modelValue', values)
    emit('update:displayValue', selection.map(s => s.display).join(', '))
    selection.forEach(s => saveRecentItem(s))
    emit('change', values)
  } else {
    const val = selection?.value ?? ''
    emit('update:modelValue', val)
    emit('update:displayValue', selection?.display || '')
    if (selection) saveRecentItem(selection)
    emit('change', val)
    if (selection && outMappings.value.length > 0) {
      const updates = applyOutMappings(selection, props.formValues)
      console.debug('[VHF handleDialogConfirm] out-mapping updates=', updates)
      if (Object.keys(updates).length > 0) {
        emit('out-mapping', updates)
      }
    }
  }
}

function handleAutocomplete(query, cb) {
  const filters = getFilterParams(props.formValues)
  loadOptions(query, { filters }).then(() => {
    cb(optionsList.value.map(opt => ({
      value: opt.display,
      item: opt,
    })))
  })
}

function handleAutocompleteSelect(item) {
  emit('update:modelValue', item.item.value)
  emit('update:displayValue', item.item.display)
  saveRecentItem(item.item)
  emit('change', item.item.value)
  if (item.item && outMappings.value.length > 0) {
    const updates = applyOutMappings(item.item, props.formValues)
    if (Object.keys(updates).length > 0) {
      emit('out-mapping', updates)
    }
  }
}

function handleAutocompleteInput(val) {
  if (!val) {
    emit('update:modelValue', '')
    emit('update:displayValue', '')
    emit('change', '')
  }
}
</script>

<style scoped>
.value-help-field {
  width: 100%;
  min-width: 0;
}
.vh-search-icon {
  cursor: pointer;
}
</style>
