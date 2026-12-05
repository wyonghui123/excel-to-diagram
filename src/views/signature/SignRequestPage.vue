<template>
  <div class="sign-page">
    <!-- 加载中 -->
    <div v-if="loading" class="sign-state">
      <el-icon class="is-loading sign-state__icon"><Loading /></el-icon>
      <p class="sign-state__hint">正在加载签署信息…</p>
    </div>

    <!-- hosted 跳转中 -->
    <div v-else-if="redirecting" class="sign-state">
      <el-icon class="is-loading sign-state__icon"><Loading /></el-icon>
      <p class="sign-state__hint">正在前往签署页…</p>
    </div>

    <!-- 终态页 -->
    <div v-else-if="terminal" class="sign-state">
      <el-tag
        v-if="terminal.badge"
        :type="terminal.badge"
        effect="light"
        size="large"
        class="sign-state__tag"
      >{{ terminal.title }}</el-tag>
      <h1 v-else class="sign-state__title">{{ terminal.title }}</h1>
      <p v-if="terminal.hint" class="sign-state__hint">{{ terminal.hint }}</p>
    </div>

    <template v-else-if="context">
      <header class="sign-header">
        <div class="sign-brand">
          <img
            v-if="brand.logo_url"
            :src="brand.logo_url"
            :alt="brand.name"
            class="sign-brand__logo"
          >
          <span class="sign-brand__name">{{ brand.name }}</span>
        </div>
        <div class="sign-header__main">
          <h1 class="sign-title">{{ context.request.subject || context.request.request_no }}</h1>
          <div class="sign-sub">
            <el-tag :type="statusBadge" effect="light">{{ statusLabel }}</el-tag>
            <span
              v-if="countdown"
              class="sign-countdown"
              :class="{ 'is-urgent': isUrgent }"
            >剩余 {{ countdown }}</span>
          </div>
        </div>
      </header>

      <main class="sign-main">
        <section class="sign-preview">
          <iframe
            v-if="previewUrl"
            :src="previewUrl"
            class="sign-preview__frame"
            title="合同预览"
          />
          <el-empty v-else description="暂无可预览文件" />
          <!-- 水印文案由后端下发（品牌 + 签署人 + 日期），前端只透传渲染 -->
          <div v-if="watermarkText" class="sign-watermark" aria-hidden="true">
            <span v-for="n in 48" :key="n">{{ watermarkText }}</span>
          </div>
        </section>

        <aside class="sign-side">
          <h2 class="sign-side__title">签署人</h2>
          <p class="sign-side__name">{{ participantName }}</p>
          <p v-if="participantRole" class="sign-side__row">{{ participantRole }}</p>
          <p v-if="documentName" class="sign-side__row">文件：{{ documentName }}</p>
        </aside>
      </main>

      <footer class="sign-footer">
        <p v-if="waiting" class="sign-declare">
          前序签署尚未完成，请等待前序签署人完成后再操作。
        </p>
        <template v-else>
          <p class="sign-declare">点击下方操作即表示您确认已阅读并同意上述文件内容，签署结果不可撤销。</p>
          <div class="sign-actions">
            <el-button
              v-for="action in actions"
              :key="action.id"
              :type="styleOf(action)"
              :loading="submitting === action.id"
              :disabled="!!submitting"
              @click="trigger(action)"
            >{{ action.label }}</el-button>
          </div>
        </template>
      </footer>
    </template>

    <el-dialog
      v-model="declineVisible"
      :title="declineAction ? `${declineAction.label}理由` : ''"
      width="min(92vw, 480px)"
      :close-on-click-modal="false"
      append-to-body
    >
      <el-input
        v-model="declineReason"
        type="textarea"
        :rows="4"
        maxlength="300"
        show-word-limit
        placeholder="请说明原因（不少于 10 个字）"
      />
      <template #footer>
        <el-button :disabled="!!submitting" @click="declineVisible = false">取消</el-button>
        <el-button
          type="danger"
          :loading="submitting === 'decline'"
          :disabled="!!submitting"
          @click="submitDecline"
        >{{ declineAction ? declineAction.label : '' }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
/**
 * 外部签署页（免登录，token 即凭证）
 *
 * 单一事实来源：
 *  - 动作清单 / 文案 / 是否二次确认 / 样式 ← 后端 sign_actions（GET sign/<token>）
 *  - 状态标签 / 徽标色 / 枚举文案 ← ui-meta（signature_request / signature_task）
 *  - 品牌、水印、预览地址、形态（hosted/embedded）← 后端上下文
 * 前端不维护任何状态名、色值或动作条件。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { Loading } from '@element-plus/icons-vue'
import { ElMessageBox } from 'element-plus'
import { useMessage } from '@/composables/useMessage'
import { useSignatureMeta } from '@/composables/useSignatureMeta'
import { getSignContext, submitSignAction } from '@/services/domain/D06/signatureService'
import { optionBadgeType, optionLabel } from './columnUtils'

const route = useRoute()
const { success: showSuccess, error: showError } = useMessage()
const { metas, load: loadMeta } = useSignatureMeta([
  'signature_request',
  'signature_task',
  'signature_participant'
])

const token = String(route.params.token || '')
const context = ref(null)
const loadError = ref('')
const loading = ref(true)
const redirecting = ref(false)
const hostedFailed = ref(false)
const submitting = ref('')
const completed = ref(null)
const now = ref(Date.now())
const declineVisible = ref(false)
const declineReason = ref('')

let timer = null

const brand = computed(() => context.value?.brand || { name: '', logo_url: null })
const previewUrl = computed(() => context.value?.document_preview_url || '')
const watermarkText = computed(() => context.value?.watermark_text || '')
const participantName = computed(() => context.value?.participant?.display_name || '')
const documentName = computed(() => context.value?.document?.file_name || '')
const actions = computed(() => context.value?.actions || [])
// 顺序签署：前序未完成时后端下发 waiting_for_previous 且 actions 为空。
const waiting = computed(() => !!context.value?.waiting_for_previous)
const declineAction = computed(() => actions.value.find((action) => action.id === 'decline') || null)

function columnOf(objectType, field) {
  const columns = metas[objectType]?.list?.columns || []
  return columns.find((column) => column.field === field) || null
}

const requestStatusColumn = computed(() => columnOf('signature_request', 'status'))
const taskStatusColumn = computed(() => columnOf('signature_task', 'status'))

const statusLabel = computed(() => optionLabel(
  requestStatusColumn.value?.enum_values,
  context.value?.request?.status
))

const statusBadge = computed(() => optionBadgeType(
  requestStatusColumn.value?.enum_values,
  context.value?.request?.status,
  requestStatusColumn.value?.badge_colors
))

const participantRole = computed(() => {
  const column = columnOf('signature_participant', 'role')
  return optionLabel(column?.enum_values, context.value?.participant?.role)
})

// ---- 有效期倒计时 ----
const expiresAtMs = computed(() => {
  const raw = context.value?.task?.token_expires_at
  if (!raw) return 0
  const ms = new Date(String(raw).replace(' ', 'T')).getTime()
  return Number.isFinite(ms) ? ms : 0
})

const remainingMs = computed(() => (expiresAtMs.value ? expiresAtMs.value - now.value : 0))
const countdown = computed(() => (remainingMs.value > 0 ? formatDuration(remainingMs.value) : ''))
const isUrgent = computed(() => remainingMs.value > 0 && remainingMs.value < 24 * 3600 * 1000)

function formatDuration(ms) {
  const total = Math.floor(ms / 1000)
  const days = Math.floor(total / 86400)
  const hours = Math.floor((total % 86400) / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = total % 60
  if (days > 0) return `${days}天${hours}小时`
  if (hours > 0) return `${hours}小时${minutes}分`
  return `${minutes}分${seconds}秒`
}

// ---- 终态：token 失效 / 已终结 / hosted 跳转失败 / 本次操作完成 ----
const terminal = computed(() => {
  if (loadError.value) {
    return { title: loadError.value, hint: '如需继续签署，请联系发起人。', badge: '' }
  }
  if (hostedFailed.value) {
    return { title: '无法跳转，请联系发起人', hint: '', badge: '' }
  }
  if (completed.value) {
    const column = taskStatusColumn.value
    const badge = optionBadgeType(
      column?.enum_values,
      completed.value.task_status,
      column?.badge_colors
    )
    return {
      title: optionLabel(column?.enum_values, completed.value.task_status),
      badge,
      hint: completed.value.action === 'decline'
        ? '您已拒绝本次签署，可关闭此页面。'
        : '操作已完成，可关闭此页面。'
    }
  }
  // 请求已被其他参与方拒签 / 撤回 / 过期：后端不再下发动作，直接展示终态。
  // 依赖 ui-meta 加载完成（requestStatusColumn 非空），避免闪现原始状态码。
  if (context.value && !waiting.value
    && !actions.value.length && requestStatusColumn.value) {
    return {
      title: statusLabel.value,
      badge: statusBadge.value,
      hint: '该签署请求已结束，请联系发起人。'
    }
  }
  return null
})

function styleOf(action) {
  if (action.style === 'primary' || action.style === 'danger') return action.style
  return 'default'
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const res = await getSignContext(token)
    if (res?.success === false) throw new Error(res.message || '签署链接无法访问')
    context.value = res?.data || {}

    if (context.value.mode === 'hosted') {
      if (context.value.sign_url) {
        redirecting.value = true
        try {
          window.location.replace(context.value.sign_url)
        } catch {
          redirecting.value = false
          hostedFailed.value = true
        }
        return
      }
      hostedFailed.value = true
      return
    }

    await loadMeta()
  } catch (error) {
    loadError.value = error?.message || '签署链接无法访问'
  } finally {
    loading.value = false
  }
}

function trigger(action) {
  if (action.id === 'decline') {
    declineReason.value = ''
    declineVisible.value = true
    return
  }
  if (action.confirm) {
    ElMessageBox.confirm('签署结果不可撤销，是否确认？', action.label, {
      type: 'warning',
      confirmButtonText: action.label,
      cancelButtonText: '取消'
    })
      .then(() => submit(action))
      .catch(() => {})
    return
  }
  submit(action)
}

function submitDecline() {
  if (declineReason.value.trim().length < 10) {
    showError('理由不少于 10 个字')
    return
  }
  submit(declineAction.value)
}

async function submit(action) {
  if (!action) return
  submitting.value = action.id
  try {
    const payload = { action: action.id }
    if (action.id === 'decline') payload.reason = declineReason.value.trim()
    const res = await submitSignAction(token, payload)
    if (res?.success === false) throw new Error(res.message || '提交失败')
    const data = res?.data || {}
    completed.value = {
      action: action.id,
      task_status: data.task_status,
      request_status: data.request_status
    }
    declineVisible.value = false
    showSuccess('操作已提交')
  } catch (error) {
    showError(error?.message || '提交失败')
  } finally {
    submitting.value = ''
  }
}

onMounted(async () => {
  await load()
  timer = setInterval(() => { now.value = Date.now() }, 1000)
})

onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
})
</script>

<style scoped>
.sign-page {
  display: flex;
  flex-direction: column;
  height: 100dvh;
  overflow: hidden;
  background: var(--el-bg-color-page);
  color: var(--el-text-color-primary);
}

/* ---- 加载 / 终态 ---- */
.sign-state {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding: 32px 20px;
  text-align: center;
}

.sign-state__icon {
  font-size: 28px;
  color: var(--el-color-primary);
}

.sign-state__title {
  margin: 0;
  font-size: 22px;
  font-weight: 600;
}

.sign-state__tag {
  font-size: 16px;
  padding: 8px 16px;
}

.sign-state__hint {
  margin: 0;
  max-width: 460px;
  color: var(--el-text-color-secondary);
  line-height: 1.6;
}

/* ---- 头部 ---- */
.sign-header {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 14px 20px;
  background: var(--el-bg-color);
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.sign-brand {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 0 0 auto;
}

.sign-brand__logo {
  height: 28px;
  max-width: 120px;
  object-fit: contain;
}

.sign-brand__name {
  font-size: 15px;
  font-weight: 600;
  white-space: nowrap;
}

.sign-header__main {
  min-width: 0;
  flex: 1;
}

.sign-title {
  margin: 0;
  font-size: 17px;
  font-weight: 600;
  line-height: 1.4;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sign-sub {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 6px;
}

.sign-countdown {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.sign-countdown.is-urgent {
  color: var(--el-color-warning);
}

/* ---- 主体 ---- */
.sign-main {
  flex: 1;
  min-height: 0;
  display: flex;
  gap: 16px;
  width: 100%;
  max-width: 1080px;
  margin: 0 auto;
  padding: 16px;
  overflow: auto;
}

.sign-preview {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
  min-height: 70vh;
  overflow: hidden;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  background: var(--el-bg-color);
}

.sign-preview__frame {
  display: block;
  width: 100%;
  height: 100%;
  min-height: 70vh;
  border: 0;
  background: var(--el-bg-color);
}

.sign-watermark {
  position: absolute;
  inset: -30%;
  display: flex;
  flex-wrap: wrap;
  align-content: center;
  justify-content: center;
  gap: 64px;
  transform: rotate(-24deg);
  opacity: 0.07;
  pointer-events: none;
  user-select: none;
  font-size: 15px;
  white-space: nowrap;
  color: var(--el-text-color-primary);
}

.sign-side {
  flex: 0 0 240px;
  align-self: flex-start;
  padding: 16px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  background: var(--el-bg-color);
}

.sign-side__title {
  margin: 0 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-secondary);
}

.sign-side__name {
  margin: 0 0 6px;
  font-size: 16px;
  font-weight: 600;
  word-break: break-all;
}

.sign-side__row {
  margin: 0 0 4px;
  font-size: 13px;
  color: var(--el-text-color-secondary);
  word-break: break-all;
}

/* ---- 吸底操作条 ---- */
.sign-footer {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 12px 20px calc(12px + env(safe-area-inset-bottom));
  background: var(--el-bg-color);
  border-top: 1px solid var(--el-border-color-lighter);
}

.sign-declare {
  flex: 1;
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--el-text-color-secondary);
}

.sign-actions {
  display: flex;
  gap: 10px;
  flex: 0 0 auto;
}

/* ---- 移动端 ---- */
@media (max-width: 768px) {
  .sign-header {
    flex-direction: column;
    align-items: flex-start;
    gap: 8px;
    padding: 12px 14px;
  }

  .sign-main {
    flex-direction: column;
    padding: 10px;
    gap: 10px;
  }

  .sign-preview {
    min-height: 55vh;
  }

  .sign-preview__frame {
    min-height: 55vh;
  }

  .sign-side {
    flex: 1 1 auto;
    width: 100%;
  }

  .sign-footer {
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
    padding: 10px 14px calc(10px + env(safe-area-inset-bottom));
  }

  .sign-declare {
    font-size: 11px;
  }

  .sign-actions {
    width: 100%;
  }

  .sign-actions .el-button {
    flex: 1;
    margin-left: 0;
  }
}
</style>