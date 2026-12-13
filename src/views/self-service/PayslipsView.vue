<!--
  我的工资条列表（B6 P1 · T5）
  依据: docs/specs/spec-hcm-payroll-result-payslip-2026-12-13.md §4.4 / §7
  · 只展示本人已发布（status=PUBLISHED）的工资条，列描述来自 payslip YAML
  · 未发布 / 已撤销 / 他人 id 由服务端统一 404，页面不区分原因
-->
<template>
  <PageShell title="我的工资条" subtitle="员工自助 · 已发布的薪资结果">
    <template #title-bar-actions>
      <el-button @click="router.push('/self-service/profile')">我的信息</el-button>
    </template>

    <el-skeleton v-if="loading" :rows="6" animated />
    <el-alert
      v-else-if="loadError"
      :title="loadError"
      type="error"
      :closable="false"
      show-icon
    />
    <AppCard v-else title="工资条">
      <DescriptorTable
        :columns="columns"
        :data="items"
        empty-text="暂无已发布的工资条"
        :actions-width="160"
      >
        <template #actions="{ row }">
          <el-button link type="primary" @click="openDetail(row)">查看</el-button>
          <el-button link type="primary" @click="downloadPdf(row)">
            下载 PDF
          </el-button>
        </template>
      </DescriptorTable>
    </AppCard>
  </PageShell>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import DescriptorTable from '@/components/self-service/DescriptorTable.vue'
import { selfServiceApi } from '@/utils/api'
import { downloadBlob } from '@/utils/httpClient'
import { useMessage } from '@/composables/useMessage'
import { errorCopy } from '@/utils/errorCopy'

defineOptions({ name: 'MyPayslips' })

const router = useRouter()
const message = useMessage()

const loading = ref(true)
const loadError = ref('')
const items = ref([])
const columns = ref([])

function openDetail(row) {
  router.push(`/self-service/payslips/${row.id}`)
}

async function downloadPdf(row) {
  try {
    const result = await selfServiceApi.downloadPayslipPdf(row.id)
    if (!result.success || !result.data) {
      message.error?.(errorCopy(result.businessCode || result.code, result.message))
      return
    }
    downloadBlob(result.data, `payslip-${row.period_code || row.id}.pdf`)
  } catch (error) {
    message.error?.(errorCopy(error?.businessCode, error?.message))
  }
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const result = await selfServiceApi.listPayslips()
    if (!result.success) {
      loadError.value = errorCopy(result.businessCode || result.code, result.message)
      return
    }
    items.value = result.data?.items || []
    columns.value = result.data?.list_columns || []
  } catch (error) {
    loadError.value = error?.message || '工资条加载失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>