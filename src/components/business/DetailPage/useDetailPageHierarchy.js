import { nextTick } from 'vue'

// 详情页字段更新与层级派生回填：
//   - service_module_id → 回填 domain / sub_domain
//   - sub_domain_id / source_bo_id / target_bo_id 等 tree picker 入口 → 回填祖先字段
//   - out-mapping 自动带出字段
export function useHierarchyFieldSync({ props, data, isSyncingDerived }) {
  function handleFieldUpdate({ key, value }) {
    if (data.value) {
      data.value = { ...data.value, [key]: value }
    }
    // [R23 2026-07-24] service_module_id 变化 → 自动回填 domain_id / sub_domain_id
    //   业务背景: 详情页服务模块是唯一可选字段, 领域/子领域作为派生 readonly 展示
    if (key === 'service_module_id' && value && value !== '') {
      syncDerivedHierarchyFields(value)
    } else if (key === 'service_module_id' && (!value || value === '')) {
      clearDerivedHierarchyFields()
    }
    // [R21 2026-07-24] tree picker 层级入口字段: 选择后自动回填祖先字段
    //   sub_domain_id (service_module 详情页) → 回填 domain_id
    //   source_bo_id (relationship 详情页) → 回填 source_service_module_id / source_sub_domain_id / source_domain_id
    //   target_bo_id (relationship 详情页) → 回填 target_service_module_id / target_sub_domain_id / target_domain_id
    else if ((key === 'sub_domain_id' || key === 'source_bo_id' || key === 'target_bo_id') && value && value !== '') {
      syncHierarchyAncestors(key, value)
    } else if ((key === 'sub_domain_id' || key === 'source_bo_id' || key === 'target_bo_id') && (!value || value === '')) {
      clearHierarchyAncestors(key)
    }
  }

  // [R27 2026-07-24] out-mapping 处理 (例如: 选服务模块时自动带出 code 字段)
  function handleOutMapping(updates) {
    console.debug('[R27 out-mapping]', updates)
    if (!data.value || !updates) return
    // 检查 out-mapping 后的值是否与当前 data 一致, 避免无限循环
    let changed = false
    const newData = { ...data.value }
    for (const [k, v] of Object.entries(updates)) {
      if (newData[k] !== v) {
        newData[k] = v
        changed = true
      }
    }
    if (changed) {
      data.value = newData
    }
  }

  // [R23 2026-07-24] 从 service_module 的 resolve 响应中拿 ancestor_ids,
  //   回填到 domain_id / sub_domain_id (并同步 _display, 保持 UI 显示文本)
  //   数据源: 后端 /api/v2/value-help/bo/service_module/resolve?value=xxx
  //   响应: { value, display, code, ancestor_path, ancestor_ids: { sub_domain, domain, version } }
  async function syncDerivedHierarchyFields(serviceModuleId) {
    // [R25 2026-07-24] 设置标志: 阻止 watchParentChanges 在此期间清空下游字段
    isSyncingDerived.value = true
    try {
      const resp = await fetch(
        `/api/v2/value-help/bo/service_module/resolve?value=${encodeURIComponent(serviceModuleId)}`,
        { credentials: 'include' }
      )
      if (!resp.ok) {
        console.warn('[R23 sync] resolve failed status=', resp.status)
        return
      }
      const json = await resp.json()
      if (!json.success || !json.data) return
      const ids = json.data.ancestor_ids || {}
      const names = json.data.ancestor_names || {}
      const display = json.data.display || ''
      const code = json.data.code || ''
      if (!data.value) {
        console.warn('[R23 sync] data.value is null, abort')
        return
      }
      const updates = { ...data.value }
      let changed = false
      // service_module 自身: 同步 display 字段
      updates.service_module_name = display
      updates.service_module_code = code
      updates.service_module_id_display = code ? `${code} - ${display}` : display
      changed = true
      // [R24 2026-07-24] 派生字段: 一次性从 ancestor_names 拿 display (避免多次异步 resolve)
      if (ids.sub_domain != null && updates.sub_domain_id !== ids.sub_domain) {
        updates.sub_domain_id = ids.sub_domain
        updates.sub_domain_id_display = names.sub_domain || `#${ids.sub_domain}`
        changed = true
      }
      if (ids.domain != null && updates.domain_id !== ids.domain) {
        updates.domain_id = ids.domain
        updates.domain_id_display = names.domain || `#${ids.domain}`
        changed = true
      }
      if (changed) {
        data.value = updates
      }
      // [R25] 等待 watch flush 完成后再清除标志, 防止异步 watch 在此之后触发清空
      await nextTick()
    } catch (e) {
      // 静默失败: 用户已经看到 service_module 选中, 不强制打断
      console.warn('[DetailPage] syncDerivedHierarchyFields failed:', e)
    } finally {
      isSyncingDerived.value = false
    }
  }

  function clearDerivedHierarchyFields() {
    if (!data.value) return
    data.value = {
      ...data.value,
      domain_id: null,
      sub_domain_id: null,
      domain_id_display: '',
      sub_domain_id_display: '',
    }
  }

  // [R21 2026-07-24] tree picker 层级入口字段的祖先回填映射
  //   key → { target_bo, prefix, fields: [{id_field, display_field, ancestor_key}] }
  //   target_bo: 用于调用 resolve API 的维度名
  //   prefix: relationship 双端字段前缀 (source/target), 单端为空
  //   fields: 需要回填的祖先字段列表 (id_field = 数据字段, display_field = 展示字段, ancestor_key = ancestor_ids 中的 key)
  const HIERARCHY_ENTRY_MAP = {
    sub_domain_id: {
      target_bo: 'sub_domain',
      prefix: '',
      fields: [
        { id_field: 'domain_id', display_field: 'domain_id_display', ancestor_key: 'domain' },
      ],
    },
    source_bo_id: {
      target_bo: 'business_object',
      prefix: 'source_',
      fields: [
        { id_field: 'source_service_module_id', display_field: 'source_service_module_id_display', ancestor_key: 'service_module' },
        { id_field: 'source_sub_domain_id', display_field: 'source_sub_domain_id_display', ancestor_key: 'sub_domain' },
        { id_field: 'source_domain_id', display_field: 'source_domain_id_display', ancestor_key: 'domain' },
      ],
    },
    target_bo_id: {
      target_bo: 'business_object',
      prefix: 'target_',
      fields: [
        { id_field: 'target_service_module_id', display_field: 'target_service_module_id_display', ancestor_key: 'service_module' },
        { id_field: 'target_sub_domain_id', display_field: 'target_sub_domain_id_display', ancestor_key: 'sub_domain' },
        { id_field: 'target_domain_id', display_field: 'target_domain_id_display', ancestor_key: 'domain' },
      ],
    },
  }

  // [R21 2026-07-24] tree picker 选择后, 从后端 resolve 获取 ancestor_ids 并回填祖先字段
  //   复用 /api/v2/value-help/bo/{target_bo}/resolve?value={id} 接口
  //   响应: { value, display, code, ancestor_path, ancestor_ids: {domain, sub_domain, service_module, ...}, ancestor_names: {...} }
  async function syncHierarchyAncestors(entryKey, entryValue) {
    const config = HIERARCHY_ENTRY_MAP[entryKey]
    if (!config) return
    isSyncingDerived.value = true
    try {
      const resp = await fetch(
        `/api/v2/value-help/bo/${config.target_bo}/resolve?value=${encodeURIComponent(entryValue)}`,
        { credentials: 'include' }
      )
      if (!resp.ok) {
        console.warn(`[R21 sync] resolve failed status=${resp.status} for ${entryKey}`)
        return
      }
      const json = await resp.json()
      if (!json.success || !json.data) return
      const ids = json.data.ancestor_ids || {}
      const names = json.data.ancestor_names || {}
      if (!data.value) return
      const updates = { ...data.value }
      let changed = false
      for (const f of config.fields) {
        const ancestorId = ids[f.ancestor_key]
        if (ancestorId != null && updates[f.id_field] !== ancestorId) {
          updates[f.id_field] = ancestorId
          updates[f.display_field] = names[f.ancestor_key] || `#${ancestorId}`
          changed = true
        }
      }
      if (changed) {
        data.value = updates
      }
      await nextTick()
    } catch (e) {
      console.warn(`[R21 sync] syncHierarchyAncestors failed for ${entryKey}:`, e)
    } finally {
      isSyncingDerived.value = false
    }
  }

  // [R21 2026-07-24] tree picker 清空后, 清除关联的祖先字段
  function clearHierarchyAncestors(entryKey) {
    const config = HIERARCHY_ENTRY_MAP[entryKey]
    if (!config || !data.value) return
    const updates = { ...data.value }
    for (const f of config.fields) {
      updates[f.id_field] = null
      updates[f.display_field] = ''
    }
    data.value = updates
  }

  function handleFieldDisplayUpdate({ key, displayValue }) {
    // 同步更新 _display 字段，让 ValueHelpField 在重新挂载时能拿到正确的 initial_options
    if (data.value) {
      data.value = { ...data.value, [`${key}_display`]: displayValue }
    }
  }

  return { handleFieldUpdate, handleOutMapping, handleFieldDisplayUpdate }
}