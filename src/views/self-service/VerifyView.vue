<template>
  <div class="verify-page">
    <div class="verify-card">
      <header class="verify-header">
        <h1 class="verify-title">证明文书核验</h1>
        <p class="verify-sub">输入或扫描证明文书上的核验码，查询真伪与有效期。</p>
      </header>

      <div class="verify-search">
        <el-input
          v-model="code"
          class="verify-input"
          placeholder="请输入核验码"
          clearable
          maxlength="32"
          @keyup.enter="verify"
        />
        <el-button type="primary" :loading="loading" @click="verify">核验</el-button>
      </div>

      <el-alert
        v-if="errorMessage"
        :title="errorMessage"
        type="warning"
        :closable="false"
        show-icon
      />

      <div v-else-if="result" class="verify-result">
        <el-tag :type="statusTag.type" effect="light" size="large">
          {{ statusTag.label }}
        </el-tag>
        <p v-if="statusTag.hint" class="verify-hint">{{ statusTag.hint }}</p>

        <el-descriptions
          v-if="hasFields"
          :column="1"
          border
          size="small"
          class="verify-fields"
        >
          <el-descriptions-item label="文书类型">
            {{ result.document_type || '-' }}
          </el-descriptions-item>
          <el-descriptions-item label="签发日期">
            {{ result.issue_date || '-' }}
          </el-descriptions-item>
          <el-descriptions-item label="签发单位">
            {{ result.issuer || '-' }}
          </el-descriptions-item>
        </el-descriptions>
      </div>

      <footer class="verify-footer">
        本页面仅展示文书最小必要信息，不含个人敏感数据。
      </footer>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { publicVerifyApi } from '@/utils/api'

const route = useRoute()

const code = ref('')
const loading = ref(false)
const result = ref(null)
const errorMessage = ref('')

const STATUS_MAP = {
  valid: { label: '有效', type: 'success', hint: '' },
  expired: { label: '已过期', type: 'warning', hint: '该文书已超出有效期。' },
  invalid: { label: '无效', type: 'danger', hint: '核验码无效或对应文书已作废。' },
  not_found: { label: '未找到', type: 'info', hint: '未查询到对应文书，请核对核验码。' }
}

const statusTag = computed(
  () => STATUS_MAP[result.value?.result] || STATUS_MAP.not_found
)

const hasFields = computed(
  () => result.value && result.value.result !== 'not_found' &&
    result.value.result !== 'invalid'
)

async function verify() {
  const value = String(code.value || '').trim()
  if (!value) {
    errorMessage.value = '请输入核验码'
    return
  }
  loading.value = true
  errorMessage.value = ''
  result.value = null
  try {
    const response = await publicVerifyApi.verifyDocument(value)
    if (response.httpStatus === 404) {
      result.value = { result: 'not_found' }
      return
    }
    if (response.httpStatus === 429) {
      errorMessage.value = response.message || '尝试过于频繁，请稍后再试'
      return
    }
    if (!response.success) {
      errorMessage.value = response.message || '核验服务暂不可用，请稍后再试'
      return
    }
    result.value = response.data || null
    if (!result.value) errorMessage.value = '核验服务暂不可用，请稍后再试'
  } catch (error) {
    errorMessage.value = error?.message || '核验服务暂不可用，请稍后再试'
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  const preset = route.params.code
  if (preset) {
    code.value = String(preset)
    verify()
  }
})
</script>

<style scoped>
.verify-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: #f5f7fa;
}
.verify-card {
  width: 100%;
  max-width: 560px;
  padding: 32px;
  background: #fff;
  border-radius: 12px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.08);
}
.verify-header {
  margin-bottom: 20px;
}
.verify-title {
  margin: 0 0 8px;
  font-size: 22px;
  color: #303133;
}
.verify-sub {
  margin: 0;
  font-size: 13px;
  color: #909399;
}
.verify-search {
  display: flex;
  gap: 10px;
  margin-bottom: 18px;
}
.verify-input {
  flex: 1;
}
.verify-result {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.verify-hint {
  margin: 0;
  font-size: 13px;
  color: #909399;
}
.verify-fields {
  margin-top: 4px;
}
.verify-footer {
  margin-top: 24px;
  font-size: 12px;
  color: #c0c4cc;
  text-align: center;
}
</style>