# -*- coding: utf-8 -*-
"""BO 活动、备注与里程碑路由（T13 拆分）。"""

from meta.api.bo.blueprints import bo_bp
from meta.api.bo.common import *  # noqa: F401,F403
from meta.api.bo.helpers import *  # noqa: F401,F403

@bo_bp.route('/<object_type>/<int:obj_id>/activities', methods=['GET'])
@login_required
def read_object_activities(object_type, obj_id):
    """对象活动时间线（审计 + 任务事件），平台通用读模型。"""
    meta_obj = registry.get(object_type)
    if meta_obj is None:
        return error_response(f'Object type not found: {object_type}', status=404)
    deny = _check_single_bo_in_dim_scope(object_type, obj_id)
    if deny:
        return error_response('对象不存在或无访问权限', status=404)

    bo = _get_bo()
    result = bo.read(object_type, obj_id)
    if not result.success:
        return error_response(result.message, status=404)

    from meta.services.activity_timeline_service import list_activities
    data = list_activities(
        _get_data_source(), meta_obj, result.data,
        limit=request.args.get('limit', 50))
    return ok(data)


@bo_bp.route('/<object_type>/<int:obj_id>/activity-log', methods=['GET'])
@login_required
def list_object_activity_log(object_type, obj_id):
    """对象留言/活动列表（CAP-27，id 倒序游标分页）。"""
    if _activity_object_denied(object_type, obj_id):
        return error_response('对象不存在或无访问权限', status=404)
    if _activity_visibility_rejected(request.args.get('visibility')):
        return error_response('visibility=customer 暂不开放', status=400)

    from meta.core import activity_log as activity_log_core
    try:
        data = activity_log_core.list_by_object(
            _get_data_source(),
            object_type=object_type,
            object_id=obj_id,
            kinds=request.args.get('kinds'),
            visibility=request.args.get('visibility'),
            limit=request.args.get('limit', 50),
            before_id=request.args.get('before_id'),
        )
    except activity_log_core.ActivityError as exc:
        return error_response(str(exc), code=exc.code, status=400)
    return ok(data)


@bo_bp.route('/<object_type>/<int:obj_id>/notes', methods=['POST'])
@login_required
def create_object_note(object_type, obj_id):
    """新增内部留言（note）。"""
    if _activity_object_denied(object_type, obj_id):
        return error_response('对象不存在或无访问权限', status=404)

    payload = request.get_json(silent=True) or {}
    if _activity_visibility_rejected(payload.get('visibility')):
        return error_response('visibility=customer 暂不开放', status=400)

    from meta.core import activity_log as activity_log_core
    try:
        entry = activity_log_core.add_note(
            _get_data_source(),
            object_type=object_type,
            object_id=obj_id,
            body=payload.get('body'),
            author_id=_activity_actor_id(get_current_user() or {}),
            visibility=payload.get('visibility') or 'internal',
            mentions=payload.get('mentions'),
            org_id=payload.get('org_id') or 0,
        )
    except activity_log_core.ActivityError as exc:
        return error_response(str(exc), code=exc.code, status=400)
    return ok(entry)


@bo_bp.route('/<object_type>/<int:obj_id>/activities', methods=['POST'])
@login_required
def create_object_activity(object_type, obj_id):
    """新增内部待办（activity）。"""
    if _activity_object_denied(object_type, obj_id):
        return error_response('对象不存在或无访问权限', status=404)

    from meta.core import activity_log as activity_log_core
    payload = request.get_json(silent=True) or {}
    if _activity_visibility_rejected(payload.get('visibility')):
        return error_response('visibility=customer 暂不开放', status=400)

    try:
        entry = activity_log_core.add_activity(
            _get_data_source(),
            object_type=object_type,
            object_id=obj_id,
            subject=payload.get('subject'),
            assignee_id=payload.get('assignee_id'),
            author_id=_activity_actor_id(get_current_user() or {}),
            due_at=payload.get('due_at'),
            body=payload.get('body'),
            visibility=payload.get('visibility') or 'internal',
            mentions=payload.get('mentions'),
            org_id=payload.get('org_id') or 0,
        )
    except activity_log_core.ActivityError as exc:
        return error_response(str(exc), code=exc.code, status=400)
    return ok(entry)


@bo_bp.route('/activity-log/<int:entry_id>/complete', methods=['POST'])
@login_required
def complete_activity_log_entry(entry_id):
    """完成活动（幂等，已完成原样返回）。"""
    from meta.core import activity_log as activity_log_core
    data_source = _get_data_source()
    try:
        entry = activity_log_core.get_entry(data_source, entry_id)
    except activity_log_core.ActivityError as exc:
        return error_response(str(exc), status=404)
    if _activity_object_denied(entry['object_type'], entry['object_id']):
        return error_response('对象不存在或无访问权限', status=404)
    try:
        result = activity_log_core.complete_activity(
            data_source, entry_id,
            actor=_activity_actor_id(get_current_user() or {}))
    except activity_log_core.ActivityError as exc:
        return error_response(str(exc), code=exc.code, status=400)
    return ok(result)


@bo_bp.route('/activity-log/<int:entry_id>', methods=['DELETE'])
@login_required
def delete_activity_log_entry(entry_id):
    """软删留言/活动：仅作者本人或 admin。"""
    from meta.core import activity_log as activity_log_core
    data_source = _get_data_source()
    user = get_current_user() or {}
    actor = _activity_actor_id(user)
    try:
        entry = activity_log_core.get_entry(data_source, entry_id)
    except activity_log_core.ActivityError as exc:
        return error_response(str(exc), status=404)
    if _activity_object_denied(entry['object_type'], entry['object_id']):
        return error_response('对象不存在或无访问权限', status=404)
    if entry.get('author_id') != actor and not is_admin(user):
        return error_response('仅作者本人或管理员可删除', status=403)
    try:
        result = activity_log_core.delete_entry(data_source, entry_id, actor=actor)
    except activity_log_core.ActivityError as exc:
        return error_response(str(exc), code=exc.code, status=400)
    return ok(result)


@bo_bp.route('/<object_type>/<int:obj_id>/actions', methods=['GET'])
@login_required
def v2_list_actions(object_type, obj_id):
    """获取可执行 Action 列表 — 委托给 v1 manage_api"""
    return _v1_handlers()['list_actions'](object_type, obj_id)


@bo_bp.route('/<object_type>/<int:obj_id>/actions', methods=['GET'])
@login_required
def v2_list_actions_string(object_type, obj_id):
    """[path variant] 字符串 id 兼容 — 委托给 v1 manage_api"""
    return _v1_handlers()['list_actions'](object_type, obj_id)


@bo_bp.route('/<object_type>/<int:obj_id>/state_history', methods=['GET'])
@login_required
def v2_get_state_history(object_type, obj_id):
    """状态转换历史 — 委托给 v1 manage_api"""
    return _v1_handlers()['get_state_history'](object_type, obj_id)


@bo_bp.route('/<object_type>/<int:obj_id>/stage_metrics', methods=['GET'])
@login_required
def v2_get_stage_metrics(object_type, obj_id):
    """状态停留统计 — 委托给 v1 manage_api"""
    return _v1_handlers()['get_stage_metrics'](object_type, obj_id)


@bo_bp.route('/<object_type>/<int:obj_id>/milestones', methods=['GET'])
@login_required
def get_delivery_milestones(object_type, obj_id):
    """[T10 2026-11-19] 交付里程碑时间线 + 可用动作（权限过滤）。

    适用 `delivery`（统一交付）等带 `doc_type / direction` 的对象；
    未启用里程碑返回 `applicable=false`，动作仅含当前用户有权限的项。
    """
    meta_obj = registry.get(object_type)
    if not meta_obj:
        return error_response(f'Object type not found: {object_type}', status=404)

    bo = _get_bo()
    result = bo.read(object_type, obj_id)
    if not result or not result.success:
        return error_response('记录不存在', status=404)
    record = result.data if hasattr(result, 'data') else result

    # 旧对象 / 台账行统一回流到物理交付头（同一 deliveries.id）
    if object_type in ('shipment', 'receipt', 'transfer_shipment', 'delivery_ledger'):
        delivery_id = record.get('source_doc_id') \
            if object_type == 'delivery_ledger' else obj_id
        if delivery_id is None:
            return error_response('交付单头不存在', status=404)
        delivery = bo.read('delivery', delivery_id)
        if not delivery or not delivery.success:
            return error_response('交付单头不存在', status=404)
        record = delivery.data if hasattr(delivery, 'data') else delivery

    user = _get_current_user_safe()
    user_id = (user.get('user_id') or user.get('id')) if isinstance(user, dict) else None
    checker = _eval_permission_checker(user_id) if user_id is not None else None

    from meta.core.delivery.lifecycle import DeliveryStateError
    from meta.services.delivery_action_service import build_delivery_timeline
    try:
        return ok(build_delivery_timeline(
            _get_data_source(), record, permission_checker=checker))
    except DeliveryStateError as exc:
        return error_response(str(exc), status=422)

