<!--
  技能核验（HCM 技能与能力域 · 管理端）
  依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §8.3 / §10.5
  · 核验队列按 verification_status 过滤；证据接受/驳回 → 核验通过/驳回 / 人工调级
-->
<template>
  <PageShell title="技能核验" subtitle="HCM · 证据核验、持有核验与人工调级">
    <template #title-bar-actions>
      <el-button   @click="load">刷新</el-button>
      <el-button type="warning" :loading="refreshing" @click="refreshStatus">
        批量刷新状态
      </el-button>
    </template>

    <AppCard title="核验队列">
      <div class="toolbar">
        <el-radio-group v-model="filters.status" @change="load">
          <el-radio-button v-for="(label, value) in VERIFICATION_LABELS"
                           :key="value" :label="value">{{ label }}</el-radio-button>
        </el-radio-group>
        <el-input v-model="filters.keyword" placeholder="技能名称 / 编码 / 持有人"
                  style="width: 220px" clearable @keyup.enter="load" />
        <el-button @click="load">查询</el-button>
      </div>

      <el-skeleton v-if="loading" :rows="5" animated />
      <el-alert v-else-if="loadError" :title="loadError" type="error"
                :closable="false" show-icon />
      <el-empty v-else-if="!items.length" description="暂无核验记录" :image-size="60" />
      <el-table v-else :data="items" size="small" stripe>
        <el-table-column label="技能" min-width="160">
          <template #default="{ row }">
            <div>{{ row.skill_name || `#${row.skill_id}` }}</div>
            <div class="sub">{{ row.skill_code }}</div>
          </template>
        </el-table-column>
        <el-table-column label="持有人" width="150">
          <template #default="{ row }">
            <div>{{ row.employee_id ? `员工 #${row.employee_id}` : `Party #${row.holder_party_id}` }}</div>
            <div class="sub">{{ row.holder_party_id }}</div>
          </template>
        </el-table-column>
        <el-table-column label="等级" width="120">
          <template #default="{ row }">
            {{ row.level }} / 申报 {{ row.declared_level ?? '-' }}
            <el-tag size="small" type="info">{{ row.level_source || 'self_declared' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="证据" min-width="240">
          <template #default="{ row }">
            <div v-for="e in row.evidences" :key="e.id" class="evidence-item">
              <el-tag size="small" :type="EVIDENCE_STATUS_TAG[e.status] || 'info'">
                {{ EVIDENCE_STATUS_LABELS[e.status] || e.status }}
              </el-tag>
              {{ e.title }}（{{ e.evidence_level }} 级 · 权重 {{ e.weight }}）
              <template v-if="e.status === 'pending'">
                <el-button link type="primary" size="small"
                           @click="acceptEvidence(e)">接受</el-button>
                <el-button link type="danger" size="small"
                           @click="rejectEvidence(e)">驳回</el-button>
              </template>
            </div>
            <span v-if="!row.evidences?.length" class="sub">无证据</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="230" fixed="right">
          <template #default="{ row }">
            <el-button v-if="row.verification_status === 'pending'" link type="primary"
                       @click="verify(row)">核验通过</el-button>
            <el-button v-if="row.verification_status === 'pending'" link type="danger"
                       @click="rejectSkill(row)">驳回</el-button>
            <el-button link type="primary" @click="openAdjust(row)">调级</el-button>
          </template>
        </el-table-column>
      </el-table>
    </AppCard>

    <el-dialog v-model="adjustDialog.visible" title="人工调级" width="440px">
      <el-form label-width="86px">
        <el-form-item label="技能">
          <span>{{ adjustDialog.row?.skill_name }}（员工 #{{ adjustDialog.row?.employee_id }}）</span>
        </el-form-item>
        <el-form-item label="新等级" required>
          <el-input-number v-model="adjustDialog.form.level" :min="1" :max="5" />
        </el-form-item>
        <el-form-item label="原因" required>
          <el-input v-model="adjustDialog.form.reason" type="textarea" :rows="3"
                    placeholder="调级原因（必填）" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="adjustDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="adjustDialog.saving"
                   @click="saveAdjust">保存</el-button>
      </template>
    </el-dialog>
  </PageShell>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import { skillApi } from '@/utils/api'
import { useMessage } from '@/composables/useMessage'
import { errorCopy } from '@/utils/errorCopy'

defineOptions({ name: 'SkillVerification' })

const VERIFICATION_LABELS = {
  pending: '待核验',
  verified: '已核验',
  failed: '已驳回',
  not_verified: '未核验'
}
const EVIDENCE_STATUS_LABELS = {
  pending: '待核验', accepted: '已接受', rejected: '已驳回', expired: '已过期'
}
const EVIDENCE_STATUS_TAG = {
  pending: 'warning', accepted: 'success', rejected: 'danger', expired: 'info'
}

const message = useMessage()
const loading = ref(true)
const refreshing = ref(false)
const loadError = ref('')
const items = ref([])
const filters = reactive({ status: 'pending', keyword: '' })
const adjustDialog = reactive({ visible: false, saving: false, row: null, form: {} })

function errorMessage(result, fallback) {
  return errorCopy(result?.businessCode || result?.code, result?.message || fallback)
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const params = { status: filters.status, page: 1, page_size: 50 }
    if (filters.keyword?.trim()) params.keyword = filters.keyword.trim()
    const res = await skillApi.listVerifications(params)
    if (!res.success) {
      loadError.value = errorMessage(res, '核验队列加载失败')
      return
    }
    items.value = res.data?.items || []
  } catch (error) {
    loadError.value = errorCopy(error?.businessCode, error?.message || '核验队列加载失败')
  } finally {
    loading.value = false
  }
}

async function acceptEvidence(evidence) {
  try {
    const res = await skillApi.acceptEvidence(evidence.id)
    if (!res.success) {
      message.error?.(errorMessage(res, '接受证据失败'))
      return
    }
    message.success?.('证据已接受')
    await load()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '接受证据失败'))
  }
}

async function rejectEvidence(evidence) {
  const reason = window.prompt('请输入驳回原因')
  if (!reason) return
  try {
    const res = await skillApi.rejectEvidence(evidence.id, { reason })
    if (!res.success) {
      message.error?.(errorMessage(res, '驳回证据失败'))
      return
    }
    message.success?.('证据已驳回')
    await load()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '驳回证据失败'))
  }
}

async function verify(row) {
  try {
    const res = await skillApi.verifyPersonSkill(row.person_skill_id || row.id,
      { verification_source: 'hr' })
    if (!res.success) {
      message.error?.(errorMessage(res, '核验失败'))
      return
    }
    message.success?.('已核验通过')
    await load()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '核验失败'))
  }
}

async function rejectSkill(row) {
  const reason = window.prompt('请输入驳回原因')
  if (!reason) return
  try {
    const res = await skillApi.rejectPersonSkill(row.person_skill_id || row.id, { reason })
    if (!res.success) {
      message.error?.(errorMessage(res, '驳回失败'))
      return
    }
    message.success?.('已驳回')
    await load()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '驳回失败'))
  }
}

function openAdjust(row) {
  adjustDialog.row = row
  adjustDialog.form = { level: row.level || 1, reason: '' }
  adjustDialog.visible = true
}

async function saveAdjust() {
  if (!adjustDialog.form.reason?.trim()) {
    message.warning?.('请填写调级原因')
    return
  }
  adjustDialog.saving = true
  try {
    const res = await skillApi.adjustLevel(
      adjustDialog.row.person_skill_id || adjustDialog.row.id,
      { level: adjustDialog.form.level, reason: adjustDialog.form.reason.trim() })
    if (!res.success) {
      message.error?.(errorMessage(res, '调级失败'))
      return
    }
    message.success?.('已调级')
    adjustDialog.visible = false
    await load()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '调级失败'))
  } finally {
    adjustDialog.saving = false
  }
}

async function refreshStatus() {
  refreshing.value = true
  try {
    const res = await skillApi.refreshStatus({})
    if (!res.success) {
      message.error?.(errorMessage(res, '刷新失败'))
      return
    }
    message.success?.('状态已刷新')
    await load()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '刷新失败'))
  } finally {
    refreshing.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.toolbar {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
  flex-wrap: wrap;
}
.sub {
  color: #909399;
  font-size: 12px;
}
.evidence-item {
  font-size: 12px;
  margin-bottom: 2px;
}
</style>
