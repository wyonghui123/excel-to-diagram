<!--
  我的技能（HCM 技能与能力域 · 员工自助）
  依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §8.2 / §10.5
  · 仅展示本人（holder_party_id 由服务端强制）
  · 待核验/已核验锁定修改；证据与核验通过 /api/v1/self/skills* 提交
-->
<template>
  <PageShell title="我的技能" subtitle="员工自助 · 技能申报、证据与差距">
    <template #title-bar-actions>
      <el-button @click="router.push('/self-service/profile')">我的信息</el-button>
      <el-button :loading="loading" @click="loadAll">刷新</el-button>
      <el-button type="primary" @click="openDeclare">申报技能</el-button>
    </template>

    <AppCard title="我的技能">
      <el-skeleton v-if="loading" :rows="5" animated />
      <el-alert v-else-if="loadError" :title="loadError" type="error"
                :closable="false" show-icon />
      <el-empty v-else-if="!items.length" description="暂无技能，点击右上角「申报技能」开始"
                :image-size="60" />
      <el-table v-else :data="items" size="small" stripe>
        <el-table-column label="技能" min-width="180">
          <template #default="{ row }">
            <div>{{ row.skill_name || `#${row.skill_id}` }}</div>
            <div class="sub">{{ row.skill_code }}</div>
          </template>
        </el-table-column>
        <el-table-column label="等级" width="130">
          <template #default="{ row }">
            <el-tag size="small">{{ row.level }} 级</el-tag>
            <span class="sub"> {{ row.level_description?.label || '' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="有效期" width="190">
          <template #default="{ row }">
            {{ row.acquired_date || '-' }} ~ {{ row.expiry_date || '长期' }}
          </template>
        </el-table-column>
        <el-table-column label="验证" width="140">
          <template #default="{ row }">
            <el-tag size="small" :type="verificationTag(row.verification_status)">
              {{ VERIFICATION_LABELS[row.verification_status] || row.verification_status }}
            </el-tag>
            <span class="sub"> {{ row.confidence ?? 0 }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="260" fixed="right">
          <template #default="{ row }">
            <el-button v-if="canEdit(row)" link type="primary"
                       @click="openEdit(row)">编辑</el-button>
            <el-button v-if="canEdit(row)" link type="primary"
                       @click="openEvidence(row)">添加证据</el-button>
            <el-button v-if="canEdit(row)" link type="primary"
                       @click="submitForVerify(row)">提交核验</el-button>
            <el-button v-if="canWithdraw(row)" link type="danger"
                       @click="withdraw(row)">撤回</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div v-if="items.length" class="evidence-summary">
        <div v-for="row in items" :key="`e-${row.id}`" class="evidence-line">
          <strong>{{ row.skill_name }}：</strong>
          <span v-for="e in row.evidences" :key="e.id" class="evidence-chip">
            {{ e.title }}（{{ e.evidence_level }} 级 · {{ EVIDENCE_STATUS[e.status] || e.status }}）
          </span>
          <span v-if="!row.evidences?.length" class="sub">暂无证据</span>
        </div>
      </div>
    </AppCard>

    <AppCard title="技能差距">
      <div class="sub" v-if="gaps.summary">
        共 {{ gaps.summary.total }} 项，已达标 {{ gaps.summary.met }}，缺口 {{ gaps.summary.missing }}，
        等级不足 {{ gaps.summary.insufficient }}，阻断 {{ gaps.summary.blocking }}
      </div>
      <el-table :data="gaps.items" size="small" stripe>
        <el-table-column prop="skill_name" label="技能" min-width="160" />
        <el-table-column prop="required_level" label="要求" width="80" />
        <el-table-column prop="actual_level" label="现状" width="80" />
        <el-table-column prop="gap" label="缺口" width="80" />
        <el-table-column label="状态" width="120">
          <template #default="{ row }">
            <el-tag size="small" :type="gapTag(row.status)">
              {{ GAP_STATUS[row.status] || row.status }}
            </el-tag>
            <el-tag v-if="row.is_critical" size="small" type="danger" class="ml">关键</el-tag>
            <el-tag v-if="row.blocking" size="small" type="warning" class="ml">阻断</el-tag>
          </template>
        </el-table-column>
      </el-table>
    </AppCard>

    <el-dialog v-model="declareDialog.visible" title="申报技能" width="560px">
      <el-form label-width="96px">
        <el-form-item label="技能" required>
          <el-select v-model="declareDialog.form.skill_id" filterable remote
                     :remote-method="searchOptions" :loading="declareDialog.searching"
                     placeholder="输入技能名称/编码搜索" style="width: 100%">
            <el-option v-for="opt in options" :key="opt.id"
                       :label="`${opt.name} (${opt.code})`" :value="opt.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="申报等级" required>
          <el-input-number v-model="declareDialog.form.level" :min="1" :max="5" />
        </el-form-item>
        <el-form-item label="取得日期" required>
          <el-date-picker v-model="declareDialog.form.acquired_date" type="date"
                          value-format="YYYY-MM-DD" style="width: 100%" />
        </el-form-item>
        <el-form-item label="到期日期">
          <el-date-picker v-model="declareDialog.form.expiry_date" type="date"
                          value-format="YYYY-MM-DD" style="width: 100%" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="declareDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="declareDialog.saving"
                   @click="saveDeclare">提交申报</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="editDialog.visible" title="编辑技能持有" width="480px">
      <el-form label-width="96px">
        <el-form-item label="等级" required>
          <el-input-number v-model="editDialog.form.level" :min="1" :max="5" />
        </el-form-item>
        <el-form-item label="取得日期" required>
          <el-date-picker v-model="editDialog.form.acquired_date" type="date"
                          value-format="YYYY-MM-DD" style="width: 100%" />
        </el-form-item>
        <el-form-item label="到期日期">
          <el-date-picker v-model="editDialog.form.expiry_date" type="date"
                          value-format="YYYY-MM-DD" style="width: 100%" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="editDialog.saving"
                   @click="saveEdit">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="evidenceDialog.visible" title="添加证据" width="560px">
      <el-form label-width="96px">
        <el-form-item label="证据类型" required>
          <el-select v-model="evidenceDialog.form.evidence_type" style="width: 100%">
            <el-option v-for="(label, value) in EVIDENCE_TYPES"
                       :key="value" :label="label" :value="value" />
          </el-select>
        </el-form-item>
        <el-form-item label="证据标题" required>
          <el-input v-model="evidenceDialog.form.title" maxlength="200" />
        </el-form-item>
        <el-form-item label="颁发机构">
          <el-input v-model="evidenceDialog.form.issuer" maxlength="200" />
        </el-form-item>
        <el-form-item label="证据日期" required>
          <el-date-picker v-model="evidenceDialog.form.evidence_date" type="date"
                          value-format="YYYY-MM-DD" style="width: 100%" />
        </el-form-item>
        <el-form-item label="支撑等级" required>
          <el-input-number v-model="evidenceDialog.form.evidence_level" :min="1" :max="5" />
        </el-form-item>
        <el-form-item label="附件引用">
          <el-input v-model="evidenceDialog.form.file_ref" maxlength="512" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="evidenceDialog.visible = false">取消</el-button>
        <el-button type="primary" :loading="evidenceDialog.saving"
                   @click="saveEvidence">提交证据</el-button>
      </template>
    </el-dialog>
  </PageShell>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import { selfServiceApi } from '@/utils/api'
import { useMessage } from '@/composables/useMessage'
import { errorCopy } from '@/utils/errorCopy'

defineOptions({ name: 'MySkills' })

const EVIDENCE_TYPES = {
  certificate: '证书',
  assessment: '测评',
  course: '课程',
  project: '项目',
  work_history: '工作经历',
  endorsement_manager: '主管背书',
  endorsement_peer: '同伴背书',
  other: '其他'
}
const EVIDENCE_STATUS = { pending: '待核验', accepted: '已接受', rejected: '已驳回', expired: '已过期' }
const VERIFICATION_LABELS = { not_verified: '未核验', pending: '待核验', verified: '已核验', failed: '已驳回' }
const GAP_STATUS = {
  met: '已达标', missing: '缺失', level_insufficient: '等级不足',
  expired: '已过期', invalid: '无效', optional_missing: '选填缺失'
}

const router = useRouter()
const message = useMessage()
const loading = ref(true)
const loadError = ref('')
const items = ref([])
const gaps = reactive({ items: [], summary: null })
const options = ref([])
const declareDialog = reactive({ visible: false, saving: false, searching: false, form: {} })
const editDialog = reactive({ visible: false, saving: false, id: null, form: {} })
const evidenceDialog = reactive({ visible: false, saving: false, id: null, form: {} })

function errorMessage(result, fallback) {
  return errorCopy(result?.businessCode || result?.code, result?.message || fallback)
}
function verificationTag(status) {
  return { verified: 'success', pending: 'warning', failed: 'danger' }[status] || 'info'
}
function gapTag(status) {
  return { met: 'success', missing: 'danger', level_insufficient: 'warning',
    expired: 'warning', invalid: 'danger', optional_missing: 'info' }[status] || 'info'
}
function canEdit(row) {
  return !['pending', 'verified'].includes(row.verification_status)
}
function canWithdraw(row) {
  return !['pending', 'verified'].includes(row.verification_status) && !row.evidences?.length
}

async function loadAll() {
  loading.value = true
  loadError.value = ''
  try {
    const [listRes, gapRes] = await Promise.all([
      selfServiceApi.listMySkills(),
      selfServiceApi.getMySkillGaps()
    ])
    if (!listRes.success) {
      loadError.value = errorMessage(listRes, '技能加载失败')
      return
    }
    items.value = listRes.data?.items || []
    if (gapRes.success) {
      gaps.items = gapRes.data?.items || []
      gaps.summary = gapRes.data?.summary || null
    }
  } catch (error) {
    loadError.value = errorCopy(error?.businessCode, error?.message || '技能加载失败')
  } finally {
    loading.value = false
  }
}

async function searchOptions(keyword) {
  declareDialog.searching = true
  try {
    const res = await selfServiceApi.searchMySkillOptions(
      keyword ? { keyword } : {})
    options.value = res.success ? (res.data?.items || []) : []
  } finally {
    declareDialog.searching = false
  }
}

function today() {
  return new Date().toISOString().slice(0, 10)
}

function openDeclare() {
  declareDialog.form = { skill_id: null, level: 1, acquired_date: today(), expiry_date: '' }
  declareDialog.visible = true
  searchOptions('')
}

async function saveDeclare() {
  const form = declareDialog.form
  if (!form.skill_id) {
    message.warning?.('请选择技能')
    return
  }
  declareDialog.saving = true
  try {
    const res = await selfServiceApi.declareMySkill({
      skill_id: form.skill_id,
      level: form.level,
      acquired_date: form.acquired_date,
      expiry_date: form.expiry_date || null
    })
    if (!res.success) {
      message.error?.(errorMessage(res, '申报失败'))
      return
    }
    message.success?.('技能申报已提交')
    declareDialog.visible = false
    await loadAll()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '申报失败'))
  } finally {
    declareDialog.saving = false
  }
}

function openEdit(row) {
  editDialog.id = row.id
  editDialog.form = {
    level: row.level,
    acquired_date: row.acquired_date,
    expiry_date: row.expiry_date || ''
  }
  editDialog.visible = true
}

async function saveEdit() {
  editDialog.saving = true
  try {
    const res = await selfServiceApi.updateMySkill(editDialog.id, {
      level: editDialog.form.level,
      acquired_date: editDialog.form.acquired_date,
      expiry_date: editDialog.form.expiry_date || null
    })
    if (!res.success) {
      message.error?.(errorMessage(res, '保存失败'))
      return
    }
    message.success?.('已保存')
    editDialog.visible = false
    await loadAll()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '保存失败'))
  } finally {
    editDialog.saving = false
  }
}

function openEvidence(row) {
  evidenceDialog.id = row.id
  evidenceDialog.form = {
    evidence_type: 'certificate',
    title: '',
    issuer: '',
    evidence_date: today(),
    evidence_level: row.level || 1,
    file_ref: ''
  }
  evidenceDialog.visible = true
}

async function saveEvidence() {
  const form = evidenceDialog.form
  if (!form.title?.trim()) {
    message.warning?.('请填写证据标题')
    return
  }
  evidenceDialog.saving = true
  try {
    const res = await selfServiceApi.addMySkillEvidence(evidenceDialog.id, {
      ...form,
      title: form.title.trim(),
      issuer: form.issuer || null,
      file_ref: form.file_ref || null
    })
    if (!res.success) {
      message.error?.(errorMessage(res, '证据提交失败'))
      return
    }
    message.success?.('证据已提交')
    evidenceDialog.visible = false
    await loadAll()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '证据提交失败'))
  } finally {
    evidenceDialog.saving = false
  }
}

async function submitForVerify(row) {
  try {
    const res = await selfServiceApi.submitMySkill(row.id)
    if (!res.success) {
      message.error?.(errorMessage(res, '提交核验失败'))
      return
    }
    message.success?.('已提交核验')
    await loadAll()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '提交核验失败'))
  }
}

async function withdraw(row) {
  try {
    const res = await selfServiceApi.withdrawMySkill(row.id)
    if (!res.success) {
      message.error?.(errorMessage(res, '撤回失败'))
      return
    }
    message.success?.('已撤回')
    await loadAll()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message || '撤回失败'))
  }
}

onMounted(loadAll)
</script>

<style scoped>
.sub {
  color: #909399;
  font-size: 12px;
}
.ml {
  margin-left: 4px;
}
.evidence-summary {
  margin-top: 12px;
  border-top: 1px solid #ebeef5;
  padding-top: 8px;
}
.evidence-line {
  font-size: 12px;
  margin-bottom: 4px;
}
.evidence-chip {
  margin-right: 8px;
}
</style>
