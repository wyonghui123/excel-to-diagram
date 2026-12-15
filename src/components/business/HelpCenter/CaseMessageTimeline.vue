<!--
  [B6-T6 2026-12-15] 通用工单消息时间线（服务台类 case 复用）
  - 员工可见回复（PUBLIC）与内部备注（INTERNAL）分栏展示；
  - 内部备注栏可见性由后端 can_internal 决定（权限 case_message:read_internal）；
  - 发送统一走 /api/v1/helpdesk/cases/<id>/messages，首响/阶段联动在服务层。
-->
<template>
  <div v-loading="loading" class="case-messages">
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon class="case-messages__alert" />
    <div class="case-messages__grid" :class="{ 'is-single': !canInternal }">
      <section class="case-messages__column">
        <header class="case-messages__header">
          <span>员工可见消息（{{ publicMessages.length }}）</span>
          <el-tag size="small" type="info">{{ publicMessages.length }}</el-tag>
        </header>
        <el-empty v-if="!publicMessages.length" description="暂无消息" :image-size="56" />
        <article v-for="item in publicMessages" :key="item.id" class="msg-card">
          <div class="msg-card__meta">
            <el-tag size="small" type="primary">{{ directionLabel(item.direction) }}</el-tag>
            <span class="msg-card__author">{{ item.author_name || '—' }}</span>
            <span class="msg-card__time">{{ item.created_at || '' }}</span>
          </div>
          <div class="msg-card__body">{{ item.body }}</div>
        </article>
        <div class="case-messages__composer">
          <el-input
            v-model="replyBody"
            type="textarea"
            :rows="3"
            :placeholder="publicPlaceholder"
          />
          <el-button
            type="primary"
            :loading="sending === 'PUBLIC'"
            :disabled="!replyBody.trim() || sending !== ''"
            @click="submit('PUBLIC')"
          >
            发送回复
          </el-button>
        </div>
      </section>

      <section v-if="canInternal" class="case-messages__column case-messages__column--internal">
        <header class="case-messages__header">
          <span>内部备注</span>
          <el-tag size="small" type="warning">员工不可见</el-tag>
        </header>
        <el-empty v-if="!internalMessages.length" description="暂无内部备注" :image-size="56" />
        <article v-for="item in internalMessages" :key="item.id" class="msg-card msg-card--internal">
          <div class="msg-card__meta">
            <el-tag size="small" type="warning">{{ directionLabel(item.direction) }}</el-tag>
            <span class="msg-card__author">{{ item.author_name || '—' }}</span>
            <span class="msg-card__time">{{ item.created_at || '' }}</span>
          </div>
          <div class="msg-card__body">{{ item.body }}</div>
        </article>
        <div class="case-messages__composer">
          <el-input
            v-model="noteBody"
            type="textarea"
            :rows="3"
            placeholder="仅服务人员可见的内部备注"
          />
          <el-button
            type="warning"
            plain
            :loading="sending === 'INTERNAL'"
            :disabled="!noteBody.trim() || sending !== ''"
            @click="submit('INTERNAL')"
          >
            保存备注
          </el-button>
        </div>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { helpdeskApi } from '@/utils/api'
import { useMessage } from '@/composables/useMessage'

const props = defineProps({
  caseId: { type: [String, Number], required: true }
})
const emit = defineEmits(['changed'])

const { success: showSuccess, error: showError } = useMessage()
const loading = ref(false)
const error = ref('')
const items = ref([])
const canInternal = ref(false)
const replyBody = ref('')
const noteBody = ref('')
const sending = ref('')

const DIRECTION_LABELS = {
  EMPLOYEE: '员工',
  AGENT: '服务人员',
  SYSTEM: '系统'
}

const publicMessages = computed(
  () => items.value.filter((item) => item.visibility === 'PUBLIC'))
const internalMessages = computed(
  () => items.value.filter((item) => item.visibility === 'INTERNAL'))
const publicPlaceholder = computed(
  () => '回复员工（员工可见，发送后记录首响时间）')

function directionLabel(value) {
  return DIRECTION_LABELS[value] || value || '—'
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const result = await helpdeskApi.listMessages(props.caseId)
    if (!result.success) {
      error.value = result.message || '消息加载失败'
      return
    }
    const data = result.data || {}
    items.value = data.items || []
    canInternal.value = Boolean(data.can_internal)
  } catch (e) {
    error.value = e?.message || '消息加载失败'
  } finally {
    loading.value = false
  }
}

async function submit(visibility) {
  const body = visibility === 'INTERNAL' ? noteBody.value : replyBody.value
  if (!body.trim()) return
  sending.value = visibility
  try {
    const result = await helpdeskApi.postMessage(props.caseId, {
      body: body.trim(),
      visibility
    })
    if (!result.success) {
      showError(result.message || '发送失败')
      return
    }
    if (visibility === 'INTERNAL') noteBody.value = ''
    else replyBody.value = ''
    showSuccess(visibility === 'INTERNAL' ? '内部备注已保存' : '回复已发送')
    await load()
    emit('changed')
  } catch (e) {
    showError(e)
  } finally {
    sending.value = ''
  }
}

defineExpose({ reload: load })

onMounted(load)
</script>

<style scoped>
.case-messages__alert { margin-bottom: 12px; }
.case-messages__grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.case-messages__grid.is-single { grid-template-columns: 1fr; }
.case-messages__column {
  border: 1px solid var(--el-border-color-lighter, #ebeef5);
  border-radius: 8px;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.case-messages__column--internal {
  border-color: var(--el-color-warning-light-5, #f3d19e);
  background: var(--el-color-warning-light-9, #fdf6ec);
}
.case-messages__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-weight: 600;
}
.msg-card {
  border: 1px solid var(--el-border-color-lighter, #ebeef5);
  border-radius: 6px;
  padding: 8px 10px;
  background: var(--el-bg-color, #fff);
}
.msg-card--internal { background: #fffdf5; }
.msg-card__meta {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--el-text-color-secondary, #909399);
  margin-bottom: 4px;
}
.msg-card__body { white-space: pre-wrap; word-break: break-word; line-height: 1.5; }
.case-messages__composer { display: flex; flex-direction: column; gap: 8px; align-items: flex-end; }
</style>
