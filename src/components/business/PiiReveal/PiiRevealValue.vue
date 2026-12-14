<!--
  PiiRevealValue - 敏感字段展示（默认掩码 + 按权限单次揭示）

  依据：B2 招聘规格 §5.3 / PII 子规格 D-PII-05
  - 掩码值由后端读面写入（`semantics.pii.mask`），组件只负责展示；
  - 无 `pii.mask` 声明、无权限码、或记录未保存时，只渲染纯文本（与旧渲染一致）；
  - 明文只保留在本组件（`usePiiReveal` 的组件级状态），60 秒后自动复原，不落 store。
-->
<template>
  <span class="pii-value">
    <span
      class="pii-value__text"
      :class="{ 'pii-value__text--plain': isRevealed }"
      :title="isRevealed ? '该明文将于 60 秒后自动隐藏' : (showToggle ? '敏感字段，默认掩码显示' : '')"
    >{{ displayValue }}</span>
    <el-button
      v-if="showToggle"
      class="pii-value__toggle"
      type="primary"
      link
      size="small"
      :loading="isPending(objectType, recordId, fieldKey)"
      :title="isRevealed ? '隐藏明文' : '揭示明文（写入访问审计）'"
      @click.stop="onToggle"
    >
      <el-icon :size="14">
        <Hide v-if="isRevealed" />
        <View v-else />
      </el-icon>
    </el-button>

    <el-dialog
      v-model="dialogVisible"
      title="揭示敏感字段"
      width="420px"
      append-to-body
      @closed="onDialogClosed"
    >
      <el-form label-width="64px">
        <el-form-item label="字段">
          <span>{{ label || fieldKey }}</span>
        </el-form-item>
        <el-form-item label="用途" required>
          <el-select v-model="purposeCode" style="width: 100%">
            <el-option
              v-for="opt in PII_PURPOSE_OPTIONS"
              :key="opt.value"
              :label="opt.label"
              :value="opt.value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="原因" required>
          <el-input
            v-model="reason"
            type="textarea"
            :rows="3"
            maxlength="200"
            show-word-limit
            placeholder="请简要说明揭示原因"
          />
        </el-form-item>
      </el-form>
      <p class="pii-value__notice">本次揭示会记录用途、原因与操作人，并写入访问审计日志。</p>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button
          type="primary"
          :loading="isPending(objectType, recordId, fieldKey)"
          :disabled="!reason.trim()"
          @click="onConfirm"
        >确认揭示</el-button>
      </template>
    </el-dialog>
  </span>
</template>

<script setup>
import { computed, ref } from 'vue'
import { Hide, View } from '@element-plus/icons-vue'
import { useCrudMessage } from '@/composables/useCrudMessage'
import { usePiiReveal, PII_PURPOSE_OPTIONS } from '@/composables/usePiiReveal'
import { isMaskedPiiField, resolveRevealPermission } from '@/utils/piiField'

const props = defineProps({
  objectType: { type: String, default: '' },
  recordId: { type: [String, Number], default: null },
  fieldKey: { type: String, required: true },
  /** 字段定义（view-config fields[i]）或列表列（columns[i]） */
  field: { type: Object, default: null },
  /** 对象级元数据，用于对象级 reveal_permission 回落 */
  objectMeta: { type: Object, default: null },
  label: { type: String, default: '' },
  /** 后端已掩码的展示值 */
  value: { type: [String, Number], default: '' },
})

const { canReveal, getRevealed, isPending, reveal, hide } = usePiiReveal()
const message = useCrudMessage()

const dialogVisible = ref(false)
const purposeCode = ref(PII_PURPOSE_OPTIONS[0].value)
const reason = ref('')

const revealedValue = computed(() =>
  getRevealed(props.objectType, props.recordId, props.fieldKey)
)
const isRevealed = computed(() => revealedValue.value !== null)
const displayValue = computed(() => {
  if (isRevealed.value) return revealedValue.value
  const raw = props.value
  return raw === null || raw === undefined || raw === '' ? '-' : raw
})

/** 揭示入口只在「后端确实掩码 + 有权限 + 记录已保存」时出现 */
const showToggle = computed(() => {
  if (!isMaskedPiiField(props.field)) return false
  const id = Number(props.recordId)
  if (!Number.isInteger(id) || id <= 0) return false
  return canReveal(resolveRevealPermission(props.field, props.objectMeta))
})

function onToggle() {
  if (isRevealed.value) {
    hide(props.objectType, props.recordId, props.fieldKey)
    return
  }
  reason.value = ''
  dialogVisible.value = true
}

function onDialogClosed() {
  reason.value = ''
}

async function onConfirm() {
  const res = await reveal({
    objectType: props.objectType,
    recordId: props.recordId,
    fieldKey: props.fieldKey,
    purposeCode: purposeCode.value,
    reason: reason.value,
  })
  if (res.success) {
    dialogVisible.value = false
    return
  }
  message.error(res.message || '揭示失败', res)
}
</script>

<style scoped>
.pii-value {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  max-width: 100%;
}

.pii-value__text {
  color: var(--color-text-secondary, #909399);
  letter-spacing: 0.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 揭示后的明文：与普通取值同色，便于识别 */
.pii-value__text--plain {
  color: var(--color-text-primary);
  letter-spacing: normal;
}

.pii-value__toggle {
  padding: 0 2px;
  min-width: auto;
  height: auto;
}

.pii-value__notice {
  margin: 0;
  font-size: 12px;
  color: var(--color-text-tertiary, #a8abb2);
}
</style>
