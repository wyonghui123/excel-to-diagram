<!--
  [B6-T7 2026-12-15] 员工工单详情（/self/help/cases/:id）
  - 数据来自 /api/v1/self/help/cases/<id>（仅本人、仅 PUBLIC 消息）；
  - 关闭/重开/满意度按钮可用性完全取后端 available_actions（前端不写状态判断）。
-->
<template>
  <PageShell :title="caseData.case_no || '工单详情'" :subtitle="caseData.title || ''">
    <template #title-bar-actions>
      <el-button @click="router.push('/self/help/cases')">返回工单列表</el-button>
      <el-button @click="router.push('/self/help')">帮助中心</el-button>
    </template>

    <el-skeleton v-if="loading" :rows="6" animated />
    <el-alert v-else-if="loadError" :title="loadError" type="error" :closable="false" show-icon />
    <div v-else class="detail">
      <AppCard title="工单信息">
        <div class="info-grid">
          <div class="info-row"><span class="info-row__label">状态</span><el-tag size="small">{{ caseData.status || '—' }}</el-tag></div>
          <div class="info-row"><span class="info-row__label">严重度</span><span>{{ caseData.severity || '—' }}</span></div>
          <div class="info-row"><span class="info-row__label">提交时间</span><span>{{ caseData.opened_at || '—' }}</span></div>
          <div class="info-row"><span class="info-row__label">响应期限</span><span>{{ caseData.first_response_due_at || '—' }}</span></div>
          <div class="info-row"><span class="info-row__label">解决期限</span><span>{{ caseData.due_at || '—' }}</span></div>
          <div class="info-row"><span class="info-row__label">问题分类</span><span>{{ caseData.reason_text || caseData.reason_code || '—' }}</span></div>
        </div>
        <div class="description">{{ caseData.description || '' }}</div>
        <div v-if="caseData.resolution_note" class="resolution">
          <span class="info-row__label">处理结果</span>
          <div>{{ caseData.resolution_note }}</div>
        </div>
      </AppCard>

      <AppCard title="处理动作">
        <div class="action-row">
          <el-tooltip
            v-for="action in actionButtons"
            :key="action.code"
            :content="action.enabled ? '' : action.reason"
            :disabled="action.enabled"
          >
            <span>
              <el-button
                :type="action.type"
                :plain="action.plain"
                :disabled="!action.enabled"
                :loading="acting === action.code"
                @click="triggerAction(action)"
              >{{ action.label }}</el-button>
            </span>
          </el-tooltip>
        </div>
        <div v-if="reopenVisible" class="reopen-box">
          <el-input v-model="reopenReason" placeholder="请说明重开原因" />
          <el-button type="warning" :loading="acting === 'reopen'" @click="submitReopen">确认重开</el-button>
        </div>
        <div v-if="canSubmitCsat" class="csat-box">
          <div class="csat-box__title">本次服务满意度</div>
          <el-radio-group v-model="csatForm.score">
            <el-radio-button v-for="n in 5" :key="n" :value="n">{{ n }}</el-radio-button>
          </el-radio-group>
          <el-input v-model="csatForm.comment" type="textarea" :rows="2" placeholder="补充评价（可选）" />
          <el-button type="primary" size="small" :loading="acting === 'csat'" @click="submitCsat">提交评价</el-button>
        </div>
        <div v-if="csatSubmitted" class="csat-result">
          已提交满意度：{{ csat.score }} 分<span v-if="csat.comment">，{{ csat.comment }}</span>
        </div>
      </AppCard>

      <AppCard title="沟通记录">
        <el-empty v-if="!messages.length" description="暂无消息" :image-size="60" />
        <article v-for="item in messages" :key="item.id" class="msg-card">
          <div class="msg-card__meta">
            <el-tag size="small" type="info">{{ directionLabel(item.direction) }}</el-tag>
            <span>{{ item.author_name || '—' }}</span>
            <span>{{ item.created_at || '' }}</span>
          </div>
          <div class="msg-card__body">{{ item.body }}</div>
        </article>
        <div class="composer">
          <el-input v-model="replyBody" type="textarea" :rows="3" placeholder="补充说明或回复" />
          <el-button type="primary" :loading="posting" :disabled="!replyBody.trim()" @click="sendMessage">发送</el-button>
        </div>
      </AppCard>
    </div>
  </PageShell>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import { selfHelpApi } from '@/utils/api'
import { useMessage } from '@/composables/useMessage'

const route = useRoute()
const router = useRouter()
const { success: showSuccess, error: showError } = useMessage()

const loading = ref(true)
const loadError = ref('')
const caseData = ref({})
const messages = ref([])
const availableActions = ref([])
const csat = ref({})
const replyBody = ref('')
const posting = ref(false)
const acting = ref('')
const reopenVisible = ref(false)
const reopenReason = ref('')
const csatForm = reactive({ score: null, comment: '' })

const ACTION_META = {
  close: { label: '关闭工单', type: 'primary', plain: true },
  reopen: { label: '重开工单', type: 'warning', plain: true },
  csat: { label: '提交满意度', type: 'success', plain: true }
}

const caseId = computed(() => route.params.id)

const csatSubmitted = computed(() => Boolean(csat.value?.submitted))

const actionButtons = computed(() => availableActions.value
  .filter((item) => ACTION_META[item.code])
  .map((item) => ({
    code: item.code,
    enabled: Boolean(item.enabled),
    reason: item.reason || '',
    ...ACTION_META[item.code]
  })))

const canSubmitCsat = computed(() => {
  if (!csat.value?.enabled || csat.value?.submitted) return false
  const csatAction = availableActions.value.find((item) => item.code === 'csat')
  return Boolean(csatAction?.enabled)
})

function directionLabel(value) {
  if (value === 'EMPLOYEE') return '我'
  if (value === 'AGENT') return '服务人员'
  if (value === 'SYSTEM') return '系统'
  return value || '—'
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const result = await selfHelpApi.getCase(caseId.value)
    if (!result.success) {
      loadError.value = result.message || '工单加载失败'
      return
    }
    const data = result.data || {}
    caseData.value = data.case || {}
    messages.value = data.messages || []
    csat.value = data.csat || {}
    availableActions.value = data.available_actions || []
  } catch (e) {
    loadError.value = e?.message || '工单加载失败'
  } finally {
    loading.value = false
  }
}

async function sendMessage() {
  if (!replyBody.value.trim()) return
  posting.value = true
  try {
    const result = await selfHelpApi.postMessage(caseId.value, { body: replyBody.value.trim() })
    if (!result.success) {
      showError(result.message || '发送失败')
      return
    }
    replyBody.value = ''
    await load()
  } catch (e) {
    showError(e)
  } finally {
    posting.value = false
  }
}

async function triggerAction(action) {
  if (action.code === 'close') await closeCase()
  else if (action.code === 'reopen') reopenVisible.value = true
  else if (action.code === 'csat' && canSubmitCsat.value) {
    showSuccess('请在下方填写满意度并提交')
  }
}

async function closeCase() {
  acting.value = 'close'
  try {
    const result = await selfHelpApi.closeCase(caseId.value)
    if (!result.success) {
      showError(result.message || '关闭失败')
      return
    }
    showSuccess('工单已关闭')
    await load()
  } catch (e) {
    showError(e)
  } finally {
    acting.value = ''
  }
}

async function submitReopen() {
  if (!reopenReason.value.trim()) {
    showError('请填写重开原因')
    return
  }
  acting.value = 'reopen'
  try {
    const result = await selfHelpApi.reopenCase(caseId.value, { reason: reopenReason.value.trim() })
    if (!result.success) {
      showError(result.message || '重开失败')
      return
    }
    reopenReason.value = ''
    reopenVisible.value = false
    showSuccess('工单已重开')
    await load()
  } catch (e) {
    showError(e)
  } finally {
    acting.value = ''
  }
}

async function submitCsat() {
  if (!csatForm.score) {
    showError('请选择满意度评分')
    return
  }
  acting.value = 'csat'
  try {
    const result = await selfHelpApi.submitCsat(caseId.value, {
      score: csatForm.score,
      comment: csatForm.comment
    })
    if (!result.success) {
      showError(result.message || '提交失败')
      return
    }
    showSuccess('满意度已提交')
    await load()
  } catch (e) {
    showError(e)
  } finally {
    acting.value = ''
  }
}

onMounted(load)
</script>

<style scoped>
.detail { display: flex; flex-direction: column; gap: 16px; }
.info-grid { display: grid; grid-template-columns: repeat(2, minmax(200px, 1fr)); gap: 8px 20px; }
.info-row { display: flex; gap: 8px; align-items: center; font-size: 13px; }
.info-row__label { color: var(--el-text-color-secondary, #909399); min-width: 72px; }
.description { white-space: pre-wrap; margin-top: 12px; line-height: 1.6; }
.resolution { margin-top: 12px; font-size: 13px; }
.action-row { display: flex; gap: 8px; flex-wrap: wrap; }
.reopen-box { display: flex; gap: 8px; margin-top: 10px; }
.csat-box {
  margin-top: 12px;
  border-top: 1px solid var(--el-border-color-lighter, #ebeef5);
  padding-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  align-items: flex-start;
}
.csat-box__title { font-weight: 600; }
.csat-result { margin-top: 8px; color: var(--el-color-success, #67c23a); }
.msg-card {
  border: 1px solid var(--el-border-color-lighter, #ebeef5);
  border-radius: 6px;
  padding: 8px 10px;
  margin-bottom: 8px;
}
.msg-card__meta { display: flex; gap: 8px; font-size: 12px; color: var(--el-text-color-secondary, #909399); margin-bottom: 4px; }
.msg-card__body { white-space: pre-wrap; line-height: 1.5; }
.composer { display: flex; flex-direction: column; gap: 8px; align-items: flex-end; margin-top: 10px; }
</style>
