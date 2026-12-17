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
      <el-button type="primary" plain @click="router.push('/self-service/payslips')">
        我的工资条
      </el-button>
      <el-button type="primary" plain @click="router.push('/self-service/goals')">
        我的目标
      </el-button>
      <el-button type="primary" plain @click="router.push('/self-service/performance')">
        我的绩效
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
        <DescriptorFacets :facets="profileFacets" :data="profileFacetData" />
      </AppCard>

      <AppCard title="联系方式">
        <DescriptorTable :columns="contactColumns" :data="contacts" empty-text="暂无联系方式" :actions-visible="false" />
      </AppCard>

      <AppCard title="证件（脱敏）">
        <DescriptorTable :columns="identificationColumns" :data="identifications" empty-text="暂无证件" :actions-visible="false" />
      </AppCard>

      <AppCard title="家庭成员与资质">
        <div class="sub-title">家庭成员</div>
        <DescriptorTable :columns="dependentColumns" :data="dependents" empty-text="暂无家庭成员" :actions-visible="false" />
        <div class="sub-title">资质证书</div>
        <DescriptorTable
          :columns="qualificationColumns"
          :data="qualificationRows"
          empty-text="暂无资质"
          :actions-visible="canRenewQualification"
          :actions-width="90"
          :extra-columns="[{ key: 'days', label: '剩余天数', width: 110 }]"
        >
          <!-- 剩余天数为端点按 expiry_date 实时计算的派生值 -->
          <template #extra-days="{ row }">
            <el-tag
              v-if="row.days_to_expiry !== null && row.days_to_expiry !== undefined"
              :type="expiryTagType(row.days_to_expiry)"
              size="small"
            >{{ row.days_to_expiry }} 天</el-tag>
            <span v-else>-</span>
          </template>
          <template #actions="{ row }">
            <el-button link type="primary" @click="goRenew(row)">续期</el-button>
          </template>
        </DescriptorTable>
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
import DescriptorFacets from '@/components/self-service/DescriptorFacets.vue'
import DescriptorTable from '@/components/self-service/DescriptorTable.vue'
import { selfServiceApi } from '@/utils/api'
import { useMessage } from '@/composables/useMessage'

const router = useRouter()
const message = useMessage()

const loading = ref(true)
const loadError = ref('')
const snapshot = ref({})
const catalogItems = ref([])
const qualificationRows = ref([])
const qualificationColumns = ref([])

const basic = computed(() => snapshot.value.basic || {})
const profile = computed(() => snapshot.value.profile || {})
// 详情分区与子表列描述均由端点从 YAML ui_view_config 派生下发
const profileFacets = computed(() => snapshot.value.detail_facets || [])
const profileFacetData = computed(() => ({ ...basic.value, ...profile.value }))
const contactColumns = computed(() => snapshot.value.contact_columns || [])
const identificationColumns = computed(() => snapshot.value.identification_columns || [])
const dependentColumns = computed(() => snapshot.value.dependent_columns || [])
const contacts = computed(() => snapshot.value.contacts || [])
const dependents = computed(() => snapshot.value.dependents || [])
const identifications = computed(() => snapshot.value.identifications || [])
const catalogCodes = computed(
  () => new Set(catalogItems.value.map((item) => item.code))
)
const canRenewQualification = computed(() => catalogCodes.value.has('HR_QUALIFICATION_RENEWAL'))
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
    qualificationColumns.value = qualifyResult.success
      ? (qualifyResult.data?.list_columns || [])
      : (snapshot.value.qualification_columns || [])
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
.sub-title {
  margin: 4px 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-secondary);
}
</style>