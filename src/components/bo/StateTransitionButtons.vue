<template>
  <div v-if="availableTransitions.length > 0" class="state-transition-buttons">
    <template v-for="transition in availableTransitions" :key="transition.id">
      <AppButton
        :variant="transition.highlight ? 'primary' : 'secondary'"
        size="sm"
        :disabled="disabled || loading"
        :loading="loading && executingId === transition.id"
        @click="handleTransition(transition)"
      >
        {{ transition.label }}
      </AppButton>
    </template>

    <el-dialog
      v-model="confirmDialogVisible"
      :title="confirmTitle"
      :width="lineField ? '640px' : '400px'"
      :close-on-click-modal="false"
      append-to-body
    >
      <p>{{ confirmMessage }}</p>
      <div v-if="pendingInputFields.length" class="transition-inputs">
        <div
          v-for="field in scalarInputFields"
          :key="field.field"
          class="transition-input"
        >
          <label class="transition-input__label">
            {{ field.label || field.field }}
            <span v-if="field.required" class="transition-input__required">*</span>
          </label>
          <el-input
            v-model="inputValues[field.field]"
            :type="field.type === 'textarea' ? 'textarea' : 'text'"
            :rows="field.type === 'textarea' ? 3 : 1"
            :placeholder="field.placeholder || ''"
            :maxlength="field.max_length || undefined"
          />
        </div>
        <!-- [A4 2026-12-11] 行级实发量录入：不改数字的行按计划量全额发运（短装需显式改数）。 -->
        <div v-if="lineField" class="transition-lines">
          <label class="transition-input__label">{{ lineField.label || '实发数量' }}</label>
          <el-table
            v-loading="lineLoading"
            :data="lineRows"
            size="small"
            max-height="280"
            border
          >
            <el-table-column prop="label" label="行" width="80" />
            <el-table-column label="容器" width="120">
              <template #default="{ row }">{{ row.hu_no || '-' }}</template>
            </el-table-column>
            <el-table-column prop="planned_qty" label="计划量" width="90" />
            <el-table-column label="实发量" width="150">
              <template #default="{ row }">
                <el-input-number
                  v-model="row.shipped_qty"
                  :min="0.01"
                  :max="row.planned_qty"
                  :step="1"
                  :precision="2"
                  size="small"
                  controls-position="right"
                />
              </template>
            </el-table-column>
          </el-table>
          <p v-if="!lineLoading && lineRows.length === 0" class="transition-input__hint">
            没有可发运的行（不改数字则按计划量全额发运）。
          </p>
          <p v-if="lineError" class="transition-input__error">{{ lineError }}</p>
        </div>
        <p v-if="inputError" class="transition-input__error">{{ inputError }}</p>
      </div>
      <template #footer>
        <el-button @click="confirmDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="loading" @click="confirmTransition">
          确定
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, watch } from 'vue'
import { useCrudMessage } from '@/composables/useCrudMessage'
import { apiV1, apiV2 } from '@/utils/httpClient'
import AppButton from '@/components/ui/AppButton/AppButton.vue'

const props = defineProps({
  objectType: {
    type: String,
    required: true
  },
  objectId: {
    type: [Number, String],
    required: true
  },
  stateField: {
    type: String,
    default: 'status'
  },
  size: {
    type: String,
    default: 'small'
  },
  disabled: {
    type: Boolean,
    default: false
  },
  autoLoad: {
    type: Boolean,
    default: true
  }
})

const emit = defineEmits(['success', 'error', 'refresh'])

const message = useCrudMessage()
const loading = ref(false)
const executingId = ref(null)
const confirmDialogVisible = ref(false)
const pendingTransition = ref(null)
const inputValues = ref({})
const inputError = ref('')
const transitions = ref([])
// [A4 2026-12-11] 行级数量录入状态（一次只支持一个 line_quantities 字段）
const lineRows = ref([])
const lineLoading = ref(false)
const lineError = ref('')

const pendingInputFields = computed(() => {
  return pendingTransition.value?.inputFields || []
})

const scalarInputFields = computed(() => {
  return pendingInputFields.value.filter(field => field.type !== 'line_quantities')
})

const lineField = computed(() => {
  return pendingInputFields.value.find(field => field.type === 'line_quantities') || null
})

const availableTransitions = computed(() => {
  return transitions.value.filter(t => t.available && !t.hidden)
})

const confirmTitle = computed(() => {
  return pendingTransition.value?.label || '确认操作'
})

const confirmMessage = computed(() => {
  return pendingTransition.value?.confirmMessage || '确定要执行此操作吗？'
})

const loadTransitions = async () => {
  if (!props.objectType || !props.objectId || props.objectId === 'new') return
  
  loading.value = true
  try {
    const data = await apiV2.get(`/bo/${props.objectType}/${props.objectId}/state_transitions`)
    if (data.success) {
      transitions.value = data.data || []
    }
  } catch (error) {
    console.error('Failed to load state transitions:', error)
  } finally {
    loading.value = false
  }
}

const resetLineRows = () => {
  lineRows.value = []
  lineError.value = ''
  lineLoading.value = false
}

const loadLineQuantities = async (transition) => {
  const field = (transition.inputFields || []).find(item => item.type === 'line_quantities')
  if (!field) return
  const sourceObject = field.source_object
  if (!sourceObject) {
    lineError.value = '未声明行级数量来源对象'
    return
  }
  lineLoading.value = true
  lineError.value = ''
  try {
    const data = await apiV2.get(`/bo/${sourceObject}`, {
      params: {
        [field.parent_field || 'delivery_id']: props.objectId,
        page_size: 200
      }
    })
    const payload = data.data
    const rows = Array.isArray(payload) ? payload : (payload?.items || [])
    const keyField = field.key_field || 'id'
    const qtyField = field.qty_field || 'qty'
    lineRows.value = rows
      .filter(row => row.status !== 'cancelled' && row.status !== 'reversed')
      .map(row => ({
        key: row[keyField],
        label: row[keyField],
        hu_no: row.hu_no || '',
        planned_qty: Number(row[qtyField] ?? 0),
        shipped_qty: Number(row[qtyField] ?? 0)
      }))
  } catch (error) {
    console.error('[StateTransitionButtons] load line quantities failed:', error)
    lineError.value = error.message || '加载交货行失败'
  } finally {
    lineLoading.value = false
  }
}

const handleTransition = async (transition) => {
  inputValues.value = {}
  inputError.value = ''
  resetLineRows()
  if (transition.confirmMessage || (transition.inputFields || []).length) {
    pendingTransition.value = transition
    confirmDialogVisible.value = true
    await loadLineQuantities(transition)
  } else {
    executeTransition(transition)
  }
}

const collectLineQuantities = () => {
  const field = lineField.value
  if (!field) return true
  if (!lineRows.value.length) {
    return true
  }
  for (const row of lineRows.value) {
    const qty = Number(row.shipped_qty)
    if (!Number.isFinite(qty) || qty <= 0) {
      lineError.value = `行 ${row.label} 的实发数量必须大于 0`
      return false
    }
    if (qty > row.planned_qty) {
      lineError.value = `行 ${row.label} 的实发数量不能超过计划量 ${row.planned_qty}`
      return false
    }
    if (row.hu_no && qty !== row.planned_qty) {
      lineError.value = `行 ${row.label} 已装箱（${row.hu_no}），必须整行发运`
      return false
    }
  }
  lineError.value = ''
  inputValues.value[field.field] = lineRows.value.map(row => ({
    line_id: row.key,
    shipped_qty: Number(row.shipped_qty)
  }))
  return true
}

const confirmTransition = () => {
  if (!pendingTransition.value) return
  const missing = (pendingTransition.value.inputFields || []).find(
    field => field.type !== 'line_quantities' && field.required &&
      !String(inputValues.value[field.field] ?? '').trim()
  )
  if (missing) {
    inputError.value = `请填写${missing.label || missing.field}`
    return
  }
  if (!collectLineQuantities()) return
  inputError.value = ''
  executeTransition(pendingTransition.value)
}

const executeTransition = async (transition) => {
  loading.value = true
  executingId.value = transition.id
  confirmDialogVisible.value = false
  
  console.debug('[StateTransitionButtons] executeTransition:', transition)
  
  try {
    // [WO-CLOSURE 2026-11-28] 工单状态迁移只走专用命令入口：
    //   commandEndpoint 由后端 work_order_commands 注册表拼出（bo_api.transitionInfo），
    //   通用 BO 更新写 status 会被 WorkOrderLifecycleGuardInterceptor 拒绝。
    const payload = { [transition.stateField]: transition.toState }
    for (const field of (transition.inputFields || [])) {
      const value = inputValues.value[field.field]
      if (field.type === 'line_quantities') {
        // [A4 2026-12-11] 行级数量以数组原样透传（后端 _prepare_data 会过滤，不落库，
        //   由发货守卫拦截器读取后交给 ship_confirm 行级写 shipped_qty）。
        if (Array.isArray(value) && value.length) {
          payload[field.field] = value
        }
        continue
      }
      if (value !== undefined && value !== null && String(value).trim() !== '') {
        payload[field.field] = String(value).trim()
      }
    }
    let data
    if (props.objectType === 'work_order') {
      if (!transition.commandEndpoint) {
        throw new Error(`工单状态迁移缺少命令入口：${transition.id}`)
      }
      const body = {}
      for (const [key, value] of Object.entries(payload)) {
        if (key !== transition.stateField) body[key] = value
      }
      data = await apiV1.post(transition.commandEndpoint, body)
    } else {
      data = await apiV2.put(
        `/bo/${props.objectType}/${props.objectId}`,
        payload
      )
    }

    if (data.success) {
      // [FIX 2026-06-09] 用 useCrudMessage 替代 ElMessage
      message.stateChanged(transition.label, '数据')
      console.debug('[StateTransitionButtons] emit success and refresh, newStatus:', transition.toState, 'stateField:', transition.stateField)
      const refreshPayload = { newStatus: transition.toState, stateField: transition.stateField }
      console.debug('[StateTransitionButtons] emitting refresh with payload:', refreshPayload)
      emit('success', { transition, result: data, ...refreshPayload })
      emit('refresh', refreshPayload)
      await loadTransitions()
    } else {
      // [Spec 22 2026-09-13] 失败走 stateChangeFailed，自动识别 403 权限拒绝场景
      // ActionPermissionInterceptor 拒绝时，后端 message 含「缺少权限 activate（state_transition: xxx）」
      message.stateChangeFailed(transition.label, data, transition.actionRef || '')
      emit('error', { transition, error: data.message, httpStatus: data.httpStatus })
    }
  } catch (error) {
    // 真正的网络异常（apiV2 不会到这里，network error 走 apiV2 包装）
    console.error('State transition unexpected error:', error)
    message.stateChangeFailed(transition.label, error, transition.actionRef || '')
    emit('error', { transition, error: error.message })
  } finally {
    loading.value = false
    executingId.value = null
    pendingTransition.value = null
  }
}

onMounted(() => {
  if (props.autoLoad) {
    loadTransitions()
  }
})

watch(() => props.objectId, () => {
  if (props.autoLoad) {
    loadTransitions()
  }
})

defineExpose({
  loadTransitions,
  availableTransitions,
  executeTransition
})
</script>

<style scoped>
.state-transition-buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  margin: 0;
  padding: 0;
}

.transition-inputs {
  margin-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.transition-input__label {
  display: block;
  margin-bottom: 4px;
  font-size: 13px;
  color: var(--el-text-color-regular, #606266);
}

.transition-input__required {
  color: var(--el-color-danger, #f56c6c);
  margin-left: 2px;
}

.transition-input__error {
  margin: 0;
  font-size: 12px;
  color: var(--el-color-danger, #f56c6c);
}

.transition-lines {
  margin-top: 4px;
}

.transition-input__hint {
  margin: 6px 0 0;
  font-size: 12px;
  color: var(--el-text-color-secondary, #909399);
}
</style>
