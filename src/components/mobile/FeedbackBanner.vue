<template>
  <div v-if="visible" class="feedback-banner" :class="`feedback-banner--${tone}`">
    {{ text }}
  </div>
</template>

<script setup>
/**
 * FeedbackBanner - 成功/失败/网络反馈（视觉 + 声音 + 震动）。
 *
 * 音频与震动失败一律静默（设备不支持 / 未授权 / 音量 0），不影响流程。
 */
import { computed, ref, watch } from 'vue'
import { useRfPreferences } from '@/composables/useRfPreferences'

const props = defineProps({
  tone: { type: String, default: 'success' }, // success | error | warn
  text: { type: String, default: '' }
})

const prefs = useRfPreferences()
const visible = ref(false)
let hideTimer = null
let audioCtx = null

const TONES = {
  success: { vibrate: 50, freq: 880, beeps: 1, ms: 1000 },
  error: { vibrate: 200, freq: 220, beeps: 1, ms: 1600 },
  warn: { vibrate: 100, freq: 440, beeps: 2, ms: 1600 }
}

const pattern = computed(() => TONES[props.tone] || TONES.success)

function beep() {
  if (!prefs.sound.value) return
  const cfg = pattern.value
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext
    if (!Ctx) return
    audioCtx = audioCtx || new Ctx()
    if (audioCtx.state === 'suspended') audioCtx.resume()
    for (let i = 0; i < cfg.beeps; i += 1) {
      const osc = audioCtx.createOscillator()
      const gain = audioCtx.createGain()
      osc.frequency.value = cfg.freq
      osc.connect(gain)
      gain.connect(audioCtx.destination)
      const start = audioCtx.currentTime + i * 0.18
      gain.gain.setValueAtTime(0.12, start)
      gain.gain.exponentialRampToValueAtTime(0.001, start + 0.12)
      osc.start(start)
      osc.stop(start + 0.13)
    }
  } catch { /* 设备不支持：静默 */ }
}

function vibrate() {
  if (!prefs.vibrate.value) return
  try {
    navigator.vibrate?.(pattern.value.vibrate)
  } catch { /* 静默 */ }
}

function flash() {
  if (!props.text) return
  visible.value = true
  if (hideTimer) clearTimeout(hideTimer)
  hideTimer = setTimeout(() => { visible.value = false }, pattern.value.ms)
}

watch(() => [props.tone, props.text], () => {
  vibrate()
  beep()
  flash()
}, { immediate: false })

defineExpose({ flash })
</script>

<style scoped>
.feedback-banner {
  position: sticky;
  top: 0;
  z-index: 20;
  padding: 14px 16px;
  border-radius: 8px;
  font-size: 16px;
  font-weight: 600;
  text-align: center;
  animation: fb-in 0.12s ease-out;
}

.feedback-banner--success { background: #f0f9eb; color: #3f8f1f; border: 1px solid #67c23a; }
.feedback-banner--error { background: #fef0f0; color: #b93a3a; border: 1px solid #f56c6c; }
.feedback-banner--warn { background: #fdf6ec; color: #a86b12; border: 1px solid #e6a23c; }

@keyframes fb-in {
  from { transform: translateY(-6px); opacity: 0; }
  to { transform: translateY(0); opacity: 1; }
}
</style>
