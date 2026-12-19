<template>
  <div class="decision-config-editor">
    <el-form :model="form" label-width="120px" size="small">
      <el-form-item :label="labelOf('name')">
        <el-input v-model="form.name" clearable />
      </el-form-item>

      <template v-if="target === 'decision_variant'">
        <el-form-item :label="labelOf('target_type')">
          <el-select v-model="form.target_type" class="full-width">
            <el-option
              v-for="option in variantTargetTypes"
              :key="option"
              :label="option"
              :value="option"
            />
          </el-select>
        </el-form-item>
        <el-form-item :label="labelOf('base_key')">
          <el-input v-model="form.base_key" clearable />
        </el-form-item>
        <el-form-item :label="labelOf('variant_key')">
          <el-input v-model="form.variant_key" clearable />
        </el-form-item>
        <el-form-item
          v-for="axis in customizationAxes"
          :key="axis.axis"
          :label="axisLabel(axis)"
        >
          <el-input v-model="scopeValues[axis.scope_column]" clearable />
        </el-form-item>
        <el-form-item :label="labelOf('priority')">
          <el-input-number
            v-model="form.priority"
            :step="1"
            size="small"
            controls-position="right"
          />
        </el-form-item>
      </template>

      <template v-else-if="target === 'decision_table'">
        <el-form-item :label="labelOf('scope_bo')">
          <el-input v-model="form.object_id" clearable />
        </el-form-item>
        <el-form-item :label="labelOf('decision_type')">
          <el-select v-model="form.decision_type" class="full-width">
            <el-option
              v-for="option in (meta.decision_types || [])"
              :key="option"
              :label="option"
              :value="option"
            />
          </el-select>
        </el-form-item>
        <el-form-item :label="labelOf('hit_policy')">
          <el-select v-model="form.hit_policy" class="full-width">
            <el-option
              v-for="option in (meta.hit_policies || [])"
              :key="option"
              :label="option"
              :value="option"
            />
          </el-select>
        </el-form-item>
      </template>

      <template v-else-if="target === 'decision_definition'">
        <el-form-item :label="labelOf('source_kind')">
          <el-select v-model="form.source_kind" class="full-width">
            <el-option
              v-for="option in (meta.source_kinds || [])"
              :key="option"
              :label="option"
              :value="option"
            />
          </el-select>
        </el-form-item>
        <el-form-item v-if="form.source_kind === 'decision_table'" :label="labelOf('source_table_code')">
          <el-input v-model="form.source_table_code" clearable />
        </el-form-item>
        <el-form-item v-else :label="labelOf('scope_bo')">
          <el-input v-model="form.source_object_id" clearable />
        </el-form-item>
        <el-form-item v-if="form.source_kind === 'rule_set'" :label="labelOf('source_rule_type')">
          <el-select v-model="form.source_rule_type" class="full-width">
            <el-option
              v-for="option in (meta.rule_types || [])"
              :key="option"
              :label="option"
              :value="option"
            />
          </el-select>
        </el-form-item>
        <el-form-item v-if="form.source_kind === 'rule_set'" :label="labelOf('rule_key')">
          <el-input v-model="form.source_rule_key_prefix" clearable />
        </el-form-item>
        <el-form-item :label="labelOf('owner')">
          <el-input v-model="form.owner" clearable />
        </el-form-item>
      </template>

      <el-form-item :label="labelOf('version')">
        <el-input v-model="form.version" clearable />
      </el-form-item>
      <el-form-item :label="labelOf('effective_from')">
        <el-input v-model="form.effective_from" clearable />
      </el-form-item>
      <el-form-item :label="labelOf('effective_to')">
        <el-input v-model="form.effective_to" clearable />
      </el-form-item>
      <el-form-item v-if="target !== 'decision_variant'" :label="labelOf('description')">
        <el-input v-model="form.description" type="textarea" :rows="2" />
      </el-form-item>
    </el-form>

    <template v-if="target === 'decision_table'">
      <div class="matrix-toolbar">
        <h5>{{ labelOf('entry_count') }}</h5>
        <el-button size="small" type="primary" @click="addEntry">
          {{ messages.add_row || '+' }}
        </el-button>
      </div>
      <el-table :data="entries" border size="small" class="matrix-table">
        <el-table-column :label="labelOf('priority')" width="80">
          <template #default="{ row }">
            <el-input-number v-model="row.seq" :min="1" size="small" controls-position="right" />
          </template>
        </el-table-column>
        <el-table-column :label="labelOf('enabled')" width="70">
          <template #default="{ row }">
            <el-switch v-model="row.enabled" size="small" />
          </template>
        </el-table-column>
        <el-table-column :label="entryLabel('condition_json')" min-width="220">
          <template #default="{ row }">
            <el-input
              v-model="row.condition_json"
              type="textarea"
              :autosize="{ minRows: 2, maxRows: 6 }"
              size="small"
            />
          </template>
        </el-table-column>
        <el-table-column :label="entryLabel('output_json')" min-width="220">
          <template #default="{ row }">
            <el-input
              v-model="row.output_json"
              type="textarea"
              :autosize="{ minRows: 2, maxRows: 6 }"
              size="small"
            />
          </template>
        </el-table-column>
        <el-table-column :label="labelOf('effective_from')" width="120">
          <template #default="{ row }">
            <el-input v-model="row.effective_from" size="small" clearable />
          </template>
        </el-table-column>
        <el-table-column :label="labelOf('effective_to')" width="120">
          <template #default="{ row }">
            <el-input v-model="row.effective_to" size="small" clearable />
          </template>
        </el-table-column>
        <el-table-column :label="messages.action_column || ''" width="70">
          <template #default="{ $index }">
            <el-button link type="danger" size="small" @click="entries.splice($index, 1)">
              {{ messages.delete || '×' }}
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </template>

    <template v-else-if="target === 'decision_definition'">
      <div class="matrix-toolbar">
        <h5>{{ labelOf('dependency_count') }}</h5>
        <el-button size="small" type="primary" @click="addDependency">
          {{ messages.add_row || '+' }}
        </el-button>
      </div>
      <el-table :data="dependencies" border size="small" class="matrix-table">
        <el-table-column :label="labelOf('priority')" width="80">
          <template #default="{ row }">
            <el-input-number v-model="row.seq" :min="1" size="small" controls-position="right" />
          </template>
        </el-table-column>
        <el-table-column :label="labelOf('decision_key')" min-width="220">
          <template #default="{ row }">
            <el-input v-model="row.depends_on_key" size="small" clearable />
          </template>
        </el-table-column>
        <el-table-column :label="messages.action_column || ''" width="70">
          <template #default="{ $index }">
            <el-button link type="danger" size="small" @click="dependencies.splice($index, 1)">
              {{ messages.delete || '×' }}
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </template>

    <div class="editor-actions">
      <el-button type="primary" :loading="saving" @click="submit">
        {{ messages.save_draft || '保存草稿' }}
      </el-button>
    </div>

    <RuleOpsPanel v-if="target === 'decision_table' && tableCode" :code="tableCode" />
  </div>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { useMessage } from '@/composables/useMessage'
import { createRuleDraft } from '@/services/domain/X1/ruleCenterService'
import {
  buildDecisionDefinitionPayload,
  buildDecisionTablePayload,
  buildDecisionVariantPayload,
  normalizeDecisionDependencies,
  normalizeDecisionTableEntries,
} from '@/views/RuleCenter/decisionConfig'
import RuleOpsPanel from '@/views/RuleCenter/RuleOpsPanel.vue'
import { decisionTableCodeOf } from '@/views/RuleCenter/ruleOps'

const props = defineProps({
  target: { type: String, required: true },
  row: { type: Object, required: true },
  meta: { type: Object, default: () => ({}) },
  labels: { type: Object, default: () => ({}) },
  messages: { type: Object, default: () => ({}) },
})

const emit = defineEmits(['saved'])
const message = useMessage()
const saving = ref(false)

const detail = props.row?.detail || {}
const rowFactors = props.row?.factors || {}
const natural = String(props.row?.rule_key || '').split(':').slice(1).join(':')

const customizationAxes = computed(() => props.meta?.customization?.axes || [])
const variantTargetTypes = computed(() => props.meta?.customization?.target_types || [])
const tableCode = computed(() => decisionTableCodeOf(props.row) || natural)

const form = reactive({
  name: props.row?.name || detail.name || natural,
  object_id: detail.object_id || rowFactors.source_object_id || props.row?.scope_bo || '',
  decision_type: detail.decision_type || rowFactors.decision_type || '',
  hit_policy: detail.hit_policy || rowFactors.hit_policy || 'first',
  source_kind: detail.source_kind || rowFactors.source_kind || 'decision_table',
  source_table_code: detail.source_table_code || rowFactors.source_table_code || '',
  source_object_id: detail.source_object_id || rowFactors.source_object_id || props.row?.scope_bo || '',
  source_rule_type: detail.source_rule_type || '',
  source_rule_key_prefix: detail.source_rule_key_prefix || '',
  owner: detail.owner || '',
  version: detail.version || props.row?.version || '',
  effective_from: detail.effective_from || props.row?.effective_from || '',
  effective_to: detail.effective_to || props.row?.effective_to || '',
  description: detail.description || '',
  target_type: detail.target_type || rowFactors.target_type || 'decision_table',
  base_key: detail.base_key || rowFactors.base_key || '',
  variant_key: detail.variant_key || rowFactors.variant_key || '',
  priority: Number(detail.priority ?? rowFactors.priority ?? 0),
})

// 变体作用域值由 decision_meta.customization.axes 动态建键，禁止静态 scope_* 字段。
const scopeValues = reactive({})
for (const axis of customizationAxes.value) {
  const column = axis?.scope_column
  if (!column) continue
  scopeValues[column] = detail[column] ?? rowFactors[column] ?? ''
}

const entries = ref(normalizeDecisionTableEntries(detail))
const dependencies = ref(normalizeDecisionDependencies(detail))

function labelOf(key) {
  return props.labels[key] || key
}

function axisLabel(axis) {
  return props.labels[axis.label_key] || axis.label || axis.axis
}

function entryLabel(key) {
  return props.meta?.customization?.entry_fields?.[key] || key
}

function addEntry() {
  const maxSeq = entries.value.reduce((max, item) => Math.max(max, Number(item.seq) || 0), 0)
  entries.value.push({
    seq: maxSeq + 1,
    condition_json: '{}',
    output_json: '{}',
    enabled: true,
    effective_from: '',
    effective_to: '',
  })
}

function addDependency() {
  const maxSeq = dependencies.value.reduce((max, item) => Math.max(max, Number(item.seq) || 0), 0)
  dependencies.value.push({ seq: maxSeq + 1, depends_on_key: '' })
}

function buildPayload() {
  if (props.target === 'decision_variant') {
    return buildDecisionVariantPayload(
      props.row, form, customizationAxes.value, scopeValues)
  }
  if (props.target === 'decision_table') {
    return buildDecisionTablePayload(props.row, form, entries.value)
  }
  return buildDecisionDefinitionPayload(
    props.row, form, dependencies.value)
}

async function submit() {
  let payload
  try {
    payload = buildPayload()
  } catch (err) {
    message.warning(err.message)
    return
  }
  saving.value = true
  try {
    const response = await createRuleDraft(payload)
    if (response.success) {
      message.success(props.messages.draft_saved || '草稿已保存')
      emit('saved')
    } else {
      message.error(response.message || props.messages.draft_failed || '保存草稿失败')
    }
  } catch (err) {
    message.error(err?.message || props.messages.draft_failed || '保存草稿失败')
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.decision-config-editor {
  width: 100%;
}
.full-width {
  width: 100%;
}
.matrix-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 8px 0;
}
.matrix-toolbar h5 {
  margin: 0;
  font-size: 13px;
}
.matrix-table {
  width: 100%;
}
.editor-actions {
  margin-top: 12px;
  display: flex;
  justify-content: flex-end;
}
</style>
