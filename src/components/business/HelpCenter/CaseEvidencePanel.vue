<!--
  [售后客服 T10 2026-12-18] 通用举证侧栏面板（元数据驱动）
  - 列表 / 上传 / 提交动作路径均由 ui_view_config.detail.tabs[].props 下发；
  - 表单场景、证据类型、提交方枚举来自 case_evidence BO 声明（后端 optionsPath 下发）；
  - 文件走平台附件服务（attachment_links.target_type=case_evidence）。
-->
<template>
  <div class="cs-evidence">
    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      show-icon
      class="cs-evidence__alert"
    />

    <div v-if="listPath && submitActionPath" class="cs-evidence__composer">
      <div class="cs-evidence__composer-title">提交举证</div>
      <div class="cs-evidence__form">
        <el-select
          v-model="form.scene"
          size="small"
          placeholder="举证场景"
          filterable
          class="cs-evidence__select"
        >
          <el-option
            v-for="opt in options.scenes"
            :key="opt.value"
            :label="opt.label"
            :value="opt.value"
          />
        </el-select>
        <el-select
          v-model="form.evidence_type"
          size="small"
          placeholder="证据类型"
          filterable
          class="cs-evidence__select"
        >
          <el-option
            v-for="opt in options.evidenceTypes"
            :key="opt.value"
            :label="opt.label"
            :value="opt.value"
          />
        </el-select>
        <el-input
          v-model="form.content"
          size="small"
          type="textarea"
          :rows="2"
          placeholder="举证说明 / 凭证编号（可选）"
          class="cs-evidence__content"
        />
        <el-button
          type="primary"
          size="small"
          :loading="submitting"
          :disabled="!form.scene || !form.evidence_type || submitting"
          @click="submitEvidence"
        >提交举证</el-button>
      </div>
    </div>

    <div class="cs-evidence__header">
      <span>证据列表</span>
      <el-tag size="small" type="info">{{ items.length }}</el-tag>
    </div>

    <el-empty
      v-if="!loading && !items.length"
      description="暂无举证记录"
      :image-size="56"
    />
    <div v-else v-loading="loading" class="cs-evidence__list">
      <article
        v-for="item in items"
        :key="item.id"
        class="evidence-card"
      >
        <div class="evidence-card__head">
          <el-tag size="small" type="primary">
            {{ labelOf(options.scenes, item.scene) }}
          </el-tag>
          <el-tag size="small" type="info">
            {{ labelOf(options.evidenceTypes, item.evidence_type) }}
          </el-tag>
          <el-tag
            size="small"
            :type="resultTagType(item.result)"
          >{{ labelOf(options.resultOptions, item.result) }}</el-tag>
          <span class="evidence-card__meta">
            {{ item.submitted_at || item.created_at || '' }}
            <template v-if="item.created_by"> · {{ item.created_by }}</template>
          </span>
        </div>
        <div v-if="item.content" class="evidence-card__content">{{ item.content }}</div>
        <div v-if="item.remark" class="evidence-card__remark">备注：{{ item.remark }}</div>

        <div class="evidence-card__attachments">
          <div
            v-for="att in item.attachments || []"
            :key="att.id || att.attachment_id"
            class="evidence-attachment"
          >
            <span class="evidence-attachment__name">
              {{ att.file_name || att.original_file_name || ('附件 #' + att.attachment_id) }}
            </span>
            <span v-if="att.size_bytes" class="evidence-attachment__size">
              {{ formatSize(att.size_bytes) }}
            </span>
            <el-button
              v-if="att.attachment_id"
              link
              type="primary"
              size="small"
              @click="downloadAttachmentFile(item, att)"
            >下载</el-button>
          </div>
          <span v-if="!(item.attachments || []).length" class="evidence-card__no-file">
            暂无附件
          </span>
          <el-upload
            v-if="uploadPath"
            :show-file-list="false"
            :http-request="(opts) => uploadFile(item, opts)"
            :before-upload="beforeUpload"
          >
            <el-button
              size="small"
              link
              type="primary"
              :loading="uploadingId === item.id"
            >上传附件</el-button>
          </el-upload>
        </div>
      </article>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { apiV1 } from '@/utils/httpClient'
import { downloadAttachment } from '@/services/meta/attachmentService'
import { useMessage } from '@/composables/useMessage'

const props = defineProps({
  caseId: { type: [String, Number], required: true },
  config: { type: Object, default: () => ({}) }
})
const emit = defineEmits(['changed'])

const { success: showSuccess, error: showError } = useMessage()
const loading = ref(false)
const error = ref('')
const items = ref([])
const submitting = ref(false)
const uploadingId = ref(null)

const options = reactive({
  scenes: [],
  evidenceTypes: [],
  subjectTypes: [],
  submittedByTypes: [],
  resultOptions: []
})

const form = reactive({
  scene: '',
  evidence_type: '',
  content: ''
})

const listPath = computed(() => props.config.listPath || '')
const optionsPath = computed(() => props.config.optionsPath || '')
const submitActionPath = computed(() => props.config.submitActionPath || '')
const uploadPath = computed(() => props.config.uploadPath || '')

function withParams(template, params = {}) {
  return String(template || '').replace(/\{(\w+)\}/g, (_, key) => {
    const value = params[key]
    return encodeURIComponent(value === undefined || value === null ? '' : value)
  })
}

function labelOf(list, value) {
  const hit = (list || []).find(item => item.value === value)
  return hit?.label || value || '—'
}

function resultTagType(value) {
  if (value === 'ACCEPTED') return 'success'
  if (value === 'REJECTED') return 'danger'
  return 'warning'
}

function formatSize(bytes) {
  const n = Number(bytes)
  if (!Number.isFinite(n) || n <= 0) return ''
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

async function loadOptions() {
  if (!optionsPath.value) return
  try {
    const res = await apiV1.get(optionsPath.value)
    if (!res.success) return
    const data = res.data || {}
    options.scenes = data.scenes || []
    options.evidenceTypes = data.evidence_types || []
    options.subjectTypes = data.subject_types || []
    options.submittedByTypes = data.submitted_by_types || []
    options.resultOptions = data.results || []
  } catch (e) {
    // 枚举加载失败不阻断列表展示，提交时仍由后端校验
  }
}

async function loadList() {
  if (!listPath.value) return
  loading.value = true
  error.value = ''
  try {
    const res = await apiV1.get(withParams(listPath.value, { id: props.caseId }))
    if (!res.success) {
      error.value = res.message || '证据加载失败'
      items.value = []
      return
    }
    items.value = res.data?.items || []
  } catch (e) {
    error.value = e?.message || '证据加载失败'
  } finally {
    loading.value = false
  }
}

async function submitEvidence() {
  if (!form.scene || !form.evidence_type || submitting.value) return
  submitting.value = true
  try {
    const payload = {
      scene: form.scene,
      evidence_type: form.evidence_type,
      content: form.content || undefined
    }
    const res = await apiV1.post(
      withParams(submitActionPath.value, { id: props.caseId }),
      payload
    )
    if (!res.success) {
      showError(res.message || '提交举证失败')
      return
    }
    showSuccess('举证已提交')
    form.scene = ''
    form.evidence_type = ''
    form.content = ''
    await loadList()
    emit('changed')
  } catch (e) {
    showError(e)
  } finally {
    submitting.value = false
  }
}

function beforeUpload(file) {
  const limitMb = Number(props.config.maxFileSizeMb || 20)
  if (file.size > limitMb * 1024 * 1024) {
    showError(`「${file.name}」超过 ${limitMb}MB 上限`)
    return false
  }
  return true
}

async function uploadFile(item, uploadOptions) {
  const path = withParams(uploadPath.value, {
    id: props.caseId,
    evidence_id: item.id
  })
  const formData = new FormData()
  formData.append('file', uploadOptions.file)
  if (props.config.linkRole) formData.append('link_role', props.config.linkRole)
  if (props.config.category) formData.append('category', props.config.category)
  uploadingId.value = item.id
  try {
    const res = await apiV1.post(path, formData, { timeout: 120000 })
    if (!res.success) {
      showError(res.message || '附件上传失败')
      return
    }
    showSuccess(`「${uploadOptions.file.name}」上传成功`)
    await loadList()
    emit('changed')
  } catch (e) {
    showError(e)
  } finally {
    uploadingId.value = null
  }
}

async function downloadAttachmentFile(item, att) {
  try {
    const res = await downloadAttachment(
      { id: att.attachment_id, file_name: att.file_name || att.original_file_name },
      {
        targetType: props.config.attachmentTargetType || 'case_evidence',
        targetId: item.id
      }
    )
    if (res && !res.success) showError(res.message || '附件下载失败')
  } catch (e) {
    showError(e)
  }
}

async function reload() {
  await Promise.all([loadOptions(), loadList()])
}

watch(() => props.caseId, () => reload())
defineExpose({ reload })
onMounted(reload)
</script>

<style scoped>
.cs-evidence { display: flex; flex-direction: column; gap: 12px; }
.cs-evidence__alert { margin-bottom: 4px; }
.cs-evidence__composer {
  border: 1px solid var(--el-border-color-lighter, #ebeef5);
  border-radius: 8px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.cs-evidence__composer-title { font-weight: 600; font-size: 13px; }
.cs-evidence__form { display: flex; flex-wrap: wrap; gap: 8px; align-items: flex-start; }
.cs-evidence__select { width: 150px; }
.cs-evidence__content { flex: 1; min-width: 220px; }
.cs-evidence__header {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
}
.cs-evidence__list { display: flex; flex-direction: column; gap: 8px; max-height: 460px; overflow: auto; }
.evidence-card {
  border: 1px solid var(--el-border-color-lighter, #ebeef5);
  border-radius: 6px;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.evidence-card__head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.evidence-card__meta { font-size: 12px; color: var(--el-text-color-secondary, #909399); }
.evidence-card__content { white-space: pre-wrap; word-break: break-word; line-height: 1.5; }
.evidence-card__remark { font-size: 12px; color: var(--el-text-color-secondary, #909399); }
.evidence-card__attachments {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  padding-top: 4px;
  border-top: 1px dashed var(--el-border-color-lighter, #ebeef5);
}
.evidence-attachment { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; }
.evidence-attachment__size { color: var(--el-text-color-secondary, #909399); }
.evidence-card__no-file { font-size: 12px; color: var(--el-text-color-secondary, #909399); }
</style>
