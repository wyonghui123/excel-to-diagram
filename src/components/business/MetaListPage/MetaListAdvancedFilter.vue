<!--
  MetaListAdvancedFilter - MetaListPage 工具栏下方的「更多筛选」抽屉面板
  [2026-12-05 前端分层] 从 MetaListPage.vue 模板 177-245 行拆出。
  父组件仍保留 `<slot name="toolbar">`，本组件作为其默认内容的第二个片段。
-->
<template>
  <transition name="slide-expand">
    <div v-if="visible" class="advanced-filter-panel">
      <el-form :model="filterValues" label-width="auto" size="small" inline>
        <el-form-item
          v-for="field in fields"
          :key="field.key"
          :label="field.label"
        >
          <el-select
            v-if="field.type === 'select'"
            v-model="filterValues[field.key]"
            :placeholder="field.placeholder || `请选择${field.label}`"
            clearable
            :multiple="field.multiple"
            style="width: 180px"
            @change="handleFilterChange(field.key, $event)"
          >
            <el-option
              v-for="opt in optionsFor(field)"
              :key="opt.value ?? opt"
              :label="opt.label ?? opt"
              :value="opt.value ?? opt"
            />
          </el-select>
          <el-date-picker
            v-else-if="isDateRangeType(field.type)"
            v-model="filterValues[field.key]"
            :type="field.type === 'datetime-range' || field.type === 'datetimerange' ? 'datetimerange' : 'daterange'"
            range-separator="-"
            start-placeholder="开始"
            end-placeholder="结束"
            style="width: 260px"
            :value-format="field.format || (field.type === 'datetime-range' || field.type === 'datetimerange' ? 'YYYY-MM-DD HH:mm:ss' : 'YYYY-MM-DD')"
            @change="handleFilterChange(field.key, $event)"
          />
          <div v-else-if="isNumberRangeType(field.type)" class="number-range-filter" style="width: 260px; display: flex; align-items: center; gap: 4px;">
            <el-input-number
              v-model="filterValues[field.key + '_min']"
              :placeholder="'最小'"
              controls-position="right"
              size="small"
              style="width: 110px"
            />
            <span style="color: #909399; font-size: 12px;">至</span>
            <el-input-number
              v-model="filterValues[field.key + '_max']"
              :placeholder="'最大'"
              controls-position="right"
              size="small"
              style="width: 110px"
            />
          </div>
          <el-input
            v-else
            v-model="filterValues[field.key]"
            :placeholder="field.placeholder || `请输入${field.label}`"
            clearable
            style="width: 180px"
            @keydown.enter="handleFilterChange(field.key, $event)"
            @clear="handleFilterChange(field.key, $event)"
          />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" size="small" @click="onKeywordSearch">查询</el-button>
          <el-button size="small" @click="resetAdvancedFilters">清空</el-button>
        </el-form-item>
      </el-form>
    </div>
  </transition>
</template>

<script setup>
defineOptions({ name: 'MetaListAdvancedFilter' })

const props = defineProps({
  visible: Boolean,
  fields: Array,
  filterValues: { type: Object, default: () => ({}) },
  handleFilterChange: Function,
  isDateRangeType: Function,
  isNumberRangeType: Function,
  onKeywordSearch: Function,
  resetAdvancedFilters: Function,
  // [13.10 B4 2026-12-13] 动态筛选项（key → options）；空对象/未声明时用静态 options
  dynamicOptions: { type: Object, default: () => ({}) },
})

function optionsFor(field) {
  const dynamic = field?.key ? props.dynamicOptions[field.key] : null
  return dynamic && dynamic.length ? dynamic : (field?.options || [])
}
</script>

<style scoped>
.advanced-filter-panel {
  padding: var(--spacing-sm) var(--spacing-md);
  background: var(--color-bg-light);
  border-radius: 0 0 var(--border-radius-md) var(--border-radius-md);
  border-top: 1px solid var(--color-border-light, #eee);
  width: 100%;
  box-sizing: border-box;
  overflow-x: auto;
  /* [FIX 2026-06-20 T-2026-06-20-002] 限制高度 + 内部滚动 (解决"过滤区域没下限"问题: 内容多时撑很长) */
  max-height: 240px;
  overflow-y: auto;
  /* [FIX 2026-06-20 T-2026-06-20-002] Sticky filter (SAP Dynamic Page Layout) - 滚动时吸顶在 toolbar 下方 */
  position: sticky;
  top: 44px;
  z-index: 9;

  :deep(.el-form) {
    flex-wrap: wrap;
  }

  :deep(.el-form-item) {
    margin-bottom: 4px;
    margin-right: var(--spacing-md);
  }

  :deep(.el-form-item__label) {
    font-size: var(--font-size-sm, 13px);
    color: var(--color-text-secondary, #666);
  }
}

.slide-expand-enter-active,
.slide-expand-leave-active {
  transition: all 0.3s ease;
  overflow: hidden;
}

.slide-expand-enter-from,
.slide-expand-leave-to {
  opacity: 0;
  max-height: 0;
  padding-top: 0;
  padding-bottom: 0;
}

.slide-expand-enter-to,
.slide-expand-leave-from {
  opacity: 1;
  max-height: 120px;
}
</style>