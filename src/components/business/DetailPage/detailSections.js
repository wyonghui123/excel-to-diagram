export function buildDetailSections({ entityMeta, effectiveMode, id, internalEditing, data, hasAuditAspect, isSystemField, authStore }) {
  const sections = []

  const isAddMode = effectiveMode === 'add' || id === 'new'
  const isEditing = internalEditing || isAddMode
  const allFields = entityMeta?.fields || []
  const fieldMetaMap = {}
  allFields.forEach(f => { fieldMetaMap[f.id] = f })

  const virtualFieldDisplayNameMap = {}
  for (const f of allFields) {
    if (f.storage === 'virtual' && f.id.endsWith('_id')) {
      const nameField = f.id.replace(/_id$/, '_name')
      if (fieldMetaMap[nameField]) {
        virtualFieldDisplayNameMap[f.id] = nameField
      }
    }
  }

  function adaptFieldForMode(fieldId) {
    if (!isEditing && virtualFieldDisplayNameMap[fieldId]) {
      return virtualFieldDisplayNameMap[fieldId]
    }
    return fieldId
  }

  function adaptFieldsForMode(fields) {
    return (fields || []).map(adaptFieldForMode)
  }

  function shouldShowField(fieldId) {
    const f = fieldMetaMap[fieldId]
    if (!f) return true
    if (f.visible === false || f.ui?.visible === false) return false
    if (f.hidden_in_detail && !isAddMode) return false
    if (f.hidden_in_form && isAddMode) return false
    if (isAddMode) {
      const semantics = f.semantics || {}
      const isSystem = semantics.system_field === true || f.system_field === true
      if (isSystem || isSystemField(f.id)) return false
      const semanticsType = (semantics.type || '').toLowerCase()
      if (semanticsType === 'audit' || semanticsType === 'system') return false
    }
    return true
  }

  function filterFields(fields) {
    return (fields || []).filter(shouldShowField)
  }

  const formConfig = entityMeta?.ui_view_config?.form
  const formSections = formConfig?.sections || []

  if (formSections.length > 0) {
    for (const section of formSections) {
      // [FIX BUG-UI-CONFIG 2026-10-11] form.sections 存在两种字段承载结构:
      //   1) section.columns[].fields  —— yaml 显式声明 form 时由 schema_loader 生成
      //   2) section.fields            —— view_config_service 兜底推导时生成
      //   原实现只认 (1), 遇到 (2) 时 columns 为空数组 → 整个 section 被 continue 跳过。
      //   判定改为「columns 里能否取到字段」, 取不到则回落 section.fields。
      const columnFields = (section.columns || []).map(c => filterFields(c.fields || []))
      const hasFieldsInColumns = columnFields.some(fs => fs.length > 0)

      if (hasFieldsInColumns) {
        const fieldGroups = []
        for (let i = 0; i < section.columns.length; i++) {
          const filteredFields = adaptFieldsForMode(columnFields[i])
          if (filteredFields.length === 0) continue
          fieldGroups.push({
            title: section.columns[i].title || '',
            layout: 'grid-2',
            fields: filteredFields
          })
        }
        if (fieldGroups.length === 0) continue
        sections.push({
          key: section.title || 'form',
          label: section.title || '表单',
          icon: 'info',
          type: 'standard',
          display: 'always',
          fieldGroups
        })
      } else {
        const filteredFields = adaptFieldsForMode(filterFields(section.fields || []))
        if (filteredFields.length === 0) continue
        sections.push({
          key: section.title || 'form',
          label: section.title || '表单',
          icon: 'info',
          type: 'standard',
          display: 'always',
          fieldGroups: [{
            title: '',
            layout: section.layout || 'grid-2',
            fields: filteredFields
          }]
        })
      }
    }
  }

  const detailConfig = entityMeta?.ui_view_config?.detail
  const facets = detailConfig?.facets || []
  const tabs = detailConfig?.tabs || []
  const entityAssociations = entityMeta?.associations || []

  console.debug('[DetailPage] computedSections:', {
    entityAssociations,
    tabs: tabs.length,
    associationsKeys: Object.keys(entityAssociations)
  })

  function isCollectionAssociation(assocName) {
    if (assocName === 'annotation') {
      return true
    }
    const assoc = entityAssociations.find(a => a.name === assocName || a.target === assocName || a.target_type === assocName)
    console.debug('[DetailPage] isCollectionAssociation:', assocName, 'found:', !!assoc, 'assoc:', assoc)
    if (!assoc) return false
    return assoc.type === 'one_to_many' || assoc.type === 'many_to_many' || assoc.type === 'merged_one_to_many' || assoc.type === 'parent_child' || assoc.type === 'reverse_many_to_many'
  }

  function shouldShowAssociation(tab) {
    if (!isEditing) {
      return true
    }
    const assocName = tab.association || tab.id || ''
    const assocDef = entityAssociations.find(a => a.name === assocName)
    if (tab.readonly || assocDef?.readonly) {
      return true
    }
    return false
  }

  // [B 2026-10-23] 分区条件显示：按父行字段值过滤 facet。
  //   场景：party_relation「一实例一角色」—— role 是唯一键四元组的一部分，
  //   role='customer' 的关系只可能挂客户档案，故客户/供应商档案两个分区必须互斥渲染。
  //   此前解析器无条件下发全部 facet，UI 因此能表达 DB 模型禁止的状态。
  //   equals：单值相等；in：多值命中；无 field 视为无条件（全部显示）。
  function matchesVisibleWhen(facet) {
    const cond = facet?.visibleWhen
    if (!cond || !cond.field) return true
    const cur = data?.[cond.field]
    if (cur === undefined || cur === null || cur === '') return false
    if (cond.equals !== undefined) return String(cur) === String(cond.equals)
    if (Array.isArray(cond.in)) return cond.in.map(String).includes(String(cur))
    return true
  }

  function getAssociationType(assocName) {
    const assoc = entityAssociations.find(a => a.name === assocName)
    return assoc?.type || null
  }

  // [CAP-27 2026-11-30] 活动时间线分区映射：tabs 与 facets 共用一份，避免两处漂移。
  //   defaults 仅提供各分支的历史缺省（key / 标题 / 展示方式），不改变既有输出。
  function pushActivityTimelineSection(item, defaults) {
    const opts = defaults || {}
    sections.push({
      key: item.id || opts.key || 'history',
      label: item.label || item.title || opts.label || '留言与待办',
      icon: item.icon || 'history',
      type: 'association',
      association: 'activity_timeline',
      assocName: 'activity_timeline',
      customFetcher: 'activity_timeline',
      props: item.props || {},
      readonly: true,
      display: item.display || opts.display || 'always',
      pageSize: 20
    })
  }

  if (tabs.length > 0) {
    for (const tab of tabs) {
      if (tab.type === 'fields' || (!tab.type && tab.fields)) {
        if (isEditing || formSections.length > 0) continue
        sections.push({
          key: tab.id || 'basic',
          label: tab.label || '基本信息',
          icon: tab.icon || 'info',
          type: 'standard',
          fieldGroups: [{
            title: tab.label || '基本信息',
            layout: 'grid-2',
            fields: filterFields(tab.fields)
          }]
        })
      } else if (tab.type === 'association') {
        if (!shouldShowAssociation(tab)) {
          console.debug('[DetailPage] Skipping association tab:', tab.association, '(editing mode)')
          continue
        }
        // [自定义取数器 2026-10-21] 与下方 facets 分支同款放行：带 customFetcher 的 tab
        //   取数由 AssociationSection 的自定义分支接管，不经平台关联端点，故不要求
        //   在 associations 里声明集合类型（org → party_relation 即此场景：
        //   party_relations 存的是 party1_id（parties.id），没有 org_id 列可过滤）。
        if (!tab.customFetcher && !isCollectionAssociation(tab.association)) {
          continue
        }
        const assocDef = entityAssociations.find(a => a.name === tab.association)
        console.debug('[DetailPage] Creating association section:', tab.association, 'assocDef:', assocDef)
        // [FIX 2026-06-09] readonly 时强制把 unassign/assign 移除,
        // 只保留 list（防止下游 manyToManyRowActions 锛宑hecked in section.readonly
        // 解析失败后仍彻底出"移除"按钮）。
        // [入口 2026-10-22] 另保留显式声明的 create（组织「往来关系」分区是只读行 +
        //   只提供新建入口的场景）；默认动作集里不含 create，故不放开 assign/unassign。
        const isAssocReadonly = !!(tab.readonly || assocDef?.readonly)
        const safeActions = isAssocReadonly
          ? (tab.actions || ['list']).filter(a => {
              const key = typeof a === 'string' ? a : (a.key || a.id)
              return key === 'list' || key === 'create'
            })
          : (tab.actions || ['assign', 'unassign', 'list'])
        sections.push({
          key: tab.id || tab.association,
          label: tab.label || tab.association,
          icon: tab.icon || 'link',
          type: 'association',
          association: assocDef?.target_type || assocDef?.target_entity || tab.association || '',
          assocName: tab.association,
          assocType: assocDef?.type,
          pageSize: tab.pageSize || 20,
          display: tab.display || 'inline',
          actions: safeActions,
          readonly: isAssocReadonly,
          // [K10a 2026-11-20] 通用读模型配置透传给分区（任务范围 / 关系声明）
          tasksConfig: tab.tasks_config || null,
          relationConfig: tab.relation_config || null,
          customFetcher: tab.customFetcher || assocDef?.customFetcher || null
        })
      } else if (tab.type === 'history') {
        sections.push({
          key: tab.id || 'audit-log',
          label: tab.label || '操作日志',
          icon: tab.icon || 'history',
          type: 'history'
        })
      } else if (tab.type === 'stage_indicator') {
        // [K10e 2026-11-20] 通用阶段步进：阶段数据由后端 detail 注入 stage_info
        sections.push({
          key: tab.id || 'stage',
          label: tab.label || '阶段',
          icon: tab.icon || 'flow',
          type: 'association',
          association: 'stage_indicator',
          assocName: 'stage_indicator',
          customFetcher: 'stage_indicator',
          props: tab.props || {},
          readonly: true,
          display: 'always',
          pageSize: 1
        })
      } else if (tab.type === 'activity_timeline') {
        // [K10e 2026-11-20] 通用活动时间线：审计 + 任务事件
        pushActivityTimelineSection(tab, {
          key: 'history', label: '历史', display: 'always'
        })
      } else if (tab.type === 'fieldGroup') {
        if (isEditing || formSections.length > 0) continue
        sections.push({
          key: tab.id || tab.title,
          label: tab.label || tab.title,
          icon: tab.icon || 'info',
          type: 'standard',
          fieldGroups: [{
            title: tab.title || tab.label,
            layout: 'grid-2',
            fields: filterFields(tab.fields)
          }]
        })
      } else if (tab.type === 'readonly_aggregate') {
        const rawProps = tab.props || {}
        const paramsFromContext = tab.params_from_context || rawProps.params_from_context || null
        // [OM-UI-P2] 口径/来源追溯展示声明（未声明时 traceSpec 不出现，旧分区输出不变）
        const traceSpec = tab.trace_spec || rawProps.trace_spec || null
        sections.push({
          key: tab.id || 'permission_preview',
          label: tab.label || '权限预览',
          icon: tab.icon || 'lock',
          type: 'readonly_aggregate',
          props: {
            ...rawProps,
            endpoint: (tab.endpoint || rawProps.endpoint || '').replace('{id}', String(id)),
            ...(paramsFromContext ? { paramsFromContext } : {}),
            ...(traceSpec ? { traceSpec } : {})
          }
        })
      } else if (tab.type === 'remote_tree') {
        // [OM-UI-P2] 通用远程只读树分区（服务端树，按 as_of 等上下文只读展示；不可勾选）
        const rawProps = tab.props || {}
        const pick = (directKey, propKey) => (
          tab[directKey] !== undefined ? tab[directKey] : rawProps[propKey]
        )
        const rawQuery = pick('query', 'query') || {}
        const interpolatedQuery = {}
        for (const [k, v] of Object.entries(rawQuery)) {
          interpolatedQuery[k] = (typeof v === 'string' && v.includes('{id}'))
            ? v.replace(/\{id\}/g, String(id))
            : v
        }
        const source = {
          treeEndpoint: tab.endpoint || rawProps.endpoint || '',
          method: String(pick('method', 'method') || 'get').toLowerCase(),
          queryParams: interpolatedQuery,
          nodeIdField: pick('node_id_field', 'node_id_field') || 'id',
          labelField: pick('label_field', 'label_field') || 'name',
          codeField: pick('code_field', 'code_field') || 'code',
          parentField: pick('parent_field', 'parent_field') || 'parent_id',
          searchParam: pick('search_param', 'search_param') || '',
          rootParam: pick('root_param', 'root_param') || '',
          searchPlaceholder: pick('search_placeholder', 'search_placeholder') || '',
          emptyText: pick('empty_text', 'empty_text') || '暂无数据'
        }
        const paramsFromContext = tab.params_from_context || rawProps.params_from_context || null
        sections.push({
          key: tab.id || 'remote_tree',
          label: tab.label || tab.id || '树',
          icon: tab.icon || 'tree',
          type: 'remote_tree',
          display: tab.display || 'always',
          props: {
            source,
            scopeKey: tab.id || 'remote_tree',
            readonly: true,
            selectable: false,
            ...(paramsFromContext ? { paramsFromContext } : {})
          }
        })
      } else if (tab.type === 'remote_table') {
        // [OM-UI-P0 2026-12-19] 通用远程只读表格分区：接口/参数/列全部声明在 YAML，
        //   loader 把 query/params_from_context/row_key/columns/empty_text 收入 props（旧对象零新增 key）。
        const rawProps = tab.props || {}
        const pick = (directKey, propKey) => (
          tab[directKey] !== undefined ? tab[directKey] : rawProps[propKey]
        )
        const remoteProps = {
          ...rawProps,
          endpoint: tab.endpoint || rawProps.endpoint || '',
          query: pick('query', 'query') || {},
          paramsFromContext: tab.params_from_context || rawProps.params_from_context || null,
          rowKey: pick('row_key', 'row_key') || 'id',
          columns: pick('columns', 'columns') || [],
          emptyText: pick('empty_text', 'empty_text') || '暂无数据',
          // [OM-UI-P2 2026-12-19] 行/区声明式动作（复用 input_fields/confirm_message）
          actions: tab.actions || rawProps.actions || [],
          readonly: !!(tab.readonly || rawProps.readonly)
        }
        sections.push({
          key: tab.id || 'remote_table',
          label: tab.label || tab.id || '列表',
          icon: tab.icon || 'list',
          type: 'remote_table',
          display: tab.display || 'always',
          props: remoteProps
        })
      } else if (tab.type === 'custom') {
        sections.push({
          key: tab.id || 'custom',
          label: tab.label || '自定义',
          icon: tab.icon || 'settings',
          type: 'custom'
        })
      } else if (['case_messages', 'kb_feedback', 'case_evidence', 'case_knowledge'].includes(tab.type)) {
        // [B6-T6/T8 2026-12-15][售后 T10 2026-12-18] 通用对象自定义面板：
        // 由 ui_view_config tab 声明，DetailPageContent 按 section-panel 渲染对应通用组件；
        // tab.props 透传接口路径 / 目标类型等配置，组件不硬编码业务端点。
        const panelIcons = {
          case_messages: 'chat',
          kb_feedback: 'feedback',
          case_evidence: 'file',
          case_knowledge: 'feedback'
        }
        sections.push({
          key: tab.id || tab.type,
          label: tab.label || '',
          icon: tab.icon || panelIcons[tab.type] || 'info',
          type: 'custom',
          panelType: tab.type,
          props: tab.props || {},
          display: 'always'
        })
      }
    }
  } else if (facets.length > 0) {
    const basicFieldGroups = facets
      .filter(f => f.type === 'fieldGroup')
      .map(f => ({
        title: f.title,
        layout: 'grid-2',
        fields: filterFields(f.fields)
      }))

    if (basicFieldGroups.length > 0 && !isEditing && formSections.length === 0) {
      sections.push({
        key: 'basic',
        label: '基本信息',
        icon: 'info',
        type: 'standard',
        display: 'always',
        fieldGroups: basicFieldGroups
      })
    }

    facets
      .filter(f => f.type === 'association')
      .forEach(f => {
        const assocName = f.association || f.id || f.title
        // [B 2026-10-23] 先按父行字段值做条件过滤（如 role 决定展示客户档案还是供应商档案）
        if (!matchesVisibleWhen(f)) return
        // [自定义取数器 2026-10-17] 带 customFetcher 的分区不要求平台 association 定义。
        //   原闸门只认 isCollectionAssociation（须在 associations 声明且 type 属集合类型），
        //   但这类分区的取数完全由 AssociationSection 的自定义分支接管，与平台关联端点无关：
        //   关联端点的过滤列写死 `{父}_id`，对「父对象不是该外键前缀」的场景（如 party →
        //   party_relation 的两侧列 party1_id/party2_id）根本不适用。
        //   放行条件：自定义取数器 → 只要编辑态可见性通过即可；否则仍走原两道闸门。
        if (f.customFetcher) {
          if (!shouldShowAssociation(f)) return
        } else if (!isCollectionAssociation(assocName) || !shouldShowAssociation(f)) {
          return
        }
        const assocDef = entityAssociations.find(a => a.name === assocName)
        sections.push({
          key: f.id || f.title || f.association,
          label: f.label || f.title || f.association,
          icon: 'link',
          type: 'association',
          association: assocDef?.target_type || assocDef?.target_entity || assocName || '',
          assocName: assocName,
          assocType: assocDef?.type,
          pageSize: f.pageSize || 20,
          display: f.display || 'inline',
          actions: f.actions || ['assign', 'unassign', 'list'],
          readonly: f.readonly || assocDef?.readonly || false,
          customFetcher: f.customFetcher || assocDef?.customFetcher || null,
          // [K10a 2026-11-20] 通用读模型配置（详情 facets 分支）
          tasksConfig: f.tasks_config || null,
          relationConfig: f.relation_config || null,
          // [B 2026-10-23] 1:1 明细面（如 party_relation 的客户/供应商档案）：
          //   渲染内联字段组表单，不渲染表格。默认 'many' 保持既有集合分区行为不变。
          cardinality: f.cardinality || 'many'
        })
      })

    facets
      .filter(f => f.type === 'history')
      .forEach(f => {
        sections.push({
          key: f.id || 'audit-log',
          label: f.label || '操作日志',
          icon: 'history',
          type: 'history'
        })
      })

    // [CAP-27 2026-11-30] 单据留言与待办：facets 分支（销售订单无 tabs），与 tabs 分支同构
    facets
      .filter(f => f.type === 'activity_timeline')
      .forEach(f => pushActivityTimelineSection(f, {
        key: 'activity', label: '留言与待办', display: 'inline'
      }))
  } else {
    const visibleFields = (entityMeta?.fields || [])
      .filter(f => f.ui?.visible !== false && f.id !== 'id')
      .map(f => f.id)

    if (visibleFields.length > 0 && !isEditing) {
      const groups = []
      const chunkSize = 4
      for (let i = 0; i < visibleFields.length; i += chunkSize) {
        groups.push({
          title: i === 0 ? '基本信息' : `信息 (${i + 1})`,
          layout: 'grid-2',
          fields: visibleFields.slice(i, i + chunkSize)
        })
      }
      sections.push({
        key: 'basic',
        label: '基本信息',
        icon: 'info',
        type: 'standard',
        fieldGroups: groups
      })
    }
  }

  // [9.13.4.1 单据侧只读审批投影 2026-11-16] 位置 = ObjectPage 顶部状态区
  //   （基本信息之后、子表与规则推导之前）；由 BO YAML 的
  //   ui_view_config.detail.approval_progress 声明，未声明的 BO 零影响。
  //   只读：不做单据页决策（D-AP-16），决策入口仍在任务抽屉。
  const approvalSection = detailConfig?.approval_progress
  if (approvalSection?.enabled && !isAddMode) {
    sections.push({
      key: 'approval_progress',
      label: approvalSection.label || '审批进度',
      icon: 'check',
      type: 'association',
      association: 'approval_progress',
      assocName: 'approval_progress',
      customFetcher: 'approval_progress',
      readonly: true,
      display: 'always',
      pageSize: 1
    })
  }

  // [K10e 2026-11-20] 来源对象反向「相关案例」：由 ui_view_config.detail.related_cases 声明；
  //   取数走通用 object_relations 端点，未声明的 BO 零影响。
  const relatedCasesSection = detailConfig?.related_cases
  if (relatedCasesSection?.enabled && !isAddMode) {
    const rcConfig = relatedCasesSection.relation_config?.related_cases || {}
    sections.push({
      key: 'related_cases',
      label: relatedCasesSection.label || '相关案例',
      icon: 'link',
      type: 'association',
      association: 'related_cases',
      assocName: 'related_cases',
      customFetcher: 'object_relations',
      relationConfig: {
        related_cases: {
          object: rcConfig.object || 'case',
          source_type_field: rcConfig.source_type_field || 'source_object_type',
          source_id_field: rcConfig.source_id_field || 'source_object_id',
          label: relatedCasesSection.label || '相关案例',
          limit: rcConfig.limit || 20
        }
      },
      readonly: true,
      display: 'always',
      pageSize: rcConfig.limit || 10
    })
  }

  // [设备在保 P2-16 2026-12-20] 在保只读提示区：由 ui_view_config.detail.warranty_hint
  //   声明驱动（仅 equipment / work_order / case 开启），前端不维护对象类型白名单。
  const warrantyHint = detailConfig?.warranty_hint
  if (warrantyHint?.enabled && !isAddMode) {
    sections.push({
      key: 'warranty_hint',
      label: warrantyHint.label || '在保信息',
      icon: warrantyHint.icon || 'info',
      type: 'custom',
      panelType: 'warranty_hint',
      display: 'always'
    })
  }

  const childSections = entityMeta?.ui_view_config?.child_sections || []
  for (const cs of childSections) {
    if (cs.child_object === 'annotation') {
      if (isAddMode) continue
      sections.push({
        key: 'annotation',
        label: cs.title || '备注信息',
        icon: 'note',
        type: 'annotation',
        association: 'annotation',
        assocName: 'annotation',
        assocType: 'annotation',
        pageSize: cs.pageSize || 10,
        display: cs.display || 'expandable',
        columns: cs.columns || [],
        actions: cs.actions || ['create', 'edit', 'delete'],
        defaultSort: cs.defaultSort || null,
        readonly: false
      })
    } else if (isCollectionAssociation(cs.child_object)) {
      const assocDef = entityAssociations.find(a =>
        a.name === cs.child_object || a.target === cs.child_object || a.target_type === cs.child_object
      )
      sections.push({
        key: cs.child_object,
        label: cs.title || cs.child_object,
        icon: 'list',
        type: 'association',
        association: assocDef?.target_type || assocDef?.target_entity || cs.child_object || '',
        assocName: cs.child_object,
        assocType: assocDef?.type || 'parent_child',
        pageSize: cs.pageSize || 20,
        display: cs.display || 'always',
        actions: cs.actions || ['assign', 'unassign', 'list'],
        readonly: cs.readonly || assocDef?.readonly || false,
        useMetaList: cs.useMetaList !== undefined ? cs.useMetaList : false,
        enableDetail: cs.enableDetail !== undefined ? cs.enableDetail : true,
        enableAutoCrud: cs.enableAutoCrud !== undefined ? cs.enableAutoCrud : false,
        rowMutability: cs.rowMutability || 'fullEditable',
        extraRowActions: cs.extraRowActions || null,
        parentKeyField: cs.parent_key_field || '',
        parentValueField: cs.parent_value_field || '',
        parentFilterValue: cs.parent_value_field
          ? (data?.[cs.parent_value_field] ?? null)
          : null
      })
    } else if (cs.child_object) {
      sections.push({
        key: cs.child_object,
        label: cs.title || cs.child_object,
        icon: 'list',
        type: 'association',
        association: cs.child_object,
        assocName: cs.child_object,
        assocType: 'parent_child',
        pageSize: cs.pageSize || 20,
        display: cs.display || 'always',
        actions: cs.actions || ['create', 'edit', 'delete'],
        readonly: cs.readonly || false,
        useMetaList: cs.useMetaList !== undefined ? cs.useMetaList : false,
        enableDetail: cs.enableDetail !== undefined ? cs.enableDetail : true,
        enableAutoCrud: cs.enableAutoCrud !== undefined ? cs.enableAutoCrud : false,
        rowMutability: cs.rowMutability || 'fullEditable',
        inlineEdit: cs.inlineEdit || null,
        columns: cs.columns || null,
        extraRowActions: cs.extraRowActions || null,
        parentKeyField: cs.parent_key_field || '',
        parentValueField: cs.parent_value_field || '',
        parentFilterValue: cs.parent_value_field
          ? (data?.[cs.parent_value_field] ?? null)
          : null
      })
    }
  }

  // [v1.7 2026-11-07] 规则推导分区：由 BO YAML 的 ui_view_config.detail.rule_trace 声明，
  //   无权限时不显示分区（权限码缺省 rule_center:trace）。
  const traceSection = detailConfig?.rule_trace
  if (traceSection?.enabled && !isAddMode) {
    const tracePermission = traceSection.permission || 'rule_center:trace'
    if (authStore.hasPermission(tracePermission)) {
      sections.push({
        key: 'rule_trace',
        label: traceSection.label || '规则推导',
        icon: 'rule',
        type: 'custom',
        display: 'always'
      })
    }
  }

  // [金额回溯 2026-11-13] 金额分解分区：由 BO YAML 的 ui_view_config.detail.amount_trace 声明；
  //   与 rule_trace 同构，无权限不渲染（权限码缺省 amount:trace）。
  const amountSection = detailConfig?.amount_trace
  if (amountSection?.enabled && !isAddMode) {
    const amountPermission = amountSection.permission || 'amount:trace'
    if (authStore.hasPermission(amountPermission)) {
      sections.push({
        key: 'amount_trace',
        label: amountSection.label || '金额回溯',
        icon: 'money',
        type: 'custom',
        display: 'always'
      })
    }
  }

  // [平台附件 2026-11-13] 附件分区：平台级能力，默认对所有可读对象开放；
  //   如对象 YAML 的 ui_view_config.detail.attachments.enabled === false 则关闭。
  if (!isAddMode && detailConfig?.attachments?.enabled !== false) {
    sections.push({
      key: 'attachments',
      label: detailConfig?.attachments?.label || '附件',
      icon: 'file',
      type: 'attachment',
      display: 'always'
    })
  }

  if (hasAuditAspect && !sections.some(s => s.type === 'history') && !isAddMode) {
    sections.push({
      key: 'audit-log',
      label: '操作日志',
      icon: 'history',
      type: 'history'
    })
  }

  // [K10c] 元数据声明顺序：detail.tabs / child_sections 的 order 参与统一排序，
  //   未声明 order 的分区保持原位（向后兼容，其他 BO 零影响）。
  const sectionOrder = {}
  ;(detailConfig?.tabs || []).forEach((tab) => {
    if (typeof tab.order === 'number') sectionOrder[tab.id] = tab.order
  })
  ;(entityMeta?.ui_view_config?.child_sections || []).forEach((cs) => {
    if (typeof cs.order === 'number') sectionOrder[cs.child_object] = cs.order
  })
  if (Object.keys(sectionOrder).length) {
    sections.sort((a, b) => {
      const ao = sectionOrder[a.key]
      const bo = sectionOrder[b.key]
      if (ao === undefined && bo === undefined) return 0
      if (ao === undefined) return 1
      if (bo === undefined) return -1
      return ao - bo
    })
  }

  // [13.10 B5 补链 2026-12-13] 后端 detail.sections 按字段下发 field_states，
  //   但页面侧分区是从 facets / form.sections 重新拼装的，不含该键。
  //   这里把后端声明按字段 id 汇总后挂到带字段组的分区上（FieldGroupSection 只查自己字段的 id，
  //   跨分区汇总不会互相影响）；生产 YAML 目前零声明 ⇒ 不写该键，渲染逐字不变。
  const mergedFieldStates = {}
  ;(entityMeta?.detail?.sections || []).forEach((sec) => {
    const states = sec?.field_states
    if (!states || typeof states !== 'object') return
    Object.assign(mergedFieldStates, states)
  })
  if (Object.keys(mergedFieldStates).length) {
    sections.forEach((sec) => {
      if (Array.isArray(sec.fieldGroups) && sec.fieldGroups.length) {
        sec.field_states = mergedFieldStates
      }
    })
  }

  console.log(`[DetailPage] [SYMBOL] computedSections 结果: ${sections.length} 个 section, 模式=${effectiveMode}, isEditing=${isEditing}`, sections.map(s => ({ key: s.key, type: s.type, fieldGroups: s.fieldGroups?.length, assocName: s.assocName })))

  return sections
}
