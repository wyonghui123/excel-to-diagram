<!--
  [B6-T7 2026-12-15] 我的工单（/self/help/cases）
  - 仅当前登录人提交的工单；状态字段按后端返回值展示（前端不维护状态枚举）。
-->
<template>
  <PageShell title="我的工单" subtitle="查看提交的问题与处理进度">
    <template #title-bar-actions>
      <el-button @click="router.push('/self/help')">帮助中心</el-button>
      <el-button type="primary" @click="router.push('/self/help')">提交问题</el-button>
    </template>

    <el-alert v-if="loadError" :title="loadError" type="error" :closable="false" show-icon class="mb" />

    <div v-loading="loading">
      <el-empty v-if="!loading && !items.length" description="暂无工单" :image-size="70" />
      <div v-else class="case-list">
        <article v-for="item in items" :key="item.id" class="case-card" @click="openDetail(item)">
          <div class="case-card__head">
            <span class="case-card__no">{{ item.case_no }}</span>
            <el-tag size="small" type="info">{{ item.status }}</el-tag>
          </div>
          <div class="case-card__title">{{ item.title }}</div>
          <div class="case-card__meta">
            <span>提交：{{ item.opened_at || '—' }}</span>
            <span v-if="item.due_at">响应期限：{{ item.due_at }}</span>
          </div>
        </article>
      </div>
    </div>
  </PageShell>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { PageShell } from '@/components/common'
import { selfHelpApi } from '@/utils/api'

const router = useRouter()
const items = ref([])
const loading = ref(false)
const loadError = ref('')

function openDetail(row) {
  router.push(`/self/help/cases/${row.id}`)
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const result = await selfHelpApi.listCases({ limit: 50 })
    if (!result.success) {
      loadError.value = result.message || '工单加载失败'
      return
    }
    items.value = result.data?.items || []
  } catch (e) {
    loadError.value = e?.message || '工单加载失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.mb { margin-bottom: 12px; }
.case-list { display: flex; flex-direction: column; gap: 10px; }
.case-card {
  border: 1px solid var(--el-border-color-lighter, #ebeef5);
  border-radius: 8px;
  padding: 12px;
  cursor: pointer;
}
.case-card:hover { border-color: var(--el-color-primary-light-3, #79bbff); }
.case-card__head { display: flex; justify-content: space-between; align-items: center; }
.case-card__no { font-size: 13px; color: var(--el-text-color-secondary, #909399); }
.case-card__title { font-weight: 600; margin: 6px 0; }
.case-card__meta { display: flex; gap: 16px; font-size: 12px; color: var(--el-text-color-secondary, #909399); }
</style>
