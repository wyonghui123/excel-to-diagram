<template>
  <div class="rule-ops-panel">
    <el-collapse>
      <el-collapse-item name="ops" title="规则运营">
        <div v-if="errorText" class="ops-error">{{ errorText }}</div>

        <section class="ops-block">
          <h5>测试场景</h5>
          <el-input
            v-model="scenarioName"
            size="small"
            clearable
            placeholder="场景名称"
          />
          <el-input
            v-model="recordText"
            type="textarea"
            :rows="3"
            placeholder="record JSON，例如 {&quot;amount&quot;: 1200}"
          />
          <div class="ops-actions">
            <el-button size="small" type="primary" :loading="loading" @click="runScenario">
              试算
            </el-button>
            <el-button size="small" :loading="loading" @click="saveScenario">
              保存场景
            </el-button>
          </div>
        </section>

        <section class="ops-block">
          <h5>CSV 导入导出</h5>
          <div class="ops-actions">
            <el-button size="small" :loading="loading" @click="exportCsv">导出 CSV</el-button>
            <el-button size="small" :loading="loading" @click="importCsv(true)">
              预览导入
            </el-button>
            <el-button
              size="small"
              type="primary"
              :loading="loading"
              @click="importCsv(false)"
            >
              导入草稿
            </el-button>
          </div>
          <el-input v-model="csvText" type="textarea" :rows="5" />
        </section>

        <section class="ops-block">
          <h5>差异与影响分析</h5>
          <div class="ops-actions">
            <el-button size="small" :loading="loading" @click="loadDiff">
              查看差异
            </el-button>
            <el-button size="small" :loading="loading" @click="loadImpact">
              影响分析
            </el-button>
          </div>
        </section>

        <pre v-if="resultText" class="ops-result">{{ resultText }}</pre>
      </el-collapse-item>
    </el-collapse>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import {
  diffRuleOpsDecisionTable,
  exportRuleOpsCsv,
  getRuleOpsWhereUsed,
  importRuleOpsCsv,
  runRuleOpsScenario,
  saveRuleOpsScenario,
} from '@/services/domain/X1/ruleCenterService'
import {
  formatOpsResult,
  parseOpsJson,
  summarizeOpsError,
} from '@/views/RuleCenter/ruleOps'

const props = defineProps({
  code: { type: String, required: true },
})

const loading = ref(false)
const errorText = ref('')
const resultText = ref('')
const scenarioName = ref('')
const recordText = ref('{}')
const csvText = ref('')

function showResponse(response, fallback) {
  if (response && response.success === false) {
    errorText.value = response.message || fallback
    resultText.value = formatOpsResult(response.details || response)
    return false
  }
  errorText.value = ''
  resultText.value = formatOpsResult(response?.data ?? response)
  return true
}

async function runAction(action, fallback) {
  loading.value = true
  try {
    await action()
  } catch (err) {
    errorText.value = summarizeOpsError(err, fallback)
    const body = err?.response?.data || err?.data || null
    resultText.value = body?.details ? formatOpsResult(body.details) : ''
  } finally {
    loading.value = false
  }
}

async function runScenario() {
  await runAction(async () => {
    let record
    try {
      record = parseOpsJson(recordText.value, 'record')
    } catch (err) {
      errorText.value = err.message
      resultText.value = ''
      return
    }
    const response = await runRuleOpsScenario(props.code, {
      record,
      config_mode: 'both',
    })
    showResponse(response, '测试场景试算失败')
  }, '测试场景试算失败')
}

async function saveScenario() {
  await runAction(async () => {
    let record
    try {
      record = parseOpsJson(recordText.value, 'record')
    } catch (err) {
      errorText.value = err.message
      resultText.value = ''
      return
    }
    const response = await saveRuleOpsScenario(props.code, {
      name: scenarioName.value || '未命名场景',
      record,
    })
    showResponse(response, '保存测试场景失败')
  }, '保存测试场景失败')
}

async function exportCsv() {
  await runAction(async () => {
    const response = await exportRuleOpsCsv(props.code)
    if (showResponse(response, '导出 CSV 失败')) {
      csvText.value = response?.data?.csv || ''
    }
  }, '导出 CSV 失败')
}

async function importCsv(dryRun) {
  await runAction(async () => {
    const response = await importRuleOpsCsv(props.code, {
      csv: csvText.value,
      dry_run: dryRun,
    })
    showResponse(response, dryRun ? 'CSV 预览失败' : 'CSV 导入失败')
  }, dryRun ? 'CSV 预览失败' : 'CSV 导入失败')
}

async function loadDiff() {
  await runAction(async () => {
    const response = await diffRuleOpsDecisionTable(props.code)
    showResponse(response, '差异计算失败')
  }, '差异计算失败')
}

async function loadImpact() {
  await runAction(async () => {
    const response = await getRuleOpsWhereUsed({
      target_type: 'decision_table',
      target_key: props.code,
    })
    showResponse(response, '影响分析失败')
  }, '影响分析失败')
}
</script>

<style scoped>
.rule-ops-panel {
  margin-top: 12px;
}
.ops-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 12px;
}
.ops-block h5 {
  margin: 0;
  font-size: 13px;
}
.ops-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.ops-error {
  margin-bottom: 8px;
  color: #f56c6c;
  font-size: 12px;
}
.ops-result {
  max-height: 240px;
  overflow: auto;
  padding: 8px;
  border-radius: 4px;
  background: #f5f7fa;
  font-size: 12px;
}
</style>
