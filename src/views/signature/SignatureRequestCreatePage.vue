<template>
  <div class="signature-create-page">
    <PageShell :title="isEdit ? '编辑签署草稿' : '发起签署'">
      <template #title-bar-actions>
        <el-button @click="goBack">返回</el-button>
        <el-button :loading="saving" @click="handleSave(false)">保存草稿</el-button>
        <el-button type="primary" :loading="saving" @click="handleSave(true)">
          保存并提交
        </el-button>
      </template>

      <div v-loading="loading" class="signature-create-page__body">
        <AppCard title="基本信息">
          <el-form label-width="120px" class="signature-create-page__form">
            <el-form-item label="签署场景" required>
              <el-select
                v-model="form.scene"
                :disabled="locked || isEdit"
                placeholder="请选择签署场景"
                style="width: 100%"
                @change="applyScene"
              >
                <el-option
                  v-for="item in scenes"
                  :key="item.code"
                  :label="item.name"
                  :value="item.code"
                />
              </el-select>
            </el-form-item>
            <el-form-item label="业务对象类型" required>
              <el-input v-model="form.business_object_type" :disabled="locked" placeholder="如 purchase_contract" />
            </el-form-item>
            <el-form-item label="业务对象 ID" required>
              <el-input-number
                v-model="form.business_object_id"
                :disabled="locked"
                :min="1"
                :controls="false"
                style="width: 100%"
                @change="loadAttachments"
              />
            </el-form-item>
            <el-form-item label="签署主题" required>
              <el-input v-model="form.subject" maxlength="200" placeholder="请输入签署主题" />
            </el-form-item>
            <el-form-item label="服务商">
              <el-select v-model="form.provider_id" clearable placeholder="请选择服务商" style="width: 100%">
                <el-option
                  v-for="item in providers"
                  :key="item.id"
                  :label="item.name"
                  :value="item.id"
                />
              </el-select>
            </el-form-item>
            <el-form-item label="最低认证等级">
              <el-select v-model="form.auth_level_required" style="width: 100%">
                <el-option
                  v-for="item in authLevelOptions"
                  :key="item.value"
                  :label="item.label"
                  :value="item.value"
                />
              </el-select>
            </el-form-item>
            <el-form-item label="到期时间">
              <el-date-picker
                v-model="form.expires_at"
                type="datetime"
                value-format="YYYY-MM-DDTHH:mm:ss"
                placeholder="默认按场景有效期计算"
                style="width: 100%"
              />
            </el-form-item>
            <el-form-item label="备注">
              <el-input v-model="form.remark" type="textarea" :rows="2" maxlength="500" />
            </el-form-item>
          </el-form>
        </AppCard>

        <AppCard title="参与方">
          <el-table :data="participants" size="small" border>
            <el-table-column label="角色" width="140">
              <template #default="{ row }">
                <el-select v-model="row.role" size="small">
                  <el-option
                    v-for="item in roleOptions"
                    :key="item.value"
                    :label="item.label"
                    :value="item.value"
                  />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="类型" width="160">
              <template #default="{ row }">
                <el-select v-model="row.party_type" size="small">
                  <el-option
                    v-for="item in partyTypeOptions"
                    :key="item.value"
                    :label="item.label"
                    :value="item.value"
                  />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="名称" min-width="150">
              <template #default="{ row }">
                <el-input v-model="row.display_name" size="small" placeholder="必填" />
              </template>
            </el-table-column>
            <el-table-column label="邮箱" min-width="160">
              <template #default="{ row }">
                <el-input v-model="row.email" size="small" />
              </template>
            </el-table-column>
            <el-table-column label="手机号" width="140">
              <template #default="{ row }">
                <el-input v-model="row.mobile" size="small" />
              </template>
            </el-table-column>
            <el-table-column label="顺序" width="90">
              <template #default="{ row }">
                <el-input-number v-model="row.order_no" size="small" :min="1" :controls="false" />
              </template>
            </el-table-column>
            <el-table-column label="认证等级" width="130">
              <template #default="{ row }">
                <el-select v-model="row.auth_level" size="small" clearable placeholder="跟随场景">
                  <el-option
                    v-for="item in authLevelOptions"
                    :key="item.value"
                    :label="item.label"
                    :value="item.value"
                  />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="70" fixed="right">
              <template #default="{ $index }">
                <el-button link type="danger" size="small" @click="participants.splice($index, 1)">
                  删除
                </el-button>
              </template>
            </el-table-column>
          </el-table>
          <el-button class="signature-create-page__add" size="small" @click="addParticipant">
            添加参与方
          </el-button>
        </AppCard>

        <AppCard title="签署文件">
          <div v-if="!attachments.length" class="signature-create-page__hint">
            请先填写业务对象类型与 ID，并确保该单据已上传附件。
          </div>
          <el-table
            v-else
            ref="attachmentTableRef"
            :data="attachments"
            size="small"
            border
            row-key="id"
            @selection-change="onAttachmentSelection"
          >
            <el-table-column type="selection" width="48" />
            <el-table-column label="文件名" min-width="220" show-overflow-tooltip>
              <template #default="{ row }">{{ row.file_name }}</template>
            </el-table-column>
            <el-table-column label="大小" width="100">
              <template #default="{ row }">{{ formatSize(row.size_bytes) }}</template>
            </el-table-column>
            <el-table-column prop="sha256" label="哈希" min-width="200" show-overflow-tooltip />
            <el-table-column prop="link_role" label="挂接角色" width="120" />
          </el-table>
        </AppCard>
      </div>
    </PageShell>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMessage } from '@/composables/useMessage'
import { queryByTarget } from '@/services/meta/attachmentService'
import {
  createSignatureRequest,
  getSignatureRequest,
  listSignatureProviders,
  listSignatureScenes,
  submitSignatureRequest,
  updateSignatureRequest
} from '@/services/domain/D06/signatureService'
import { useSignatureMeta } from '@/composables/useSignatureMeta'

const route = useRoute()
const router = useRouter()
const { success, warning, error: showError } = useMessage()
const { metas, load: loadMeta } = useSignatureMeta(['signature_request', 'signature_participant'])

const isEdit = computed(() => Boolean(route.query.request_id))
const locked = computed(() => Boolean(route.query.object_type))

const form = reactive({
  scene: '',
  business_object_type: '',
  business_object_id: null,
  subject: '',
  provider_id: null,
  auth_level_required: 'none',
  expires_at: '',
  remark: ''
})

const scenes = ref([])
const providers = ref([])
const participants = ref([])
const attachments = ref([])
const selectedDocuments = ref([])
const attachmentTableRef = ref(null)
const loading = ref(false)
const saving = ref(false)

function fieldOptions(meta, field) {
  const sections = meta?.detail?.sections || []
  for (const section of sections) {
    const options = section.field_options?.[field]
    if (options && options.length) return options
  }
  return []
}

const roleOptions = computed(() => fieldOptions(metas.signature_participant, 'role'))
const partyTypeOptions = computed(() => fieldOptions(metas.signature_participant, 'party_type'))
const authLevelOptions = computed(() => fieldOptions(metas.signature_request, 'auth_level_required'))

function addParticipant() {
  participants.value.push({
    role: roleOptions.value[0]?.value || 'signer',
    party_type: partyTypeOptions.value[0]?.value || 'external_email',
    display_name: '',
    email: '',
    mobile: '',
    order_no: participants.value.length + 1,
    auth_level: form.auth_level_required
  })
}

function applyScene(code) {
  const scene = scenes.value.find((item) => item.code === code)
  if (!scene) return
  form.business_object_type = scene.business_object || form.business_object_type
  form.auth_level_required = scene.default_auth_level || 'none'
  if (!form.expires_at && scene.expires_days) {
    form.expires_at = formatDate(new Date(Date.now() + scene.expires_days * 86400000))
  }
  if (!isEdit.value) {
    participants.value = (scene.participants || []).map((item, index) => ({
      role: item.role,
      party_type: item.party_type,
      display_name: '',
      email: '',
      mobile: '',
      order_no: item.order_no || index + 1,
      auth_level: item.auth_level || scene.default_auth_level || 'none'
    }))
  }
  loadAttachments()
}

function formatDate(date) {
  const pad = (n) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

function formatSize(size) {
  if (!size) return '-'
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(1)} MB`
}

function onAttachmentSelection(rows) {
  selectedDocuments.value = rows
}

async function loadAttachments() {
  if (!form.business_object_type || !form.business_object_id) {
    attachments.value = []
    return
  }
  try {
    const res = await queryByTarget(form.business_object_type, form.business_object_id)
    attachments.value = res?.data?.items || []
    await nextTick()
    const defaultRows = attachments.value.filter((item) => item.link_role === 'contract')
    defaultRows.forEach((row) => attachmentTableRef.value?.toggleRowSelection(row, true))
  } catch {
    attachments.value = []
  }
}

function validateForm() {
  if (!form.scene) return '请选择签署场景'
  if (!form.business_object_type) return '请填写业务对象类型'
  if (!form.business_object_id) return '请填写业务对象 ID'
  if (!form.subject.trim()) return '请填写签署主题'
  if (!participants.value.length) return '至少需要一个参与方'
  const missing = participants.value.find((item) => !String(item.display_name || '').trim())
  if (missing) return '请填写参与方名称'
  if (!selectedDocuments.value.length) return '至少选择一个签署文件'
  return ''
}

function buildPayload() {
  return {
    request: {
      scene: form.scene,
      business_object_type: form.business_object_type,
      business_object_id: Number(form.business_object_id),
      subject: form.subject.trim(),
      provider_id: form.provider_id || null,
      auth_level_required: form.auth_level_required,
      expires_at: form.expires_at || null,
      remark: form.remark || null
    },
    participants: participants.value.map((item, index) => ({
      role: item.role,
      party_type: item.party_type,
      display_name: String(item.display_name || '').trim(),
      email: item.email || null,
      mobile: item.mobile || null,
      order_no: Number(item.order_no) || index + 1,
      auth_level: item.auth_level || form.auth_level_required
    })),
    documents: selectedDocuments.value.map((item) => ({
      source_attachment_id: item.id,
      file_name: item.file_name || `attachment-${item.id}`,
      mime_type: item.mime_type || null,
      file_size: item.size_bytes || null,
      sha256_before: item.sha256 || null,
      attachment_role: item.link_role || null
    }))
  }
}

async function handleSave(submit) {
  const error = validateForm()
  if (error) {
    warning(error)
    return
  }
  if (submit && !form.provider_id) {
    warning('提交前请选择服务商')
    return
  }
  saving.value = true
  try {
    const payload = buildPayload()
    let requestId = route.query.request_id
    if (requestId) {
      await updateSignatureRequest(requestId, payload)
    } else {
      const res = await createSignatureRequest(payload)
      requestId = res?.data?.request?.id
    }
    if (!requestId) throw new Error('创建失败：未返回请求 ID')
    if (submit) {
      await submitSignatureRequest(requestId, form.provider_id)
      success('已提交签署')
    } else {
      success('草稿已保存')
    }
    router.replace({ name: 'signature-request-detail', params: { id: requestId } })
  } catch (e) {
    showError(e?.message || '保存失败')
  } finally {
    saving.value = false
  }
}

function goBack() {
  router.back()
}

async function loadEditDetail() {
  const requestId = route.query.request_id
  if (!requestId) return
  const res = await getSignatureRequest(requestId)
  const data = res?.data || {}
  const request = data.request || {}
  Object.assign(form, {
    scene: request.scene || '',
    business_object_type: request.business_object_type || '',
    business_object_id: request.business_object_id || null,
    subject: request.subject || '',
    provider_id: request.provider_id || null,
    auth_level_required: request.auth_level_required || 'none',
    expires_at: request.expires_at || '',
    remark: request.remark || ''
  })
  participants.value = (data.participants || []).map((item) => ({
    role: item.role,
    party_type: item.party_type,
    display_name: item.display_name || '',
    email: item.email || '',
    mobile: item.mobile || '',
    order_no: item.order_no || 1,
    auth_level: item.auth_level || ''
  }))
  await loadAttachments()
  await nextTick()
  const documentIds = new Set((data.documents || []).map((doc) => doc.source_attachment_id))
  attachments.value
    .filter((item) => documentIds.has(item.id))
    .forEach((row) => attachmentTableRef.value?.toggleRowSelection(row, true))
}

onMounted(async () => {
  loading.value = true
  try {
    const [sceneRes, providerRes] = await Promise.all([
      listSignatureScenes(),
      listSignatureProviders()
    ])
    scenes.value = sceneRes?.data?.items || []
    providers.value = providerRes?.data?.items || []
    loadMeta()
    if (isEdit.value) {
      await loadEditDetail()
      return
    }
    const presetScene = route.query.scene
    if (route.query.object_type) {
      form.business_object_type = String(route.query.object_type)
      form.business_object_id = Number(route.query.object_id) || null
    }
    if (route.query.subject) form.subject = String(route.query.subject)
    if (presetScene) {
      form.scene = String(presetScene)
      applyScene(form.scene)
    }
  } catch (e) {
    showError(e?.message || '签署场景加载失败')
  } finally {
    loading.value = false
  }
})
</script>

<style scoped lang="scss">
.signature-create-page {
  height: 100%;
  overflow: auto;
}

.signature-create-page__body {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-md);
}

.signature-create-page__form {
  max-width: 720px;
}

.signature-create-page__add {
  margin-top: var(--spacing-sm);
}

.signature-create-page__hint {
  padding: 12px 0;
  font-size: 13px;
  color: var(--color-text-tertiary);
}
</style>