<!--
  工资条详情（B6 P1 · T5）
  依据: docs/specs/spec-hcm-payroll-result-payslip-2026-12-13.md §4.4
  · 头字段（应发/扣除/实发/币种/发布）走 detail_facets；明细按三类分组展示
  · 明细行字段 item_name / quantity / unit / amount 来自 groups，列描述沿用
    payroll_result_line YAML（line_columns），页面不写死列
-->
<template>
  <PageShell title="工资条详情" subtitle="员工自助 · 本期薪资明细">
    <template #title-bar-actions>
      <el-button @click="router.push('/self-service/payslips')">返回列表</el-button>
      <el-button type="primary" :loading="downloading" @click="downloadPdf">
        下载 PDF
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
    <div v-else class="payslip-detail">
      <AppCard title="工资条信息">
        <DescriptorFacets :facets="detailFacets" :data="payslip" />
      </AppCard>

      <AppCard
        v-for="group in visibleGroups"
        :key="group.key"
        :title="group.label"
      >
        <DescriptorTable
          :columns="lineColumns"
          :data="group.lines"
          empty-text="无明细"
          :actions-visible="false"
        />
      </AppCard>
    </div>
  </PageShell>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import DescriptorFacets from '@/components/self-service/DescriptorFacets.vue'
import DescriptorTable from '@/components/self-service/DescriptorTable.vue'
import { selfServiceApi } from '@/utils/api'
import { downloadBlob } from '@/utils/httpClient'
import { useMessage } from '@/composables/useMessage'
import { errorCopy } from '@/utils/errorCopy'

defineOptions({ name: 'MyPayslipDetail' })

const GROUP_LABELS = {
  earnings: '应发项目',
  deductions: '扣除项目',
  employer_costs: '单位成本'
}

const route = useRoute()
const router = useRouter()
const message = useMessage()

const loading = ref(true)
const downloading = ref(false)
const loadError = ref('')
const payslip = ref({})
const groups = ref({})
const detailFacets = ref([])
const lineColumns = ref([])

const payslipId = computed(() => route.params.id)

const visibleGroups = computed(() => Object.entries(groups.value)
  .filter(([, lines]) => (lines || []).length > 0)
  .map(([key, lines]) => ({
    key,
    label: GROUP_LABELS[key] || key,
    lines
  })))

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const result = await selfServiceApi.getPayslip(payslipId.value)
    if (!result.success) {
      loadError.value = errorCopy(result.businessCode || result.code, result.message)
      return
    }
    const data = result.data || {}
    payslip.value = data.payslip || {}
    groups.value = data.groups || {}
    detailFacets.value = data.detail_facets || []
    lineColumns.value = data.line_columns || []
  } catch (error) {
    loadError.value = error?.message || '工资条加载失败'
  } finally {
    loading.value = false
  }
}

async function downloadPdf() {
  downloading.value = true
  try {
    const result = await selfServiceApi.downloadPayslipPdf(payslipId.value)
    if (!result.success || !result.data) {
      message.error?.(errorCopy(result.businessCode || result.code, result.message))
      return
    }
    downloadBlob(result.data, `payslip-${payslip.value.period_code || payslipId.value}.pdf`)
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message))
  } finally {
    downloading.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.payslip-detail {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
</style>