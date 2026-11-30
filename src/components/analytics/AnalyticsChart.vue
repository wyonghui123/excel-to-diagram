<template>
  <div class="analytics-chart">
    <div ref="chartRef" class="analytics-chart__canvas"></div>
    <p v-if="truncated" class="analytics-chart__hint">图表仅展示前 {{ items.length }} 项</p>
  </div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts/core'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

echarts.use([BarChart, LineChart, GridComponent, TooltipComponent, CanvasRenderer])

const props = defineProps({
  /** [{ label, value }] */
  items: { type: Array, default: () => [] },
  /** bar | line */
  type: { type: String, default: 'bar' },
  title: { type: String, default: '' },
  truncated: { type: Boolean, default: false },
})

const emit = defineEmits(['item-click'])

const chartRef = ref(null)
let chart = null
let observer = null

function render() {
  if (!chart) return
  const labels = props.items.map((item) => item.label)
  const values = props.items.map((item) => Number(item.value || 0))
  chart.setOption({
    title: props.title ? { text: props.title, left: 'center', textStyle: { fontSize: 14 } } : undefined,
    tooltip: { trigger: 'axis' },
    grid: { left: 48, right: 24, top: props.title ? 44 : 24, bottom: 32 },
    xAxis: {
      type: 'category',
      data: labels,
      axisLabel: { color: '#8c8c8c', interval: 0, rotate: labels.length > 8 ? 30 : 0 },
    },
    yAxis: { type: 'value', axisLabel: { color: '#8c8c8c' } },
    series: [{
      type: props.type === 'line' ? 'line' : 'bar',
      data: values,
      barMaxWidth: 48,
      smooth: props.type === 'line',
      itemStyle: { color: '#f59e0b', borderRadius: [4, 4, 0, 0] },
    }],
  }, true)
}

onMounted(() => {
  chart = echarts.init(chartRef.value)
  chart.on('click', (params) => {
    const item = props.items[params.dataIndex]
    if (item) emit('item-click', item)
  })
  render()
  observer = new ResizeObserver(() => chart?.resize())
  observer.observe(chartRef.value)
})

onBeforeUnmount(() => {
  observer?.disconnect()
  chart?.dispose()
  chart = null
})

watch(() => [props.items, props.type], render, { deep: true })
</script>

<style scoped>
.analytics-chart__canvas {
  width: 100%;
  height: 260px;
}

.analytics-chart__hint {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--color-text-secondary, #6b7280);
  text-align: right;
}
</style>