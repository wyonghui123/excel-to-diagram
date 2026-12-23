# -*- coding: utf-8 -*-
"""BO 动作、校验、条件、查重、状态流转路由（T13 拆分）。"""

from meta.api.bo.blueprints import bo_bp
from meta.api.bo.common import *  # noqa: F401,F403
from meta.api.bo.helpers import *  # noqa: F401,F403

# ───────────────────────────────────────────
# [Spec 22 FR-005 2026-09-13] 必须放在 '/<object_type>/<path:obj_id>' 之前
# 否则 path:obj_id 贪婪匹配会吞掉 'state-transition-actions' 字面量，导致
# 该 endpoint 永远命中不到 read_bo_by_string_id 并返回 '用户 with id=state-transition-actions not found'
# ───────────────────────────────────────────
@bo_bp.route('/<object_type>/state-transition-actions', methods=['GET'])
@login_required
def get_state_transition_actions(object_type):
    """[Spec 22 FR-005] 列出对象类型所有 state_transition 引用的 instance 级 action_ref"""
    meta_obj = registry.get(object_type)
    if not meta_obj:
        return error_response(f'Object type not found: {object_type}', status=404)

    # 从 _standard_actions.yaml 加载 action 池，按 id 索引找 instance_scope
    try:
        from meta.core.standard_action_loader import StandardActionLoader
        all_actions = StandardActionLoader.get_actions()
        action_index = {a.id: a for a in all_actions}
    except Exception:
        action_index = {}

    action_refs = []
    # [F1 write_anchor 2026-10-11] 面=入口、锚=执行：状态机 action_ref 按锚读取
    for rule in get_rule_provider().get_rules(resolve_write_anchor(meta_obj) or meta_obj):
        if not hasattr(rule, 'state_field') or not hasattr(rule, 'to_state'):
            continue
        action_ref = getattr(rule, 'action_ref', '')
        if not action_ref:
            continue
        # [Spec 22 PM 反馈 2026-09-13] 只返回 instance_scope: instance 的 action_ref
        # 对象级 action（manage 等）不进详情页头部按钮
        meta_action = action_index.get(action_ref)
        if meta_action and getattr(meta_action, 'instance_scope', None) is not None:
            from meta.core.models import InstanceScope
            if meta_action.instance_scope != InstanceScope.INSTANCE:
                continue
        action_refs.append({
            'action_ref': action_ref,
            'rule_id': rule.id,
            'state_field': rule.state_field,
            'to_state': rule.to_state,
        })

    return ok(action_refs)


@bo_bp.route('/<object_type>/actions/evaluate', methods=['POST'])
@login_required
def evaluate_bo_actions(object_type):
    """[B1-2] 批量判定动作可用性（fail-closed）。

    body: {"ids": [...], "actions": [...]}；ids 为空时按对象级动作（`_object` 桶）。
    resp: { [id]: { [action_id]: {enabled, reason, required_permission} } }
    """
    meta_obj = registry.get(object_type)
    if meta_obj is None:
        return error_response(f'Object type not found: {object_type}', status=404)

    body = request.get_json(silent=True) or {}
    ids = body.get('ids') or []
    actions = body.get('actions') or []
    if not isinstance(ids, list):
        return error_response('ids 必须是数组', error_code='INVALID_ARGUMENT', status=400)
    if not isinstance(actions, list):
        return error_response('actions 必须是数组', error_code='INVALID_ARGUMENT', status=400)

    from meta.services.action_policy import create_action_policy
    user = _get_current_user_safe() or {}
    user_id = user.get('user_id') or user.get('id')

    result = create_action_policy(meta_obj).evaluate_batch(
        ids=ids,
        actions=actions,
        permission_checker=_eval_permission_checker(user_id),
        condition_evaluator=_eval_condition_evaluator(),
        records=_load_eval_records(meta_obj, ids),
    )
    return ok(result)


@bo_bp.route('/<object_type>/validate', methods=['POST'])
@login_required
def validate_bo_payload(object_type):
    """[B2-4] 字段策略校验下沉。

    body: {"data": {...}, "object_id": 可选, "mode": "create"|"update"}
    resp: {"valid": bool, "errors": [{field_id, field_name, message, error_code}]}
    """
    meta_obj = registry.get(object_type)
    if meta_obj is None:
        return error_response(f'Object type not found: {object_type}', status=404)

    body = request.get_json(silent=True) or {}
    data = body.get('data')
    if not isinstance(data, dict):
        return error_response('data 必须是对象', error_code='INVALID_ARGUMENT', status=400)

    object_id = body.get('object_id')
    mode = body.get('mode')
    if mode not in ('create', 'update'):
        mode = 'update' if object_id is not None else 'create'

    from meta.services.field_policy_validation import create_validation_interceptor

    user = _get_current_user_safe() or {}
    user_context = {'user_id': user.get('user_id') or user.get('id'), 'roles': _current_user_roles()}
    interceptor = create_validation_interceptor(meta_obj, _get_data_source())
    if mode == 'update' and object_id is not None:
        result = interceptor.validate_update(object_id, data, user_context)
    else:
        result = interceptor.validate_create(data, user_context)

    errors = [
        {
            'field_id': err.field_id,
            'field_name': err.field_name,
            'message': err.message,
            'error_code': err.error_code,
        }
        for err in result.errors
    ]
    # FR-14：messages[] 是唯一可编辑数组；errors[] 保留为 E 的派生视图（兼容既有前端）
    messages = [err.to_message() for err in result.errors]

    # [DP-09 2026-11-22] 预校验同步声明式 validations，避免"预校验通过、
    # 真实创建被拒"的两套判定。
    from meta.core.record_validations import validate_record
    for message in validate_record(meta_obj, data, mode=mode,
                                   data_source=_get_data_source()):
        errors.append({
            'field_id': '',
            'field_name': '',
            'message': message,
            'error_code': 'DECLARATION_VALIDATION_FAILED',
        })
        messages.append(message)

    return ok({'valid': not errors, 'errors': errors, 'messages': messages})


@bo_bp.route('/<object_type>/conditions/evaluate', methods=['POST'])
@login_required
def evaluate_bo_conditions(object_type):
    """[B1-2] 批量条件求值（fail-closed）。

    body: {"ids": [...], "conditions": ["...", ...]}；ids 为空时按对象级求值。
    resp: { [id]: { [condition]: {matched, trace} } }
    """
    meta_obj = registry.get(object_type)
    if meta_obj is None:
        return error_response(f'Object type not found: {object_type}', status=404)

    body = request.get_json(silent=True) or {}
    ids = body.get('ids') or []
    conditions = body.get('conditions') or []
    if not isinstance(ids, list):
        return error_response('ids 必须是数组', error_code='INVALID_ARGUMENT', status=400)
    if not isinstance(conditions, list) or not all(
            isinstance(c, str) for c in conditions):
        return error_response(
            'conditions 必须是字符串数组', error_code='INVALID_ARGUMENT', status=400)

    from meta.services.action_policy import _OBJECT_BUCKET
    evaluator = _eval_condition_evaluator()
    records = _load_eval_records(meta_obj, ids)
    id_list = [str(i) for i in ids] or [_OBJECT_BUCKET]

    result = {}
    for obj_id in id_list:
        record = records.get(obj_id)
        result[obj_id] = {
            condition: {'matched': evaluator(condition, record), 'trace': []}
            for condition in conditions
        }
    return ok(result)


@bo_bp.route('/<object_type>/lookup', methods=['GET'])
@login_required
@declare_permission('crud_read')
def lookup_bo_by_alternative_key(object_type):
    """按键反查单条记录（仅 ``alternative_keys`` 中 ``lookup: true`` 的键）。

    读取链与详情接口一致（dim scope + bo.read + 脱敏），不另写 SQL 裁剪（R13）；
    租户谓词由 sql_adapters 重写层注入，不手拼 tenant_id。
    """
    from meta.core.business_key_resolver import group_db_columns, resolve_lookup_keys

    meta_obj = registry.get(object_type)
    if meta_obj is None:
        return error_response('对象不存在或无访问权限', status=404)

    key_id = (request.args.get('key') or '').strip()
    lookup_groups = resolve_lookup_keys(meta_obj)
    group = next((g for g in lookup_groups if g.key_id == key_id), None)
    if group is None:
        return error_response(
            '替代键不支持反查: {0}'.format(key_id or '(missing)'),
            error_code='alternative_key_unknown',
            status=400,
            errors=[{
                'message': '可用键: ' + ', '.join(g.key_id for g in lookup_groups)
            }],
        )

    raw_value = request.args.get('value')
    if raw_value is None or not str(raw_value).strip():
        return error_response(
            '缺少 value 参数', error_code='lookup_invalid_value', status=400)
    if len(group.field_ids) > 1:
        values = [part.strip() for part in str(raw_value).split(',')]
    else:
        values = [str(raw_value)]
    if len(values) != len(group.field_ids) or any(v == '' for v in values):
        return error_response(
            '替代键 {0} 需要 {1} 个值'.format(group.key_id, len(group.field_ids)),
            error_code='lookup_invalid_value',
            status=400,
        )

    columns = group_db_columns(meta_obj, group)
    if not columns:
        return error_response(
            '替代键缺少持久化列', error_code='alternative_key_unknown', status=400)

    where = ' AND '.join('{0} = ?'.format(col) for col in columns)
    rows = _get_data_source().query(
        'SELECT id FROM {0} WHERE {1} LIMIT 2'.format(meta_obj.table_name, where),
        values)
    if not rows:
        return error_response('对象不存在或无访问权限', status=404)
    if len(rows) > 1:
        return error_response(
            '按键反查命中多条', error_code='lookup_ambiguous', status=409)

    obj_id = (rows[0] or {}).get('id')
    if _check_single_bo_in_dim_scope(object_type, obj_id):
        return error_response('对象不存在或无访问权限', status=404)
    result = _get_bo().read(object_type, obj_id)
    if not result.success:
        return error_response(result.message, status=404)

    record = mask_record(object_type, result.data)
    fields = [f.strip() for f in (request.args.get('fields') or '').split(',')
              if f.strip()]
    if fields:
        record = {k: v for k, v in record.items() if k in fields or k == 'id'}
    return ok({
        'id': obj_id,
        'key_id': group.key_id,
        'values': dict(zip(group.field_ids, values)),
        'record': record,
    })


@bo_bp.route('/<object_type>/duplicate-check', methods=['POST'])
@login_required
@declare_permission('crud_read')
def duplicate_check_bo(object_type):
    """[MDM-P0 2026-11-22] 新建前查重预览（只读）。

    强键命中 → ``decision=block``；弱键（``lookup: true``）命中 → ``decision=warn``；
    不写业务表、不发事件。判定与保存/导入共用 ``business_key_resolver``。
    """
    from meta.core.master_data import DuplicateCheckError, check_duplicates

    meta_obj = registry.get(object_type)
    if meta_obj is None:
        return error_response('对象不存在或无访问权限', status=404)

    body = request.get_json(silent=True) or {}
    candidate = body.get('candidate')
    if not isinstance(candidate, dict) or not candidate:
        return error_response('candidate 必须是非空对象',
                              error_code='INVALID_ARGUMENT', status=400)

    unknown = [key for key in candidate if meta_obj.get_field(key) is None]
    if unknown:
        return error_response(
            '未知字段: ' + ', '.join(sorted(unknown)),
            error_code='duplicate_field_unknown',
            status=400,
        )

    exclude_id = body.get('exclude_id')
    try:
        result = check_duplicates(
            meta_obj, candidate, exclude_id=exclude_id,
            data_source=_get_data_source(),
        )
    except DuplicateCheckError:
        # [B1-4 2026-12-23] fail-closed：查重不可用不再静默返回 clear
        return error_response(
            '查重服务暂不可用，请稍后重试', status=503,
            error_code='DUPLICATE_CHECK_UNAVAILABLE')
    return ok({
        'decision': result.decision,
        'level': result.level,
        'overridable': result.overridable,
        'override_permission': ('duplicate_override' if result.overridable
                                else None),
        'hits': [hit.as_dict() for hit in result.hits],
    })


# ── Action ──

@bo_bp.route('/<object_type>/<int:obj_id>/actions/<action_id>', methods=['POST'])
@login_required
@declare_permission('crud_update')
def execute_action(object_type, obj_id, action_id):
    bo = _get_bo()
    params = request.get_json(silent=True) or {}
    params['id'] = obj_id
    result = bo.execute_action(object_type, action_id, params)
    if result.success:
        return ok(result.data, message=result.message)
    return error_response(result.message, code=result.code,
                          status=(result.status_code or 400))


@bo_bp.route('/<object_type>/<int:obj_id>/state_transitions', methods=['GET'])
@login_required
def get_state_transitions(object_type, obj_id):
    meta_obj = registry.get(object_type)
    if not meta_obj:
        return error_response(f'Object type not found: {object_type}', status=404)

    bo = _get_bo()
    result = bo.read(object_type, obj_id)
    if not result or not result.success:
        return error_response('记录不存在', status=404)

    record = result.data if hasattr(result, 'data') else result

    state_transitions = []
    # [F1 write_anchor 2026-10-11] 面=入口、锚=执行：状态机规则按锚读取（记录/状态值仍按面读）
    for rule in get_rule_provider().get_rules(resolve_write_anchor(meta_obj) or meta_obj):
        if not hasattr(rule, 'state_field'):
            continue
        if not hasattr(rule, 'from_states') or not hasattr(rule, 'to_state'):
            continue

        current_state = record.get(rule.state_field) if isinstance(record, dict) else getattr(record, rule.state_field, None)
        is_available = current_state in rule.from_states

        ui_hints = getattr(rule, 'ui_hints', None)
        # [Spec 22 FR-003 2026-09-13] 暴露 action_ref，供 ActionPermissionInterceptor 校验
        action_ref = getattr(rule, 'action_ref', '')

        transition_info = {
            'id': rule.id,
            'name': rule.name,
            'stateField': rule.state_field,
            'fromStates': list(rule.from_states),
            'toState': rule.to_state,
            'currentState': current_state,
            'available': is_available,
            'actionRef': action_ref,
            'label': ui_hints.label if ui_hints else rule.name,
            'icon': ui_hints.icon if ui_hints else '',
            'confirmMessage': ui_hints.confirm_message if ui_hints else '',
            'highlight': ui_hints.highlight if ui_hints else False,
            'hidden': ui_hints.hidden if ui_hints else False,
            'inputFields': list(getattr(ui_hints, 'input_fields', None) or []),
        }

        if rule.condition:
            transition_info['condition'] = rule.condition

        _with_command_endpoint(object_type, obj_id, transition_info, rule.id)

        if not transition_info['hidden']:
            state_transitions.append(transition_info)

    return ok(state_transitions)


@bo_bp.route('/<object_type>/<path:obj_id>/state_transitions', methods=['GET'])
@login_required
def get_state_transitions_by_string_id(object_type, obj_id):
    """支持字符串ID的状态转换路由"""
    meta_obj = registry.get(object_type)
    if not meta_obj:
        return error_response(f'Object type not found: {object_type}', status=404)

    bo = _get_bo()
    result = bo.read(object_type, obj_id)
    if not result or not result.success:
        return error_response('记录不存在', status=404)

    record = result.data if hasattr(result, 'data') else result

    state_transitions = []
    # [F1 write_anchor 2026-10-11] 面=入口、锚=执行：状态机规则按锚读取（记录/状态值仍按面读）
    for rule in get_rule_provider().get_rules(resolve_write_anchor(meta_obj) or meta_obj):
        if not hasattr(rule, 'state_field'):
            continue
        if not hasattr(rule, 'from_states') or not hasattr(rule, 'to_state'):
            continue

        current_state = record.get(rule.state_field) if isinstance(record, dict) else getattr(record, rule.state_field, None)
        is_available = current_state in rule.from_states

        ui_hints = getattr(rule, 'ui_hints', None)
        action_ref = getattr(rule, 'action_ref', '')

        transition_info = {
            'id': rule.id,
            'name': rule.name,
            'stateField': rule.state_field,
            'fromStates': list(rule.from_states),
            'toState': rule.to_state,
            'currentState': current_state,
            'available': is_available,
            'actionRef': action_ref,
            'label': ui_hints.label if ui_hints else rule.name,
            'icon': ui_hints.icon if ui_hints else '',
            'confirmMessage': ui_hints.confirm_message if ui_hints else '',
            'highlight': ui_hints.highlight if ui_hints else False,
            'hidden': ui_hints.hidden if ui_hints else False,
            'inputFields': list(getattr(ui_hints, 'input_fields', None) or []),
        }

        if rule.condition:
            transition_info['condition'] = rule.condition

        _with_command_endpoint(object_type, obj_id, transition_info, rule.id)

        if not transition_info['hidden']:
            state_transitions.append(transition_info)

    return ok(state_transitions)


# ---------------------------------------------------------------------------
# 统一规则解释 / dry-run（FR-011）
# ---------------------------------------------------------------------------

@bo_bp.route('/<object_type>/rules/explain', methods=['POST'])
@login_required
def explain_bo_rules(object_type):
    """解释一次规则决策：default / permission / state_transition / approval。

    只读接口：不落库、不改变数据。
    Body: ``{"scenario": "...", ...场景参数}``
    """
    from meta.core.rule_explainer import SCENARIOS, explain

    payload = request.get_json(silent=True) or {}
    scenario = payload.get('scenario')
    if scenario not in SCENARIOS or registry.get(object_type) is None:
        return error_response(
            'scenario 或 object_type 非法', code='BAD_REQUEST', status=400)

    try:
        result = explain(
            object_type,
            scenario,
            data=payload.get('data'),
            user_id=payload.get('user_id'),
            action_id=payload.get('action_id') or 'read',
            record_id=payload.get('record_id'),
            state_field=payload.get('state_field') or 'status',
            from_state=payload.get('from_state'),
            to_state=payload.get('to_state'),
            table_code=payload.get('table_code'),
            decision_key=payload.get('decision_key'),
            customization_context=(payload.get('customization_context')
                                   or payload.get('context')),
        )
    except ValueError as exc:
        return error_response(str(exc), code='BAD_REQUEST', status=400)
    return ok(result)

