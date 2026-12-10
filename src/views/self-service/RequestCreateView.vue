<template>
  <PageShell title="发起申请" subtitle="员工自助 · 提交后进入审批流程">
    <template #title-bar-actions>
      <el-button @click="router.back()">返回</el-button>
    </template>

    <el-skeleton v-if="loadingCatalog" :rows="4" animated />
    <el-alert
      v-else-if="catalogError"
      :title="catalogError"
      type="error"
      :closable="false"
      show-icon
    />
    <el-empty
      v-else-if="!catalog.length"
      description="当前没有可发起的自助服务"
    />
    <AppCard v-else title="申请信息">
      <el-form ref="formRef" :model="form" label-width="110px">
        <el-form-item label="服务类型" required>
          <el-select v-model="form.catalog_code" style="width: 320px" @change="onCatalogChange">
            <el-option
              v-for="item in catalog"
              :key="item.code"
              :label="item.name"
              :value="item.code"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="标题" required>
          <el-input v-model="form.title" maxlength="120" show-word-limit style="width: 420px" />
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="form.description" type="textarea" :rows="3" maxlength="500" show-word-limit />
        </el-form-item>
        <el-form-item label="期望完成日">
          <el-date-picker v-model="form.need_date" type="date" value-format="YYYY-MM-DD" style="width: 220px" />
        </el-form-item>

        <!-- 证明/续期表单：字段定义来自目录 payload_schema，前端不写字段常量 -->
        <template v-if="hasPayload">
          <el-divider content-position="left">证明信息</el-divider>
          <el-form-item
            v-for="field in visibleFields"
            :key="field.key"
            :label="field.label"
            :required="isFieldRequired(field)"
          >
            <el-select
              v-if="isEnumField(field)"
              v-model="form.payload[field.key]"
              placeholder="请选择"
              style="width: 320px"
            >
              <el-option
                v-for="option in enumOptions(field)"
                :key="option.value"
                :label="option.label"
                :value="option.value"
              />
            </el-select>
            <el-select
              v-else-if="field.type === 'ref'"
              v-model="form.payload[field.key]"
              placeholder="请选择"
              style="width: 360px"
            >
              <el-option
                v-for="row in holdings"
                :key="row.id"
                :label="holdingLabel(row)"
                :value="row.id"
              />
            </el-select>
            <el-date-picker
              v-else-if="field.type === 'date'"
              v-model="form.payload[field.key]"
              type="date"
              value-format="YYYY-MM-DD"
              style="width: 220px"
            />
            <el-switch
              v-else-if="field.type === 'bool'"
              v-model="form.payload[field.key]"
            />
            <el-input
              v-else
              v-model="form.payload[field.key]"
              :maxlength="field.max_length || undefined"
              :type="field.type === 'text' ? 'textarea' : 'text'"
              :rows="3"
              :placeholder="field.pattern ? '附件存储路径（attachments/...）' : ''"
              style="width: 420px"
            />
          </el-form-item>
        </template>
      </el-form>
    </AppCard>

    <AppCard v-if="needsChanges" title="变更明细" style="margin-top: 16px">
      <el-alert
        type="info"
        :closable="false"
        show-icon
        title="仅可修改本人联系方式与家庭成员信息，提交后由 HR 审批生效。"
        style="margin-bottom: 12px"
      />
      <div v-for="(row, index) in form.changes" :key="index" class="change-row">
        <el-select v-model="row.target_object" style="width: 150px" @change="onTargetChange(row)">
          <el-option label="联系方式" value="person_contact" />
          <el-option label="家庭成员" value="dependent" />
        </el-select>
        <el-select v-model="row.change_action" style="width: 120px" @change="onActionChange(row)">
          <el-option label="修改" value="update" />
          <el-option label="新增" value="create" />
        </el-select>

        <template v-if="row.change_action === 'update'">
          <el-select v-model="row.target_id" placeholder="目标记录" style="width: 200px">
            <el-option
              v-for="option in targetOptions(row.target_object)"
              :key="option.value"
              :label="option.label"
              :value="option.value"
            />
          </el-select>
          <el-select v-model="row.field_name" placeholder="字段" style="width: 150px">
            <el-option
              v-for="field in updateFields(row.target_object)"
              :key="field.value"
              :label="field.label"
              :value="field.value"
            />
          </el-select>
          <el-input v-model="row.new_value" placeholder="新值" style="width: 220px" />
        </template>

        <template v-else>
          <template v-if="row.target_object === 'person_contact'">
            <el-input v-model="row.new_value.contact_type" placeholder="类型（如 mobile）" style="width: 170px" />
            <el-input v-model="row.new_value.value" placeholder="号码 / 邮箱" style="width: 200px" />
            <el-input v-model="row.new_value.country_code" placeholder="国家码 CN" style="width: 110px" />
          </template>
          <template v-else>
            <el-input v-model="row.new_value.full_name" placeholder="姓名" style="width: 160px" />
            <el-input v-model="row.new_value.relationship_code" placeholder="关系（如 child）" style="width: 170px" />
            <el-input v-model="row.new_value.birth_date" placeholder="出生日期 YYYY-MM-DD" style="width: 200px" />
          </template>
        </template>

        <el-button link type="danger" @click="removeChange(index)">删除</el-button>
      </div>
      <el-button type="primary" plain @click="addChange">添加变更项</el-button>
    </AppCard>

    <div v-if="catalog.length" class="actions">
      <el-button type="primary" :loading="submitting" @click="submit">提交申请</el-button>
      <el-button :disabled="submitting" @click="router.back()">取消</el-button>
    </div>
  </PageShell>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import { selfServiceApi } from '@/utils/api'
import { useMessage } from '@/composables/useMessage'

const UPDATE_FIELDS = {
  person_contact: [
    { value: 'value', label: '号码 / 邮箱' },
    { value: 'is_primary', label: '是否主用（true/false）' }
  ],
  dependent: [
    { value: 'full_name', label: '姓名' },
    { value: 'relationship_code', label: '关系' },
    { value: 'birth_date', label: '出生日期' },
    { value: 'gender_code', label: '性别' },
    { value: 'nationality_code', label: '国籍' }
  ]
}

// 仅枚举展示文案；字段定义/必填/长度仍以后端 payload_schema 为唯一真源
const ENUM_LABELS = {
  cert_purpose: {
    housing_fund: '公积金',
    visa: '签证',
    rental: '租房',
    schooling: '入学',
    background_check: '背景调查',
    other: '其他'
  },
  language: { zh: '中文', en: 'English' }
}

const route = useRoute()
const router = useRouter()
const { success: showSuccess, error: showError } = useMessage()

const catalog = ref([])
const profile = ref({})
const holdings = ref([])
const loadingCatalog = ref(true)
const catalogError = ref('')
const submitting = ref(false)

const form = ref({
  catalog_code: '',
  title: '',
  description: '',
  need_date: '',
  payload: {},
  changes: []
})

const needsChanges = computed(() => form.value.catalog_code === 'HR_PROFILE_CHANGE')

const activeItem = computed(
  () => catalog.value.find((entry) => entry.code === form.value.catalog_code) || null
)

const payloadFields = computed(() => activeItem.value?.payload_schema?.fields || [])

const hasPayload = computed(() => payloadFields.value.length > 0)

const visibleFields = computed(
  () => payloadFields.value.filter((field) => isFieldVisible(field))
)

function isFieldVisible(field) {
  const rule = field.required_when
  if (!rule) return true
  return String(form.value.payload?.[rule.field] ?? '') === String(rule.eq)
}

function isFieldRequired(field) {
  return Boolean(field.required || field.required_when)
}

function isEnumField(field) {
  return field.type === 'enum' || field.type === 'enum_type'
}

function enumLabel(field, value) {
  const labels = ENUM_LABELS[field.enum_type] || {}
  if (labels[value]) return labels[value]
  if (value === 'other') return '其他'
  return value
}

function enumOptions(field) {
  const values = Array.isArray(field.enum)
    ? field.enum
    : Object.keys(ENUM_LABELS[field.enum_type] || {})
  const options = values.map((value) => ({ value, label: enumLabel(field, value) }))
  if (field.allow_other && !options.some((option) => option.value === 'other')) {
    options.push({ value: 'other', label: '其他' })
  }
  return options
}

function holdingLabel(row) {
  const name = row.name || row.qualification_code
  const extra = [row.level, row.expiry_date ? `至 ${row.expiry_date}` : '长期']
    .filter(Boolean)
    .join(' · ')
  return extra ? `${name}（${extra}）` : name
}

function initPayload() {
  const payload = {}
  payloadFields.value.forEach((field) => {
    if (field.default !== undefined) payload[field.key] = field.default
    else if (field.type === 'bool') payload[field.key] = false
  })
  form.value.payload = payload
}

async function loadHoldings() {
  const result = await selfServiceApi.listQualifications()
  if (result.success) holdings.value = result.data?.items || []
}

function buildPayload() {
  const payload = {}
  visibleFields.value.forEach((field) => {
    const value = form.value.payload?.[field.key]
    if (value === null || value === undefined || value === '') return
    payload[field.key] = field.type === 'ref' ? Number(value) : value
  })
  return payload
}

function targetOptions(targetObject) {
  if (targetObject === 'person_contact') {
    return (profile.value.contacts || []).map((row) => ({
      value: row.id,
      label: `${row.contact_type}: ${row.value}`
    }))
  }
  return (profile.value.dependents || []).map((row) => ({
    value: row.id,
    label: `${row.relationship_code || '家庭成员'} #${row.id}`
  }))
}

function updateFields(targetObject) {
  return UPDATE_FIELDS[targetObject] || []
}

function addChange() {
  form.value.changes.push({
    target_object: 'person_contact',
    change_action: 'update',
    target_id: null,
    field_name: 'value',
    new_value: ''
  })
}

function removeChange(index) {
  form.value.changes.splice(index, 1)
}

function onTargetChange(row) {
  row.target_id = null
  row.field_name = row.change_action === 'update' ? updateFields(row.target_object)[0]?.value || '' : ''
  if (row.change_action === 'create') row.new_value = {}
}

function onActionChange(row) {
  if (row.change_action === 'create') {
    row.target_id = null
    row.field_name = ''
    row.new_value = {}
  } else {
    row.field_name = updateFields(row.target_object)[0]?.value || ''
    row.new_value = ''
  }
}

function onCatalogChange() {
  const item = catalog.value.find((entry) => entry.code === form.value.catalog_code)
  if (item) form.value.title = form.value.title || item.name
  if (!needsChanges.value) form.value.changes = []
  initPayload()
  if (payloadFields.value.some((field) => field.type === 'ref')) loadHoldings()
}

function buildChanges() {
  return form.value.changes.map((row) => {
    if (row.change_action === 'update') {
      return {
        target_object: row.target_object,
        change_action: 'update',
        target_id: row.target_id,
        field_name: row.field_name,
        new_value: row.new_value
      }
    }
    return {
      target_object: row.target_object,
      change_action: 'create',
      new_value: { ...row.new_value }
    }
  })
}

async function submit() {
  if (!form.value.catalog_code) {
    showError('请选择服务类型')
    return
  }
  if (!form.value.title) {
    showError('请填写标题')
    return
  }
  if (needsChanges.value && !form.value.changes.length) {
    showError('请至少添加一条变更明细')
    return
  }
  for (const field of visibleFields.value) {
    const value = form.value.payload?.[field.key]
    if (isFieldRequired(field) && (value === undefined || value === null || value === '')) {
      showError(`请填写${field.label}`)
      return
    }
  }
  submitting.value = true
  try {
    const result = await selfServiceApi.createRequest({
      catalog_code: form.value.catalog_code,
      title: form.value.title,
      description: form.value.description || null,
      need_date: form.value.need_date || null,
      payload: hasPayload.value ? buildPayload() : undefined,
      changes: needsChanges.value ? buildChanges() : []
    })
    if (!result.success) {
      showError(result.message || '提交失败')
      return
    }
    showSuccess('申请已提交')
    const requestId = result.data?.request_id
    if (requestId) {
      router.replace(`/self-service/requests/${requestId}`)
    } else {
      router.replace('/self-service/requests')
    }
  } catch (error) {
    showError(error)
  } finally {
    submitting.value = false
  }
}

async function load() {
  loadingCatalog.value = true
  try {
    const [catalogResult, profileResult] = await Promise.all([
      selfServiceApi.listCatalog(),
      selfServiceApi.getProfile()
    ])
    if (!catalogResult.success) {
      catalogError.value = catalogResult.message || '服务目录加载失败'
      return
    }
    catalog.value = catalogResult.data?.items || []
    profile.value = profileResult.success ? (profileResult.data || {}) : {}
    const preset = route.query.catalog
    if (preset && catalog.value.some((item) => item.code === preset)) {
      form.value.catalog_code = preset
    } else if (catalog.value.length) {
      form.value.catalog_code = catalog.value[0].code
    }
    onCatalogChange()
    const presetHolding = Number(route.query.holding || 0)
    if (presetHolding && payloadFields.value.some((field) => field.key === 'holding_id')) {
      form.value.payload.holding_id = presetHolding
    }
  } catch (error) {
    catalogError.value = error?.message || '服务目录加载失败'
  } finally {
    loadingCatalog.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.change-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}
.actions {
  display: flex;
  gap: 12px;
  margin-top: 16px;
}
</style>