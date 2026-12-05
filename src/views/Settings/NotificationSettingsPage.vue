<template>
  <div class="notification-settings">
    <div class="notification-settings__header">
      <div>
        <h2>{{ t('notification.settings.title', '消息订阅设置') }}</h2>
        <p class="notification-settings__hint">
          {{ t('notification.settings.hint', '订阅只决定推送通道；站内消息始终会进入消息中心。') }}
        </p>
      </div>
      <div class="notification-settings__header-actions">
        <el-button size="small" @click="goCenter">
          {{ t('notification.settings.backToCenter', '返回消息中心') }}
        </el-button>
        <el-button type="primary" size="small" @click="openCreate">
          {{ t('notification.settings.create', '新建订阅') }}
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="hasChatId === false"
      type="warning"
      :closable="false"
      show-icon
      class="notification-settings__alert"
      :title="t('notification.feishu.missingChat', '飞书默认群未配置（FEISHU_CHAT_ID），feishu://default 会被跳过')"
    />
    <el-alert
      v-else
      type="info"
      :closable="false"
      show-icon
      class="notification-settings__alert"
      :title="t('notification.feishu.guide', '飞书通道：目标填 feishu://default 使用服务端默认群，或填 feishu://chat/<chat_id>')"
    />

    <el-table
      v-loading="loading"
      :data="subscriptions"
      border
      size="small"
      class="notification-settings__table"
      empty-text=" "
    >
      <template #empty>
        <el-empty :description="t('notification.settings.empty', '还没有订阅，点击「新建订阅」开始')" />
      </template>

      <el-table-column :label="t('notification.settings.objectType', '对象类型')" min-width="140">
        <template #default="{ row }">
          {{ objectTypeLabel(row.object_type) }}
        </template>
      </el-table-column>

      <el-table-column :label="t('notification.settings.eventTypes', '事件类型')" min-width="220">
        <template #default="{ row }">
          <el-tag
            v-for="eventType in parseEventTypes(row.event_types)"
            :key="eventType"
            size="small"
            effect="plain"
            class="notification-settings__tag"
          >
            {{ eventTypeLabel(eventType) }}
          </el-tag>
        </template>
      </el-table-column>

      <el-table-column :label="t('notification.settings.channel', '通道')" width="110">
        <template #default="{ row }">
          {{ channelLabel(row.channel) }}
        </template>
      </el-table-column>

      <el-table-column :label="t('notification.settings.target', '目标')" min-width="180">
        <template #default="{ row }">
          <span class="notification-settings__target">{{ row.webhook_url || '-' }}</span>
        </template>
      </el-table-column>

      <el-table-column :label="t('notification.settings.actionRequired', '需处理')" width="90" align="center">
        <template #default="{ row }">
          <el-tag v-if="isActionRequired(row)" type="warning" effect="plain" size="small">
            {{ t('notification.settings.actionRequiredTag', '需处理') }}
          </el-tag>
          <span v-else>-</span>
        </template>
      </el-table-column>

      <el-table-column :label="t('notification.settings.enabled', '启用')" width="90" align="center">
        <template #default="{ row }">
          <el-switch
            :model-value="isEnabled(row)"
            size="small"
            @change="value => handleToggle(row, value)"
          />
        </template>
      </el-table-column>

      <el-table-column :label="t('notification.settings.actions', '操作')" width="200" align="right">
        <template #default="{ row }">
          <el-button link type="primary" size="small" @click="handleTest(row)">
            {{ t('notification.settings.test', '测试发送') }}
          </el-button>
          <el-button
            link
            type="primary"
            size="small"
            :disabled="row.channel === 'webhook'"
            @click="openEdit(row)"
          >
            {{ t('common.edit', '编辑') }}
          </el-button>
          <el-button link type="danger" size="small" @click="handleDelete(row)">
            {{ t('common.delete', '删除') }}
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog
      v-model="dialogVisible"
      :title="editingId ? t('notification.settings.editTitle', '编辑订阅') : t('notification.settings.createTitle', '新建订阅')"
      width="520px"
    >
      <el-form label-width="90px">
        <el-form-item :label="t('notification.settings.objectType', '对象类型')" required>
          <el-select
            v-if="!editingId"
            v-model="form.objectTypes"
            multiple
            filterable
            collapse-tags
            :placeholder="t('notification.settings.objectTypePlaceholder', '可多选，每个对象类型生成一条订阅')"
            class="notification-settings__form-control"
          >
            <el-option
              v-for="option in objectTypeOptions"
              :key="option.id"
              :label="option.name"
              :value="option.id"
            />
          </el-select>
          <span v-else>{{ objectTypeLabel(form.objectTypes[0]) }}</span>
        </el-form-item>

        <el-form-item :label="t('notification.settings.eventTypes', '事件类型')" required>
          <el-select
            v-model="form.eventTypes"
            multiple
            class="notification-settings__form-control"
          >
            <el-option
              v-for="eventType in EVENT_TYPES"
              :key="eventType"
              :label="eventTypeLabel(eventType)"
              :value="eventType"
            />
          </el-select>
        </el-form-item>

        <el-form-item :label="t('notification.settings.channel', '通道')" required>
          <el-radio-group v-model="form.channel">
            <el-radio value="in_app">{{ channelLabel('in_app') }}</el-radio>
            <el-radio value="im">{{ channelLabel('im') }}</el-radio>
          </el-radio-group>
        </el-form-item>

        <el-form-item v-if="form.channel === 'im'" :label="t('notification.settings.target', '目标')" required>
          <el-input
            v-model="form.target"
            placeholder="feishu://default"
            class="notification-settings__form-control"
          />
          <div class="notification-settings__field-hint">
            {{ t('notification.feishu.targetHint', 'feishu://default 使用服务端默认群；也可填 feishu://chat/<chat_id>') }}
          </div>
        </el-form-item>

        <el-form-item v-if="form.channel === 'in_app'" :label="t('notification.settings.actionRequired', '需处理')">
          <el-switch v-model="form.actionRequired" />
          <div class="notification-settings__field-hint">
            {{ t('notification.settings.actionRequiredHint', '开启后，该订阅的站内消息会派生一条待办任务，消息与任务互相引用') }}
          </div>
        </el-form-item>

        <el-form-item v-if="editingId" :label="t('notification.settings.enabled', '启用')">
          <el-switch v-model="form.enabled" />
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="dialogVisible = false">{{ t('common.cancel', '取消') }}</el-button>
        <el-button type="primary" :loading="submitting" @click="handleSubmit">
          {{ t('common.save', '保存') }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import { useMessage } from '@/composables/useMessage'
import { t } from '@/i18n'
import { objectTypeService } from '@/services/meta/objectTypeService'
import {
  EVENT_TYPES,
  createSubscription,
  deleteSubscription,
  fetchFeishuStatus,
  listObjectTypeOptions,
  listSubscriptions,
  parseEventTypes,
  testSubscription,
  updateSubscription,
} from '@/services/integration/notificationService'

const router = useRouter()
const { success, warning, error } = useMessage()

const subscriptions = ref([])
const objectTypeOptions = ref([])
const loading = ref(false)
const submitting = ref(false)
const dialogVisible = ref(false)
const editingId = ref(null)
const hasChatId = ref(null)

const form = ref({
  objectTypes: [],
  eventTypes: [...EVENT_TYPES],
  channel: 'in_app',
  target: 'feishu://default',
  enabled: true,
  actionRequired: false,
})

onMounted(async () => {
  await Promise.all([loadSubscriptions(), loadObjectTypes(), loadFeishuStatus()])
})

async function loadSubscriptions() {
  loading.value = true
  try {
    const result = await listSubscriptions()
    if (result.success) {
      subscriptions.value = result.items
    } else {
      error(result.message || t('notification.error.loadSubscriptions', '加载订阅失败'))
    }
  } finally {
    loading.value = false
  }
}

async function loadObjectTypes() {
  try {
    objectTypeOptions.value = await listObjectTypeOptions()
  } catch {
    objectTypeOptions.value = []
  }
}

async function loadFeishuStatus() {
  const result = await fetchFeishuStatus()
  hasChatId.value = result.success ? result.hasChatId : null
}

function openCreate() {
  editingId.value = null
  form.value = {
    objectTypes: [],
    eventTypes: [...EVENT_TYPES],
    channel: 'in_app',
    target: 'feishu://default',
    enabled: true,
    actionRequired: false,
  }
  dialogVisible.value = true
}

function openEdit(row) {
  editingId.value = row.id
  form.value = {
    objectTypes: [row.object_type],
    eventTypes: parseEventTypes(row.event_types),
    channel: row.channel === 'im' ? 'im' : 'in_app',
    target: row.webhook_url || 'feishu://default',
    enabled: isEnabled(row),
    actionRequired: isActionRequired(row),
  }
  dialogVisible.value = true
}

function isActionRequired(row) {
  return row.action_required === true || row.action_required === 1
    || row.action_required === '1'
}

function isEnabled(row) {
  return row.enabled === undefined || row.enabled === true
    || row.enabled === 1 || row.enabled === '1'
}

async function handleSubmit() {
  if (form.value.objectTypes.length === 0) {
    warning(t('notification.settings.validateObjectType', '请选择对象类型'))
    return
  }
  if (form.value.eventTypes.length === 0) {
    warning(t('notification.settings.validateEventTypes', '请选择事件类型'))
    return
  }
  if (form.value.channel === 'im' && !String(form.value.target || '').trim()) {
    warning(t('notification.settings.validateTarget', '飞书通道需要填写目标'))
    return
  }

  submitting.value = true
  try {
    if (editingId.value) {
      const result = await updateSubscription(editingId.value, buildPayload(form.value))
      if (!result.success) {
        error(result.message || t('notification.error.saveSubscription', '保存订阅失败'))
        return
      }
      success(t('notification.success.saveSubscription', '订阅已保存'))
    } else {
      for (const objectType of form.value.objectTypes) {
        const existing = subscriptions.value.find(item => (
          item.object_type === objectType && item.channel === form.value.channel
        ))
        const result = existing
          ? await updateSubscription(existing.id, buildPayload({
            ...form.value,
            objectTypes: [objectType],
            eventTypes: Array.from(new Set([...parseEventTypes(existing.event_types), ...form.value.eventTypes])),
          }))
          : await createSubscription(buildPayload({ ...form.value, objectTypes: [objectType] }))
        if (!result.success) {
          error(result.message || t('notification.error.saveSubscription', '保存订阅失败'))
          return
        }
      }
      success(t('notification.success.createSubscription', '订阅已创建'))
    }

    dialogVisible.value = false
    await loadSubscriptions()
  } finally {
    submitting.value = false
  }
}

function buildPayload(data) {
  const payload = {
    object_type: data.objectTypes[0],
    event_types: data.eventTypes,
    channel: data.channel,
    enabled: data.enabled !== false,
    action_required: data.channel === 'in_app' && data.actionRequired === true,
  }
  if (data.channel === 'im') {
    payload.webhook_url = String(data.target || '').trim() || 'feishu://default'
  } else {
    payload.webhook_url = ''
  }
  return payload
}

async function handleToggle(row, value) {
  const result = await updateSubscription(row.id, {
    enabled: value,
    event_types: parseEventTypes(row.event_types),
    channel: row.channel,
    webhook_url: row.webhook_url || '',
  })
  if (result.success) {
    row.enabled = value
    success(value
      ? t('notification.success.enabled', '订阅已启用')
      : t('notification.success.disabled', '订阅已停用'))
  } else {
    error(result.message || t('notification.error.toggleSubscription', '更新订阅失败'))
  }
}

async function handleTest(row) {
  const result = await testSubscription(row.id)
  if (!result.success) {
    error(result.message || t('notification.error.testSubscription', '测试发送失败'))
    return
  }
  const data = result.data || {}
  if (data.status === 'delivered') {
    success(t('notification.success.testDelivered', '测试消息已发送'))
  } else {
    warning(data.error || t('notification.error.testSkipped', '测试消息未送达（目标不可用或未在线）'))
  }
}

async function handleDelete(row) {
  try {
    await ElMessageBox.confirm(
      t('notification.settings.confirmDelete', '确认删除该订阅？'),
      t('common.tip', '提示'),
      { type: 'warning' },
    )
  } catch {
    return
  }

  const result = await deleteSubscription(row.id)
  if (result.success) {
    success(t('notification.success.deleteSubscription', '订阅已删除'))
    await loadSubscriptions()
  } else {
    error(result.message || t('notification.error.deleteSubscription', '删除订阅失败'))
  }
}

function objectTypeLabel(objectType) {
  return objectTypeService.getLabel(objectType) || objectType
}

function eventTypeLabel(eventType) {
  return t(`notification.event.${eventType}`, eventType)
}

function channelLabel(channel) {
  return t(`notification.channel.${channel}`, channel)
}

function goCenter() {
  router.push('/notifications')
}
</script>

<style scoped>
.notification-settings {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 16px 20px 24px;
}

.notification-settings__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.notification-settings__header h2 {
  margin: 0 0 4px;
  font-size: 18px;
  font-weight: 600;
  color: var(--el-text-color-primary, #303133);
}

.notification-settings__hint {
  margin: 0;
  font-size: 12px;
  color: var(--el-text-color-secondary, #909399);
}

.notification-settings__header-actions {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}

.notification-settings__tag {
  margin: 0 6px 4px 0;
}

.notification-settings__target {
  font-family: var(--el-font-family-mono, monospace);
  font-size: 12px;
  word-break: break-all;
}

.notification-settings__form-control {
  width: 100%;
}

.notification-settings__field-hint {
  width: 100%;
  margin-top: 4px;
  font-size: 12px;
  line-height: 1.5;
  color: var(--el-text-color-secondary, #909399);
}
</style>
