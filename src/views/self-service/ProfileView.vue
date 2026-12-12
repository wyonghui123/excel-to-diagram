<template>
  <PageShell title="我的信息" subtitle="员工自助 · 个人档案（按字段分级脱敏）">
    <template #title-bar-actions>
      <el-button
        v-if="availableCodes.has('HR_PROFILE_CHANGE')"
        @click="goCreate('HR_PROFILE_CHANGE')"
      >发起信息变更</el-button>
      <el-button
        v-if="availableCodes.has('HR_EMPLOYMENT_CERT')"
        @click="goCreate('HR_EMPLOYMENT_CERT')"
      >开具在职证明</el-button>
      <el-button
        v-if="availableCodes.has('HR_INCOME_CERT')"
        @click="goCreate('HR_INCOME_CERT')"
      >开具收入证明</el-button>
      <el-button
        v-if="availableCodes.has('HR_EXIT_CERT')"
        @click="goCreate('HR_EXIT_CERT')"
      >开具离职证明</el-button>
      <el-button
        v-if="catalogCodes.has('HR_QUALIFICATION_RENEWAL')"
        @click="goCreate('HR_QUALIFICATION_RENEWAL')"
      >资质续期</el-button>
      <el-button type="primary" plain @click="router.push('/self-service/benefits')">
        我的福利
      </el-button>
      <el-button type="primary" plain @click="router.push('/self-service/requests')">
        我的申请
      </el-button>
    </template>

    <el-skeleton v-if="loading" :rows="6" animated />
    <el-alert
      v-else-if="loadError"
      :title="loadError"
      type="error"
      :closable="false"
      show-icon
    />
    <div v-else class="self-profile">
      <AppCard title="基本信息">
        <el-descriptions :column="2" border size="small">
          <el-descriptions-item label="姓名">{{ basic.name || '-' }}</el-descriptions-item>
          <el-descriptions-item label="工号">{{ basic.employee_no || '-' }}</el-descriptions-item>
          <el-descriptions-item label="岗位">{{ basic.position || '-' }}</el-descriptions-item>
          <el-descriptions-item label="职级">{{ basic.job_grade || '-' }}</el-descriptions-item>
          <el-descriptions-item label="用工类型">{{ basic.employment_type || '-' }}</el-descriptions-item>
          <el-descriptions-item label="入职日期">{{ basic.hire_date || '-' }}</el-descriptions-item>
          <el-descriptions-item label="手机号">{{ profile.mobile || '-' }}</el-descriptions-item>
          <el-descriptions-item label="邮箱">{{ profile.email || '-' }}</el-descriptions-item>
        </el-descriptions>
      </AppCard>

      <AppCard title="联系方式">
        <el-table :data="contacts" size="small" empty-text="暂无联系方式">
          <el-table-column prop="contact_type" label="类型" width="120" />
          <el-table-column prop="value" label="值" />
          <el-table-column label="主用" width="80">
            <template #default="{ row }">{{ row.is_primary ? '是' : '否' }}</template>
          </el-table-column>
          <el-table-column label="已核验" width="90">
            <template #default="{ row }">{{ row.is_verified ? '是' : '否' }}</template>
          </el-table-column>
        </el-table>
      </AppCard>

      <AppCard title="证件（脱敏）">
        <el-table :data="identifications" size="small" empty-text="暂无证件">
          <el-table-column prop="id_type" label="证件类型" width="140" />
          <el-table-column prop="id_number_masked" label="证件号（脱敏）" />
          <el-table-column prop="expiry_date" label="有效期至" width="130" />
          <el-table-column prop="status" label="状态" width="100" />
        </el-table>
      </AppCard>

      <AppCard title="家庭成员与资质">
        <el-table :data="dependents" size="small" empty-text="暂无家庭成员">
          <el-table-column prop="relationship_code" label="关系" width="140" />
          <el-table-column prop="gender_code" label="性别" width="100" />
          <el-table-column prop="nationality_code" label="国籍" width="120" />
        </el-table>
        <el-table
          :data="qualificationRows"
          size="small"
          empty-text="暂无资质"
          style="margin-top: 12px"
        >
          <el-table-column label="资质">
            <template #default="{ row }">{{ row.name || row.qualification_code }}</template>
          </el-table-column>
          <el-table-column prop="level" label="等级" width="100" />
          <el-table-column prop="issue_date" label="发证日期" width="120" />
          <el-table-column label="有效期至" width="120">
            <template #default="{ row }">{{ row.expiry_date || '长期' }}</template>
          </el-table-column>
          <el-table-column label="剩余天数" width="110">
            <template #default="{ row }">
              <el-tag
                v-if="row.days_to_expiry !== null && row.days_to_expiry !== undefined"
                :type="expiryTagType(row.days_to_expiry)"
                size="small"
              >{{ row.days_to_expiry }} 天</el-tag>
              <span v-else>-</span>
            </template>
          </el-table-column>
          <el-table-column
            v-if="catalogCodes.has('HR_QUALIFICATION_RENEWAL')"
            label="操作"
            width="90"
          >
            <template #default="{ row }">
              <el-button link type="primary" @click="goRenew(row)">续期</el-button>
            </template>
          </el-table-column>
        </el-table>
      </AppCard>

      <AppCard title="合规概览">
        <el-descriptions :column="3" border size="small">
          <el-descriptions-item label="背景调查">{{ complianceCounts.background }}</el-descriptions-item>
          <el-descriptions-item label="职业健康检查">{{ complianceCounts.health }}</el-descriptions-item>
          <el-descriptions-item label="安全许可">{{ complianceCounts.permit }}</el-descriptions-item>
        </el-descriptions>
        <div class="compliance-note">统计截至 {{ complianceAsOf || '当前时点' }}，明细请咨询 HR。</div>
      </AppCard>
    </div>
  </PageShell>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import { selfServiceApi } from '@/utils/api'
import { useMessage } from '@/composables/useMessage'

const router = useRouter()
const message = useMessage()

const loading = ref(true)
const loadError = ref('')
const snapshot = ref({})
const catalogItems = ref([])
const qualificationRows = ref([])

const basic = computed(() => snapshot.value.basic || {})
const profile = computed(() => snapshot.value.profile || {})
const contacts = computed(() => snapshot.value.contacts || [])
const dependents = computed(() => snapshot.value.dependents || [])
const identifications = computed(() => snapshot.value.identifications || [])
const catalogCodes = computed(
  () => new Set(catalogItems.value.map((item) => item.code))
)
const availableCodes = computed(
  () => new Set(catalogItems.value.filter((item) => item.available).map((item) => item.code))
)
const complianceAsOf = computed(
  () => (snapshot.value.compliance_overview || {}).as_of || ''
)

const complianceCounts = computed(() => {
  const overview = snapshot.value.compliance_overview || {}
  return {
    background: (overview.background_checks || []).length,
    health: (overview.occupational_health_exams || []).length,
    permit: (overview.safety_permits || []).length
  }
})

function goCreate(code) {
  router.push({ path: '/self-service/requests/create', query: { catalog: code } })
}

function goRenew(row) {
  router.push({
    path: '/self-service/requests/create',
    query: { catalog: 'HR_QUALIFICATION_RENEWAL', holding: row.id }
  })
}

function expiryTagType(days) {
  if (days < 0) return 'danger'
  if (days <= 30) return 'warning'
  return 'success'
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const [profileResult, catalogResult, qualifyResult] = await Promise.all([
      selfServiceApi.getProfile(),
      selfServiceApi.listCatalog(),
      selfServiceApi.listQualifications()
    ])
    if (!profileResult.success) {
      loadError.value = profileResult.message || '档案加载失败'
      return
    }
    snapshot.value = profileResult.data || {}
    if (catalogResult.success) {
      catalogItems.value = catalogResult.data?.items || catalogResult.data || []
    }
    qualificationRows.value = qualifyResult.success
      ? (qualifyResult.data?.items || [])
      : (snapshot.value.qualifications || [])
  } catch (error) {
    loadError.value = error?.message || '档案加载失败'
    message.error?.(loadError.value)
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.self-profile {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.compliance-note {
  margin-top: 8px;
  color: #909399;
  font-size: 12px;
}
</style>