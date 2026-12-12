<!--
  员工福利自助（B5 P0 · T10）
  依据: docs/specs/tasks-hcm-benefits-b5-2026-12-12.md T10.2
  · 可参保计划（资格 / 窗口 / 已参保标记由服务端批量求值）
  · 我的参保（草稿提交 / 撤销 / 放弃）
  · 家属挂接（本人 dependents 绑定到参保记录）
-->
<template>
  <PageShell title="我的福利" subtitle="员工自助 · 福利参保与家属挂接">
    <el-skeleton v-if="loading" :rows="6" animated />
    <el-alert
      v-else-if="loadError"
      :title="loadError"
      type="error"
      :closable="false"
      show-icon
    />
    <div v-else class="benefit-self">
      <AppCard title="可参保计划">
        <div class="benefit-self__meta">
          <span>福利组：{{ group.name || '-' }}</span>
          <span>参保窗口：{{ windowText }}</span>
          <span>截至：{{ asOf || '-' }}</span>
        </div>
        <div v-if="plans.length" class="benefit-self__plans">
          <div
            v-for="plan in plans"
            :key="plan.plan_id"
            class="benefit-plan-card"
            :class="{ 'benefit-plan-card--disabled': !plan.eligible }"
          >
            <div class="benefit-plan-card__head">
              <span class="benefit-plan-card__name">{{ plan.plan_name }}</span>
              <el-tag size="small" type="info">{{ plan.plan_code }}</el-tag>
              <el-tag v-if="plan.enrolled_status" size="small" type="success">
                已参保
              </el-tag>
              <el-tag v-else-if="!plan.eligible" size="small" type="warning">
                不符合资格
              </el-tag>
            </div>
            <div class="benefit-plan-card__line">
              缴费项：{{ plan.contribution_item_code || '-' }}
            </div>
            <div
              v-if="!plan.eligible && plan.eligibility_reasons.length"
              class="benefit-plan-card__line benefit-plan-card__line--warn"
            >
              未满足：{{ plan.eligibility_reasons.join('，') }}
            </div>
            <el-button
              type="primary"
              size="small"
              :disabled="!plan.eligible || !!plan.enrolled_status"
              @click="openEnroll(plan)"
            >参保</el-button>
          </div>
        </div>
        <el-empty v-else description="当前没有可参保的福利计划" />
      </AppCard>

      <AppCard title="我的参保">
        <DescriptorTable
          :columns="enrollmentColumns"
          :data="enrollments"
          empty-text="暂无参保记录"
          :actions-width="230"
        >
          <template #actions="{ row }">
            <el-button
              v-if="row.status === 'DRAFT'"
              type="primary"
              link
              @click="handleSubmit(row)"
            >提交</el-button>
            <el-button
              v-if="['DRAFT', 'SUBMITTED'].includes(row.status)"
              type="danger"
              link
              @click="handleWithdraw(row, 'cancel')"
            >撤销</el-button>
            <el-button
              v-if="['DRAFT', 'SUBMITTED'].includes(row.status)"
              link
              @click="handleWithdraw(row, 'waive')"
            >放弃</el-button>
            <el-button
              v-if="['DRAFT', 'SUBMITTED', 'APPROVED', 'ACTIVE'].includes(row.status)"
              link
              @click="openDependent(row)"
            >家属挂接</el-button>
          </template>
        </DescriptorTable>
      </AppCard>

      <AppCard title="我的家属">
        <DescriptorTable
          :columns="dependentColumns"
          :data="dependents"
          empty-text="暂无家属档案"
          :actions-visible="false"
        />
      </AppCard>
    </div>

    <el-dialog v-model="enrollVisible" title="福利参保" width="480px">
      <el-form label-width="100px">
        <el-form-item label="福利计划">
          {{ currentPlan.plan_name || '-' }}
        </el-form-item>
        <el-form-item label="选项">
          <el-select v-model="enrollForm.option_id" clearable placeholder="不选则按计划默认">
            <el-option
              v-for="option in currentPlan.options || []"
              :key="option.id"
              :label="option.name || option.code"
              :value="option.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="生效日期" required>
          <el-date-picker
            v-model="enrollForm.effective_from"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="选择生效日期"
          />
        </el-form-item>
        <el-form-item label="结束日期">
          <el-date-picker
            v-model="enrollForm.effective_to"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="可不填（长期有效）"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="enrollVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="handleEnroll">
          保存草稿
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="dependentVisible" title="家属挂接" width="420px">
      <el-form label-width="100px">
        <el-form-item label="福利计划">
          {{ currentEnrollment.plan_name || '-' }}
        </el-form-item>
        <el-form-item label="家属" required>
          <el-select v-model="dependentForm.dependent_id" placeholder="选择家属">
            <el-option
              v-for="item in dependents"
              :key="item.id"
              :label="`${item.full_name}（${item.relationship_code || '-'}）`"
              :value="item.id"
            />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dependentVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="handleAddDependent">
          挂接
        </el-button>
      </template>
    </el-dialog>
  </PageShell>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessageBox } from 'element-plus'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import DescriptorTable from '@/components/self-service/DescriptorTable.vue'
import { selfServiceApi } from '@/utils/api'
import { useMessage } from '@/composables/useMessage'
import { errorCopy } from '@/utils/errorCopy'

defineOptions({ name: 'BenefitSelfService' })

const message = useMessage()

const loading = ref(true)
const saving = ref(false)
const loadError = ref('')
const asOf = ref('')
const group = ref({})
const planWindow = ref(null)
const plans = ref([])
const enrollments = ref([])
const enrollmentColumns = ref([])
const dependents = ref([])
const dependentColumns = ref([])

const enrollVisible = ref(false)
const dependentVisible = ref(false)
const currentPlan = ref({})
const currentEnrollment = ref({})
const enrollForm = reactive({
  option_id: null,
  effective_from: '',
  effective_to: ''
})
const dependentForm = reactive({ dependent_id: null })

const windowText = computed(() => {
  const item = planWindow.value
  if (!item) return '当前无开放窗口'
  return `${item.name || '-'}（${(item.starts_at || '').slice(0, 10)} ~ ${(item.ends_at || '').slice(0, 10) || '长期'}）`
})

function today() {
  const now = new Date()
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const [planResult, enrollmentResult, dependentResult] = await Promise.all([
      selfServiceApi.listBenefitPlans(),
      selfServiceApi.listBenefitEnrollments(),
      selfServiceApi.listBenefitDependents()
    ])
    if (!planResult.success) {
      const code = planResult.businessCode || planResult.code
      loadError.value = errorCopy(code, planResult.message)
      return
    }
    const data = planResult.data || {}
    asOf.value = data.as_of || ''
    group.value = data.benefit_group || {}
    planWindow.value = data.window || null
    plans.value = data.plans || []
    enrollments.value = enrollmentResult.success
      ? (enrollmentResult.data?.items || [])
      : []
    enrollmentColumns.value = enrollmentResult.success
      ? (enrollmentResult.data?.list_columns || [])
      : []
    dependents.value = dependentResult.success
      ? (dependentResult.data?.items || [])
      : []
    dependentColumns.value = dependentResult.success
      ? (dependentResult.data?.list_columns || [])
      : []
  } catch (error) {
    loadError.value = error?.message || '福利信息加载失败'
    message.error?.(loadError.value)
  } finally {
    loading.value = false
  }
}

function openEnroll(plan) {
  currentPlan.value = plan
  enrollForm.option_id = null
  enrollForm.effective_from = today()
  enrollForm.effective_to = ''
  enrollVisible.value = true
}

async function handleEnroll() {
  if (!enrollForm.effective_from) {
    message.warning?.('请选择生效日期')
    return
  }
  saving.value = true
  try {
    const result = await selfServiceApi.createBenefitEnrollment({
      plan_id: currentPlan.value.plan_id,
      option_id: enrollForm.option_id || undefined,
      effective_from: enrollForm.effective_from,
      effective_to: enrollForm.effective_to || undefined,
      window_id: planWindow.value?.id
    })
    if (!result.success) {
      message.error?.(errorCopy(result.businessCode || result.code, result.message))
      return
    }
    message.success?.('参保申请已保存为草稿')
    enrollVisible.value = false
    await load()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message))
  } finally {
    saving.value = false
  }
}

async function handleSubmit(row) {
  const result = await selfServiceApi.submitBenefitEnrollment(row.id)
  if (!result.success) {
    message.error?.(errorCopy(result.businessCode || result.code, result.message))
    return
  }
  message.success?.('参保已提交')
  await load()
}

async function handleWithdraw(row, action) {
  let reason = ''
  try {
    const { value } = await ElMessageBox.prompt(
      action === 'cancel' ? '请填写撤销原因' : '请填写放弃原因',
      action === 'cancel' ? '撤销参保' : '放弃参保',
      { inputPlaceholder: '必填', confirmButtonText: '确定', cancelButtonText: '取消' }
    )
    reason = (value || '').trim()
  } catch (error) {
    return
  }
  if (!reason) {
    message.warning?.('请填写原因')
    return
  }
  const api = action === 'cancel'
    ? selfServiceApi.cancelBenefitEnrollment
    : selfServiceApi.waiveBenefitEnrollment
  const result = await api(row.id, reason)
  if (!result.success) {
    message.error?.(errorCopy(result.businessCode || result.code, result.message))
    return
  }
  message.success?.(action === 'cancel' ? '参保已撤销' : '参保已放弃')
  await load()
}

function openDependent(row) {
  currentEnrollment.value = row
  dependentForm.dependent_id = null
  dependentVisible.value = true
}

async function handleAddDependent() {
  if (!dependentForm.dependent_id) {
    message.warning?.('请选择家属')
    return
  }
  saving.value = true
  try {
    const result = await selfServiceApi.addBenefitDependent(
      currentEnrollment.value.id, dependentForm.dependent_id)
    if (!result.success) {
      message.error?.(errorCopy(result.businessCode || result.code, result.message))
      return
    }
    message.success?.('家属已挂接')
    dependentVisible.value = false
    await load()
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message))
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.benefit-self {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.benefit-self__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  color: #606266;
  font-size: 13px;
  margin-bottom: 12px;
}
.benefit-self__plans {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 12px;
}
.benefit-plan-card {
  border: 1px solid #e4e7ed;
  border-radius: 6px;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.benefit-plan-card--disabled {
  background: #fafafa;
}
.benefit-plan-card__head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.benefit-plan-card__name {
  font-weight: 600;
}
.benefit-plan-card__line {
  color: #606266;
  font-size: 13px;
}
.benefit-plan-card__line--warn {
  color: #e6a23c;
}
</style>