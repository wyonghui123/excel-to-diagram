<template>
  <div class="mobile-list">
    <nav class="mobile-list__tabs">
      <button
        v-for="tab in scopes"
        :key="tab.value"
        type="button"
        class="mobile-list__tab"
        :class="{ 'is-active': activeScope === tab.value }"
        @click="$emit('switch-scope', tab.value)"
      >{{ tab.label }}</button>
    </nav>

    <div class="mobile-list__bar">
      <span class="mobile-list__count">
        共 {{ total }} 条<span v-if="loading"> · 加载中…</span>
      </span>
      <button type="button" class="mobile-list__refresh" :disabled="loading" @click="$emit('refresh')">
        刷新
      </button>
    </div>

    <p v-if="error" class="mobile-list__error">{{ error.message }}</p>

    <ul class="mobile-list__items">
      <li
        v-for="item in items"
        :key="taskIdOf(item)"
        class="task-card"
        @click="$emit('open', item)"
      >
        <slot name="card" :item="item">
          <WorkTaskCard v-bind="cardView(item)" />
        </slot>
      </li>
    </ul>

    <p v-if="!loading && !items.length" class="mobile-list__empty">
      暂无任务
    </p>

    <button
      v-if="hasMore && items.length"
      type="button"
      class="mobile-list__more"
      :disabled="loading"
      @click="$emit('load-more')"
    >加载更多</button>
  </div>
</template>

<script setup>
/**
 * WorkTaskListShell - 作业任务列表通用壳（tabs + 计数 + 错误 / 空态 + 加载更多）。
 *
 * 不含任何业务字段：卡片由 cardView(item) 提供视图数据，或由 #card slot 覆盖。
 * 行级可见性与 scope 过滤全部由服务端裁决，壳只负责展示与事件上抛。
 */
import WorkTaskCard from './WorkTaskCard.vue'

defineProps({
  scopes: { type: Array, default: () => [] },
  activeScope: { type: String, default: '' },
  items: { type: Array, default: () => [] },
  total: { type: Number, default: 0 },
  loading: { type: Boolean, default: false },
  error: { type: Object, default: null },
  hasMore: { type: Boolean, default: false },
  taskIdOf: { type: Function, required: true },
  cardView: { type: Function, required: true }
})
defineEmits(['switch-scope', 'refresh', 'load-more', 'open'])
</script>

<style scoped>
.mobile-list { display: flex; flex-direction: column; gap: 10px; }

.mobile-list__tabs {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 8px;
}

.mobile-list__tab {
  min-height: 48px;
  border: 1px solid #dcdfe6;
  border-radius: 10px;
  background: #fff;
  font-size: 16px;
}

.mobile-list__tab.is-active {
  background: #409eff;
  border-color: #409eff;
  color: #fff;
}

.mobile-list__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
  color: #909399;
}

.mobile-list__refresh {
  min-height: 36px;
  padding: 0 14px;
  border: 1px solid #dcdfe6;
  border-radius: 8px;
  background: #fff;
}

.mobile-list__error {
  margin: 0;
  padding: 10px 12px;
  border-radius: 8px;
  background: #fef0f0;
  color: #f56c6c;
  font-size: 14px;
}

.mobile-list__items {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.task-card {
  background: #fff;
  border-radius: 12px;
  padding: 14px;
  box-shadow: 0 1px 6px rgba(0, 0, 0, 0.08);
}

.mobile-list__empty {
  text-align: center;
  color: #909399;
  padding: 40px 0;
}

.mobile-list__more {
  min-height: 48px;
  border: 1px solid #dcdfe6;
  border-radius: 10px;
  background: #fff;
  font-size: 15px;
}
</style>
