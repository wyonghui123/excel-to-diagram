<template>
  <div class="exception-mask" @click.self="$emit('close')">
    <div class="exception-sheet">
      <header class="exception-sheet__head">
        <h3>上报异常</h3>
        <button type="button" class="exception-sheet__close" @click="$emit('close')">×</button>
      </header>

      <div class="exception-sheet__body">
        <label class="exception-sheet__label">异常类型</label>
        <div class="exception-sheet__types">
          <button
            v-for="opt in options"
            :key="opt.value"
            type="button"
            class="exception-sheet__type"
            :class="{ 'is-active': form.type === opt.value }"
            @click="form.type = opt.value"
          >{{ opt.label }}</button>
        </div>

        <label class="exception-sheet__label" for="exc-qty">实际数量（可选）</label>
        <input
          id="exc-qty"
          v-model="form.actual_qty"
          class="exception-sheet__input"
          inputmode="decimal"
          placeholder="仅数量相关异常填写"
        />

        <label class="exception-sheet__label" for="exc-note">原因说明（至少 5 个字）</label>
        <textarea
          id="exc-note"
          v-model="form.note"
          class="exception-sheet__textarea"
          rows="3"
          placeholder="例如：库位为空，未找到该批次物料"
        />

        <p v-if="error" class="exception-sheet__error">{{ error }}</p>
      </div>

      <footer class="exception-sheet__foot">
        <button type="button" class="exception-sheet__cancel" @click="$emit('close')">取消</button>
        <button
          type="button"
          class="exception-sheet__submit"
          :disabled="submitting || !form.type"
          @click="onSubmit"
        >{{ submitting ? '提交中…' : '提交异常' }}</button>
      </footer>
    </div>
  </div>
</template>

<script setup>
/**
 * ExceptionSheet - 异常上报底部弹层。
 * 提交后任务转 blocked（服务端裁决），页面回列表。
 */
import { computed, reactive, ref } from 'vue'

const props = defineProps({
  allowedTypes: { type: Array, default: () => [] },
  submitting: { type: Boolean, default: false }
})
const emit = defineEmits(['submit', 'close'])

// 仅 UI 文案；服务端仍以 task_exceptions.type 枚举为准
const LABELS = {
  short_pick: '短拣',
  damage: '损坏',
  wrong_item: '错料',
  empty_location: '空库位',
  qty_mismatch: '数量不符',
  hu_mismatch: '容器不符',
  other: '其他'
}

const options = computed(() => {
  const list = props.allowedTypes || []
  return list.map((item) => {
    if (typeof item === 'string') return { value: item, label: LABELS[item] || item }
    const value = item.value || item.type
    return { value, label: item.label || LABELS[value] || value }
  }).filter(o => !!o.value)
})

const form = reactive({ type: '', actual_qty: '', note: '' })
const error = ref('')

function onSubmit() {
  error.value = ''
  if (!form.type) {
    error.value = '请选择异常类型'
    return
  }
  if ((form.note || '').trim().length < 5) {
    error.value = '原因说明至少 5 个字'
    return
  }
  const payload = {
    type: form.type,
    reason_code: form.type,
    note: form.note.trim()
  }
  const qty = Number(form.actual_qty)
  if (form.actual_qty !== '' && Number.isFinite(qty)) payload.actual_qty = qty
  emit('submit', payload)
}

defineExpose({ setError: (msg) => { error.value = msg || '' } })
</script>

<style scoped>
.exception-mask {
  position: fixed;
  inset: 0;
  z-index: 100;
  background: rgba(0, 0, 0, 0.45);
  display: flex;
  align-items: flex-end;
}

.exception-sheet {
  width: 100%;
  max-height: 88vh;
  overflow-y: auto;
  background: #fff;
  border-radius: 16px 16px 0 0;
  padding: 16px 16px calc(16px + env(safe-area-inset-bottom));
}

.exception-sheet__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.exception-sheet__head h3 { margin: 0; font-size: 18px; }

.exception-sheet__close {
  width: 44px;
  height: 44px;
  border: none;
  background: transparent;
  font-size: 26px;
  color: #909399;
}

.exception-sheet__label {
  display: block;
  margin: 14px 0 8px;
  font-size: 14px;
  color: #606266;
}

.exception-sheet__types {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 8px;
}

.exception-sheet__type {
  min-height: 48px;
  border: 1px solid #dcdfe6;
  border-radius: 8px;
  background: #fff;
  font-size: 15px;
}

.exception-sheet__type.is-active {
  border-color: var(--el-color-primary, #409eff);
  background: #ecf5ff;
  color: #409eff;
}

.exception-sheet__input,
.exception-sheet__textarea {
  width: 100%;
  box-sizing: border-box;
  padding: 12px;
  font-size: 16px;
  border: 1px solid #dcdfe6;
  border-radius: 8px;
}

.exception-sheet__error {
  margin: 10px 0 0;
  color: #f56c6c;
  font-size: 14px;
}

.exception-sheet__foot {
  display: flex;
  gap: 12px;
  margin-top: 18px;
}

.exception-sheet__cancel,
.exception-sheet__submit {
  flex: 1;
  min-height: 56px;
  border-radius: 10px;
  font-size: 17px;
  border: 1px solid #dcdfe6;
  background: #fff;
}

.exception-sheet__submit {
  border: none;
  background: #f56c6c;
  color: #fff;
}

.exception-sheet__submit:disabled { opacity: 0.6; }
</style>
