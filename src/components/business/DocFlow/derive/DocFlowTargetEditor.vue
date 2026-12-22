<template>
  <div class="doc-flow-target-editor" data-test="target-editor" :data-mode="mode">
    <div v-if="headFields.length" class="doc-flow-target-editor__section" data-test="target-head-section">
      <h6 class="doc-flow-target-editor__title">目标头字段</h6>
      <div class="doc-flow-target-editor__fields">
        <label
          v-for="field in headFields"
          :key="field.field"
          class="doc-flow-target-editor__field"
          :data-field="field.field"
        >
          <span>
            {{ field.label || field.field }}
            <em v-if="field.required" class="doc-flow-target-editor__required">*</em>
          </span>
          <input
            v-if="isFieldEditable(field)"
            :type="inputType(field)"
            :value="local[field.field] ?? ''"
            :data-test="`head-field-${field.field}`"
            @input="onInput(field, $event)"
          >
          <input
            v-else
            type="text"
            :value="readonlyValue(field)"
            readonly
            :data-test="`head-field-${field.field}`"
          >
          <span
            v-if="fieldErrors[field.field]"
            class="doc-flow-target-editor__error"
            :data-test="`field-error-${field.field}`"
          >{{ fieldErrors[field.field] }}</span>
        </label>
      </div>
    </div>

    <div v-if="lineFields.length" class="doc-flow-target-editor__section" data-test="target-line-section">
      <h6 class="doc-flow-target-editor__title">
        {{ mode === 'append' ? '新增行字段' : '目标行字段' }}
      </h6>
      <div class="doc-flow-target-editor__fields">
        <label
          v-for="field in lineFields"
          :key="field.field"
          class="doc-flow-target-editor__field"
          :data-field="field.field"
        >
          <span>
            {{ field.label || field.field }}
            <em v-if="field.required && isFieldEditable(field)" class="doc-flow-target-editor__required">*</em>
          </span>
          <input
            v-if="isFieldEditable(field)"
            :type="inputType(field)"
            :value="local[field.field] ?? ''"
            :data-test="`line-field-${field.field}`"
            @input="onInput(field, $event)"
          >
          <input
            v-else
            type="text"
            :value="readonlyValue(field)"
            readonly
            :data-test="`line-field-${field.field}`"
          >
          <span
            v-if="fieldErrors[field.field]"
            class="doc-flow-target-editor__error"
            :data-test="`field-error-${field.field}`"
          >{{ fieldErrors[field.field] }}</span>
        </label>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

const props = defineProps({
  rule: { type: Object, required: true },
  mode: { type: String, default: 'create' },
  targetId: { type: [String, Number], default: '' },
  targetData: { type: Object, default: null },
  modelValue: { type: Object, default: () => ({}) }
})

const emit = defineEmits(['update:modelValue', 'validation'])

const local = ref({ ...(props.modelValue || {}) })

function allFields() {
  const tf = props.rule?.target_fields || {}
  return [...(tf.head || []), ...(tf.line || [])]
}

function headFieldsComputed() {
  return props.rule?.target_fields?.head || []
}

function lineFieldsComputed() {
  return props.rule?.target_fields?.line || []
}

const headFields = computed(headFieldsComputed)
const lineFields = computed(lineFieldsComputed)

function isFieldEditable(field) {
  if (!field || field.readonly === true || field.editable === false) return false
  if (props.mode === 'append') {
    return lineFieldsComputed().includes(field)
  }
  return true
}

const editableFields = computed(() => allFields().filter((field) => {
  if (!field || field.readonly === true || field.editable === false) return false
  if (props.mode === 'append') return lineFieldsComputed().includes(field)
  return true
}))

function numericField(field) {
  const t = String(field?.type || '').toLowerCase()
  return ['int', 'integer', 'number', 'decimal', 'float', 'numeric'].some((k) => t.includes(k))
}

function inputType(field) {
  return numericField(field) ? 'number' : 'text'
}

function readonlyValue(field) {
  const key = field?.field
  if (!key) return ''
  const source = props.targetData || {}
  const value = source[key] !== undefined ? source[key] : local.value[key]
  return value === undefined || value === null ? '' : String(value)
}

function coerce(field, raw) {
  if (raw === '' || raw === null || raw === undefined) return ''
  if (numericField(field) && !Number.isNaN(Number(raw))) return Number(raw)
  return raw
}

const fieldErrors = computed(() => {
  const errors = {}
  for (const field of editableFields.value) {
    if (!field.required) continue
    const v = local.value[field.field]
    if (v === undefined || v === null || String(v).trim() === '') {
      errors[field.field] = `${field.label || field.field}为必填项`
    }
  }
  return errors
})

const valid = computed(() => Object.keys(fieldErrors.value).length === 0)

function emitChange() {
  const data = {}
  for (const field of editableFields.value) {
    const raw = local.value[field.field]
    if (raw === undefined || raw === null || String(raw).trim() === '') continue
    data[field.field] = coerce(field, raw)
  }
  emit('update:modelValue', data)
  emit('validation', { valid: valid.value, errors: fieldErrors.value })
}

function onInput(field, event) {
  local.value = { ...local.value, [field.field]: event.target.value }
  emitChange()
}

watch(
  () => props.modelValue,
  (val) => {
    const next = val || {}
    if (JSON.stringify(next) !== JSON.stringify(local.value)) {
      local.value = { ...next }
    }
  },
  { deep: true }
)

watch(
  () => props.mode,
  () => {
    local.value = {}
    emitChange()
  }
)
</script>

<style scoped lang="scss">
.doc-flow-target-editor {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 8px;
}

.doc-flow-target-editor__section {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.doc-flow-target-editor__title {
  margin: 0;
  font-size: 12px;
  color: var(--color-text-secondary);
}

.doc-flow-target-editor__fields {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12px;
}

.doc-flow-target-editor__field {
  display: flex;
  flex-direction: column;
  gap: 2px;

  input {
    width: 140px;
  }

  input[readonly] {
    background: var(--color-bg-secondary, #f5f5f5);
  }
}

.doc-flow-target-editor__required {
  color: var(--color-danger, #d03050);
  font-style: normal;
}

.doc-flow-target-editor__error {
  color: var(--color-danger, #d03050);
  font-size: 11px;
}
</style>
