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
        v-if="cameraAvailable"
        type="button"
        class="scan-input__camera"
        :disabled="!active"
        @click="openCamera"
      >相机</button>
      <button
        type="button"
        class="scan-input__manual"
        :disabled="!active"
        @click="openManual"
      >手动</button>
    </div>
    <p v-if="hint" class="scan-input__hint">{{ hint }}</p>

    <div v-if="cameraOpen" class="scan-input__mask" @click.self="closeCamera">
      <video ref="videoRef" class="scan-input__video" playsinline muted />
      <button type="button" class="scan-input__close" @click="closeCamera">关闭</button>
    </div>
  </div>
</template>

<script setup>
/**
 * ScanInput - 键盘楔入扫码框（自动聚焦 + Enter 结束）。
 *
 * 缓冲全部交给 useScanGun（单一事实），input 自身不保留值：
 * 扫描枪字符逐个 keydown 进入装配器，Enter 时 emit('scan', value)。
 * 相机入口仅在开关打开且平板/桌面 Profile + 安全上下文 + BarcodeDetector 可用时显示；
 * 相机只作为扫码值来源，失败静默关闭并回落到键盘/手动输入。
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useScanGun } from '@/composables/useScanGun'
import { isCameraScanAvailable } from '@/config/rfFlags'

const props = defineProps({
  active: { type: Boolean, default: true },
  minLength: { type: Number, default: 3 },
  hint: { type: String, default: '' },
  profile: { type: String, default: 'pda' }
})
const emit = defineEmits(['scan', 'manual-open'])

const inputRef = ref(null)
const videoRef = ref(null)
const cameraOpen = ref(false)
let stream = null
let detector = null
let frameId = 0

const gun = useScanGun({
  enabled: props.active,
  minLength: props.minLength,
  onScan: (value) => emit('scan', value)
})

const preview = computed(() => '•'.repeat(gun.bufferLength.value))
// PDA（4" 键盘机）默认不给相机入口；平板/桌面且能力齐备才显示。
const cameraAvailable = computed(() => props.profile !== 'pda' && isCameraScanAvailable())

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

async function scanFrame() {
  if (!cameraOpen.value || !videoRef.value || !detector) return
  try {
    const codes = await detector.detect(videoRef.value)
    const raw = (codes || []).find(code => code.rawValue)?.rawValue
    if (raw) {
      closeCamera()
      emit('scan', raw)
      return
    }
  } catch {
    // 单帧解码失败继续下一帧，不打断作业
  }
  frameId = window.requestAnimationFrame(scanFrame)
}

async function openCamera() {
  if (!cameraAvailable.value || cameraOpen.value) return
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: 'environment' },
      audio: false
    })
    cameraOpen.value = true
    await nextTick()
    const video = videoRef.value
    if (!video) {
      closeCamera()
      return
    }
    video.srcObject = stream
    await video.play()
    detector = new window.BarcodeDetector()
    frameId = window.requestAnimationFrame(scanFrame)
  } catch {
    closeCamera()
  }
}

function closeCamera() {
  if (frameId) {
    window.cancelAnimationFrame(frameId)
    frameId = 0
  }
  if (stream) {
    stream.getTracks().forEach(track => track.stop())
    stream = null
  }
  detector = null
  cameraOpen.value = false
  focus()
}

watch(() => props.active, (val) => {
  if (!val) closeCamera()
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

onBeforeUnmount(closeCamera)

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

.scan-input__camera {
  min-width: 64px;
  min-height: 56px;
  border: 1px solid var(--el-color-primary, #409eff);
  border-radius: 8px;
  background: #ecf5ff;
  color: #2b6cb0;
  font-size: 15px;
}

.scan-input__mask {
  position: fixed;
  inset: 0;
  z-index: 300;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 14px;
  background: rgba(10, 16, 24, 0.92);
}

.scan-input__video {
  width: min(88vw, 560px);
  aspect-ratio: 3 / 4;
  object-fit: cover;
  border-radius: 12px;
  background: #000;
}

.scan-input__close {
  min-height: 48px;
  padding: 0 24px;
  border: 1px solid rgba(255, 255, 255, 0.6);
  border-radius: 8px;
  background: transparent;
  color: #fff;
  font-size: 16px;
}

.scan-input__hint {
  margin: 6px 0 0;
  font-size: 13px;
  color: #909399;
}
</style>
