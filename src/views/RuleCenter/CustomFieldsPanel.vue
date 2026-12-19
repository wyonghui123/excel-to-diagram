<template>
  <div class="custom-fields-panel">
    <div class="cf-toolbar">
      <el-input
        v-model="objectFilter"
        size="small"
        clearable
        placeholder="对象 ID，如 sales_order"
        class="cf-object"
        @keyup.enter="load"
      />
      <el-checkbox v-model="includeInactive">含停用</el-checkbox>
      <el-button size="small" type="primary" :loading="loading" @click="load">
        查询
      </el-button>
    </div>

    <div v-if="errorText" class="cf-error">{{ errorText }}</div>

    <section v-if="canWrite" class="cf-create">
      <h5>新增自定义字段</h5>
      <div class="cf-create-row">
        <el-input v-model="form.object_id" size="small" placeholder="对象 ID" />
        <el-input v-model="form.field_id" size="small" placeholder="字段 ID（cf_ 前缀）" />
        <el-input v-model="form.label" size="small" placeholder="显示名" />
        <el-input v-model="form.data_type" size="small" placeholder="数据类型，如 string/number" />
        <el-input v-model="form.previous_ids" size="small" placeholder="历史别名，逗号分隔" />
        <el-button size="small" type="primary" :loading="loading" @click="createField">
          新增
        </el-button>
      </div>
    </section>

    <el-table v-loading="loading" :data="items" size="small" border>
      <el-table-column prop="object_id" label="对象" min-width="120" />
      <el-table-column prop="field_id" label="字段 ID" min-width="140" />
      <el-table-column prop="label" label="显示名" min-width="120" />
      <el-table-column prop="data_type" label="类型" width="90" />
      <el-table-column prop="status" label="状态" width="90" />
      <el-table-column label="历史别名" min-width="140">
        <template #default="{ row }">
          {{ (row.previous_ids || []).join(', ') }}
        </template>
      </el-table-column>
      <el-table-column v-if="canWrite" label="操作" min-width="300">
        <template #default="{ row }">
          <el-button
            link
            type="primary"
            size="small"
            :loading="loading"
            @click="toggleStatus(row)"
          >
            {{ row.status === 'active' ? '停用' : '启用' }}
          </el-button>
          <el-input
            v-model="renameDrafts[rowKey(row)]"
            size="small"
            class="cf-rename-input"
            placeholder="新 field_id"
          />
          <el-button
            link
            type="primary"
            size="small"
            :loading="loading"
            @click="renameField(row)"
          >
            重命名
          </el-button>
          <el-button
            link
            type="danger"
            size="small"
            :loading="loading"
            @click="deleteField(row)"
          >
            删除
          </el-button>
          <el-button
            link
            type="info"
            size="small"
            :loading="loading"
            @click="loadReferences(row)"
          >
            引用
          </el-button>
        </template>
      </el-table-column>
      <el-table-column label="引用查询" width="100">
        <template #default="{ row }">
          <el-button link type="info" size="small" @click="loadReferences(row)">
            查看引用
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <pre v-if="resultText" class="cf-result">{{ resultText }}</pre>
  </div>
</template>

<script setup>
import { reactive, ref } from 'vue'
import {
  createRuleCustomField,
  deleteRuleCustomField,
  getRuleCustomFieldReferences,
  listRuleCustomFields,
  renameRuleCustomField,
  setRuleCustomFieldStatus,
} from '@/services/domain/X1/ruleCenterService'
import {
  buildCreatePayload,
  formatReferences,
  normalizeCustomFieldItems,
  summarizeCustomFieldError,
} from '@/views/RuleCenter/customFields'

defineProps({
  canWrite: { type: Boolean, default: false },
})

const loading = ref(false)
const errorText = ref('')
const resultText = ref('')
const objectFilter = ref('')
const includeInactive = ref(false)
const items = ref([])
const renameDrafts = reactive({})
const form = reactive({
  object_id: '',
  field_id: '',
  label: '',
  data_type: 'string',
  previous_ids: '',
})

function rowKey(row) {
  return `${row.object_id || ''}:${row.field_id || ''}`
}

async function runAction(action, fallback) {
  loading.value = true
  errorText.value = ''
  try {
    await action()
  } catch (err) {
    errorText.value = summarizeCustomFieldError(err, fallback)
  } finally {
    loading.value = false
  }
}

async function load() {
  await runAction(async () => {
    const response = await listRuleCustomFields({
      object_id: objectFilter.value || undefined,
      include_inactive: includeInactive.value || undefined,
    })
    if (response?.success === false) {
      errorText.value = response.message || '查询自定义字段失败'
      return
    }
    items.value = normalizeCustomFieldItems(response)
    resultText.value = ''
  }, '查询自定义字段失败')
}

async function createField() {
  await runAction(async () => {
    const response = await createRuleCustomField(buildCreatePayload(form))
    if (response?.success === false) {
      errorText.value = response.message || '创建自定义字段失败'
      return
    }
    form.field_id = ''
    form.label = ''
    form.previous_ids = ''
    await load()
  }, '创建自定义字段失败')
}

async function toggleStatus(row) {
  const nextStatus = row.status === 'active' ? 'inactive' : 'active'
  await runAction(async () => {
    const response = await setRuleCustomFieldStatus(
      row.object_id, row.field_id, nextStatus)
    if (response?.success === false) {
      errorText.value = response.message || '更新状态失败'
      return
    }
    await load()
  }, '更新状态失败')
}

async function renameField(row) {
  const newFieldId = String(renameDrafts[rowKey(row)] || '').trim()
  if (!newFieldId) {
    errorText.value = '请输入新的 field_id'
    return
  }
  await runAction(async () => {
    const response = await renameRuleCustomField(
      row.object_id, row.field_id, { new_field_id: newFieldId })
    if (response?.success === false) {
      errorText.value = response.message || '重命名字段失败'
      return
    }
    renameDrafts[rowKey(row)] = ''
    await load()
  }, '重命名字段失败')
}

async function deleteField(row) {
  if (typeof window !== 'undefined' && typeof window.confirm === 'function') {
    if (!window.confirm(`确认删除字段 ${row.object_id}.${row.field_id}？`)) {
      return
    }
  }
  await runAction(async () => {
    const response = await deleteRuleCustomField(row.object_id, row.field_id)
    if (response?.success === false) {
      errorText.value = response.message || '删除字段失败'
      return
    }
    await load()
  }, '删除字段失败')
}

async function loadReferences(row) {
  await runAction(async () => {
    const response = await getRuleCustomFieldReferences(
      row.object_id, row.field_id)
    if (response?.success === false) {
      errorText.value = response.message || '查询引用失败'
      return
    }
    resultText.value = formatReferences(response)
  }, '查询引用失败')
}
</script>

<style scoped>
.custom-fields-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.cf-toolbar,
.cf-create-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.cf-object {
  width: 220px;
}
.cf-create {
  padding: 8px;
  border: 1px solid #ebeef5;
  border-radius: 4px;
}
.cf-create h5 {
  margin: 0 0 8px;
  font-size: 13px;
}
.cf-rename-input {
  width: 130px;
  margin: 0 4px;
}
.cf-error {
  color: #f56c6c;
  font-size: 12px;
}
.cf-result {
  max-height: 240px;
  overflow: auto;
  padding: 8px;
  border-radius: 4px;
  background: #f5f7fa;
  font-size: 12px;
}
</style>
