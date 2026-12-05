<template>
  <section class="evidence-capture">
    <header class="evidence-capture__head">
      <span class="evidence-capture__title">
        {{ title }}<em v-if="min > 0" class="evidence-capture__required">*</em>
      </span>
      <span class="evidence-capture__count">{{ items.length }}/{{ max }}</span>
    </header>

    <template v-if="kind === 'photo'">
      <div class="evidence-capture__grid">
        <figure v-for="(item, index) in items" :key="index" class="evidence-capture__thumb">
          <img v-if="previewOf(item)" :src="previewOf(item)" alt="证据照片" />
          <figcaption class="evidence-capture__thumb-name">{{ item.file?.name || '照片' }}</figcaption>
          <button
            type="button"
            class="evidence-capture__thumb-del"
            data-test="evidence-remove"
            :disabled="disabled"
            @click="removeAt(index)"
          >×</button>
        </figure>
        <button
          v-if="items.length < max"
          type="button"
          class="evidence-capture__add"
          data-test="evidence-add"
          :disabled="disabled"
          @click="pickFiles"
        >+ 拍照</button>
      </div>
      <input
        ref="fileInput"
        class="evidence-capture__file"
        type="file"
        accept="image/*"
        capture="environment"
        multiple
        :disabled="disabled"
        @change="onFiles"
      />
    </template>

    <template v-else>
      <div v-if="items.length" class="evidence-capture__signed">
        <img v-if="previewOf(items[0])" :src="previewOf(items[0])" alt="签名" />
        <div class="evidence-capture__signed-actions">
          <button type="button" class="evidence-capture__ghost" :disabled="disabled" @click="removeAt(0)">删除</button>
          <button type="button" class="evidence-capture__ghost" :disabled="disabled" @click="resign">重签</button>
        </div>
      </div>
      <template v-else>
        <canvas
          ref="canvasRef"
          class="evidence-capture__canvas"
          width="600"
          height="240"
          @pointerdown="startDraw"
          @pointermove="moveDraw"
          @pointerup="endDraw"
          @pointerleave="endDraw"
          @pointercancel="endDraw"
        ></canvas>
        <div class="evidence-capture__canvas-actions">
          <button type="button" class="evidence-capture__ghost" :disabled="disabled" @click="clearCanvas">清除</button>
          <button
            type="button"
            class="evidence-capture__confirm"
            data-test="signature-confirm"
            :disabled="disabled"
            @click="confirmSignature"
          >确认签名</button>
        </div>
      </template>
    </template>

    <p v-if="error" class="evidence-capture__error">{{ error }}</p>
  </section>
</template>

<script setup>
/**
 * EvidenceCapture - 结果证据采集（照片 / 手写签名）。
 *
 * v-model 为整个证据数组（页面可能同时挂照片与签名两个实例），本组件只增删
 * 自己 kind 的条目，其余原样保留。条目形状 `{kind, file, captured_at}`，
 * File 的内存引用只在页面存活期有效；离线持久化由 store 落到 evidence store。
 */
import { computed, onBeforeUnmount, ref } from 'vue'

const props = defineProps({
  modelValue: { type: Array, default: () => [] },
  kind: { type: String, default: 'photo' },
  title: { type: String, default: '照片' },
  max: { type: Number, default: 6 },
  min: { type: Number, default: 0 },
  maxBytes: { type: Number, default: 20 * 1024 * 1024 },
  disabled: { type: Boolean, default: false }
})
const emit = defineEmits(['update:modelValue'])

const fileInput = ref(null)
const canvasRef = ref(null)
const error = ref('')
const drawing = ref(false)
let lastPoint = null
const previewUrls = new Map()

const items = computed(() => props.modelValue.filter(item => item && item.kind === props.kind))

function previewOf(item) {
  const file = item?.file
  if (!file) return ''
  let url = previewUrls.get(file)
  if (!url) {
    try {
      url = typeof URL !== 'undefined' && URL.createObjectURL ? URL.createObjectURL(file) : ''
    } catch {
      url = ''
    }
    if (url) previewUrls.set(file, url)
  }
  return url
}

function emitItems(nextItems) {
  const others = props.modelValue.filter(item => item && item.kind !== props.kind)
  emit('update:modelValue', [...others, ...nextItems])
}

function removeAt(index) {
  const next = items.value.slice()
  next.splice(index, 1)
  emitItems(next)
}

function pickFiles() {
  fileInput.value?.click()
}

function onFiles(event) {
  const picked = Array.from(event.target?.files || [])
  event.target.value = ''
  const remaining = Math.max(props.max - items.value.length, 0)
  const accepted = []
  for (const file of picked.slice(0, remaining)) {
    if (!String(file.type || '').startsWith('image/')) {
      error.value = '仅支持图片文件'
      continue
    }
    if (Number(file.size) > props.maxBytes) {
      error.value = `单张图片不能超过 ${Math.round(props.maxBytes / 1024 / 1024)}MB`
      continue
    }
    accepted.push({ kind: props.kind, file, captured_at: new Date().toISOString() })
  }
  if (accepted.length) {
    error.value = ''
    emitItems([...items.value, ...accepted])
  }
}

function pointOf(event) {
  const canvas = canvasRef.value
  const rect = canvas.getBoundingClientRect()
  return { x: event.clientX - rect.left, y: event.clientY - rect.top }
}

function startDraw(event) {
  if (props.disabled) return
  event.preventDefault()
  drawing.value = true
  lastPoint = pointOf(event)
}

function moveDraw(event) {
  if (!drawing.value) return
  event.preventDefault()
  const context = canvasRef.value?.getContext?.('2d')
  if (!context) return
  const point = pointOf(event)
  context.beginPath()
  context.moveTo(lastPoint.x, lastPoint.y)
  context.lineTo(point.x, point.y)
  context.stroke()
  lastPoint = point
}

function endDraw() {
  drawing.value = false
  lastPoint = null
}

function clearCanvas() {
  const canvas = canvasRef.value
  const context = canvas?.getContext?.('2d')
  if (context) context.clearRect(0, 0, canvas.width, canvas.height)
}

async function confirmSignature() {
  const canvas = canvasRef.value
  if (!canvas || typeof canvas.toBlob !== 'function') {
    error.value = '当前设备不支持手写签名'
    return
  }
  const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'))
  if (!blob) {
    error.value = '签名生成失败，请重试'
    return
  }
  const name = `signature-${Date.now()}.png`
  const file = typeof File !== 'undefined'
    ? new File([blob], name, { type: 'image/png' })
    : blob
  error.value = ''
  emitItems([{ kind: props.kind, file, captured_at: new Date().toISOString() }])
  clearCanvas()
}

function resign() {
  removeAt(0)
}

onBeforeUnmount(() => {
  previewUrls.forEach((url) => {
    try { URL.revokeObjectURL?.(url) } catch { /* 忽略 */ }
  })
  previewUrls.clear()
})
</script>

<style scoped>
.evidence-capture {
  margin-top: 14px;
}

.evidence-capture__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.evidence-capture__title {
  font-size: 14px;
  color: #606266;
}

.evidence-capture__required {
  margin-left: 2px;
  color: #f56c6c;
  font-style: normal;
}

.evidence-capture__count {
  font-size: 13px;
  color: #909399;
}

.evidence-capture__grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 8px;
}

.evidence-capture__thumb {
  position: relative;
  margin: 0;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  overflow: hidden;
  background: #f5f7fa;
}

.evidence-capture__thumb img {
  display: block;
  width: 100%;
  height: 88px;
  object-fit: cover;
}

.evidence-capture__thumb-name {
  padding: 4px 6px;
  font-size: 11px;
  color: #909399;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.evidence-capture__thumb-del {
  position: absolute;
  top: 2px;
  right: 2px;
  width: 24px;
  height: 24px;
  border: none;
  border-radius: 50%;
  background: rgba(0, 0, 0, 0.55);
  color: #fff;
  font-size: 16px;
  line-height: 1;
}

.evidence-capture__add {
  min-height: 88px;
  border: 1px dashed #c0c4cc;
  border-radius: 8px;
  background: #fafafa;
  color: #606266;
  font-size: 15px;
}

.evidence-capture__file {
  display: none;
}

.evidence-capture__canvas {
  display: block;
  width: 100%;
  height: 160px;
  border: 1px solid #dcdfe6;
  border-radius: 8px;
  background: #fff;
  touch-action: none;
}

.evidence-capture__canvas-actions,
.evidence-capture__signed-actions {
  display: flex;
  gap: 10px;
  margin-top: 8px;
}

.evidence-capture__signed img {
  display: block;
  width: 100%;
  max-height: 160px;
  object-fit: contain;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  background: #fff;
}

.evidence-capture__ghost,
.evidence-capture__confirm {
  flex: 1;
  min-height: 44px;
  border-radius: 8px;
  font-size: 15px;
}

.evidence-capture__ghost {
  border: 1px solid #dcdfe6;
  background: #fff;
  color: #606266;
}

.evidence-capture__confirm {
  border: none;
  background: var(--el-color-primary, #409eff);
  color: #fff;
}

.evidence-capture__error {
  margin: 8px 0 0;
  color: #f56c6c;
  font-size: 13px;
}
</style>