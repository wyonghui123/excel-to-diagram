<template>
  <el-dialog
    :model-value="modelValue"
    :title="config?.label || '新建'"
    width="640"
    :close-on-click-overlay="false"
    destroy-on-close
    @update:model-value="(v) => emit('update:modelValue', v)"
  >
    <div class="cwd">
      <el-steps :active="step - 1" finish-status="success" simple>
        <el-step title="基本信息" />
        <el-step title="明细" />
        <el-step title="确认草稿" />
      </el-steps>

      <div v-if="step === 1" class="cwd-body">
        <el-form label-position="top" @submit.prevent>
          <el-form-item
            v-for="field in fields"
            :key="field.field"
            :label="field.label || field.field"
            :required="!!field.required"
          >
            <el-date-picker
              v-if="field.type === 'date'"
              v-model="header[field.field]"
              type="date"
              value-format="YYYY-MM-DD"
              :placeholder="field.placeholder || '请选择日期'"
              style="width: 100%"
            />
            <el-input-number
              v-else-if="field.type === 'number'"
              v-model="header[field.field]"
              :controls="false"
              :placeholder="field.placeholder || ''"
              style="width: 100%"
            />
            <el-input
              v-else
              v-model="header[field.field]"
              :type="field.type === 'textarea' ? 'textarea' : 'text'"
              :rows="field.rows || 3"
              :placeholder="field.placeholder || ''"
            />
          </el-form-item>
        </el-form>
      </div>

      <div v-else-if="step === 2" class="cwd-body">
        <template v-if="itemsConfig">
          <el-form label-position="top" @submit.prevent>
            <div class="cwd-item-form">
              <el-form-item
                v-for="field in itemsConfig.itemFields"
                :key="field.field"
                :label="field.label || field.field"
                :required="!!field.required"
              >
                <el-date-picker
                  v-if="field.type === 'date'"
                  v-model="itemDraft[field.field]"
                  type="date"
                  value-format="YYYY-MM-DD"
                  :placeholder="field.placeholder || '请选择日期'"
                  style="width: 100%"
                />
                <el-input-number
                  v-else-if="field.type === 'number'"
                  v-model="itemDraft[field.field]"
                  :controls="false"
                  :placeholder="field.placeholder || ''"
                  style="width: 100%"
                />
                <el-input
                  v-else
                  v-model="itemDraft[field.field]"
                  :type="field.type === 'textarea' ? 'textarea' : 'text'"
                  :rows="field.rows || 2"
                  :placeholder="field.placeholder || ''"
                />
              </el-form-item>
            </div>
            <el-button type="primary" plain size="small" @click="addItem">
              {{ itemsConfig.addLabel }}
            </el-button>
          </el-form>
          <p v-if="error" class="cwd-error">{{ error }}</p>
          <el-table v-if="items.length" :data="items" size="small" border>
            <el-table-column
              v-for="field in itemsConfig.itemFields"
              :key="field.field"
              :label="field.label || field.field"
              min-width="100"
              show-overflow-tooltip
            >
              <template #default="{ row }">
                {{ formatCell(row[field.field]) }}
              </template>
            </el-table-column>
            <el-table-column label="操作" width="80">
              <template #default="{ $index }">
                <el-button link type="danger" size="small" @click="removeItem($index)">移除</el-button>
              </template>
            </el-table-column>
          </el-table>
          <el-empty v-else :description="`暂无${itemsConfig.label}`" :image-size="50" />
        </template>
        <el-empty v-else description="无需填写明细" :image-size="50" />
      </div>

      <div v-else class="cwd-body">
        <el-descriptions :column="2" border size="small">
          <el-descriptions-item
            v-for="field in fields"
            :key="field.field"
            :label="field.label || field.field"
          >
            {{ formatCell(header[field.field]) }}
          </el-descriptions-item>
        </el-descriptions>
        <div v-if="itemsConfig" class="cwd-confirm-items">
          <div class="cwd-confirm-title">{{ itemsConfig.label }}（{{ items.length }}）</div>
          <el-table v-if="items.length" :data="items" size="small" border>
            <el-table-column
              v-for="field in itemsConfig.itemFields"
              :key="field.field"
              :label="field.label || field.field"
              min-width="100"
              show-overflow-tooltip
            >
              <template #default="{ row }">{{ formatCell(row[field.field]) }}</template>
            </el-table-column>
          </el-table>
        </div>
        <p v-if="error" class="cwd-error">{{ error }}</p>
      </div>
    </div>

    <template #footer>
      <el-button @click="close">取消</el-button>
      <el-button v-if="step > 1" @click="step -= 1">上一步</el-button>
      <el-button v-if="step < 3" type="primary" @click="nextStep">下一步</el-button>
      <el-button v-else type="primary" :loading="saving" @click="save">保存草稿</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
/**
 * CreateWizardDialog — 通用 3 步创建向导（[OM-UI-P3 2026-12-19]）。
 *
 * 全部步骤/字段/明细声明来自 hub.view_context.wizard；写入口复用 action_runtime，
 * 不包含任何领域字面量（无对象名/接口硬编码）。
 */
import { ref, reactive, computed, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useBoAction } from '@/composables/useBoAction'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  config: { type: Object, default: null }
})
const emit = defineEmits(['update:modelValue', 'saved'])

const step = ref(1)
const saving = ref(false)
const error = ref('')
const header = reactive({})
const itemDraft = reactive({})
const items = ref([])

const fields = computed(() => props.config?.fields || [])
const itemsConfig = computed(() => props.config?.items || null)

function initState() {
  step.value = 1
  error.value = ''
  saving.value = false
  items.value = []
  Object.keys(header).forEach((k) => delete header[k])
  Object.keys(itemDraft).forEach((k) => delete itemDraft[k])
  fields.value.forEach((field) => {
    if (field.default !== undefined) header[field.field] = field.default
    else header[field.field] = field.type === 'number' ? null : ''
  })
  ;(itemsConfig.value?.itemFields || []).forEach((field) => {
    if (field.default !== undefined) itemDraft[field.field] = field.default
    else itemDraft[field.field] = field.type === 'number' ? null : ''
  })
}

watch(() => props.modelValue, (visible) => {
  if (visible) initState()
})

function formatCell(value) {
  if (value === null || value === undefined || value === '') return '-'
  return String(value)
}

function validateFields(defs, values, prefix = '') {
  const missing = defs.find((field) => (
    field.required && !String(values[field.field] ?? '').trim()
  ))
  if (missing) {
    error.value = `请填写${prefix}${missing.label || missing.field}`
    return false
  }
  return true
}

function nextStep() {
  error.value = ''
  if (step.value === 1) {
    if (!validateFields(fields.value, header)) return
    step.value = 2
    return
  }
  if (step.value === 2) {
    const minItems = itemsConfig.value?.minItems || 0
    if (items.value.length < minItems) {
      error.value = `请至少添加 ${minItems} 条${itemsConfig.value?.label || '明细'}`
      return
    }
    step.value = 3
  }
}

function addItem() {
  error.value = ''
  if (!itemsConfig.value) return
  if (!validateFields(itemsConfig.value.itemFields, itemDraft, '明细：')) return
  const copy = {}
  itemsConfig.value.itemFields.forEach((field) => {
    copy[field.field] = itemDraft[field.field]
  })
  items.value.push(copy)
  itemsConfig.value.itemFields.forEach((field) => {
    itemDraft[field.field] = field.type === 'number' ? null : (field.default ?? '')
  })
}

function removeItem(index) {
  items.value.splice(index, 1)
}

function close() {
  if (saving.value) return
  emit('update:modelValue', false)
}

async function save() {
  error.value = ''
  if (!validateFields(fields.value, header)) {
    step.value = 1
    return
  }
  saving.value = true
  try {
    const payload = { ...header }
    if (itemsConfig.value) payload.items = items.value.map((item) => ({ ...item }))
    const { call } = useBoAction()
    const result = await call(props.config.action, payload)
    if (result && result.success === false) {
      error.value = result.message || '保存失败'
      return
    }
    ElMessage.success(result?.message || props.config.successMessage || '保存成功')
    emit('saved', result)
    emit('update:modelValue', false)
  } catch (e) {
    error.value = String(e?.message || e)
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.cwd {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.cwd-body {
  min-height: 220px;
}
.cwd-item-form {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 12px;
}
.cwd-error {
  margin: 8px 0 0;
  color: var(--color-danger, #d93025);
  font-size: 13px;
}
.cwd-confirm-items {
  margin-top: 14px;
}
.cwd-confirm-title {
  margin-bottom: 6px;
  font-weight: 600;
}
</style>
