<!--
  [B6-T8 2026-12-15] 知识文章反馈面板（读时聚合 + 原因分布 + 明细）
  - 聚合与明细由 /api/v1/kb/articles/<id>/feedback 读时计算（D-B6-18）；
  - 反馈原因/来源 label 由后端读取 BO YAML 内联枚举下发，前端不硬编码。
-->
<template>
  <div v-loading="loading" class="kb-feedback">
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon class="kb-feedback__alert" />
    <div class="kb-feedback__stats">
      <div class="stat-card">
        <div class="stat-card__value">{{ stats.total ?? 0 }}</div>
        <div class="stat-card__label">反馈总数</div>
      </div>
      <div class="stat-card">
        <div class="stat-card__value">{{ stats.helpful_count ?? 0 }}</div>
        <div class="stat-card__label">有用</div>
      </div>
      <div class="stat-card">
        <div class="stat-card__value">{{ stats.not_helpful_count ?? 0 }}</div>
        <div class="stat-card__label">无用</div>
      </div>
      <div class="stat-card">
        <div class="stat-card__value">{{ helpfulRateText }}</div>
        <div class="stat-card__label">有用率</div>
      </div>
    </div>

    <div v-if="reasonRows.length" class="kb-feedback__reasons">
      <span class="kb-feedback__subtitle">原因分布</span>
      <div class="kb-feedback__reason-list">
        <el-tag v-for="row in reasonRows" :key="row.code" type="info" effect="plain">
          {{ row.label }}：{{ row.count }}
        </el-tag>
      </div>
    </div>

    <el-table :data="items" size="small" empty-text="暂无反馈记录">
      <el-table-column label="时间" min-width="160">
        <template #default="{ row }">{{ row.created_at || '—' }}</template>
      </el-table-column>
      <el-table-column label="是否有用" width="100">
        <template #default="{ row }">
          <el-tag :type="isHelpful(row) ? 'success' : 'danger'" size="small">
            {{ isHelpful(row) ? '有用' : '无用' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="原因" min-width="160">
        <template #default="{ row }">{{ row.reason_label || row.reason_code || '—' }}</template>
      </el-table-column>
      <el-table-column label="来源" width="120">
        <template #default="{ row }">{{ row.source_label || row.source || '—' }}</template>
      </el-table-column>
      <el-table-column label="搜索词" min-width="180">
        <template #default="{ row }">{{ row.query_text || '—' }}</template>
      </el-table-column>
    </el-table>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { helpdeskApi } from '@/utils/api'

const props = defineProps({
  articleId: { type: [String, Number], required: true }
})

const loading = ref(false)
const error = ref('')
const stats = ref({})
const items = ref([])
const reasonOptions = ref([])

const helpfulRateText = computed(() => {
  const rate = stats.value.helpful_rate
  if (rate === null || rate === undefined) return '—'
  return `${Math.round(Number(rate) * 1000) / 10}%`
})

const reasonRows = computed(() => items.value.reduce((acc, item) => {
  const code = item.reason_code || ''
  if (!code) return acc
  const label = item.reason_label ||
    (reasonOptions.value.find((opt) => opt.value === code)?.label || code)
  const existing = acc.find((row) => row.code === code)
  if (existing) existing.count += 1
  else acc.push({ code, label, count: 1 })
  return acc
}, []))

function isHelpful(row) {
  return Number(row.helpful || 0) === 1
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const result = await helpdeskApi.getArticleFeedback(props.articleId)
    if (!result.success) {
      error.value = result.message || '反馈加载失败'
      return
    }
    const data = result.data || {}
    stats.value = data.stats || {}
    items.value = data.items || []
    reasonOptions.value = data.reason_options || []
  } catch (e) {
    error.value = e?.message || '反馈加载失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.kb-feedback__alert { margin-bottom: 12px; }
.kb-feedback__stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(120px, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}
.stat-card {
  border: 1px solid var(--el-border-color-lighter, #ebeef5);
  border-radius: 8px;
  padding: 10px 12px;
  text-align: center;
}
.stat-card__value { font-size: 20px; font-weight: 600; }
.stat-card__label { font-size: 12px; color: var(--el-text-color-secondary, #909399); margin-top: 4px; }
.kb-feedback__reasons { margin-bottom: 12px; }
.kb-feedback__subtitle { font-weight: 600; margin-right: 8px; }
.kb-feedback__reason-list { display: inline-flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
</style>
