<template>
  <div class="scan-input">
    <div class="scan-input__field">
      <input
        ref="inputRef"
        class="scan-input__box"
        type="text"
        inputmode="none"
        autocomplete="off"
        autocorrect="off"
        autocapitalize="off"
        spellcheck="false"
        :placeholder="active ? '扫描枪扫码 / 点击后手动输入' : '当前步骤未激活'"
        :disabled="!active"
        :value="preview"
        @keydown="handleKey"
        @beforeinput.prevent
      />
      <button
        type="button"
        class="scan-input__manual"
        :disabled="!active"
        @click="openManual"
      >手动</button>
    </div>
    <p v-if="hint" class="scan-input__hint">{{ hint }}</p>
  </div>
</template>

<script setup>
/**
 * ScanInput - 键盘楔入扫码框（自动聚焦 + Enter 结束）。
 *
 * 缓冲全部交给 useScanGun（单一事实），input 自身不保留值：
 * 扫描枪字符逐个 keydown 进入装配器，Enter 时 emit('scan', value)。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useScanGun } from '@/composables/useScanGun'

const props = defineProps({
  active: { type: Boolean, default: true },
  minLength: { type: Number, default: 3 },
  hint: { type: String, default: '' }
})
const emit = defineEmits(['scan', 'manual-open'])

const inputRef = ref(null)

const gun = useScanGun({
  enabled: props.active,
  minLength: props.minLength,
  onScan: (value) => emit('scan', value)
})

const preview = computed(() => '•'.repeat(gun.bufferLength.value))

function handleKey(event) {
  if (!props.active) return
  if (event.ctrlKey || event.altKey || event.metaKey) return
  if (event.key === 'Tab') return
  event.preventDefault()
  gun.pushKey(event.key)
}

function focus() {
  inputRef.value?.focus?.()
}

function openManual() {
  focus()
  emit('manual-open')
}

watch(() => props.active, (val) => {
  if (val) {
    gun.resume()
    focus()
  } else {
    gun.pause()
  }
})

onMounted(() => {
  if (props.active) focus()
})

defineExpose({ focus })
</script>

<style scoped>
.scan-input__field {
  display: flex;
  gap: 8px;
}

.scan-input__box {
  flex: 1;
  min-height: 56px;
  padding: 0 14px;
  font-size: 18px;
  letter-spacing: 2px;
  border: 2px solid var(--el-border-color, #dcdfe6);
  border-radius: 8px;
  background: #fff;
  color: #303133;
}

.scan-input__box:focus {
  outline: none;
  border-color: var(--el-color-primary, #409eff);
}

.scan-input__manual {
  min-width: 64px;
  min-height: 56px;
  border: 1px solid var(--el-border-color, #dcdfe6);
  border-radius: 8px;
  background: #f5f7fa;
  font-size: 15px;
}

.scan-input__hint {
  margin: 6px 0 0;
  font-size: 13px;
  color: #909399;
}
</style>
