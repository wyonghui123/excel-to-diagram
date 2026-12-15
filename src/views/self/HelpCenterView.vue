<!--
  [B6-T7 2026-12-15] 通用员工帮助中心（/self/help）
  - 可建单类型 / 分类 / 反馈原因全部来自 GET /api/v1/self/help/types；
  - 不写死任何域、分类、类型码或入口文案，其他内部服务台新增 case_type 后可直接复用。
-->
<template>
  <PageShell title="帮助中心" subtitle="搜索知识 · 提交问题 · 跟踪进度">
    <template #title-bar-actions>
      <el-button @click="router.push('/self/help/cases')">我的工单</el-button>
    </template>

    <el-alert v-if="metaError" :title="metaError" type="error" :closable="false" show-icon class="mb" />

    <AppCard title="知识搜索" class="mb">
      <div class="search-bar">
        <el-input
          v-model="keyword"
          placeholder="输入关键字搜索知识文章"
          clearable
          style="max-width: 320px"
          @keyup.enter="searchArticles"
        />
        <el-select v-model="category" placeholder="全部分类" clearable style="width: 180px" @change="searchArticles">
          <el-option v-for="item in categories" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
        <el-button type="primary" :loading="articleLoading" @click="searchArticles">搜索</el-button>
      </div>
      <el-empty v-if="!articleLoading && !articles.length" description="暂无匹配的知识文章" :image-size="60" />
      <div v-else v-loading="articleLoading" class="article-list">
        <article v-for="item in articles" :key="item.id" class="article-card" @click="openArticle(item)">
          <div class="article-card__head">
            <span class="article-card__title">{{ item.title }}</span>
            <el-tag v-if="item.category_code" size="small" type="info">{{ categoryLabel(item.category_code) }}</el-tag>
          </div>
          <div class="article-card__summary">{{ item.summary }}</div>
          <div class="article-card__meta">
            <span>{{ item.article_no }}</span>
            <span v-if="item.helpful_rate !== null && item.helpful_rate !== undefined">
              有用率 {{ Math.round(Number(item.helpful_rate) * 1000) / 10 }}%
            </span>
          </div>
        </article>
      </div>
    </AppCard>

    <AppCard title="提交问题">
      <el-empty v-if="!types.length" description="当前没有可提交的问题类型" :image-size="60" />
      <el-form v-else label-position="top" class="help-form">
        <el-form-item label="问题类型" required>
          <el-select v-model="form.type" placeholder="请选择问题类型" style="width: 320px" @change="onTypeChange">
            <el-option v-for="item in types" :key="item.code" :label="item.name" :value="item.code" />
          </el-select>
          <div v-if="selectedType?.description" class="hint">{{ selectedType.description }}</div>
        </el-form-item>
        <el-form-item label="标题" required>
          <el-input v-model="form.title" maxlength="120" placeholder="用一句话描述你的问题" />
        </el-form-item>
        <el-form-item v-if="selectedType?.reasons?.length" label="问题分类">
          <el-select v-model="form.reason_code" placeholder="请选择" clearable style="width: 320px">
            <el-option v-for="item in selectedType.reasons" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
        </el-form-item>
        <el-form-item label="详细描述">
          <el-input v-model="form.description" type="textarea" :rows="4" placeholder="补充背景、诉求或期望结果" />
        </el-form-item>
        <div v-if="recommended.length" class="recommended">
          <div class="recommended__title">相关问题知识</div>
          <article
            v-for="item in recommended"
            :key="item.id"
            class="article-card article-card--compact"
            @click="openArticle(item)"
          >
            <span class="article-card__title">{{ item.title }}</span>
            <span class="article-card__summary">{{ item.summary }}</span>
          </article>
        </div>
        <el-form-item>
          <el-button type="primary" :loading="submitting" @click="submitCase">提交问题</el-button>
        </el-form-item>
      </el-form>
    </AppCard>

    <el-dialog v-model="articleDialog.visible" :title="articleDialog.article?.title || '知识文章'" width="720px">
      <div v-loading="articleDialog.loading" class="article-detail">
        <div class="article-detail__summary">{{ articleDialog.article?.summary }}</div>
        <div class="article-detail__body">{{ articleDialog.article?.body }}</div>
        <div class="feedback-box">
          <div class="feedback-box__title">这篇文章对你有帮助吗？</div>
          <el-radio-group v-model="feedback.helpful" @change="onHelpfulChange">
            <el-radio :value="true">有用</el-radio>
            <el-radio :value="false">无用</el-radio>
          </el-radio-group>
          <template v-if="feedback.helpful === false">
            <el-select v-model="feedback.reason_code" placeholder="请选择原因" clearable style="width: 240px">
              <el-option v-for="item in feedbackReasons" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
            <el-input v-model="feedback.query_text" placeholder="你原本想找什么？（可选）" style="max-width: 260px" />
          </template>
          <el-button
            type="primary"
            size="small"
            :loading="feedback.submitting"
            :disabled="feedback.helpful === null || isCustomArticle()"
            @click="submitFeedback"
          >提交反馈</el-button>
          <span v-if="feedback.submitted" class="feedback-box__done">已感谢你的反馈</span>
        </div>
      </div>
    </el-dialog>
  </PageShell>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import { selfHelpApi } from '@/utils/api'
import { useMessage } from '@/composables/useMessage'

const router = useRouter()
const { success: showSuccess, error: showError } = useMessage()

const types = ref([])
const categories = ref([])
const feedbackReasons = ref([])
const metaError = ref('')

const keyword = ref('')
const category = ref('')
const articles = ref([])
const articleLoading = ref(false)

const form = reactive({
  type: '',
  title: '',
  description: '',
  reason_code: '',
  reason_text: ''
})
const recommended = ref([])
const submitting = ref(false)

const articleDialog = reactive({ visible: false, loading: false, article: null })
const feedback = reactive({
  helpful: null,
  reason_code: '',
  query_text: '',
  submitting: false,
  submitted: false
})

const selectedType = computed(
  () => types.value.find((item) => item.code === form.type) || null)

function categoryLabel(value) {
  return categories.value.find((item) => item.value === value)?.label || value
}

async function loadMeta() {
  metaError.value = ''
  try {
    const result = await selfHelpApi.getTypes()
    if (!result.success) {
      metaError.value = result.message || '帮助中心配置加载失败'
      return
    }
    const data = result.data || {}
    types.value = data.items || []
    categories.value = data.categories || []
    feedbackReasons.value = data.feedback_reasons || []
  } catch (e) {
    metaError.value = e?.message || '帮助中心配置加载失败'
  }
}

async function searchArticles() {
  articleLoading.value = true
  try {
    const params = { limit: 50 }
    if (keyword.value.trim()) params.q = keyword.value.trim()
    if (category.value) params.category = category.value
    const result = await selfHelpApi.listArticles(params)
    articles.value = result.success ? (result.data?.items || []) : []
    if (!result.success) showError(result.message || '知识搜索失败')
  } catch (e) {
    showError(e)
  } finally {
    articleLoading.value = false
  }
}

async function onTypeChange() {
  form.reason_code = ''
  recommended.value = []
  const current = selectedType.value
  if (!current?.kb_category) return
  try {
    const result = await selfHelpApi.listArticles({ category: current.kb_category, limit: 3 })
    recommended.value = result.success ? (result.data?.items || []) : []
  } catch {
    recommended.value = []
  }
}

async function openArticle(row) {
  articleDialog.visible = true
  articleDialog.loading = true
  articleDialog.article = row
  feedback.helpful = null
  feedback.reason_code = ''
  feedback.query_text = ''
  feedback.submitted = false
  try {
    const result = await selfHelpApi.getArticle(row.id)
    if (result.success && result.data) articleDialog.article = result.data
    else if (!result.success) showError(result.message || '文章加载失败')
  } catch (e) {
    showError(e)
  } finally {
    articleDialog.loading = false
  }
}

function isCustomArticle() {
  return Boolean(feedback.submitted)
}

function onHelpfulChange(value) {
  if (value === true) {
    feedback.reason_code = ''
    feedback.query_text = ''
  }
}

async function submitFeedback() {
  if (feedback.helpful === null || !articleDialog.article?.id) return
  feedback.submitting = true
  try {
    const result = await selfHelpApi.submitArticleFeedback(articleDialog.article.id, {
      helpful: feedback.helpful,
      reason_code: feedback.helpful ? '' : feedback.reason_code,
      query_text: feedback.query_text || '',
      source: 'ARTICLE'
    })
    if (!result.success) {
      showError(result.message || '反馈提交失败')
      return
    }
    feedback.submitted = true
    showSuccess('反馈已提交')
  } catch (e) {
    showError(e)
  } finally {
    feedback.submitting = false
  }
}

async function submitCase() {
  if (!form.type || !form.title.trim()) {
    showError('请先选择问题类型并填写标题')
    return
  }
  submitting.value = true
  try {
    const result = await selfHelpApi.createCase({
      type: form.type,
      title: form.title.trim(),
      description: form.description,
      reason_code: form.reason_code,
      reason_text: form.reason_text
    })
    if (!result.success) {
      showError(result.message || '提交失败')
      return
    }
    const created = result.data?.case || {}
    showSuccess('问题已提交')
    if (created.id) router.push(`/self/help/cases/${created.id}`)
    else router.push('/self/help/cases')
  } catch (e) {
    showError(e)
  } finally {
    submitting.value = false
  }
}

onMounted(async () => {
  await loadMeta()
  await searchArticles()
})
</script>

<style scoped>
.mb { margin-bottom: 16px; }
.search-bar { display: flex; gap: 8px; margin-bottom: 12px; flex-wrap: wrap; }
.article-list { display: flex; flex-direction: column; gap: 10px; }
.article-card {
  border: 1px solid var(--el-border-color-lighter, #ebeef5);
  border-radius: 8px;
  padding: 10px 12px;
  cursor: pointer;
}
.article-card:hover { border-color: var(--el-color-primary-light-3, #79bbff); }
.article-card--compact { display: flex; flex-direction: column; gap: 4px; }
.article-card__head { display: flex; align-items: center; gap: 8px; }
.article-card__title { font-weight: 600; }
.article-card__summary { font-size: 13px; color: var(--el-text-color-secondary, #606266); margin-top: 4px; }
.article-card__meta { display: flex; gap: 16px; font-size: 12px; color: var(--el-text-color-secondary, #909399); margin-top: 4px; }
.hint { font-size: 12px; color: var(--el-text-color-secondary, #909399); margin-top: 4px; }
.recommended { margin: 8px 0 14px; display: flex; flex-direction: column; gap: 8px; }
.recommended__title { font-size: 13px; font-weight: 600; }
.article-detail__summary {
  background: var(--el-fill-color-light, #f5f7fa);
  border-radius: 6px;
  padding: 8px 10px;
  margin-bottom: 12px;
}
.article-detail__body { white-space: pre-wrap; line-height: 1.7; min-height: 80px; }
.feedback-box {
  margin-top: 16px;
  border-top: 1px solid var(--el-border-color-lighter, #ebeef5);
  padding-top: 12px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}
.feedback-box__title { width: 100%; font-weight: 600; }
.feedback-box__done { color: var(--el-color-success, #67c23a); font-size: 13px; }
</style>
