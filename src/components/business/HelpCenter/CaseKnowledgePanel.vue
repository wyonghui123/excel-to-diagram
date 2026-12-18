<!--
  [售后客服 T10 2026-12-18] 知识推荐侧栏面板（元数据驱动）
  - 推荐列表：后端按 case_type.config.kb_category + 已发布/可见性过滤下发；
  - 反馈原因枚举来自 kb_article_feedback BO 声明（optionsPath 下发）；
  - 列表与反馈路径均由 ui_view_config.detail.tabs[].props 配置，组件不硬编码接口。
-->
<template>
  <div class="cs-knowledge">
    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      show-icon
      class="cs-knowledge__alert"
    />

    <div v-loading="loading" class="cs-knowledge__list">
      <el-empty
        v-if="!loading && !articles.length"
        description="暂无推荐知识"
        :image-size="56"
      />
      <article
        v-for="article in articles"
        :key="article.id"
        class="kb-card"
      >
        <div class="kb-card__head">
          <span class="kb-card__title">{{ article.title || article.article_no }}</span>
          <el-tag v-if="article.category_code" size="small" type="info">
            {{ article.category_code }}
          </el-tag>
          <el-tag
            v-if="article.sensitivity && article.sensitivity !== 'PUBLIC'"
            size="small"
            type="warning"
          >{{ article.sensitivity }}</el-tag>
        </div>
        <div v-if="article.summary" class="kb-card__summary">{{ article.summary }}</div>
        <div class="kb-card__meta">
          <span v-if="article.article_no">{{ article.article_no }}</span>
          <span v-if="article.published_at">· {{ article.published_at }}</span>
        </div>

        <div class="kb-card__feedback">
          <template v-if="feedbackPath">
            <el-tag v-if="submitted[article.id]" size="small" type="success">
              已反馈
            </el-tag>
            <template v-else>
              <el-button
                size="small"
                :type="draftOf(article.id).helpful === 1 ? 'success' : 'default'"
                @click="draftOf(article.id).helpful = 1"
              >有用</el-button>
              <el-button
                size="small"
                :type="draftOf(article.id).helpful === 0 ? 'danger' : 'default'"
                @click="draftOf(article.id).helpful = 0"
              >无用</el-button>
              <el-select
                v-model="draftOf(article.id).reason_code"
                size="small"
                clearable
                placeholder="原因（可选）"
                class="kb-card__reason"
              >
                <el-option
                  v-for="opt in reasonOptions"
                  :key="opt.value"
                  :label="opt.label"
                  :value="opt.value"
                />
              </el-select>
              <el-button
                size="small"
                type="primary"
                :loading="submittingId === article.id"
                :disabled="draftOf(article.id).helpful === null || submittingId === article.id"
                @click="submitFeedback(article)"
              >提交反馈</el-button>
            </template>
          </template>
          <span v-else class="kb-card__hint">未配置反馈接口</span>
        </div>
      </article>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { apiV1 } from '@/utils/httpClient'
import { useMessage } from '@/composables/useMessage'

const props = defineProps({
  caseId: { type: [String, Number], required: true },
  config: { type: Object, default: () => ({}) }
})

const { success: showSuccess, error: showError } = useMessage()
const loading = ref(false)
const error = ref('')
const articles = ref([])
const reasonOptions = ref([])
const submittingId = ref(null)
const drafts = reactive({})
const submitted = reactive({})

const listPath = computed(() => props.config.listPath || '')
const optionsPath = computed(() => props.config.optionsPath || '')
const feedbackPath = computed(() => props.config.feedbackPath || '')

function withParams(template, params = {}) {
  return String(template || '').replace(/\{(\w+)\}/g, (_, key) => {
    const value = params[key]
    return encodeURIComponent(value === undefined || value === null ? '' : value)
  })
}

function draftOf(articleId) {
  if (!drafts[articleId]) {
    drafts[articleId] = { helpful: null, reason_code: '' }
  }
  return drafts[articleId]
}

async function loadOptions() {
  if (!optionsPath.value) return
  try {
    const res = await apiV1.get(optionsPath.value)
    if (!res.success) return
    reasonOptions.value = res.data?.feedback_reasons || []
  } catch (e) {
    // 选项失败不阻断列表，后端仍会校验 reason_code
  }
}

async function loadList() {
  if (!listPath.value) return
  loading.value = true
  error.value = ''
  try {
    const res = await apiV1.get(withParams(listPath.value, { id: props.caseId }))
    if (!res.success) {
      error.value = res.message || '知识推荐加载失败'
      articles.value = []
      return
    }
    articles.value = res.data?.items || []
    articles.value.forEach((article) => {
      delete submitted[article.id]
      draftOf(article.id)
    })
  } catch (e) {
    error.value = e?.message || '知识推荐加载失败'
  } finally {
    loading.value = false
  }
}

async function submitFeedback(article) {
  const draft = draftOf(article.id)
  if (draft.helpful === null || submittingId.value !== null) return
  submittingId.value = article.id
  try {
    const payload = { helpful: draft.helpful }
    if (draft.reason_code) payload.reason_code = draft.reason_code
    const res = await apiV1.post(
      withParams(feedbackPath.value, { article_id: article.id }),
      payload
    )
    if (!res.success) {
      showError(res.message || '反馈提交失败')
      return
    }
    submitted[article.id] = true
    showSuccess('感谢反馈')
  } catch (e) {
    showError(e)
  } finally {
    submittingId.value = null
  }
}

async function reload() {
  await Promise.all([loadOptions(), loadList()])
}

watch(() => props.caseId, () => reload())
onMounted(reload)
</script>

<style scoped>
.cs-knowledge { display: flex; flex-direction: column; gap: 10px; }
.cs-knowledge__alert { margin-bottom: 4px; }
.cs-knowledge__list { display: flex; flex-direction: column; gap: 8px; max-height: 460px; overflow: auto; }
.kb-card {
  border: 1px solid var(--el-border-color-lighter, #ebeef5);
  border-radius: 6px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.kb-card__head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.kb-card__title { font-weight: 600; }
.kb-card__summary { font-size: 13px; line-height: 1.5; color: var(--el-text-color-regular, #606266); }
.kb-card__meta { display: flex; gap: 6px; font-size: 12px; color: var(--el-text-color-secondary, #909399); }
.kb-card__feedback {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding-top: 4px;
  border-top: 1px dashed var(--el-border-color-lighter, #ebeef5);
}
.kb-card__reason { width: 150px; }
.kb-card__hint { font-size: 12px; color: var(--el-text-color-secondary, #909399); }
</style>
