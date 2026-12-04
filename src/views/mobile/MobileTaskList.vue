<template>
  <WorkTaskListShell
    :scopes="adapter.scopes"
    :active-scope="store.scope"
    :items="store.items"
    :total="store.total"
    :loading="store.loading"
    :error="store.error"
    :has-more="store.hasMore"
    :task-id-of="adapter.taskIdOf"
    :card-view="adapter.cardView"
    @switch-scope="switchScope"
    @refresh="reload"
    @load-more="store.loadMore()"
    @open="open"
  />
</template>

<script setup>
/**
 * MobileTaskList - 三视图列表（可抢池 / 我的 / 待人工处理）。
 * 骨架交给 WorkTaskListShell，tab 与卡片视图来自 wmsTaskAdapter。
 */
import { onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { useMobileTaskStore } from '@/stores/mobileTaskStore'
import { useVisiblePolling } from '@/composables/useVisiblePolling'
import WorkTaskListShell from '@/components/work-exec/WorkTaskListShell.vue'
import { wmsTaskAdapter } from '@/adapters/work/wmsTaskAdapter'
import { isMoveKind } from '@/constants/taskKind'

const adapter = wmsTaskAdapter
const router = useRouter()
const store = useMobileTaskStore()

function reload() {
  store.loadList({ reset: true })
}

function switchScope(value) {
  if (store.scope === value) return
  store.setScope(value)
  reload()
}

async function open(item) {
  // 白名单兜底：服务端过滤之外的异常数据也不进执行路由。
  if (!isMoveKind(item.task_kind)) {
    store.error = { message: '该任务不支持手持端执行，请使用桌面端处理' }
    return
  }
  const id = item.task_id
  const err = await store.claimThenOpen(id)
  if (err) {
    store.error = err
    return
  }
  router.push(`/m/task/${encodeURIComponent(id)}`)
}

onMounted(() => {
  store.reset()
  reload()
})

// T17：列表可见时 15s 刷新当前视图，隐藏暂停，回前台/联网立即刷新。
useVisiblePolling(reload)
</script>
