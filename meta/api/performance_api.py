# -*- coding: utf-8 -*-
"""[B3-T8 2026-12-15] HCM 绩效与目标自定义接口（/api/v1/performance/*）。

D12：评审/目标/反馈/校准**不走通用 CRUD 直出**，统一走服务层 serializer 裁剪。
错误信封统一 `{error: {code, message, details}}`；业务错误附 http_status。
"""
from __future__ import annotations

from functools import wraps
from typing import Any, Dict, Optional, Set

from flask import Blueprint, g, request

from meta.api._response_contract import error_response, ok
from meta.api.decorators import require_permission
from meta.core.permission_gate import evaluate_code
from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.services.auth_middleware import login_required
from meta.services.performance_score import PerformanceError

performance_bp = Blueprint('performance', __name__)

_data_source = None

_KNOWN_PERMS = (
    'goal:read', 'goal:create', 'goal:update', 'goal:delete',
    'goal:cascade', 'goal:manage_org',
    'performance_cycle:read', 'performance_cycle:create',
    'performance_cycle:update', 'performance_cycle:start',
    'performance_cycle:close',
    'performance_template:read', 'performance_template:create',
    'performance_template:update',
    'performance_review:read', 'performance_review:create',
    'performance_review:update', 'performance_review:start',
    'performance_review:submit_self', 'performance_review:submit_manager',
    'performance_review:acknowledge', 'performance_review:request_participant',
    'performance_review:approve', 'performance_review:cancel',
    'performance_review:reopen', 'performance_review:transfer_manager',
    'performance_review:override_score',
    'performance_feedback:read', 'performance_feedback:create',
    'performance_feedback:update', 'performance_feedback:read_confidential',
    'calibration_session:read', 'calibration_session:create',
    'calibration_session:manage',
    'performance_result:read',
)


def init_performance_api(data_source=None) -> None:
    global _data_source
    _data_source = data_source


def _get_data_source():
    if _data_source is not None:
        return _data_source
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _current_user() -> Dict[str, Any]:
    user = getattr(g, 'current_user', None) or {}
    return user if isinstance(user, dict) else {}


def _actor(ds) -> Dict[str, Any]:
    """把登录态解析为服务层 actor 上下文（员工/HR/审批人/校准负责人）。"""
    user = _current_user()
    user_id = user.get('user_id')
    employee_id = None
    org_id = None
    if user_id not in (None, ''):
        try:
            rows = list(tenant_scoped_query(ds, 
                'SELECT id, org_id FROM employees WHERE user_id = ? ORDER BY id LIMIT 1',
                [int(user_id)]))
            if rows:
                employee_id = int(rows[0]['id'])
                org_id = rows[0].get('org_id')
        except Exception:  # noqa: BLE001
            pass
    if employee_id is None and user.get('employee_id') not in (None, ''):
        employee_id = int(user['employee_id'])
    perms: Set[str] = {code for code in _KNOWN_PERMS if evaluate_code(user, code)}
    is_hr = bool(
        'performance_review:update' in perms
        or 'performance_cycle:start' in perms
        or user.get('is_superadmin') or user.get('role') in ('admin', 'hr'))
    return {
        'user_id': int(user_id) if user_id not in (None, '') else None,
        'employee_id': employee_id,
        'org_id': org_id,
        'permissions': perms,
        'is_hr': is_hr,
        'is_calibrator': 'calibration_session:manage' in perms,
        'is_approver': _is_approver(ds, user),
    }


def _is_approver(ds, user: Dict[str, Any]) -> bool:
    if evaluate_code(user, 'performance_review:approve'):
        return True
    user_id = user.get('user_id')
    if user_id in (None, ''):
        return False
    try:
        rows = list(tenant_scoped_query(ds, 
            "SELECT 1 FROM tasks WHERE type = 'approval' "
            "AND doc_ref_type = 'performance_review' "
            "AND executor_assignee = ? AND COALESCE(status, '') NOT IN "
            "('done', 'failed', 'cancelled', 'skipped', 'dead') "
            'LIMIT 1', [str(user_id)]))
        return bool(rows)
    except Exception:  # noqa: BLE001
        return False


def _handle(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except PerformanceError as exc:
            return error_response(exc.message, code=exc.code,
                                  status=exc.http_status)
        except ValueError as exc:
            return error_response(str(exc), code='PERF_INVALID_PARAM', status=400)

    return wrapper


def _body() -> Dict[str, Any]:
    return request.get_json(silent=True) or {}


# ===========================================================================
# 目标
# ===========================================================================
@performance_bp.route('/api/v1/performance/goals', methods=['GET'])
@login_required
@require_permission('goal:read')
@_handle
def get_goals():
    from meta.services import goal_service
    ds = _get_data_source()
    filters = {k: request.args.get(k) for k in (
        'owner_type', 'owner_id', 'status', 'goal_type', 'org_id',
        'period_start', 'period_end') if request.args.get(k) not in (None, '')}
    items = goal_service.list_goals_for(ds, _actor(ds), filters)
    return ok({'items': items})


@performance_bp.route('/api/v1/performance/goals', methods=['POST'])
@login_required
@require_permission('goal:create')
@_handle
def post_goal():
    from meta.services import goal_service
    ds = _get_data_source()
    goal = goal_service.create_goal(ds, _body(), _actor(ds))
    return ok({'goal': goal}, '目标已创建')


@performance_bp.route('/api/v1/performance/goals/<int:goal_id>', methods=['GET'])
@login_required
@require_permission('goal:read')
@_handle
def get_goal(goal_id: int):
    from meta.services import goal_service
    ds = _get_data_source()
    return ok({'goal': goal_service.get_goal_for(ds, _actor(ds), goal_id)})


@performance_bp.route('/api/v1/performance/goals/<int:goal_id>', methods=['PATCH'])
@login_required
@require_permission('goal:update')
@_handle
def patch_goal(goal_id: int):
    from meta.services import goal_service
    ds = _get_data_source()
    goal = goal_service.update_goal(ds, goal_id, _body(), _actor(ds))
    return ok({'goal': goal}, '目标已更新')


@performance_bp.route('/api/v1/performance/goals/<int:goal_id>/progress',
                      methods=['POST'])
@login_required
@require_permission('goal:update')
@_handle
def post_goal_progress(goal_id: int):
    from meta.services import goal_service
    ds = _get_data_source()
    body = _body()
    goal = goal_service.update_progress(
        ds, goal_id, progress_pct=body.get('progress_pct'),
        current_value=body.get('current_value'), status=body.get('status'),
        actor=_actor(ds), reason=body.get('reason'))
    return ok({'goal': goal}, '目标进度已更新')


@performance_bp.route('/api/v1/performance/goals/<int:goal_id>/publish',
                      methods=['POST'])
@login_required
@require_permission('goal:update')
@_handle
def post_goal_publish(goal_id: int):
    from meta.services import goal_service
    ds = _get_data_source()
    return ok({'goal': goal_service.publish_goal(ds, goal_id, _actor(ds))},
              '目标已发布')


@performance_bp.route('/api/v1/performance/goals/<int:goal_id>/cancel',
                      methods=['POST'])
@login_required
@require_permission('goal:update')
@_handle
def post_goal_cancel(goal_id: int):
    from meta.services import goal_service
    ds = _get_data_source()
    goal = goal_service.cancel_goal(ds, goal_id, _actor(ds),
                                    reason=_body().get('reason'))
    return ok({'goal': goal}, '目标已取消')


@performance_bp.route('/api/v1/performance/goals/<int:goal_id>/cascade',
                      methods=['POST'])
@login_required
@require_permission('goal:cascade')
@_handle
def post_goal_cascade(goal_id: int):
    from meta.services import goal_service
    ds = _get_data_source()
    results = goal_service.cascade_goal(ds, goal_id, _body().get('targets') or [],
                                        _actor(ds))
    return ok({'goals': results}, '目标已级联')


# ===========================================================================
# 模板 / 分区 / 周期
# ===========================================================================
@performance_bp.route('/api/v1/performance/templates', methods=['POST'])
@login_required
@require_permission('performance_template:create')
@_handle
def post_template():
    from meta.services import performance_admin_service as admin
    ds = _get_data_source()
    return ok({'template': admin.create_template(ds, _body(), _actor(ds))},
              '模板已创建')


@performance_bp.route('/api/v1/performance/templates/<int:template_id>',
                      methods=['PATCH'])
@login_required
@require_permission('performance_template:update')
@_handle
def patch_template(template_id: int):
    from meta.services import performance_admin_service as admin
    ds = _get_data_source()
    return ok({'template': admin.update_template(ds, template_id, _body(),
                                                 _actor(ds))}, '模板已更新')


@performance_bp.route('/api/v1/performance/templates/<int:template_id>/activate',
                      methods=['POST'])
@login_required
@require_permission('performance_template:update')
@_handle
def post_template_activate(template_id: int):
    from meta.services import performance_admin_service as admin
    ds = _get_data_source()
    return ok({'template': admin.activate_template(ds, template_id, _actor(ds))},
              '模板已启用')


@performance_bp.route('/api/v1/performance/templates/<int:template_id>/sections',
                      methods=['POST'])
@login_required
@require_permission('performance_template:update')
@_handle
def post_section(template_id: int):
    from meta.services import performance_admin_service as admin
    ds = _get_data_source()
    return ok({'section': admin.create_section(ds, template_id, _body(),
                                               _actor(ds))}, '分区已创建')


@performance_bp.route('/api/v1/performance/sections/<int:section_id>',
                      methods=['PATCH'])
@login_required
@require_permission('performance_template:update')
@_handle
def patch_section(section_id: int):
    from meta.services import performance_admin_service as admin
    ds = _get_data_source()
    return ok({'section': admin.update_section(ds, section_id, _body(),
                                               _actor(ds))}, '分区已更新')


@performance_bp.route('/api/v1/performance/sections/<int:section_id>',
                      methods=['DELETE'])
@login_required
@require_permission('performance_template:update')
@_handle
def delete_section(section_id: int):
    from meta.services import performance_admin_service as admin
    ds = _get_data_source()
    admin.delete_section(ds, section_id, _actor(ds))
    return ok({}, '分区已删除')


@performance_bp.route('/api/v1/performance/cycles', methods=['POST'])
@login_required
@require_permission('performance_cycle:create')
@_handle
def post_cycle():
    from meta.services import performance_admin_service as admin
    ds = _get_data_source()
    return ok({'cycle': admin.create_cycle(ds, _body(), _actor(ds))},
              '周期已创建')


@performance_bp.route('/api/v1/performance/cycles/<int:cycle_id>/start',
                      methods=['POST'])
@login_required
@require_permission('performance_cycle:start')
@_handle
def post_cycle_start(cycle_id: int):
    from meta.services import performance_admin_service as admin
    ds = _get_data_source()
    return ok({'cycle': admin.start_cycle(ds, cycle_id, _actor(ds))},
              '周期已启动')


@performance_bp.route('/api/v1/performance/cycles/<int:cycle_id>/close',
                      methods=['POST'])
@login_required
@require_permission('performance_cycle:close')
@_handle
def post_cycle_close(cycle_id: int):
    from meta.services import performance_admin_service as admin
    ds = _get_data_source()
    return ok({'cycle': admin.close_cycle(ds, cycle_id, _actor(ds))},
              '周期已关闭')


@performance_bp.route('/api/v1/performance/cycles/<int:cycle_id>/cancel',
                      methods=['POST'])
@login_required
@require_permission('performance_cycle:update')
@_handle
def post_cycle_cancel(cycle_id: int):
    from meta.services import performance_admin_service as admin
    ds = _get_data_source()
    return ok({'cycle': admin.cancel_cycle(ds, cycle_id, _actor(ds))},
              '周期已取消')


@performance_bp.route('/api/v1/performance/cycles/<int:cycle_id>/generate-reviews',
                      methods=['POST'])
@login_required
@require_permission('performance_review:create')
@_handle
def post_generate_reviews(cycle_id: int):
    from meta.services import performance_admin_service as admin
    from meta.services import performance_service
    ds = _get_data_source()
    body = _body()
    result = admin.generate_reviews(ds, cycle_id,
                                    employee_ids=body.get('employee_ids'),
                                    actor=_actor(ds))
    for item in result.get('created', []):
        try:
            performance_service.start_review(ds, item['review_id'], _actor(ds))
        except PerformanceError:
            pass
    return ok(result, '评审已生成')


# ===========================================================================
# 评审
# ===========================================================================
@performance_bp.route('/api/v1/performance/reviews', methods=['GET'])
@login_required
@require_permission('performance_review:read')
@_handle
def get_reviews():
    from meta.services import performance_service as svc
    ds = _get_data_source()
    actor = _actor(ds)
    where = ['1=1']
    params = []
    for field in ('cycle_id', 'employee_id', 'manager_employee_id', 'status'):
        value = request.args.get(field)
        if value not in (None, ''):
            where.append('%s = ?' % field)
            params.append(int(value) if field.endswith('_id') else value)
    rows = list(tenant_scoped_query(ds, 
        'SELECT * FROM performance_reviews WHERE %s ORDER BY id DESC'
        % ' AND '.join(where), params))
    items = []
    for row in rows:
        try:
            items.append(svc.serialize_review_for(ds, actor, row))
        except PerformanceError:
            continue
    return ok({'items': items})


@performance_bp.route('/api/v1/performance/reviews/<int:review_id>',
                      methods=['GET'])
@login_required
@require_permission('performance_review:read')
@_handle
def get_review(review_id: int):
    from meta.services import performance_service as svc
    ds = _get_data_source()
    review = svc.load_review(ds, review_id)
    if not review:
        raise PerformanceError('PERF_REVIEW_NOT_FOUND', '评审不存在', 404)
    return ok({'review': svc.serialize_review_for(ds, _actor(ds), review)})


@performance_bp.route('/api/v1/performance/reviews/<int:review_id>/start',
                      methods=['POST'])
@login_required
@require_permission('performance_review:start')
@_handle
def post_review_start(review_id: int):
    from meta.services import performance_service as svc
    ds = _get_data_source()
    return ok({'review': svc.start_review(ds, review_id, _actor(ds))},
              '评审已启动')


@performance_bp.route('/api/v1/performance/reviews/<int:review_id>/self-eval',
                      methods=['POST'])
@login_required
@require_permission('performance_review:submit_self')
@_handle
def post_review_self_eval(review_id: int):
    from meta.services import performance_service as svc
    ds = _get_data_source()
    body = _body()
    return ok({'review': svc.submit_self_eval(
        ds, review_id, body.get('ratings') or [], _actor(ds))}, '自评已提交')


@performance_bp.route('/api/v1/performance/reviews/<int:review_id>/participants',
                      methods=['POST'])
@login_required
@require_permission('performance_review:request_participant')
@_handle
def post_review_participant(review_id: int):
    from meta.services import performance_service as svc
    ds = _get_data_source()
    return ok({'participant': svc.add_participant(ds, review_id, _body(),
                                                  _actor(ds))}, '参与者已添加')


@performance_bp.route('/api/v1/performance/participants/<int:participant_id>/submit',
                      methods=['POST'])
@login_required
@require_permission('performance_review:update')
@_handle
def post_participant_submit(participant_id: int):
    from meta.services import performance_service as svc
    ds = _get_data_source()
    body = _body()
    return ok({'review': svc.submit_participant_feedback(
        ds, participant_id, body.get('ratings') or [], _actor(ds))},
        '参与者反馈已提交')


@performance_bp.route('/api/v1/performance/participants/<int:participant_id>/decline',
                      methods=['POST'])
@login_required
@require_permission('performance_review:update')
@_handle
def post_participant_decline(participant_id: int):
    from meta.services import performance_service as svc
    ds = _get_data_source()
    return ok({'review': svc.decline_participant(
        ds, participant_id, _body().get('reason'), _actor(ds))},
        '参与者已拒绝')


@performance_bp.route('/api/v1/performance/participants/<int:participant_id>/cancel',
                      methods=['POST'])
@login_required
@require_permission('performance_review:request_participant')
@_handle
def post_participant_cancel(participant_id: int):
    from meta.services import performance_service as svc
    ds = _get_data_source()
    return ok({'review': svc.cancel_participant(
        ds, participant_id, _body().get('reason'), _actor(ds))},
        '参与者已取消')


@performance_bp.route('/api/v1/performance/reviews/<int:review_id>/manager-eval',
                      methods=['POST'])
@login_required
@require_permission('performance_review:submit_manager')
@_handle
def post_review_manager_eval(review_id: int):
    from meta.services import performance_service as svc
    ds = _get_data_source()
    body = _body()
    return ok({'review': svc.submit_manager_eval(
        ds, review_id, body.get('ratings') or [], _actor(ds),
        manual_input=body.get('manual_input'))}, '经理评估已提交')


@performance_bp.route('/api/v1/performance/reviews/<int:review_id>/approval',
                      methods=['POST'])
@login_required
@require_permission('performance_review:approve')
@_handle
def post_review_approval(review_id: int):
    from meta.services import performance_service as svc
    ds = _get_data_source()
    body = _body()
    return ok({'review': svc.handle_approval(
        ds, review_id, body.get('decision'), _actor(ds),
        body.get('comment'))}, '审批已处理')


@performance_bp.route('/api/v1/performance/reviews/<int:review_id>/acknowledge',
                      methods=['POST'])
@login_required
@require_permission('performance_review:acknowledge')
@_handle
def post_review_acknowledge(review_id: int):
    from meta.services import performance_service as svc
    ds = _get_data_source()
    return ok({'review': svc.acknowledge(ds, review_id, _actor(ds))},
              '评审已确认')


@performance_bp.route('/api/v1/performance/reviews/<int:review_id>/cancel',
                      methods=['POST'])
@login_required
@require_permission('performance_review:cancel')
@_handle
def post_review_cancel(review_id: int):
    from meta.services import performance_service as svc
    ds = _get_data_source()
    return ok({'review': svc.cancel_review(
        ds, review_id, _body().get('reason'), _actor(ds))}, '评审已取消')


@performance_bp.route('/api/v1/performance/reviews/<int:review_id>/reopen',
                      methods=['POST'])
@login_required
@require_permission('performance_review:reopen')
@_handle
def post_review_reopen(review_id: int):
    from meta.services import performance_service as svc
    ds = _get_data_source()
    return ok({'review': svc.reopen_review(
        ds, review_id, _body().get('reason'), _actor(ds))}, '评审已重开')


@performance_bp.route('/api/v1/performance/reviews/<int:review_id>/transfer-manager',
                      methods=['POST'])
@login_required
@require_permission('performance_review:transfer_manager')
@_handle
def post_review_transfer_manager(review_id: int):
    from meta.services import performance_service as svc
    ds = _get_data_source()
    body = _body()
    return ok({'review': svc.transfer_manager(
        ds, review_id, body.get('new_manager_employee_id'), _actor(ds))},
        '经理已转移')


@performance_bp.route('/api/v1/performance/reviews/<int:review_id>/override-score',
                      methods=['POST'])
@login_required
@require_permission('performance_review:override_score')
@_handle
def post_review_override_score(review_id: int):
    from meta.services import performance_service as svc
    ds = _get_data_source()
    body = _body()
    return ok({'review': svc.override_score(
        ds, review_id, body.get('override_reason'),
        overall_score=body.get('overall_score'),
        rating_level_id=body.get('rating_level_id'), actor=_actor(ds))},
        '分数已覆盖')


@performance_bp.route('/api/v1/performance/reviews/<int:review_id>/items',
                      methods=['POST'])
@login_required
@require_permission('performance_review:update')
@_handle
def post_review_item(review_id: int):
    from meta.services import performance_admin_service as admin
    ds = _get_data_source()
    return ok({'item': admin.add_item(ds, review_id, _body(), _actor(ds))},
              '评审项已添加')


@performance_bp.route(
    '/api/v1/performance/reviews/<int:review_id>/items/<int:item_id>',
    methods=['DELETE'])
@login_required
@require_permission('performance_review:update')
@_handle
def delete_review_item(review_id: int, item_id: int):
    from meta.services import performance_admin_service as admin
    ds = _get_data_source()
    admin.remove_item(ds, review_id, item_id, _actor(ds))
    return ok({}, '评审项已删除')


@performance_bp.route('/api/v1/performance/results', methods=['GET'])
@login_required
@require_permission('performance_result:read')
@_handle
def get_results():
    from meta.services import performance_service as svc
    ds = _get_data_source()
    items = svc.get_results(
        ds, _actor(ds), cycle_id=request.args.get('cycle_id'),
        employee_id=request.args.get('employee_id'))
    return ok({'items': items})


# ===========================================================================
# 反馈
# ===========================================================================
@performance_bp.route('/api/v1/performance/feedbacks', methods=['GET'])
@login_required
@require_permission('performance_feedback:read')
@_handle
def get_feedbacks():
    from meta.services import performance_feedback_service as svc
    ds = _get_data_source()
    filters = {k: request.args.get(k) for k in (
        'subject_employee_id', 'provider_employee_id', 'review_id',
        'feedback_type', 'status', 'visibility')
        if request.args.get(k) not in (None, '')}
    return ok({'items': svc.list_visible_feedbacks(ds, _actor(ds), filters)})


@performance_bp.route('/api/v1/performance/feedbacks/anytime', methods=['POST'])
@login_required
@require_permission('performance_feedback:create')
@_handle
def post_feedback_anytime():
    from meta.services import performance_feedback_service as svc
    ds = _get_data_source()
    return ok({'feedback': svc.create_anytime(ds, _body(), _actor(ds))},
              '随时反馈已提交')


@performance_bp.route('/api/v1/performance/feedbacks/request', methods=['POST'])
@login_required
@require_permission('performance_feedback:create')
@_handle
def post_feedback_request():
    from meta.services import performance_feedback_service as svc
    ds = _get_data_source()
    return ok({'feedback': svc.request_feedback(ds, _body(), _actor(ds))},
              '请求反馈已发起')


@performance_bp.route('/api/v1/performance/feedbacks/review', methods=['POST'])
@login_required
@require_permission('performance_feedback:create')
@_handle
def post_feedback_review():
    from meta.services import performance_feedback_service as svc
    ds = _get_data_source()
    return ok({'feedback': svc.create_review_feedback(ds, _body(), _actor(ds))},
              '评审反馈已创建')


@performance_bp.route('/api/v1/performance/feedbacks/<int:feedback_id>',
                      methods=['GET'])
@login_required
@require_permission('performance_feedback:read')
@_handle
def get_feedback(feedback_id: int):
    from meta.services import performance_feedback_service as svc
    ds = _get_data_source()
    row = svc.load_feedback(ds, feedback_id)
    if not row:
        raise PerformanceError('PERF_FEEDBACK_NOT_FOUND', '反馈不存在', 404)
    return ok({'feedback': svc.serialize_feedback_for(ds, _actor(ds), row)})


@performance_bp.route('/api/v1/performance/feedbacks/<int:feedback_id>/submit',
                      methods=['POST'])
@login_required
@require_permission('performance_feedback:update')
@_handle
def post_feedback_submit(feedback_id: int):
    from meta.services import performance_feedback_service as svc
    ds = _get_data_source()
    return ok({'feedback': svc.submit_feedback(
        ds, feedback_id, _body().get('body'), _actor(ds))}, '反馈已提交')


@performance_bp.route('/api/v1/performance/feedbacks/<int:feedback_id>/decline',
                      methods=['POST'])
@login_required
@require_permission('performance_feedback:update')
@_handle
def post_feedback_decline(feedback_id: int):
    from meta.services import performance_feedback_service as svc
    ds = _get_data_source()
    return ok({'feedback': svc.decline_feedback(
        ds, feedback_id, _body().get('reason'), _actor(ds))}, '反馈已拒绝')


# ===========================================================================
# 校准
# ===========================================================================
@performance_bp.route('/api/v1/performance/calibrations', methods=['POST'])
@login_required
@require_permission('calibration_session:create')
@_handle
def post_calibration():
    from meta.services import calibration_service as svc
    ds = _get_data_source()
    return ok({'session': svc.create_session(ds, _body(), _actor(ds))},
              '校准场次已创建')


@performance_bp.route('/api/v1/performance/calibrations/<int:session_id>/open',
                      methods=['POST'])
@login_required
@require_permission('calibration_session:manage')
@_handle
def post_calibration_open(session_id: int):
    from meta.services import calibration_service as svc
    ds = _get_data_source()
    return ok({'session': svc.open_session(ds, session_id, _actor(ds))},
              '校准场次已打开')


@performance_bp.route('/api/v1/performance/calibrations/<int:session_id>/sync',
                      methods=['POST'])
@login_required
@require_permission('calibration_session:manage')
@_handle
def post_calibration_sync(session_id: int):
    from meta.services import calibration_service as svc
    ds = _get_data_source()
    return ok(svc.sync_session(ds, session_id, _actor(ds)), '校准场次已同步')


@performance_bp.route('/api/v1/performance/calibrations/<int:session_id>/submit',
                      methods=['POST'])
@login_required
@require_permission('calibration_session:manage')
@_handle
def post_calibration_submit(session_id: int):
    from meta.services import calibration_service as svc
    ds = _get_data_source()
    return ok(svc.submit_session(ds, session_id, _actor(ds)), '校准已提交')


@performance_bp.route('/api/v1/performance/calibrations/<int:session_id>/cancel',
                      methods=['POST'])
@login_required
@require_permission('calibration_session:manage')
@_handle
def post_calibration_cancel(session_id: int):
    from meta.services import calibration_service as svc
    ds = _get_data_source()
    return ok({'session': svc.cancel_session(ds, session_id, _actor(ds))},
              '校准场次已取消')


@performance_bp.route('/api/v1/performance/calibrations/<int:session_id>',
                      methods=['GET'])
@login_required
@require_permission('calibration_session:read')
@_handle
def get_calibration(session_id: int):
    from meta.services import calibration_service as svc
    ds = _get_data_source()
    return ok(svc.list_placements(ds, session_id, _actor(ds)))


@performance_bp.route('/api/v1/performance/placements/<int:placement_id>',
                      methods=['PATCH'])
@login_required
@require_permission('calibration_session:manage')
@_handle
def patch_placement(placement_id: int):
    from meta.services import calibration_service as svc
    ds = _get_data_source()
    return ok({'placement': svc.update_placement(
        ds, placement_id, _body(), _actor(ds))}, '校准明细已更新')


def register_performance_blueprint(app) -> None:
    app.register_blueprint(performance_bp)
