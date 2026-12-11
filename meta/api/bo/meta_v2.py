# -*- coding: utf-8 -*-
"""元数据 / 视图 / 层级 / OpenAPI 路由（T13 拆分）。"""

from meta.api.bo.blueprints import meta_v2_bp
from meta.api.bo.common import *  # noqa: F401,F403
from meta.api.bo.helpers import *  # noqa: F401,F403
from meta.api.bo.openapi_helpers import *  # noqa: F401,F403
from meta.core.instance_info import get_instance_display_name

@meta_v2_bp.route('/schema-version', methods=['GET'])
def get_schema_version():
    import hashlib
    from datetime import datetime

    schema_dir = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'schemas')
    hasher = hashlib.md5()

    try:
        for filename in sorted(os.listdir(schema_dir)):
            if filename.endswith('.yaml') and not filename.startswith('_'):
                filepath = os.path.join(schema_dir, filename)
                with open(filepath, 'rb') as f:
                    hasher.update(f.read())
    except Exception as e:
        logger.warning(f"[schema-version] failed to hash schemas: {e}")
        hasher.update(str(datetime.now().date()).encode())

    return ok({
        'schema_version': hasher.hexdigest()[:12],
        'timestamp': datetime.now().isoformat()
    })


@meta_v2_bp.route('/instance', methods=['GET'])
def get_instance_info():
    """本实例的展示信息 —— 左上角名称 / 登录页标题的数据源。

    display_name 取值优先级：
      1. 环境变量 `PLATFORM_DISPLAY_NAME`（部署层配置，实例名）—— source='env'
      2. 恰好加载了 1 个 app → 该 app 的 `app.yaml` name —— source='app'
      3. 其余（0 个 / ≥2 个 app）→ DEFAULT_DISPLAY_NAME（空串）—— source='default'

    不加鉴权：登录页在拿到 token 之前就要用它。
    """
    from meta.core.app_registry import get_loaded_apps

    apps = get_loaded_apps()
    display_name, source = get_instance_display_name()

    return ok({
        'display_name': display_name,
        'source': source,
        'apps': [{'id': a['id'], 'name': a['name']} for a in apps],
    })


# ────────────────────────────────────────────
# [Spec 22 FR-005 2026-09-13] 此 endpoint 已上移到 read_bo_by_string_id 之前（避开 path:obj_id 贪婪匹配）
# 保留分隔注释便于阅读
# ────────────────────────────────────────────
# ── Meta / UI Config ──

@meta_v2_bp.route('/<object_type>/ui-config', methods=['GET'])
@login_required
def get_ui_config(object_type):
    try:
        bo = _get_bo()
        config = bo.get_ui_config(object_type)
        if config:
            json_safe_config = _make_json_safe(config)
            return ok(json_safe_config)
        return error_response(f'Unknown object type: {object_type}', status=404)
    except Exception as e:
        import traceback
        logger.error(f"[bo_api] ui-config error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)


@meta_v2_bp.route('/<object_type>/schema', methods=['GET'])
@login_required
def get_object_schema(object_type):
    try:
        bo = _get_bo()
        schema = bo.get_schema(object_type)
        if not schema:
            return error_response(f'Unknown object type: {object_type}', status=404)

        meta_obj = registry.get(object_type)
        if meta_obj:
            actions = getattr(meta_obj, 'actions', None)
            if actions:
                action_list = []
                if isinstance(actions, dict):
                    for name, action in actions.items():
                        a = _to_json_dict(action)
                        a['name'] = name
                        action_list.append(a)
                elif isinstance(actions, list):
                    for action in actions:
                        a = _to_json_dict(action)
                        action_list.append(a)
                schema['actions'] = action_list

            if hasattr(meta_obj, 'hierarchy') and meta_obj.hierarchy:
                schema['hierarchy'] = meta_obj.hierarchy

            if hasattr(meta_obj, 'context') and meta_obj.context:
                schema['context'] = meta_obj.context

            if hasattr(meta_obj, 'cascade_select') and meta_obj.cascade_select:
                schema['cascade_select'] = meta_obj.cascade_select

            # [S1 2026-11-06] 状态目录 + 状态×字段矩阵下发给前端，供按状态渲染只读/必填。
            if getattr(meta_obj, 'states', None):
                schema['states'] = [_to_json_dict(s) for s in meta_obj.states]
            # [R2 2026-11-21] 单一模型：旧 state_field_policies 与列表语法统一由归一器展开，
            # 只下发状态维度（角色维度不下发，保持既有契约）。
            from meta.core.field_policy_model import normalize_field_policies

            state_policies = {}
            for entry in normalize_field_policies(meta_obj).entries:
                for state in entry.when_states:
                    bucket = state_policies.setdefault(
                        state, {'readonly': [], 'required': [], 'hidden': []})
                    bucket[entry.effect].extend(entry.fields)
            if state_policies:
                schema['state_field_policies'] = state_policies

            if object_type == 'relationship':
                scope_rules = _load_scope_rules()
                if scope_rules:
                    schema['scope_rules'] = scope_rules

            if object_type in ['domain', 'sub_domain', 'service_module', 'business_object']:
                annotation_categories = _load_annotation_categories()
                if annotation_categories:
                    schema['annotations'] = {
                        'enabled': True,
                        'categories': annotation_categories
                    }

        return ok(schema)
    except Exception as e:
        import traceback
        logger.error(f"[bo_api] schema error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)


@meta_v2_bp.route('/<object_type>/full', methods=['GET'])
@login_required
def get_meta_full(object_type):
    """元数据合并 API - 一次返回 ui_config + schema + field_policies"""
    try:
        bo = _get_bo()

        # 获取 ui_config
        ui_config = bo.get_ui_config(object_type)

        # 获取 schema
        schema = bo.get_schema(object_type)

        # 获取 field_policies
        meta_obj = registry.get(object_type)
        field_policies = {}
        if meta_obj:
            context = request.args.get('context', 'read')
            mutability = request.args.get('mutability')
            engine = FieldPolicyEngine(meta_object=meta_obj)
            object_context = ObjectContext(mutability=mutability, object_type=object_type)
            policy_context = PolicyContext(
                object_context=object_context,
                action=context,
                user_context=UserContext(roles=_current_user_roles()),
            )
            for f in meta_obj.fields:
                field_policies[f.id] = {
                    'editable': engine.is_field_editable(f.id, policy_context),
                    'visible': engine.is_field_visible(f.id, policy_context),
                    'required': engine.is_field_required(f.id, policy_context),
                }

        return ok({
            'ui_config': _make_json_safe(ui_config) if ui_config else {},
            'schema': schema,
            'field_policies': field_policies,
        })
    except Exception as e:
        import traceback
        logger.error(f"[bo_api] meta-full error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# [DECORATIVE] [NEW] v1.2 / FR-2.4: 全量 OpenAPI 端点（Action + BO CRUD + Meta）
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

@meta_v2_bp.route('/impact', methods=['GET'])
@login_required
def get_meta_impact():
    """[T5.1 2026-11-06] 元数据影响分析（where-used）。

    GET /api/v2/meta/impact?object=purchase_order[&field=status]
    返回该字段被哪些规则 / 状态转换 / 状态矩阵 / 关联 / 索引 / 查询 / 视图 /
    值帮助 / 级联 / 删除策略 / 变更事件 / 动作参数引用；不传 field 时返回整对象。
    """
    from meta.services.meta_impact_service import MetaImpactService

    object_type = (request.args.get('object') or '').strip()
    field_id = (request.args.get('field') or '').strip() or None
    if not object_type:
        return error_response('缺少 object 参数', error_code='INVALID_ARGUMENT', status=400)

    try:
        result = MetaImpactService().analyze(object_type, field_id)
    except KeyError:
        return error_response(f'Object type {object_type} not found', status=404)
    except ValueError as exc:
        return error_response(str(exc), error_code='INVALID_ARGUMENT', status=400)
    return ok(result)


@meta_v2_bp.route('/number-sequences', methods=['GET'])
@login_required
def get_number_sequences():
    """[T6.1 2026-11-06] 编号序列只读区间查询。

    GET /api/v2/meta/number-sequences
    返回每个序列的声明（模式 / 起始值 / 耗尽策略）与运行游标（已用 / 剩余）。
    on_exhaust=error 时 remaining 按 {SEQ:n} 位数上限计算；extend 时为 null。
    """
    from meta.core.key_template_engine import _SEQUENCES_TABLE
    from meta.services.document_number_service import (
        DocumentNumberService, get_numbering_map, resolve_document_numbering)

    ds = _get_data_source()
    seq_sql, seq_params = apply_tenant_scope(
        'SELECT id, code, name, pattern, scope_fields, date_field, start_value, '
        f'on_exhaust, status FROM {_NUMBER_SEQUENCES_TABLE} ORDER BY code',
        [], _NUMBER_SEQUENCES_TABLE, data_source=ds)
    rows = ds.query(seq_sql, seq_params)
    sequences = []
    for row in rows:
        padding = DocumentNumberService._seq_padding(row.get('pattern') or '')
        on_exhaust = row.get('on_exhaust') or 'error'
        start_value = int(row.get('start_value') or 1)
        capacity = (10 ** padding - 1) if padding else None

        runtimes = []
        for runtime in ds.query(
                'SELECT sequence_name, current_value FROM %s '
                'WHERE sequence_name LIKE ? ORDER BY sequence_name'
                % _SEQUENCES_TABLE, [row['code'] + ':%']):
            current = int(runtime.get('current_value') or 0)
            runtimes.append({
                'sequence_name': runtime.get('sequence_name'),
                'current_value': current,
                'used': max(current - start_value + 1, 0),
                'remaining': None if on_exhaust == 'extend' else max(
                    (capacity or current) - current, 0),
            })

        sequences.append({
            'id': row.get('id'),
            'code': row.get('code'),
            'name': row.get('name'),
            'pattern': row.get('pattern'),
            'scope_fields': row.get('scope_fields'),
            'date_field': row.get('date_field'),
            'start_value': start_value,
            'padding': padding,
            'capacity': capacity,
            'on_exhaust': on_exhaust,
            'status': row.get('status'),
            'runtimes': runtimes,
        })

    numbering = []
    seen = set()
    for key in list(get_numbering_map()) + [obj.id for obj in registry.all()]:
        if key in seen:
            continue
        cfg = resolve_document_numbering(key)
        if not cfg:
            continue
        seen.add(key)
        numbering.append({
            'object_type': key, 'no_field': cfg.get('no_field'),
            'date_field': cfg.get('date_field'), 'type_table': cfg.get('type_table'),
            'fallback_sequence_code': cfg.get('fallback_sequence_code'),
        })
    return ok({'sequences': sequences, 'numbering': numbering})


@meta_v2_bp.route('/_openapi.json', methods=['GET'])
def get_full_openapi():
    """
    [DECORATIVE] [NEW] v1.2 / FR-2.4: 全量 OpenAPI 规范（Action + BO CRUD + Meta）

    与 bo_action_api._openapi.json（Action-only）共存。
    复用 _generate_action_openapi + _generate_bo_crud_paths + _generate_bo_schema。
    """
    try:
        from flask import request as _req
        from meta.api.bo_action_api import _generate_action_openapi
        from meta.core.models import registry

        base_url = _req.host_url.rstrip('/')

        # 1. Action OpenAPI（从 bo_action_api 复用）
        action_spec = _generate_action_openapi(base_url)

        # 2. BO CRUD paths（防御性检查 registry.all()）
        meta_objects = list(registry.all()) if hasattr(registry, 'all') else []
        bo_paths = _generate_bo_crud_paths(meta_objects)

        # 3. BO schemas
        bo_schemas = {
            obj.id: _generate_bo_schema(obj)
            for obj in meta_objects
            if getattr(obj, 'table_name', None)
        }

        # 4. 合并
        spec = action_spec.copy()
        spec['paths'].update(bo_paths)
        spec['components']['schemas'].update(bo_schemas)
        spec['info']['title'] = 'Excel-to-Diagram Full API'
        spec['info']['version'] = 'v2.0'
        spec['info']['description'] = '全量 OpenAPI 规范（Action + BO CRUD + Meta）'

        return json_response(spec)
    except Exception as e:
        logger.exception("[openapi] 生成 OpenAPI 文档失败")
        return error_response(
            '生成 OpenAPI 文档失败',
            error_code='internal_error',
            status=500,
            details={'exception': type(e).__name__},
        )


@meta_v2_bp.route('/<object_type>/field-policies', methods=['GET'])
@login_required
def get_field_policies(object_type):
    """获取字段策略评估结果"""
    try:
        context = request.args.get('context', 'read')
        mutability = request.args.get('mutability', None)
        # [S1 2026-11-06] 可选 state：传入时按状态×字段矩阵求值（前端切换状态后重查）。
        state = (request.args.get('state') or '').strip() or None

        meta_obj = registry.get(object_type)
        if not meta_obj:
            return error_response(f'Object type {object_type} not found', status=404)

        engine = FieldPolicyEngine(meta_object=meta_obj)

        object_context = ObjectContext(mutability=mutability, object_type=object_type)
        policy_context = PolicyContext(object_context=object_context, action=context,
                                       state=state,
                                       user_context=UserContext(roles=_current_user_roles()))

        field_ids = [f.id for f in meta_obj.fields]
        editable_fields = engine.get_editable_fields(field_ids, policy_context)
        readonly_fields = engine.get_readonly_fields(field_ids, policy_context)

        # [DECORATIVE] [NEW] v1.2 / FR-4.5a: 提取 conditional_required 规则（从 field.constraints）
        # 供前端 useFieldPolicy.requiredMap 消费
        policies = {}
        for field_id in field_ids:
            field_def = None
            for f in meta_obj.fields:
                if f.id == field_id:
                    field_def = f
                    break
            conditional_required = []
            if field_def:
                constraints = getattr(field_def, 'constraints', None)
                if isinstance(constraints, list):
                    for c in constraints:
                        if isinstance(c, dict) and c.get('type') == 'conditional_required':
                            conditional_required.append({
                                'condition': c.get('condition', ''),
                                'message': c.get('message', ''),
                                'severity': c.get('severity', 'error'),
                            })
                elif isinstance(constraints, dict) and constraints.get('type') == 'conditional_required':
                    conditional_required.append({
                        'condition': constraints.get('condition', ''),
                        'message': constraints.get('message', ''),
                        'severity': constraints.get('severity', 'error'),
                    })
            policies[field_id] = {
                'editable': field_id in editable_fields,
                'visible': engine.is_field_visible(field_id, policy_context),
                'required': engine.is_field_required(field_id, policy_context),
                'conditional_required': conditional_required,  # [DECORATIVE] FR-4.5a
            }

        return ok(policies)
    except Exception as e:
        import traceback
        logger.error(f"[bo_api] field-policies error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)


@meta_v2_bp.route('/<object_type>/view-config', methods=['GET'])
@meta_v2_bp.route('/<object_type>/view-config/<view_name>', methods=['GET'])
@login_required
def get_view_config(object_type, view_name='default'):
    try:
        from meta.services.view_config_service import view_config_service
        from meta.api.meta_api import _dataclass_to_dict, _ensure_fresh_meta

        # [BUG-V036 2026-06-29] 调用 _ensure_fresh_meta() 确保 YAML 修改被热加载
        # 否则 DEV_MODE=False 时 YAML 修改不会生效, 导致 column 的 value_help/filter_type 等配置丢失
        _ensure_fresh_meta()

        # 先获取原始配置
        original_config = view_config_service.get_view_config(object_type, view_name)
        # [TEST-EFF 2026-12-11] 改用惰性 %s 格式化：INFO 未开启时不再对
        # 整个视图配置做 __repr__（每个对象一次请求，419 个对象会被放大）。
        logger.info("[bo_api] original_config: %s", original_config)
        logger.info("[bo_api] original_config.list: %s",
                    original_config.list if original_config else 'None')
        logger.info("[bo_api] original_config.list.actions: %s",
                    original_config.list.actions
                    if original_config and original_config.list else 'None')
        
        config = view_config_service.get_or_build_view_config(object_type, view_name)
        
        if not config:
            return error_response(f'View config not found for: {object_type}', status=404)
        
        logger.info("[bo_api] config.list.actions: %s", config.list.actions)
        logger.info("[bo_api] config.list.actions length: %s", len(config.list.actions))
        
        data = _dataclass_to_dict(config)

        # [T3 2026-12-04] v1 出口下线后，显示名称字段/业务标识字段在此补齐（原 meta_api v1 行为），
        # 保证前端 MetaListPage 删除确认等处的取值口径不变。
        meta_obj = registry.get(object_type)
        display_name_field = meta_obj.get_display_name_field() if meta_obj else None
        business_key_field = meta_obj.get_business_key_field() if meta_obj else None
        data['display_name_field'] = display_name_field.id if display_name_field else None
        data['business_key_field'] = business_key_field.id if business_key_field else None

        bo = _get_bo()
        ui_config = bo.get_ui_config(object_type)
        if ui_config.get('fields'):
            data['fields'] = ui_config['fields']
        # [FIX 2026-06-09] 合并 associations 元数据。
        # 原因：role.yaml 的 assigned_groups.readonly: true 需要传到前端
        #       DetailPage.vue 用 tab.readonly || assocDef?.readonly 判定，
        #       若不合并 associations → assocDef 找不到 → readonly 永远 false
        #       → AssociationSection.vue 仍显示"移除"按钮。
        if ui_config.get('associations'):
            data['associations'] = ui_config['associations']

        logger.info(f"[bo_api] data['list']['actions']: {data['list']['actions']}")
        logger.info(f"[bo_api] data['list']['actions'] length: {len(data['list']['actions'])}")
        
        return ok(data)
    except Exception as e:
        import traceback
        logger.error(f"[bo_api] view-config error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)


@meta_v2_bp.route('/<object_type>/views', methods=['GET'])
@login_required
def list_view_configs(object_type):
    try:
        meta_obj = registry.get(object_type)
        if not meta_obj:
            return error_response(f'Unknown object type: {object_type}', status=404)

        views = [{'name': 'default', 'label': '默认视图'}]

        view_configs = getattr(meta_obj, 'view_configs', None)
        if view_configs and isinstance(view_configs, dict):
            for name, config in view_configs.items():
                views.append({
                    'name': name,
                    'label': config.get('label', name)
                })

        ui_view_config = getattr(meta_obj, 'ui_view_config', None)
        if ui_view_config and isinstance(ui_view_config, dict):
            configured_views = ui_view_config.get('views', {})
            for name, config in configured_views.items():
                if not any(v['name'] == name for v in views):
                    views.append({
                        'name': name,
                        'label': config.get('label', name)
                    })

        return ok({'views': views})
    except Exception as e:
        import traceback
        logger.error(f"[bo_api] list views error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)


@meta_v2_bp.route('/hierarchy/tree', methods=['GET'])
@login_required
def get_hierarchy_tree():
    """
    获取层级树

    Query params:
        - object_type: 起始对象类型（可选，默认从顶层开始）
        - parent_id: 父节点ID（可选，用于构建子树）
        - version_id: 版本ID（可选，用于版本上下文过滤）
        - levels: 包含的层级列表（可选，逗号分隔）

    Returns:
        {
            "success": true,
            "data": {
                "tree": [...]
            }
        }
    """
    try:
        from meta.services.hierarchy_service import HierarchyService

        object_type = request.args.get('object_type')
        parent_id = request.args.get('parent_id', type=int)
        version_id = request.args.get('version_id', type=int)
        levels_str = request.args.get('levels')
        include_relation_counts = request.args.get('include_counts', 'true').lower() == 'true'

        levels = None
        if levels_str:
            levels = [l.strip() for l in levels_str.split(',') if l.strip()]

        svc = HierarchyService()
        tree = svc.build_tree(
            object_type=object_type,
            parent_id=parent_id,
            version_id=version_id,
            levels=levels,
            include_relation_counts=include_relation_counts
        )

        return ok({
            'tree': tree,
            'levels': svc.get_levels()
        })
    except Exception as e:
        import traceback
        logger.error(f"[bo_api] hierarchy tree error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)


@meta_v2_bp.route('/hierarchy/levels', methods=['GET'])
@login_required
def get_hierarchy_levels():
    """获取层级定义列表"""
    try:
        from meta.services.hierarchy_service import HierarchyService
        svc = HierarchyService()
        levels = svc.get_levels()
        return ok({'levels': levels})
    except Exception as e:
        return error_response(str(e), status=500)

