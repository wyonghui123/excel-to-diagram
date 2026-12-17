<!--
  我的绩效（B3 自助）
  依据: docs/specs/spec-hcm-performance-b3-2026-12-15.md §10.2
  · 评审列表/详情按 employee 读取裁剪矩阵返回（共享前不返回总分与最终等级）
  · 自评：仅 SELF_EVAL 状态可提交；确认：仅 SHARED 且未确认可操作
  · 反馈：我收到的/我提供的反馈，REQUESTED 且我是提供者可提交或拒绝
-->
<template>
  <PageShell title="我的绩效" subtitle="员工自助 · 绩效评审与反馈">
    <template #title-bar-actions>
      <el-button @click="router.push('/self-service/profile')">我的信息</el-button>
    </template>

    <el-tabs v-model="activeTab">
      <el-tab-pane label="绩效评审" name="reviews">
        <AppCard title="我的绩效评审">
          <div class="toolbar">
            <el-button :loading="reviews.loading" @click="loadReviews">刷新</el-button>
            <span class="hint">评审结果共享后可见总分，并需要你确认。</span>
          </div>
          <el-skeleton v-if="reviews.loading && !reviews.items.length" :rows="4" animated />
          <el-alert
            v-else-if="reviews.error"
            :title="reviews.error"
            type="error"
            :closable="false"
            show-icon
          />
          <el-empty
            v-else-if="!reviews.items.length"
            description="暂无绩效评审"
            :image-size="60"
          />
          <el-table v-else :data="reviews.items" size="small" stripe>
            <el-table-column prop="review_no" label="评审编号" width="150" />
            <el-table-column label="状态" width="120">
              <template #default="{ row }">
                <el-tag size="small" :type="reviewStatusTag(row.status)">
                  {{ REVIEW_STATUS_LABELS[row.status] || row.status }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="总分" width="110">
              <template #default="{ row }">{{ formatScore(row.overall_score) }}</template>
            </el-table-column>
            <el-table-column label="确认时间" min-width="160">
              <template #default="{ row }">
                {{ row.acknowledged_at || (canAcknowledge(row) ? '待确认' : '—') }}
              </template>
            </el-table-column>
            <el-table-column label="操作" width="110" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" @click="openDetail(row)">查看详情</el-button>
              </template>
            </el-table-column>
          </el-table>
        </AppCard>
      </el-tab-pane>

      <el-tab-pane label="我的反馈" name="feedbacks">
        <AppCard title="我的反馈">
          <div class="toolbar">
            <el-button type="primary" plain @click="openAnytime">发起随时反馈</el-button>
            <el-button type="primary" plain @click="openRequest">请求反馈</el-button>
            <el-button :loading="feedbacks.loading" @click="loadFeedbacks">刷新</el-button>
          </div>
          <el-skeleton v-if="feedbacks.loading && !feedbacks.items.length" :rows="4" animated />
          <el-alert
            v-else-if="feedbacks.error"
            :title="feedbacks.error"
            type="error"
            :closable="false"
            show-icon
          />
          <el-empty
            v-else-if="!feedbacks.items.length"
            description="暂无反馈记录"
            :image-size="60"
          />
          <el-table v-else :data="feedbacks.items" size="small" stripe>
            <el-table-column prop="id" label="编号" width="70" />
            <el-table-column label="类型" width="90">
              <template #default="{ row }">
                {{ FEEDBACK_TYPE_LABELS[row.feedback_type] || row.feedback_type }}
              </template>
            </el-table-column>
            <el-table-column label="方向" width="80">
              <template #default="{ row }">{{ directionLabel(row) }}</template>
            </el-table-column>
            <el-table-column label="对象 → 提供者" width="130">
              <template #default="{ row }">
                #{{ row.subject_employee_id }} → #{{ row.provider_employee_id }}
              </template>
            </el-table-column>
            <el-table-column label="可见性" width="110">
              <template #default="{ row }">
                {{ VISIBILITY_LABELS[row.visibility] || row.visibility }}
              </template>
            </el-table-column>
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                <el-tag size="small" :type="feedbackStatusTag(row.status)">
                  {{ FEEDBACK_STATUS_LABELS[row.status] || row.status }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="内容" min-width="220">
              <template #default="{ row }">
                <div>{{ row.body || '—' }}</div>
                <div v-if="row.decline_reason" class="decline-reason">
                  拒绝原因：{{ row.decline_reason }}
                </div>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="130" fixed="right">
              <template #default="{ row }">
                <template v-if="canHandleFeedback(row)">
                  <el-button link type="primary" @click="openSubmitFeedback(row)">提交</el-button>
                  <el-button link type="danger" @click="openDeclineFeedback(row)">拒绝</el-button>
                </template>
                <span v-else class="hint">—</span>
              </template>
            </el-table-column>
          </el-table>
        </AppCard>
      </el-tab-pane>
    </el-tabs>

    <!-- 评审详情 -->
    <el-dialog
      v-model="detail.visible"
      :title="detail.review ? `评审详情 ${detail.review.review_no || ''}` : '评审详情'"
      width="860px"
      top="6vh"
    >
      <el-skeleton v-if="detail.loading" :rows="6" animated />
      <el-alert
        v-else-if="detail.error"
        :title="detail.error"
        type="error"
        :closable="false"
        show-icon
      />
      <template v-else-if="detail.review">
        <el-descriptions :column="3" border size="small">
          <el-descriptions-item label="评审编号">{{ detail.review.review_no }}</el-descriptions-item>
          <el-descriptions-item label="状态">
            <el-tag size="small" :type="reviewStatusTag(detail.review.status)">
              {{ REVIEW_STATUS_LABELS[detail.review.status] || detail.review.status }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="总分">
            {{ formatScore(detail.review.overall_score) }}
          </el-descriptions-item>
          <el-descriptions-item label="自评提交">
            {{ detail.review.self_submitted_at || '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="结果共享">
            {{ detail.review.shared_at || '—' }}
          </el-descriptions-item>
          <el-descriptions-item label="确认时间">
            {{ detail.review.acknowledged_at || '—' }}
          </el-descriptions-item>
        </el-descriptions>

        <div class="section-title">评审项</div>
        <el-table :data="detail.review.items || []" size="small" border>
          <el-table-column label="评审项" min-width="240">
            <template #default="{ row }">
              <div class="item-title">{{ row.title_snapshot }}</div>
              <div v-if="row.description_snapshot" class="item-desc">
                {{ row.description_snapshot }}
              </div>
            </template>
          </el-table-column>
          <el-table-column label="类型" width="80">
            <template #default="{ row }">
              {{ ITEM_TYPE_LABELS[row.item_type] || row.item_type }}
            </template>
          </el-table-column>
          <el-table-column label="权重" width="80">
            <template #default="{ row }">{{ row.weight ?? '-' }}</template>
          </el-table-column>
        </el-table>

        <div v-if="detail.review.status === 'SELF_EVAL'" class="eval-box">
          <div class="section-title">自评打分</div>
          <el-alert
            v-if="!scaleLevels.length"
            title="当前评估模板未配置可用评分档位，请联系 HR 处理后重试。"
            type="warning"
            :closable="false"
            show-icon
          />
          <div
            v-for="item in detail.review.items || []"
            :key="item.id"
            class="eval-item"
          >
            <div class="eval-item__head">
              <span class="item-title">{{ item.title_snapshot }}</span>
              <el-tag size="small" type="info">
                {{ ITEM_TYPE_LABELS[item.item_type] || item.item_type }}
              </el-tag>
              <span class="item-desc">权重 {{ item.weight }}</span>
            </div>
            <div v-if="item.description_snapshot" class="item-desc">
              {{ item.description_snapshot }}
            </div>
            <template v-if="selfEvalForm[item.id]">
              <el-select
                v-model="selfEvalForm[item.id].rating_level_id"
                placeholder="选择评分档位"
                clearable
                style="width: 260px"
              >
                <el-option
                  v-for="lvl in scaleLevels"
                  :key="lvl.id"
                  :label="levelOptionLabel(lvl)"
                  :value="lvl.id"
                />
              </el-select>
              <el-input
                v-model="selfEvalForm[item.id].comment"
                type="textarea"
                :rows="2"
                placeholder="评价说明（可选）"
                class="eval-comment"
              />
            </template>
          </div>
        </div>

        <div class="section-title">评分明细</div>
        <el-empty
          v-if="!(detail.review.ratings || []).length"
          description="暂无评分记录"
          :image-size="48"
        />
        <el-table v-else :data="detail.review.ratings || []" size="small" border>
          <el-table-column label="评审项" min-width="180">
            <template #default="{ row }">{{ itemTitle(row.item_id) }}</template>
          </el-table-column>
          <el-table-column label="评分人" width="90">
            <template #default="{ row }">
              {{ RATER_ROLE_LABELS[row.rater_role] || row.rater_role }}
            </template>
          </el-table-column>
          <el-table-column label="档位" width="140">
            <template #default="{ row }">{{ levelLabel(row.rating_level_id) }}</template>
          </el-table-column>
          <el-table-column label="评语" min-width="200">
            <template #default="{ row }">{{ row.comment || '—' }}</template>
          </el-table-column>
        </el-table>

        <template v-if="(detail.review.feedbacks || []).length">
          <div class="section-title">评审反馈</div>
          <div
            v-for="fb in detail.review.feedbacks"
            :key="fb.id"
            class="feedback-card"
          >
            <div class="feedback-card__head">
              <el-tag size="small" :type="feedbackStatusTag(fb.status)">
                {{ FEEDBACK_STATUS_LABELS[fb.status] || fb.status }}
              </el-tag>
              <el-tag size="small" type="info">
                {{ VISIBILITY_LABELS[fb.visibility] || fb.visibility }}
              </el-tag>
              <span class="item-desc">
                {{ FEEDBACK_TYPE_LABELS[fb.feedback_type] || fb.feedback_type }}
              </span>
            </div>
            <div class="feedback-card__body">{{ fb.body || '（暂无内容）' }}</div>
          </div>
        </template>
      </template>

      <template #footer>
        <el-button @click="detail.visible = false">关闭</el-button>
        <el-button
          v-if="detail.review?.status === 'SELF_EVAL'"
          type="primary"
          :loading="detail.saving"
          @click="submitSelfEval"
        >提交自评</el-button>
        <el-button
          v-if="canAcknowledge(detail.review)"
          type="primary"
          :loading="detail.saving"
          @click="acknowledge"
        >确认绩效结果</el-button>
      </template>
    </el-dialog>

    <!-- 随时反馈 -->
    <el-dialog v-model="anytimeDialog.visible" title="发起随时反馈" width="480px">
      <el-form label-width="90px">
        <el-form-item label="反馈对象" required>
          <el-input-number
            v-model="anytimeDialog.form.subject_employee_id"
            :min="1"
            :controls="false"
            placeholder="员工 ID"
            style="width: 160px"
          />
          <span class="field-hint">员工 ID</span>
        </el-form-item>
        <el-form-item label="可见性">
          <el-select v-model="anytimeDialog.form.visibility" style="width: 100%">
            <el-option
              v-for="(label, value) in VISIBILITY_LABELS"
              :key="value"
              :label="label"
              :value="value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="反馈内容" required>
          <el-input
            v-model="anytimeDialog.form.body"
            type="textarea"
            :rows="4"
            maxlength="1000"
            show-word-limit
            placeholder="写下你的观察与建议"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="anytimeDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="anytimeDialog.saving" @click="saveAnytime">
          提交
        </el-button>
      </template>
    </el-dialog>

    <!-- 请求反馈 -->
    <el-dialog v-model="requestDialog.visible" title="请求反馈" width="480px">
      <el-form label-width="90px">
        <el-form-item label="反馈提供者" required>
          <el-input-number
            v-model="requestDialog.form.provider_employee_id"
            :min="1"
            :controls="false"
            placeholder="员工 ID"
            style="width: 160px"
          />
          <span class="field-hint">员工 ID</span>
        </el-form-item>
        <el-form-item label="可见性">
          <el-select v-model="requestDialog.form.visibility" style="width: 100%">
            <el-option
              v-for="(label, value) in VISIBILITY_LABELS"
              :key="value"
              :label="label"
              :value="value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="期望日期">
          <el-date-picker
            v-model="requestDialog.form.due_date"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="可选"
            style="width: 100%"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="requestDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="requestDialog.saving" @click="saveRequest">
          发起请求
        </el-button>
      </template>
    </el-dialog>

    <!-- 提交反馈 -->
    <el-dialog v-model="submitDialog.visible" title="提交反馈" width="480px">
      <el-form label-width="90px">
        <el-form-item label="反馈内容" required>
          <el-input
            v-model="submitDialog.body"
            type="textarea"
            :rows="4"
            maxlength="1000"
            show-word-limit
            placeholder="请填写反馈内容"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="submitDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="submitDialog.saving" @click="saveSubmitFeedback">
          提交
        </el-button>
      </template>
    </el-dialog>

    <!-- 拒绝反馈 -->
    <el-dialog v-model="declineDialog.visible" title="拒绝反馈请求" width="440px">
      <el-form label-width="90px">
        <el-form-item label="拒绝原因" required>
          <el-input
            v-model="declineDialog.reason"
            type="textarea"
            :rows="3"
            placeholder="请说明拒绝原因"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="declineDialog.visible = false">取消</el-button>
        <el-button type="danger" :loading="declineDialog.saving" @click="saveDeclineFeedback">
          确认拒绝
        </el-button>
      </template>
    </el-dialog>
  </PageShell>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import { selfServiceApi } from '@/utils/api'
import { useMessage } from '@/composables/useMessage'
import { errorCopy } from '@/utils/errorCopy'

defineOptions({ name: 'MyPerformance' })

const REVIEW_STATUS_LABELS = {
  DRAFT: '草稿',
  SELF_EVAL: '待自评',
  MANAGER_EVAL: '经理评估',
  PARTICIPANT_FEEDBACK: '360 评估',
  PENDING_APPROVAL: '待审批',
  SHARED: '已共享',
  COMPLETED: '已完成',
  CANCELLED: '已取消'
}
const REVIEW_STATUS_TAG = {
  DRAFT: 'info',
  SELF_EVAL: 'warning',
  MANAGER_EVAL: 'primary',
  PARTICIPANT_FEEDBACK: 'primary',
  PENDING_APPROVAL: 'primary',
  SHARED: 'success',
  COMPLETED: 'success',
  CANCELLED: 'info'
}
const FEEDBACK_TYPE_LABELS = {
  ANYTIME: '随时反馈',
  REQUESTED: '请求反馈',
  REVIEW: '评审反馈'
}
const FEEDBACK_STATUS_LABELS = {
  REQUESTED: '待处理',
  SUBMITTED: '已提交',
  DECLINED: '已拒绝',
  CANCELLED: '已取消'
}
const FEEDBACK_STATUS_TAG = {
  REQUESTED: 'warning',
  SUBMITTED: 'success',
  DECLINED: 'danger',
  CANCELLED: 'info'
}
const VISIBILITY_LABELS = {
  PUBLIC: '公开',
  MANAGER_ONLY: '仅经理可见',
  CONFIDENTIAL: '机密'
}
const RATER_ROLE_LABELS = {
  SELF: '自评',
  MANAGER: '经理',
  PARTICIPANT: '他人'
}
const ITEM_TYPE_LABELS = {
  GOAL: '目标',
  COMPETENCY: '能力'
}

const router = useRouter()
const message = useMessage()

const activeTab = ref('reviews')
const reviews = reactive({ loading: true, error: '', items: [] })
const feedbacks = reactive({
  loading: true,
  error: '',
  items: [],
  employeeId: null
})

const detail = reactive({
  visible: false,
  loading: false,
  saving: false,
  error: '',
  review: null
})
const selfEvalForm = reactive({})

const anytimeDialog = reactive({
  visible: false,
  saving: false,
  form: { subject_employee_id: null, visibility: 'PUBLIC', body: '' }
})
const requestDialog = reactive({
  visible: false,
  saving: false,
  form: { provider_employee_id: null, visibility: 'PUBLIC', due_date: '' }
})
const submitDialog = reactive({ visible: false, saving: false, feedback: null, body: '' })
const declineDialog = reactive({ visible: false, saving: false, feedback: null, reason: '' })

const scaleLevels = computed(() => detail.review?.scale_levels || [])

function errorMessage(result, fallback) {
  return errorCopy(result?.businessCode || result?.code, result?.message || fallback)
}

function reviewStatusTag(status) {
  return REVIEW_STATUS_TAG[status] || 'info'
}

function feedbackStatusTag(status) {
  return FEEDBACK_STATUS_TAG[status] || 'info'
}

function formatScore(value) {
  if (value === null || value === undefined || value === '') return '—'
  const num = Number(value)
  return Number.isNaN(num) ? String(value) : String(Math.round(num * 100) / 100)
}

function canAcknowledge(review) {
  return !!review && review.status === 'SHARED' && !review.acknowledged_at
}

function levelOptionLabel(level) {
  return `${level.label} · ${Number(level.score)} 分`
}

function levelLabel(levelId) {
  if (levelId === null || levelId === undefined || levelId === '') return '—'
  const found = scaleLevels.value.find((lvl) => String(lvl.id) === String(levelId))
  return found ? levelOptionLabel(found) : `档位 #${levelId}`
}

function itemTitle(itemId) {
  const found = (detail.review?.items || []).find(
    (item) => String(item.id) === String(itemId)
  )
  return found?.title_snapshot || `评审项 #${itemId}`
}

function resetSelfEvalForm(review) {
  Object.keys(selfEvalForm).forEach((key) => delete selfEvalForm[key])
  for (const item of review?.items || []) {
    const existing = (review.ratings || []).find(
      (rating) =>
        rating.rater_role === 'SELF' && String(rating.item_id) === String(item.id)
    )
    selfEvalForm[item.id] = {
      rating_level_id: existing?.rating_level_id ?? null,
      comment: existing?.comment || ''
    }
  }
}

function applyReview(review) {
  detail.review = review || null
  resetSelfEvalForm(review)
}

async function loadReviews() {
  reviews.loading = true
  reviews.error = ''
  try {
    const result = await selfServiceApi.listMyPerformance()
    if (!result.success) {
      reviews.error = errorMessage(result, '绩效评审加载失败')
      return
    }
    reviews.items = result.data?.items || []
  } catch (error) {
    reviews.error = errorCopy(error?.businessCode, error?.message || '绩效评审加载失败')
  } finally {
    reviews.loading = false
  }
}

async function openDetail(row) {
  detail.visible = true
  detail.loading = true
  detail.error = ''
  detail.review = null
  resetSelfEvalForm(null)
  try {
    const result = await selfServiceApi.getMyPerformance(row.id)
    if (!result.success) {
      detail.error = errorMessage(result, '评审详情加载失败')
      return
    }
    applyReview(result.data?.review)
  } catch (error) {
    detail.error = errorCopy(error?.businessCode, error?.message || '评审详情加载失败')
  } finally {
    detail.loading = false
  }
}

async function submitSelfEval() {
  const review = detail.review
  if (!review) return
  const ratings = (review.items || []).map((item) => {
    const entry = selfEvalForm[item.id] || {}
    return {
      item_id: item.id,
      rating_level_id: entry.rating_level_id || null,
      comment: entry.comment || ''
    }
  })
  detail.saving = true
  try {
    const result = await selfServiceApi.submitMySelfEval(review.id, ratings)
    if (!result.success) {
      message.error?.(errorMessage(result, '自评提交失败'))
      return
    }
    message.success?.('自评已提交')
    applyReview(result.data?.review)
    loadReviews()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '自评提交失败'))
  } finally {
    detail.saving = false
  }
}

async function acknowledge() {
  const review = detail.review
  if (!review) return
  detail.saving = true
  try {
    const result = await selfServiceApi.acknowledgeMyPerformance(review.id)
    if (!result.success) {
      message.error?.(errorMessage(result, '确认失败'))
      return
    }
    message.success?.('绩效结果已确认')
    applyReview(result.data?.review)
    loadReviews()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '确认失败'))
  } finally {
    detail.saving = false
  }
}

function directionLabel(row) {
  const me = feedbacks.employeeId
  if (me === null || me === undefined) return '—'
  if (String(row.provider_employee_id) === String(me)) return '我提供'
  if (String(row.subject_employee_id) === String(me)) return '我收到'
  return '—'
}

function canHandleFeedback(row) {
  const me = feedbacks.employeeId
  if (me === null || me === undefined) return false
  return row.status === 'REQUESTED' && String(row.provider_employee_id) === String(me)
}

async function loadFeedbacks() {
  feedbacks.loading = true
  feedbacks.error = ''
  try {
    const result = await selfServiceApi.listMyFeedbacks()
    if (!result.success) {
      feedbacks.error = errorMessage(result, '反馈加载失败')
      return
    }
    feedbacks.items = result.data?.items || []
    feedbacks.employeeId = result.data?.employee_id ?? null
  } catch (error) {
    feedbacks.error = errorCopy(error?.businessCode, error?.message || '反馈加载失败')
  } finally {
    feedbacks.loading = false
  }
}

function openAnytime() {
  anytimeDialog.form = { subject_employee_id: null, visibility: 'PUBLIC', body: '' }
  anytimeDialog.visible = true
}

async function saveAnytime() {
  const form = anytimeDialog.form
  if (!form.subject_employee_id) {
    message.warning?.('请填写反馈对象员工 ID')
    return
  }
  if (!form.body || !form.body.trim()) {
    message.warning?.('请填写反馈内容')
    return
  }
  anytimeDialog.saving = true
  try {
    const result = await selfServiceApi.createMyAnytimeFeedback({
      subject_employee_id: form.subject_employee_id,
      visibility: form.visibility,
      body: form.body.trim()
    })
    if (!result.success) {
      message.error?.(errorMessage(result, '反馈提交失败'))
      return
    }
    message.success?.('反馈已提交')
    anytimeDialog.visible = false
    await loadFeedbacks()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '反馈提交失败'))
  } finally {
    anytimeDialog.saving = false
  }
}

function openRequest() {
  requestDialog.form = { provider_employee_id: null, visibility: 'PUBLIC', due_date: '' }
  requestDialog.visible = true
}

async function saveRequest() {
  const form = requestDialog.form
  if (!form.provider_employee_id) {
    message.warning?.('请填写反馈提供者员工 ID')
    return
  }
  const payload = {
    provider_employee_id: form.provider_employee_id,
    visibility: form.visibility
  }
  if (form.due_date) payload.due_date = form.due_date
  requestDialog.saving = true
  try {
    const result = await selfServiceApi.requestMyFeedback(payload)
    if (!result.success) {
      message.error?.(errorMessage(result, '请求反馈发起失败'))
      return
    }
    message.success?.('已发起反馈请求')
    requestDialog.visible = false
    await loadFeedbacks()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '请求反馈发起失败'))
  } finally {
    requestDialog.saving = false
  }
}

function openSubmitFeedback(row) {
  submitDialog.feedback = row
  submitDialog.body = ''
  submitDialog.visible = true
}

async function saveSubmitFeedback() {
  const feedback = submitDialog.feedback
  if (!feedback) return
  if (!submitDialog.body || !submitDialog.body.trim()) {
    message.warning?.('请填写反馈内容')
    return
  }
  submitDialog.saving = true
  try {
    const result = await selfServiceApi.submitMyFeedback(feedback.id, submitDialog.body.trim())
    if (!result.success) {
      message.error?.(errorMessage(result, '反馈提交失败'))
      return
    }
    message.success?.('反馈已提交')
    submitDialog.visible = false
    await loadFeedbacks()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '反馈提交失败'))
  } finally {
    submitDialog.saving = false
  }
}

function openDeclineFeedback(row) {
  declineDialog.feedback = row
  declineDialog.reason = ''
  declineDialog.visible = true
}

async function saveDeclineFeedback() {
  const feedback = declineDialog.feedback
  if (!feedback) return
  if (!declineDialog.reason || !declineDialog.reason.trim()) {
    message.warning?.('请填写拒绝原因')
    return
  }
  declineDialog.saving = true
  try {
    const result = await selfServiceApi.declineMyFeedback(
      feedback.id,
      declineDialog.reason.trim()
    )
    if (!result.success) {
      message.error?.(errorMessage(result, '拒绝失败'))
      return
    }
    message.success?.('已拒绝该反馈请求')
    declineDialog.visible = false
    await loadFeedbacks()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '拒绝失败'))
  } finally {
    declineDialog.saving = false
  }
}

onMounted(() => {
  loadReviews()
  loadFeedbacks()
})
</script>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}
.hint {
  color: #909399;
  font-size: 12px;
}
.section-title {
  font-weight: 600;
  margin: 16px 0 8px;
}
.item-title {
  font-weight: 600;
}
.item-desc {
  color: #909399;
  font-size: 12px;
  margin-top: 2px;
}
.eval-box {
  margin-top: 4px;
}
.eval-item {
  border: 1px solid #ebeef5;
  border-radius: 6px;
  padding: 10px 12px;
  margin-bottom: 10px;
}
.eval-item__head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}
.eval-comment {
  margin-top: 8px;
}
.feedback-card {
  border: 1px solid #ebeef5;
  border-radius: 6px;
  padding: 10px 12px;
  margin-bottom: 8px;
}
.feedback-card__head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
}
.feedback-card__body {
  white-space: pre-wrap;
}
.decline-reason {
  color: #f56c6c;
  font-size: 12px;
  margin-top: 2px;
}
.field-hint {
  margin-left: 8px;
  color: #909399;
  font-size: 12px;
}
</style>
