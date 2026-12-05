<template>
  <div class="notification-center">
    <div class="notification-center__toolbar">
      <div class="notification-center__title">
        <h2>{{ t('notification.title', '消息中心') }}</h2>
        <span v-if="store.unreadCount > 0" class="notification-center__unread">
          {{ t('notification.unreadCount', '未读 {count}', { count: store.unreadCount }) }}
        </span>
      </div>
      <div class="notification-center__actions">
        <el-button
          size="small"
          :disabled="store.unreadCount === 0"
          @click="handleMarkAllRead"
        >
          {{ t('notification.markAllRead', '全部已读') }}
        </el-button>
        <el-button size="small" @click="goSettings">
          {{ t('notification.subscriptionSettings', '订阅设置') }}
        </el-button>
      </div>
    </div>

    <el-tabs v-model="store.activeTab" class="notification-center__tabs" @tab-change="handleTabChange">
      <el-tab-pane :label="t('notification.tab.unread', '未读')" name="unread" />
      <el-tab-pane :label="t('notification.tab.all', '全部')" name="all" />
    </el-tabs>

    <div class="notification-center__filters">
      <el-select
        v-model="store.filters.objectType"
        clearable
        size="small"
        :placeholder="t('notification.filter.objectType', '对象类型')"
        class="notification-center__filter"
        @change="handleFilterChange"
      >
        <el-option
          v-for="option in objectTypeOptions"
          :key="option.id"
          :label="option.name"
          :value="option.id"
        />
      </el-select>

      <el-select
        v-model="store.filters.eventType"
        clearable
        size="small"
        :placeholder="t('notification.filter.eventType', '事件类型')"
        class="notification-center__filter"
        @change="handleFilterChange"
      >
        <el-option
          v-for="eventType in EVENT_TYPES"
          :key="eventType"
          :label="eventTypeLabel(eventType)"
          :value="eventType"
        />
      </el-select>

      <el-input
        v-model="store.filters.keyword"
        clearable
        size="small"
        :placeholder="t('notification.filter.keyword', '搜索标题或内容')"
        class="notification-center__search"
        @keyup.enter="handleFilterChange"
        @clear="handleFilterChange"
      >
        <template #append>
          <el-button @click="handleFilterChange">{{ t('common.search', '搜索') }}</el-button>
        </template>
      </el-input>
    </div>

    <div class="notification-center__body">
      <div class="notification-center__list">
        <el-skeleton v-if="store.loading && store.notifications.length === 0" :rows="6" animated />
        <el-empty
          v-else-if="store.notifications.length === 0"
          :description="emptyText"
        />
        <template v-else>
          <button
            v-for="item in store.notifications"
            :key="item.id"
            type="button"
            class="notification-item"
            :class="{ 'is-active': item.id === store.selectedId, 'is-unread': store.isUnread(item) }"
            @click="selectItem(item)"
          >
            <span class="notification-item__dot" />
            <span class="notification-item__main">
              <span class="notification-item__title">{{ item.title || t('notification.untitled', '未命名消息') }}</span>
              <span class="notification-item__summary">{{ item.body || '-' }}</span>
            </span>
            <span class="notification-item__meta">
              <el-tag v-if="item.object_type" size="small" effect="plain">
                {{ objectTypeLabel(item.object_type) }}
              </el-tag>
              <span class="notification-item__time">{{ formatTime(item.created_at) }}</span>
            </span>
          </button>
        </template>

        <div v-if="store.total > store.pageSize" class="notification-center__pagination">
          <el-pagination
            layout="prev, pager, next"
            :total="store.total"
            :page-size="store.pageSize"
            :current-page="store.page"
            small
            @current-change="handlePageChange"
          />
        </div>
      </div>

      <div class="notification-center__detail">
        <el-empty
          v-if="!activeItem"
          :description="t('notification.selectHint', '选择左侧消息查看详情')"
        />
        <template v-else>
          <div class="notification-detail__header">
            <h3>{{ activeItem.title || t('notification.untitled', '未命名消息') }}</h3>
            <div class="notification-detail__tags">
              <el-tag v-if="activeItem.message_type" size="small" :type="messageTypeTag(activeItem.message_type)">
                {{ messageTypeLabel(activeItem.message_type) }}
              </el-tag>
              <el-tag v-if="activeItem.object_type" size="small" effect="plain">
                {{ objectTypeLabel(activeItem.object_type) }}
              </el-tag>
              <el-tag v-if="activeItem.event_type" size="small" effect="plain">
                {{ eventTypeLabel(activeItem.event_type) }}
              </el-tag>
              <span class="notification-detail__time">{{ formatTime(activeItem.created_at) }}</span>
            </div>
          </div>

          <div class="notification-detail__body">{{ activeItem.body || '-' }}</div>

          <div class="notification-detail__footer">
            <el-button
              v-if="activeItem.object_id && activeItem.object_type"
              type="primary"
              size="small"
              @click="openObject(activeItem)"
            >
              {{ t('notification.viewObject', '查看对象') }}
            </el-button>
            <el-button
              v-if="activeItem.task_id"
              type="primary"
              size="small"
              @click="openTask(activeItem)"
            >
              {{ t('notification.goHandle', '去处理') }}
            </el-button>
            <el-button
              v-if="store.isUnread(activeItem)"
              size="small"
              @click="handleMarkRead(activeItem)"
            >
              {{ t('notification.markRead', '标记已读') }}
            </el-button>
            <el-button
              v-if="!activeItem.dismissed_at"
              size="small"
              @click="handleDismiss(activeItem)"
            >
              {{ t('notification.dismiss', '忽略') }}
            </el-button>
          </div>
        </template>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useNotificationStore } from '@/stores/notificationStore'
import { useMessage } from '@/composables/useMessage'
import { t } from '@/i18n'
import { objectTypeService } from '@/services/meta/objectTypeService'
import {
  EVENT_TYPES,
  listObjectTypeOptions,
} from '@/services/integration/notificationService'

const router = useRouter()
const store = useNotificationStore()
const { error, success } = useMessage()
const objectTypeOptions = ref([])

const activeItem = computed(() => (
  store.notifications.find(item => item.id === store.selectedId) || null
))

const emptyText = computed(() => (
  store.activeTab === 'unread'
    ? t('notification.empty.unread', '没有未读消息')
    : t('notification.empty.all', '暂无消息')
))

onMounted(async () => {
  await store.fetchInbox()
  try {
    objectTypeOptions.value = await listObjectTypeOptions()
  } catch {
    objectTypeOptions.value = []
  }
})

function handleTabChange() {
  store.page = 1
  store.selectedId = null
  store.fetchInbox()
}

function handleFilterChange() {
  store.page = 1
  store.selectedId = null
  store.fetchInbox()
}

function handlePageChange(page) {
  store.page = page
  store.fetchInbox()
}

async function selectItem(item) {
  store.selectedId = item.id
  if (store.isUnread(item)) {
    const result = await store.markRead(item.id)
    if (!result.success) {
      error(result.message || t('notification.error.markRead', '标记已读失败'))
    }
  }
}

async function handleMarkRead(item) {
  const result = await store.markRead(item.id)
  if (!result.success) {
    error(result.message || t('notification.error.markRead', '标记已读失败'))
  } else {
    success(t('notification.success.markRead', '已标记为已读'))
  }
}

async function handleMarkAllRead() {
  const result = await store.markAllRead()
  if (result.success) {
    success(t('notification.success.markAllRead', '已全部标记为已读'))
  } else {
    error(result.message || t('notification.error.markAllRead', '全部已读失败'))
  }
}

async function handleDismiss(item) {
  const result = await store.dismiss(item.id)
  if (result.success) {
    success(t('notification.success.dismiss', '已忽略该消息'))
  } else {
    error(result.message || t('notification.error.dismiss', '忽略失败'))
  }
}

function openObject(item) {
  router.push(`/objects/${item.object_type}/${item.object_id}`)
}

function openTask(item) {
  router.push({ path: '/system/task-management', query: { task_id: item.task_id } })
}

function goSettings() {
  router.push('/settings/notifications')
}

function objectTypeLabel(objectType) {
  return objectTypeService.getLabel(objectType) || objectType
}

function eventTypeLabel(eventType) {
  return t(`notification.event.${eventType}`, eventType)
}

function messageTypeLabel(messageType) {
  return t(`notification.messageType.${messageType}`, messageType)
}

function messageTypeTag(messageType) {
  if (messageType === 'error' || messageType === 'E') return 'danger'
  if (messageType === 'warning' || messageType === 'W') return 'warning'
  if (messageType === 'success' || messageType === 'S') return 'success'
  return 'info'
}

function formatTime(value) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString()
}
</script>

<style scoped>
.notification-center {
  display: flex;
  flex-direction: column;
  gap: 12px;
  height: 100%;
  padding: 16px 20px 20px;
  box-sizing: border-box;
}

.notification-center__toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.notification-center__title {
  display: flex;
  align-items: baseline;
  gap: 12px;
}

.notification-center__title h2 {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
  color: var(--el-text-color-primary, #303133);
}

.notification-center__unread {
  font-size: 12px;
  color: var(--yonyou-orange-600, #ea580c);
}

.notification-center__actions {
  display: flex;
  gap: 8px;
}

.notification-center__tabs {
  flex-shrink: 0;
}

.notification-center__filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.notification-center__filter {
  width: 180px;
}

.notification-center__search {
  width: 260px;
}

.notification-center__body {
  display: flex;
  gap: 16px;
  min-height: 0;
  flex: 1;
}

.notification-center__list {
  flex: 1 1 55%;
  min-width: 0;
  overflow-y: auto;
  border: 1px solid var(--el-border-color-lighter, #ebeef5);
  border-radius: 6px;
  background: #fff;
}

.notification-center__pagination {
  display: flex;
  justify-content: center;
  padding: 12px 0;
}

.notification-item {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  width: 100%;
  padding: 12px 14px;
  border: none;
  border-bottom: 1px solid var(--el-border-color-lighter, #ebeef5);
  background: transparent;
  text-align: left;
  cursor: pointer;
  transition: background 0.2s;
}

.notification-item:hover,
.notification-item.is-active {
  background: var(--el-fill-color-light, #f5f7fa);
}

.notification-item__dot {
  width: 8px;
  height: 8px;
  margin-top: 6px;
  border-radius: 50%;
  background: transparent;
  flex-shrink: 0;
}

.notification-item.is-unread .notification-item__dot {
  background: var(--yonyou-orange-600, #ea580c);
}

.notification-item__main {
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex: 1;
  min-width: 0;
}

.notification-item__title {
  font-size: 14px;
  font-weight: 500;
  color: var(--el-text-color-primary, #303133);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.notification-item__summary {
  font-size: 12px;
  color: var(--el-text-color-secondary, #909399);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.notification-item__meta {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 4px;
  flex-shrink: 0;
}

.notification-item__time {
  font-size: 12px;
  color: var(--el-text-color-secondary, #909399);
  white-space: nowrap;
}

.notification-center__detail {
  flex: 1 1 45%;
  min-width: 0;
  overflow-y: auto;
  padding: 16px;
  border: 1px solid var(--el-border-color-lighter, #ebeef5);
  border-radius: 6px;
  background: #fff;
}

.notification-detail__header h3 {
  margin: 0 0 8px;
  font-size: 16px;
  color: var(--el-text-color-primary, #303133);
}

.notification-detail__tags {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 16px;
}

.notification-detail__time {
  font-size: 12px;
  color: var(--el-text-color-secondary, #909399);
}

.notification-detail__body {
  font-size: 14px;
  line-height: 1.7;
  color: var(--el-text-color-regular, #606266);
  white-space: pre-wrap;
  word-break: break-word;
}

.notification-detail__footer {
  display: flex;
  gap: 8px;
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px solid var(--el-border-color-lighter, #ebeef5);
}

@media screen and (max-width: 900px) {
  .notification-center__body {
    flex-direction: column;
  }

  .notification-center__list,
  .notification-center__detail {
    flex: 1 1 auto;
  }
}
</style>
