<template>
  <el-dialog
    :model-value="visible"
    title="生成退货订单"
    width="920px"
    :close-on-click-modal="false"
    class="return-order-dialog"
    @update:model-value="val => $emit('update:visible', val)"
  >
    <el-alert
      type="info"
      :closable="false"
      show-icon
      style="margin-bottom: 12px"
    >
      可退数量由后端按 R-RET-8 计算（原数量 − 累计已退，排除已取消行/单）；单价与税率由后端复制原行，页面不传价。
      <div style="margin-top: 4px">
        服务行无实物可退，不参与退货；服务退货请走红字贷项（create_credit_from_invoice）。
      </div>
    </el-alert>

    <el-table
      v-loading="loading"
      :data="rows"
      size="small"
      border
      max-height="420"
      :row-class-name="rowClassName"
      empty-text="没有可退行"
    >
      <el-table-column width="46" align="center">
        <template #header>
          <el-checkbox
            :model-value="allChecked"
            :indeterminate="someChecked && !allChecked"
            :disabled="!selectableRows.length"
            @update:model-value="toggleAll"
          />
        </template>
        <template #default="{ row }">
          <el-checkbox
            :model-value="row.checked"
            :disabled="row.returnable_qty <= 0"
            @update:model-value="val => (row.checked = val)"
          />
        </template>
      </el-table-column>
      <el-table-column prop="line_no" label="行号" width="70" />
      <el-table-column label="物料" min-width="180">
        <template #default="{ row }">
          <el-tag v-if="row.is_service" size="small" type="info" style="margin-right: 6px">服务</el-tag>
          {{ row.description || row.customer_item_code || row.item_id }}
        </template>
      </el-table-column>
      <el-table-column prop="qty" label="原数量" width="90" align="right" />
      <el-table-column prop="returned_qty" label="已退" width="80" align="right" />
      <el-table-column prop="returnable_qty" label="可退" width="80" align="right" />
      <el-table-column label="本次退货" width="130">
        <template #default="{ row }">
          <el-input-number
            v-model="row.return_qty"
            :min="0"
            :max="row.returnable_qty"
            :precision="row.returnable_qty % 1 === 0 ? 0 : 3"
            :disabled="!row.checked"
            size="small"
            controls-position="right"
            style="width: 100%"
          />
        </template>
      </el-table-column>
      <el-table-column label="退货原因" min-width="180">
        <template #default="{ row }">
          <el-input
            v-model="row.return_reason"
            :disabled="!row.checked"
            size="small"
            maxlength="200"
            placeholder="必填"
          />
        </template>
      </el-table-column>
      <el-table-column prop="unit_price" label="单价" width="90" align="right" />
    </el-table>

    <template #footer>
      <el-button @click="$emit('update:visible', false)">取消</el-button>
      <el-button type="primary" :loading="submitting" @click="handleSubmit">
        生成退货订单
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useBoAction } from '@/composables/useBoAction'

const props = defineProps({
  visible: {
    type: Boolean,
    default: false
  },
  orderId: {
    type: [String, Number],
    default: null
  }
})

const emit = defineEmits(['update:visible', 'success'])

const { call } = useBoAction()

const loading = ref(false)
const submitting = ref(false)
const rows = ref([])

const selectableRows = computed(
  () => rows.value.filter(r => !r.is_service && r.returnable_qty > 0)
)
const allChecked = computed(
  () => selectableRows.value.length > 0 && selectableRows.value.every(r => r.checked)
)
const someChecked = computed(() => selectableRows.value.some(r => r.checked))

watch(() => props.visible, (val) => {
  if (val) loadLines()
})

function rowClassName({ row }) {
  return row.is_service ? 'is-service-row' : ''
}

function toggleAll(val) {
  selectableRows.value.forEach((row) => {
    row.checked = val
    if (val && !row.return_qty) row.return_qty = row.returnable_qty
  })
}

async function loadLines() {
  rows.value = []
  if (!props.orderId) return
  loading.value = true
  try {
    const res = await call('sales_order.returnable_lines', {
      source_order_id: props.orderId
    })
    if (!res?.success) {
      ElMessage.error(res?.message || '读取可退行失败')
      return
    }
    rows.value = (res.data?.lines || []).map(line => ({
      ...line,
      checked: false,
      return_qty: 0,
      return_reason: ''
    }))
  } finally {
    loading.value = false
  }
}

async function handleSubmit() {
  if (submitting.value) return
  const picked = rows.value.filter(r => r.checked && r.return_qty > 0 && !r.is_service)
  if (!picked.length) {
    ElMessage.error('请至少选择一行并填写退货数量')
    return
  }
  const missingReason = picked.find(r => !String(r.return_reason || '').trim())
  if (missingReason) {
    ElMessage.error(`第 ${missingReason.line_no} 行缺少退货原因`)
    return
  }

  submitting.value = true
  try {
    const res = await call('sales_order.create_return', {
      source_order_id: props.orderId,
      lines: picked.map(r => ({
        source_line_id: r.line_id,
        qty: r.return_qty,
        return_reason: String(r.return_reason).trim()
      }))
    })
    if (res?.success) {
      ElMessage.success(res.data?.order_no
        ? `已生成退货订单 ${res.data.order_no}`
        : '已生成退货订单')
      emit('success', res.data)
      emit('update:visible', false)
      return
    }
    ElMessage.error(res?.message || '生成退货订单失败')
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.return-order-dialog :deep(.el-table) {
  font-size: 12px;
}

.return-order-dialog :deep(.el-table .is-service-row) {
  color: var(--el-text-color-secondary);
  background: var(--el-fill-color-lighter);
}
</style>
