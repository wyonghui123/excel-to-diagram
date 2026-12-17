<!--
  团队技能盘点（HCM 技能与能力域 · 主管视图，P1 T9）
  依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §8.3 / §13 T9
  · GET /api/v1/skills/team-overview?org_id=&as_of= → 组织成员技能覆盖与缺口（只读）
-->
<template>
  <PageShell title="团队技能盘点" subtitle="HCM · 团队技能覆盖与缺口（只读）">
    <template #title-bar-actions>
      <el-input-number v-model="filters.org_id" :min="1" :controls="false"
                       placeholder="组织 ID" style="width: 130px" />
      <el-date-picker v-model="filters.as_of" type="date" value-format="YYYY-MM-DD"
                      placeholder="盘点日期" style="width: 150px" />
      <el-button :loading="loading" @click="load">查询</el-button>
    </template>

    <AppCard title="技能覆盖">
      <el-skeleton v-if="loading" :rows="5" animated />
      <el-alert v-else-if="loadError" :title="loadError" type="error"
                :closable="false" show-icon />
      <el-empty v-else-if="!items.length" description="输入组织 ID 查询团队技能盘点"
                :image-size="60" />
      <el-table v-else :data="items" size="small" stripe>
        <el-table-column prop="skill_name" label="技能" min-width="180" />
        <el-table-column label="要求等级" width="100">
          <template #default="{ row }">
            {{ row.required_by_roles ? (row.required_level ?? '不限') : '-' }}
          </template>
        </el-table-column>
        <el-table-column prop="holders" label="持有人数" width="100" />
        <el-table-column label="平均等级" width="100">
          <template #default="{ row }">
            {{ row.avg_level ?? '-' }}
          </template>
        </el-table-column>
        <el-table-column label="缺口人数" width="110">
          <template #default="{ row }">
            <el-tag v-if="Number(row.gap_holders) > 0" size="small" type="warning">
              {{ row.gap_holders }}
            </el-tag>
            <span v-else>0</span>
          </template>
        </el-table-column>
      </el-table>
    </AppCard>
  </PageShell>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { PageShell } from '@/components/common'
import { AppCard } from '@/components/ui'
import { skillApi } from '@/utils/api'
import { errorCopy } from '@/utils/errorCopy'

defineOptions({ name: 'SkillTeamOverview' })

const loading = ref(false)
const loadError = ref('')
const items = ref([])
const filters = reactive({ org_id: null, as_of: '' })

async function load() {
  if (!filters.org_id) {
    items.value = []
    loadError.value = '请先填写组织 ID'
    return
  }
  loading.value = true
  loadError.value = ''
  try {
    const params = { org_id: filters.org_id }
    if (filters.as_of) params.as_of = filters.as_of
    const res = await skillApi.getTeamOverview(params)
    if (!res.success) {
      loadError.value = errorCopy(
        res?.businessCode || res?.code, res?.message || '团队技能盘点加载失败')
      items.value = []
      return
    }
    items.value = res.data?.items || []
  } catch (error) {
    loadError.value = errorCopy(
      error?.businessCode, error?.message || '团队技能盘点加载失败')
  } finally {
    loading.value = false
  }
}

defineExpose({ filters, load })
</script>

<style scoped>
:deep(.el-input-number) {
  margin-right: 6px;
}
</style>
