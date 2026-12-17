# -*- coding: utf-8 -*-
"""[B3-T7/T8] 绩效端到端服务测试：目标/模板/周期/评审/360/审批/校准/反馈/结果契约。"""
import pytest

from meta.services import calibration_service as cal
from meta.services import goal_service
from meta.services import performance_admin_service as admin
from meta.services import performance_feedback_service as feedback_svc
from meta.services import performance_service as svc
from meta.services.performance_score import PerformanceError


def _seed_world(db):
    ds = db.ds
    org_id = ds.insert('orgs', {
        'code': 'PERF_ORG', 'name': '总部', 'org_type': 'company',
        'status': 'active'})
    emps = {}
    for key, no, uid, manager in (
            ('mgr', 'E001', 9001, None),
            ('emp', 'E002', 9002, 'mgr'),
            ('peer', 'E003', 9003, None),
            ('peer2', 'E004', 9004, None)):
        party_id = ds.insert('parties', {
            'code': 'P_' + no, 'name': '人员' + no, 'party_type': 'person',
            'status': 'active'})
        profile_id = ds.insert('person_profiles', {'party_id': party_id})
        emp_id = ds.insert('employees', {
            'employee_no': no, 'name': '人员' + no,
            'person_profile_id': profile_id,
            'org_id': org_id, 'status': 'active',
            'hire_date': '2024-01-01',
            'manager_employee_id': emps[manager]['id'] if manager else None})
        emps[key] = {'id': emp_id, 'user_id': uid}
    scale = ds.query("SELECT * FROM rating_scales WHERE code='SCALE_1_5'")[0]
    levels = list(ds.query(
        'SELECT * FROM rating_scale_levels WHERE scale_id = ? ORDER BY score',
        [scale['id']]))
    return {'org_id': org_id, 'emps': emps, 'scale': scale, 'levels': levels}


def _level_id(world, score):
    for lvl in world['levels']:
        if float(lvl['score']) == float(score):
            return int(lvl['id'])
    raise AssertionError('no level %s' % score)


def _actor(world, key='mgr', **extra):
    emp_id = world['emps'][key]['id']
    actor = {'employee_id': emp_id, 'user_id': world['emps'][key]['user_id'],
             'permissions': set(), 'is_hr': False}
    actor.update(extra)
    return actor


def _hr_actor():
    return {'employee_id': None, 'user_id': 1, 'permissions': set(), 'is_hr': True}


def _make_template(db, *, approval=False, ack=True, participants=False,
                   self_eval=True, calc_method='WEIGHTED_AVERAGE', scale_id=None):
    ds = db.ds
    tpl = admin.create_template(ds, {
        'code': 'TPL_%s_%s' % (int(approval), int(ack)),
        'name': '年度模板', 'template_type': 'ANNUAL', 'scale_id': scale_id,
        'calc_method': calc_method,
        'is_self_eval_enabled': int(self_eval),
        'is_participant_enabled': int(participants),
        'is_approval_required': int(approval),
        'is_employee_ack_required': int(ack),
    })
    goal_sec = admin.create_section(ds, tpl['id'], {
        'section_type': 'GOAL', 'name': '目标', 'weight': 60})
    comp_sec = admin.create_section(ds, tpl['id'], {
        'section_type': 'COMPETENCY', 'name': '能力', 'weight': 40})
    summary_sec = admin.create_section(ds, tpl['id'], {
        'section_type': 'SUMMARY', 'name': '总体评语'})
    admin.activate_template(ds, tpl['id'])
    return {'template': admin._must_template(ds, tpl['id']),
            'goal_section': goal_sec, 'comp_section': comp_sec,
            'summary_section': summary_sec}


def _make_cycle(db, tpl, code='CYC1'):
    ds = db.ds
    cycle = admin.create_cycle(ds, {
        'code': code, 'name': '2026 年度', 'cycle_type': 'ANNUAL',
        'template_id': tpl['id'], 'period_start': '2026-01-01',
        'period_end': '2026-12-31'})
    admin.start_cycle(ds, cycle['id'])
    return admin._must_cycle(ds, cycle['id'])


def _review_for(db, world, cycle, employee_key='emp'):
    result = admin.generate_reviews(db.ds, cycle['id'],
                                    employee_ids=[world['emps'][employee_key]['id']])
    review_id = result['created'][0]['review_id']
    svc.start_review(db.ds, review_id)
    return svc.load_review(db.ds, review_id)


# ---------------------------------------------------------------------------
# 目标
# ---------------------------------------------------------------------------
def test_goal_cycle_lock_progress_and_cascade(db):
    world = _seed_world(db)
    ds = db.ds
    emp_actor = _actor(world, 'emp')
    goal = goal_service.create_goal(ds, {
        'title': '销售额达成', 'goal_type': 'PERFORMANCE',
        'owner_type': 'EMPLOYEE', 'owner_id': world['emps']['emp']['id'],
        'period_start': '2026-01-01', 'period_end': '2026-12-31',
        'weight': 1, 'target_value': 100}, emp_actor)
    assert goal['goal_no'].startswith('GOAL-')
    goal = goal_service.publish_goal(ds, goal['id'], emp_actor)
    assert goal['status'] == 'ACTIVE'

    # 进度越界 422；100% 不自动 ACHIEVED
    with pytest.raises(PerformanceError) as exc:
        goal_service.update_progress(ds, goal['id'], progress_pct=120)
    assert exc.value.code == 'PERF_PROGRESS_OUT_OF_RANGE'
    goal = goal_service.update_progress(ds, goal['id'], progress_pct=100)
    assert goal['status'] == 'ACTIVE'
    assert float(goal['progress_pct']) == 100

    # 成环检测
    child = goal_service.create_goal(ds, {
        'title': '子目标', 'goal_type': 'OPERATIONAL',
        'owner_type': 'EMPLOYEE', 'owner_id': world['emps']['emp']['id'],
        'period_start': '2026-01-01', 'period_end': '2026-12-31',
        'parent_goal_id': goal['id']}, emp_actor)
    with pytest.raises(PerformanceError) as exc:
        goal_service.update_goal(ds, goal['id'],
                                 {'parent_goal_id': child['id']}, emp_actor)
    assert exc.value.code == 'PERF_GOAL_CYCLE_DETECTED'

    # 级联复制：幂等
    copied = goal_service.cascade_goal(ds, goal['id'], [{
        'owner_type': 'EMPLOYEE', 'owner_id': world['emps']['peer']['id']}],
        _hr_actor())
    assert copied[0]['source_type'] == 'CASCADE'
    again = goal_service.cascade_goal(ds, goal['id'], [{
        'owner_type': 'EMPLOYEE', 'owner_id': world['emps']['peer']['id']}],
        _hr_actor())
    assert again[0]['id'] == copied[0]['id']

    # 可见性：PRIVATE 对无关同事不可读
    with pytest.raises(PerformanceError) as exc:
        goal_service.get_goal_for(ds, _actor(world, 'peer2'), goal['id'])
    assert exc.value.code == 'PERF_GOAL_FORBIDDEN'


def test_goal_locked_after_review_items(db):
    world = _seed_world(db)
    ds = db.ds
    emp_actor = _actor(world, 'emp')
    goal = goal_service.create_goal(ds, {
        'title': '客户满意度', 'goal_type': 'PERFORMANCE',
        'owner_type': 'EMPLOYEE', 'owner_id': world['emps']['emp']['id'],
        'period_start': '2026-01-01', 'period_end': '2026-12-31',
        'weight': 2}, emp_actor)
    goal = goal_service.publish_goal(ds, goal['id'], emp_actor)
    tpl = _make_template(db, scale_id=world['scale']['id'])
    cycle = _make_cycle(db, tpl['template'])
    review = _review_for(db, world, cycle)

    refreshed = goal_service.load_goal(ds, goal['id'])
    assert int(refreshed['is_locked']) == 1

    # 定义字段锁定 409；进度仍可改
    with pytest.raises(PerformanceError) as exc:
        goal_service.update_goal(ds, goal['id'], {'title': '改名'}, emp_actor)
    assert exc.value.code == 'PERF_GOAL_LOCKED'
    updated = goal_service.update_progress(ds, goal['id'], progress_pct=50,
                                           actor=emp_actor)
    assert float(updated['progress_pct']) == 50
    assert review['status'] == 'SELF_EVAL'


# ---------------------------------------------------------------------------
# 评审全流程（自评 → 经理 → 确认 → 完成）+ 结果契约
# ---------------------------------------------------------------------------
def test_review_full_flow_and_results(db):
    world = _seed_world(db)
    ds = db.ds
    emp_actor = _actor(world, 'emp')
    mgr_actor = _actor(world, 'mgr')
    hr = _hr_actor()
    goal = goal_service.create_goal(ds, {
        'title': '交付准时率', 'goal_type': 'PERFORMANCE',
        'owner_type': 'EMPLOYEE', 'owner_id': world['emps']['emp']['id'],
        'period_start': '2026-01-01', 'period_end': '2026-12-31',
        'weight': 100}, emp_actor)
    goal_service.publish_goal(ds, goal['id'], emp_actor)

    tpl = _make_template(db, scale_id=world['scale']['id'])
    cycle = _make_cycle(db, tpl['template'])
    review = _review_for(db, world, cycle)
    items = list(ds.query(
        'SELECT * FROM performance_review_items WHERE review_id = ?',
        [review['id']]))
    assert len(items) == 1
    goal_item = items[0]
    # 手动加一个能力项（COMPETENCY 分区权重 40）
    skill_id = ds.insert('skills', {
        'code': 'SK_DELIVERY', 'name': '交付能力', 'category': 'trade'})
    comp_item = admin.add_item(ds, review['id'], {
        'item_type': 'COMPETENCY', 'section_id': tpl['comp_section']['id'],
        'ref_id': skill_id, 'weight': 1.0})
    assert comp_item['item_type'] == 'COMPETENCY'

    # 自评
    review = svc.submit_self_eval(ds, review['id'], [
        {'item_id': goal_item['id'],
         'rating_level_id': _level_id(world, 4), 'comment': '完成不错'},
        {'item_id': comp_item['id'],
         'rating_level_id': _level_id(world, 4)}], emp_actor)
    assert review['status'] == 'MANAGER_EVAL'
    assert review['self_submitted_at']

    # 经理评估：缺失必填分区评分 → 422
    with pytest.raises(PerformanceError) as exc:
        svc.submit_manager_eval(ds, review['id'], [
            {'item_id': goal_item['id'],
             'rating_level_id': _level_id(world, 5)}], mgr_actor)
    assert exc.value.code == 'PERF_MANAGER_RATING_REQUIRED'

    # 经理评估：0.6*5 + 0.4*3 = 4.2 → level 4
    review = svc.submit_manager_eval(ds, review['id'], [
        {'item_id': goal_item['id'], 'rating_level_id': _level_id(world, 5),
         'comment': '超额完成'},
        {'item_id': comp_item['id'], 'rating_level_id': _level_id(world, 3)}],
        mgr_actor)
    assert review['status'] == 'SHARED'
    assert float(review['calculated_score']) == pytest.approx(4.2)
    assert float(review['overall_score']) == pytest.approx(4.2)
    assert int(review['rating_level_id']) == _level_id(world, 4)

    # 员工共享前取 effective/评分裁剪；共享后可读 overall_score 与 effective
    detail = svc.serialize_review_for(ds, emp_actor, review)
    assert detail['effective_level_id'] == _level_id(world, 4)
    assert 'calculated_score' not in detail
    assert 'rating_level_id' not in detail

    # override_score: 必填原因、不改 calculated_score
    with pytest.raises(PerformanceError) as exc:
        svc.override_score(ds, review['id'], '', overall_score=4.5,
                           actor=_actor(world, 'mgr',
                                        permissions={'performance_review:override_score'}))
    assert exc.value.code == 'PERF_REASON_REQUIRED'
    hr_override = _hr_actor()
    hr_override['permissions'] = {'performance_review:override_score'}
    review = svc.override_score(ds, review['id'], '校准委员会决议',
                                overall_score=4.6, actor=hr_override)
    assert float(review['calculated_score']) == pytest.approx(4.2)
    assert float(review['overall_score']) == pytest.approx(4.6)
    assert int(review['rating_level_id']) == _level_id(world, 5)

    # 确认完成
    ack_actor = dict(emp_actor,
                     permissions={'performance_review:acknowledge'})
    review = svc.acknowledge(ds, review['id'], ack_actor)
    assert review['status'] == 'COMPLETED'
    assert review['completed_at']

    results = svc.get_results(ds, {**hr, 'permissions': {'performance_result:read'}},
                              cycle_id=cycle['id'])
    assert len(results) == 1
    assert results[0]['effective_level_id'] == _level_id(world, 5)
    assert results[0]['overall_score'] == pytest.approx(4.6)

    # 重开：保留分数，清校准/完成时间；取消需原因
    hr_reopen = _hr_actor()
    hr_reopen['permissions'] = {'performance_review:reopen'}
    with pytest.raises(PerformanceError) as exc:
        svc.reopen_review(ds, review['id'], '', hr_reopen)
    assert exc.value.code == 'PERF_REASON_REQUIRED'
    reopened = svc.reopen_review(ds, review['id'], '指标复核', hr_reopen)
    assert reopened['status'] == 'MANAGER_EVAL'
    assert float(reopened['calculated_score']) == pytest.approx(4.2)
    assert reopened['completed_at'] is None
    assert reopened['calibrated_level_id'] is None


# ---------------------------------------------------------------------------
# 审批 + 参与者 + 不需要确认
# ---------------------------------------------------------------------------
def test_review_participant_and_approval_flow(db):
    world = _seed_world(db)
    ds = db.ds
    emp_actor = _actor(world, 'emp')
    mgr_actor = _actor(world, 'mgr')
    goal = goal_service.create_goal(ds, {
        'title': '项目上线', 'goal_type': 'PERFORMANCE',
        'owner_type': 'EMPLOYEE', 'owner_id': world['emps']['emp']['id'],
        'period_start': '2026-01-01', 'period_end': '2026-12-31'}, emp_actor)
    goal_service.publish_goal(ds, goal['id'], emp_actor)
    tpl = _make_template(db, approval=True, ack=True, participants=True,
                         scale_id=world['scale']['id'])
    cycle = _make_cycle(db, tpl['template'], code='CYC2')
    review = _review_for(db, world, cycle)
    item = list(ds.query('SELECT * FROM performance_review_items WHERE review_id=?',
                         [review['id']]))[0]
    svc.submit_self_eval(ds, review['id'], [
        {'item_id': item['id'], 'rating_level_id': _level_id(world, 4)}],
        emp_actor)

    # 添加参与者
    participant = svc.add_participant(ds, review['id'], {
        'participant_employee_id': world['emps']['peer']['id'],
        'role_code': 'PEER'}, mgr_actor)
    assert participant['status'] == 'REQUESTED'
    # 经理提交 → 进入 PARTICIPANT_FEEDBACK（还有未终态参与者）
    review = svc.submit_manager_eval(ds, review['id'], [
        {'item_id': item['id'], 'rating_level_id': _level_id(world, 4)}],
        mgr_actor)
    assert review['status'] == 'PARTICIPANT_FEEDBACK'

    peer_actor = _actor(world, 'peer')
    # 参与者只能落在自己名下：peer2 提交越权 403
    with pytest.raises(PerformanceError) as exc:
        svc.submit_participant_feedback(
            ds, participant['id'],
            [{'item_id': item['id'], 'rating_level_id': _level_id(world, 5)}],
            _actor(world, 'peer2'))
    assert exc.value.http_status == 403
    review = svc.submit_participant_feedback(
        ds, participant['id'],
        [{'item_id': item['id'], 'rating_level_id': _level_id(world, 5),
          'comment': '合作顺畅'}], peer_actor)
    assert review['status'] == 'PENDING_APPROVAL'

    # 审批任务已创建（type='approval'）
    approval_tasks = list(ds.query(
        "SELECT * FROM tasks WHERE type='approval' AND doc_ref_type='performance_review' "
        "AND doc_ref_id = ?", [str(review['id'])]))
    assert approval_tasks, '审批任务未创建'

    approver = {'employee_id': world['emps']['mgr']['id'], 'user_id': 9001,
                'permissions': {'performance_review:approve'},
                'is_approver': True}
    # 拒绝 → 回到 MANAGER_EVAL
    review = svc.handle_approval(ds, review['id'], 'reject', approver, '再核对')
    assert review['status'] == 'MANAGER_EVAL'
    # 重提 → 仍需走审批
    review = svc.submit_manager_eval(ds, review['id'], [
        {'item_id': item['id'], 'rating_level_id': _level_id(world, 5)}],
        mgr_actor)
    assert review['status'] == 'PENDING_APPROVAL'
    review = svc.handle_approval(ds, review['id'], 'approve', approver)
    assert review['status'] == 'SHARED'
    # 幂等重放
    again = svc.handle_approval(ds, review['id'], 'approve', approver)
    assert again['status'] == 'SHARED'


def test_self_eval_disabled_and_no_ack_template(db):
    world = _seed_world(db)
    ds = db.ds
    emp_actor = _actor(world, 'emp')
    mgr_actor = _actor(world, 'mgr')
    goal = goal_service.create_goal(ds, {
        'title': '自动化覆盖', 'goal_type': 'PERFORMANCE',
        'owner_type': 'EMPLOYEE', 'owner_id': world['emps']['emp']['id'],
        'period_start': '2026-01-01', 'period_end': '2026-12-31'}, emp_actor)
    goal_service.publish_goal(ds, goal['id'], emp_actor)
    tpl = _make_template(db, self_eval=False, ack=False,
                         scale_id=world['scale']['id'])
    cycle = _make_cycle(db, tpl['template'], code='CYC3')
    review = _review_for(db, world, cycle)
    assert review['status'] == 'MANAGER_EVAL'
    item = list(ds.query('SELECT * FROM performance_review_items WHERE review_id=?',
                         [review['id']]))[0]
    review = svc.submit_manager_eval(ds, review['id'], [
        {'item_id': item['id'], 'rating_level_id': _level_id(world, 4)}],
        mgr_actor)
    # 免审批 + 免确认 → 直接 COMPLETED
    assert review['status'] == 'COMPLETED'
    assert review['shared_at'] and review['completed_at']


# ---------------------------------------------------------------------------
# 校准
# ---------------------------------------------------------------------------
def test_calibration_submit_and_reopen(db):
    world = _seed_world(db)
    ds = db.ds
    emp_actor = _actor(world, 'emp')
    mgr_actor = _actor(world, 'mgr')
    goal = goal_service.create_goal(ds, {
        'title': '校准测试', 'goal_type': 'PERFORMANCE',
        'owner_type': 'EMPLOYEE', 'owner_id': world['emps']['emp']['id'],
        'period_start': '2026-01-01', 'period_end': '2026-12-31'}, emp_actor)
    goal_service.publish_goal(ds, goal['id'], emp_actor)
    tpl = _make_template(db, scale_id=world['scale']['id'])
    cycle = _make_cycle(db, tpl['template'], code='CYC4')
    review = _review_for(db, world, cycle)
    item = list(ds.query('SELECT * FROM performance_review_items WHERE review_id=?',
                         [review['id']]))[0]
    svc.submit_self_eval(ds, review['id'], [
        {'item_id': item['id'], 'rating_level_id': _level_id(world, 4)}],
        emp_actor)
    review = svc.submit_manager_eval(ds, review['id'], [
        {'item_id': item['id'], 'rating_level_id': _level_id(world, 4),
         'comment': '不错'}, ], mgr_actor)
    # 经理评估需要两个必填分区：能力分区 0 item 不阻塞（D33）
    assert review['status'] == 'SHARED'
    original_level = int(review['rating_level_id'])

    cal_actor = {'employee_id': None, 'user_id': 1,
                 'permissions': {'calibration_session:manage'},
                 'is_calibrator': True}
    session = cal.create_session(ds, {'cycle_id': cycle['id'],
                                      'name': '经理校准'}, cal_actor)
    assert session['session_no'].startswith('CAL-')
    # 非 PERFORMANCE 轴拒绝
    with pytest.raises(PerformanceError) as exc:
        cal.create_session(ds, {'cycle_id': cycle['id'], 'name': '九宫格',
                                'axis_mode': 'PERFORMANCE_POTENTIAL'}, cal_actor)
    assert exc.value.code == 'PERF_CALIBRATION_AXIS_UNSUPPORTED'

    session = cal.open_session(ds, session['id'], cal_actor)
    assert session['status'] == 'OPEN'
    stock = cal.list_placements(ds, session['id'], cal_actor)
    assert len(stock['placements']) == 1
    placement = stock['placements'][0]
    assert placement['original_level_id'] == original_level
    assert 'HIGH' in stock['board'] and 'LOW' in stock['board']

    new_level = _level_id(world, 5)
    # 改档必填原因
    with pytest.raises(PerformanceError) as exc:
        cal.update_placement(ds, placement['id'], {
            'calibrated_level_id': new_level}, cal_actor)
    assert exc.value.code == 'PERF_REASON_REQUIRED'
    cal.update_placement(ds, placement['id'], {
        'calibrated_level_id': new_level, 'reason': '关键项目贡献'}, cal_actor)
    result = cal.submit_session(ds, session['id'], cal_actor)
    assert len(result['applied']) == 1
    refreshed = svc.load_review(ds, review['id'])
    assert int(refreshed['calibrated_level_id']) == new_level
    assert int(refreshed['rating_level_id']) == original_level
    from meta.services.performance_score import effective_level
    assert effective_level(refreshed) == new_level

    # 已提交场次只读
    with pytest.raises(PerformanceError) as exc:
        cal.update_placement(ds, placement['id'], {
            'calibrated_level_id': original_level, 'reason': '反悔'}, cal_actor)
    assert exc.value.http_status == 409


# ---------------------------------------------------------------------------
# 反馈
# ---------------------------------------------------------------------------
def test_feedback_anytime_request_visibility(db):
    world = _seed_world(db)
    ds = db.ds
    peer_actor = _actor(world, 'peer')
    emp_actor = _actor(world, 'emp')
    mgr_actor = _actor(world, 'mgr')
    hr = _hr_actor()

    fb = feedback_svc.create_anytime(ds, {
        'subject_employee_id': world['emps']['emp']['id'],
        'provider_employee_id': world['emps']['peer']['id'],
        'body': '项目协作很顺畅', 'visibility': 'PUBLIC'}, peer_actor)
    assert fb['status'] == 'SUBMITTED'
    assert feedback_svc.serialize_feedback_for(ds, emp_actor, fb)['id'] == fb['id']
    # 无关同事不可见
    with pytest.raises(PerformanceError) as exc:
        feedback_svc.serialize_feedback_for(ds, _actor(world, 'peer2'), fb)
    assert exc.value.http_status == 403
    # 自己给自己发反馈拒绝
    with pytest.raises(PerformanceError) as exc:
        feedback_svc.create_anytime(ds, {
            'subject_employee_id': world['emps']['peer']['id'],
            'provider_employee_id': world['emps']['peer']['id'],
            'body': '自我表扬'}, peer_actor)
    assert exc.value.code == 'PERF_FEEDBACK_SELF_FORBIDDEN'

    # 请求反馈：对象本人发起 → 提供者提交
    req = feedback_svc.request_feedback(ds, {
        'subject_employee_id': world['emps']['emp']['id'],
        'provider_employee_id': world['emps']['peer2']['id'],
        'visibility': 'MANAGER_ONLY'}, emp_actor)
    assert req['status'] == 'REQUESTED'
    # 非提供者提交拒绝
    with pytest.raises(PerformanceError) as exc:
        feedback_svc.submit_feedback(ds, req['id'], '代写', peer_actor)
    assert exc.value.http_status == 403
    submitted = feedback_svc.submit_feedback(ds, req['id'], '配合度高',
                                             _actor(world, 'peer2'))
    assert submitted['status'] == 'SUBMITTED'
    # 经理可见 MANAGER_ONLY；对象本人不可见
    assert feedback_svc.serialize_feedback_for(ds, mgr_actor, submitted)['id']
    with pytest.raises(PerformanceError):
        feedback_svc.serialize_feedback_for(ds, emp_actor, submitted)

    # CONFIDENTIAL：HR 需 read_confidential
    conf = feedback_svc.create_anytime(ds, {
        'subject_employee_id': world['emps']['emp']['id'],
        'provider_employee_id': world['emps']['peer']['id'],
        'body': '敏感内容', 'visibility': 'CONFIDENTIAL'}, peer_actor)
    with pytest.raises(PerformanceError):
        feedback_svc.serialize_feedback_for(ds, hr, conf)
    hr_perm = dict(hr, permissions={'performance_feedback:read_confidential'})
    assert feedback_svc.serialize_feedback_for(ds, hr_perm, conf)['id'] == conf['id']


def test_manual_template_requires_manual_input(db):
    world = _seed_world(db)
    ds = db.ds
    emp_actor = _actor(world, 'emp')
    mgr_actor = _actor(world, 'mgr')
    goal = goal_service.create_goal(ds, {
        'title': '手动给分目标', 'goal_type': 'PERFORMANCE',
        'owner_type': 'EMPLOYEE', 'owner_id': world['emps']['emp']['id'],
        'period_start': '2026-01-01', 'period_end': '2026-12-31'}, emp_actor)
    goal_service.publish_goal(ds, goal['id'], emp_actor)
    tpl = _make_template(db, calc_method='MANUAL',
                         scale_id=world['scale']['id'])
    cycle = _make_cycle(db, tpl['template'], code='CYC5')
    review = _review_for(db, world, cycle)
    item = list(ds.query('SELECT * FROM performance_review_items WHERE review_id=?',
                         [review['id']]))[0]
    svc.submit_self_eval(ds, review['id'], [
        {'item_id': item['id'], 'rating_level_id': _level_id(world, 4)}],
        emp_actor)
    review = svc.submit_manager_eval(
        ds, review['id'],
        [{'item_id': item['id'], 'rating_level_id': _level_id(world, 4)}],
        mgr_actor, manual_input={'rating_level_id': _level_id(world, 5)})
    assert review['calculated_score'] is None
    assert float(review['overall_score']) == pytest.approx(5.0)
    assert int(review['rating_level_id']) == _level_id(world, 5)
