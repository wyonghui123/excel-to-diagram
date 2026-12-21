export function buildDetailFieldDefs({ entityMeta, effectiveMode, id, runtimeReadonly = {}, runtimeHints = {} }) {
  if (!entityMeta?.fields) return {}
  const defs = {}
  const isAddMode = effectiveMode === 'add' || id === 'new'
  
  for (const f of entityMeta.fields) {
    if (f.visible === false) continue
    if (f.ui?.visible === false) continue
    if (f.hidden_in_detail && !isAddMode) continue
    if (f.hidden_in_form && isAddMode) continue
    
    const semantics = f.semantics || {}
    // parent_key（自引用外键）允许用户修改（可重新指定父组），不应被视作 immutable。
    const isImmutable = semantics.immutable === true || f.immutable === true
    const isReadonlyAlways = semantics.readonly_always === true
    const isBusinessKey = semantics.business_key === true
    const isComputed = f.computed === true
    const backendNotEditable = f.editable === false
    const backendReadonly = f.readonly === true
    const uiEditable = f.ui?.editable
    
    // 可编辑性求交：后端字段声明（editable/readonly/semantics）∩ 通用展示规则。
    // 注意：这里只做「字段级通用只读规则」，不承载字段级策略（如按角色/状态的
    // field_policies，由后端下发、useFieldPolicy 消费）；不要把业务策略加到这里。
    // [OM-UI-P3 2026-12-19] 运行时开关绑定只读（hint 来自页面声明，缺省无影响）
    const runtimeHint = runtimeReadonly && Object.prototype.hasOwnProperty.call(runtimeReadonly, f.id)
      ? runtimeReadonly[f.id]
      : undefined
    const runtimeForcedReadonly = runtimeHint !== undefined && runtimeHint !== false

    const fieldEditable = uiEditable !== false 
      && f.id !== 'id' 
      && !backendNotEditable
      && !(isBusinessKey && !isAddMode)
      && !isComputed
      && !runtimeForcedReadonly
    
    const fieldReadonly = isReadonlyAlways
      || backendReadonly
      || uiEditable === false
      || (isBusinessKey && !isAddMode)
      || isComputed
      || f.id.toLowerCase() === 'type'
      // [R21 2026-07-24] 元模型驱动: 有 derived_from 或 readonly_always 的字段始终 readonly
      //   覆盖所有 BO: business_object / service_module / relationship
      || (f.semantics?.readonly_always === true)
      || (f.semantics?.derived_from)
      || runtimeForcedReadonly
    
    let valueHelp = f.value_help
    if (!valueHelp && f.ui?.relation) {
      valueHelp = {
        source: {
          type: 'bo',
          target_bo: f.ui.relation,
          value_field: 'id',
          display_field: f.ui.display_field || 'name'
        }
      }
    }

    // [V1.2.0 2026-06-15] 透传 dual_mode 标志
    // YAML 示例:
    //   value_help:
    //     source: { type: bo, target_bo: business_object, ... }
    //     dual_mode: true            # ← 加这一行启用 BoSelectorDualMode
    // 或 ui.relation 路径:
    //   ui:
    //     relation: business_object
    //     dual_mode: true
    if (valueHelp && f.value_help?.dual_mode === true) {
      valueHelp = { ...valueHelp, dual_mode: true }
    } else if (valueHelp && f.ui?.dual_mode === true) {
      valueHelp = { ...valueHelp, dual_mode: true }
    }

    defs[f.id] = {
      label: f.name || f.id,
      type: f.type || 'text',
      widget: f.ui?.widget || undefined,
      required: f.required === true,
      editable: fieldEditable,
      readonly: fieldReadonly,
      readonlyHint: typeof runtimeHint === 'string'
        ? runtimeHint
        : String((runtimeHints && runtimeHints[f.id]) || ''),
      immutable: isImmutable && !isAddMode,
      placeholder: f.ui?.placeholder || '',
      options: f.enum_values || f.options || undefined,
      valueHelp,
      // [FIX 2026-06-16] 把 business_key 透传给 fieldDefs，让 ObjectPageField
      //   在 view 模式下能给业务键(主key) 加橙色高亮 (YonDesign primary)
      business_key: isBusinessKey,
      // [R27 2026-07-24] 透传 semantics, 让 ObjectPageField 能识别 derived_from / readonly_always
      //   业务背景: 详情页层级字段 (domain_id / sub_domain_id) 由 service_module_id 反推,
      //   ObjectPageField.isFieldReadonly 需要通过 derived_from 判定 readonly
      semantics
    }
  }
  return defs
}
