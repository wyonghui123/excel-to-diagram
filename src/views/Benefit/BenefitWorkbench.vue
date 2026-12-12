<!--
  福利工作台（B5 P0 · T10）
  依据: docs/specs/tasks-hcm-benefits-b5-2026-12-12.md T10.1
  5 个页签：计划（含选项绑定）/ 资格 / 费率与保额 / 参保窗口 / 参保查询。
  全部列表复用 GenericObjectList（读 ui_view_config + 通用 CRUD 与动作），
  不在本页写死字段与列，保证配置随 YAML 演进。
-->
<template>
  <PageShell
    title="福利工作台"
    subtitle="福利计划 / 资格 / 费率保额 / 参保窗口 / 参保记录"
    :show-back-button="false"
  >
    <div class="benefit-workbench">
      <el-tabs v-model="activeTab" class="benefit-workbench__tabs">
        <el-tab-pane label="计划" name="plan" lazy>
          <el-tabs v-model="planTab" type="card" class="benefit-workbench__sub">
            <el-tab-pane label="福利组" name="group" lazy>
              <div class="benefit-pane">
                <GenericObjectList object-type="benefit_group" />
              </div>
            </el-tab-pane>
            <el-tab-pane label="福利项目" name="program" lazy>
              <div class="benefit-pane">
                <GenericObjectList object-type="benefit_program" />
              </div>
            </el-tab-pane>
            <el-tab-pane label="福利计划" name="plan-list" lazy>
              <div class="benefit-pane">
                <GenericObjectList object-type="benefit_plan" />
              </div>
            </el-tab-pane>
            <el-tab-pane label="计划选项绑定" name="option" lazy>
              <div class="benefit-pane">
                <GenericObjectList object-type="benefit_plan_option" />
              </div>
            </el-tab-pane>
          </el-tabs>
        </el-tab-pane>

        <el-tab-pane label="资格" name="eligibility" lazy>
          <el-tabs v-model="eligibilityTab" type="card" class="benefit-workbench__sub">
            <el-tab-pane label="资格档案" name="profile" lazy>
              <div class="benefit-pane">
                <GenericObjectList object-type="benefit_eligibility_profile" />
              </div>
            </el-tab-pane>
            <el-tab-pane label="资格条件" name="criterion" lazy>
              <div class="benefit-pane">
                <GenericObjectList object-type="benefit_eligibility_criterion" />
              </div>
            </el-tab-pane>
          </el-tabs>
        </el-tab-pane>

        <el-tab-pane label="费率与保额" name="rate" lazy>
          <el-tabs v-model="rateTab" type="card" class="benefit-workbench__sub">
            <el-tab-pane label="费率" name="rate-list" lazy>
              <div class="benefit-pane">
                <GenericObjectList object-type="benefit_rate" />
              </div>
            </el-tab-pane>
            <el-tab-pane label="保额规则" name="coverage" lazy>
              <div class="benefit-pane">
                <GenericObjectList object-type="benefit_coverage_rule" />
              </div>
            </el-tab-pane>
          </el-tabs>
        </el-tab-pane>

        <el-tab-pane label="参保窗口" name="window" lazy>
          <div class="benefit-pane">
            <GenericObjectList object-type="benefit_enrollment_window" />
          </div>
        </el-tab-pane>

        <el-tab-pane label="参保查询" name="enrollment" lazy>
          <el-tabs v-model="enrollmentTab" type="card" class="benefit-workbench__sub">
            <el-tab-pane label="参保记录" name="enrollment-list" lazy>
              <div class="benefit-pane">
                <GenericObjectList object-type="benefit_enrollment" />
              </div>
            </el-tab-pane>
            <el-tab-pane label="缴费记录" name="contribution" lazy>
              <div class="benefit-pane">
                <GenericObjectList object-type="benefit_contribution" />
              </div>
            </el-tab-pane>
          </el-tabs>
        </el-tab-pane>
      </el-tabs>
    </div>
  </PageShell>
</template>

<script setup>
import { ref } from 'vue'
import { PageShell } from '@/components/business/PageShell'
import GenericObjectList from '@/components/business/object/GenericObjectList.vue'

defineOptions({ name: 'BenefitWorkbench' })

const activeTab = ref('plan')
const planTab = ref('plan-list')
const eligibilityTab = ref('profile')
const rateTab = ref('rate-list')
const enrollmentTab = ref('enrollment-list')
</script>

<style scoped>
/* 列表组件（MetaListPage 根 flex:1）需要父级 flex 链路 + 确定高度才能填满页签 */
.benefit-workbench {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}
.benefit-workbench__tabs,
.benefit-workbench__sub {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}
:deep(.el-tabs__content) {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}
:deep(.el-tab-pane) {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.benefit-pane {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
:deep(.generic-object-list) {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
</style>