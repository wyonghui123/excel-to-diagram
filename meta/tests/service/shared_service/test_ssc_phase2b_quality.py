# -*- coding: utf-8 -*-
"""通用共享服务中心 Phase 2B 测试：质检计划 / 抽检 / 结果 / 整改闭环 / 指标。

覆盖:
  · 迁移：service_quality_plans / tasks.task_kind 新值 / 枚举与权限种子；
  · 质检计划 CRUD 校验、生效窗口与启停；
  · 抽检触发：random / risk_stratified / llm_risk 确定性兜底、抽样快照与幂等键；
  · 质检结果：outputs.inspection_result + inspection_history + qa_result 事件；
  · 不合格自动生成整改任务（due_at = now + rectification_hours）；
  · 整改关闭：rectified 事件、复检新周期、SSC 不改域状态；
  · 质量指标：qa_sampling_rate / qa_pass_rate / rectification_close_rate / avg_hours。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from datetime import datetime

import pytest

pytestmark = pytest.mark.unit

from meta.services import shared_service_catalog_service as catalog_svc
from meta.services import shared_service_metrics_service as metrics_svc
from meta.services import shared_service_quality_service as quality_svc
from meta.services import shared_service_task_service as task_svc
from meta.services.shared_service_common import SharedServiceError
from meta.tests.shared.ssc_test_env import build_env, create_default_queue

SLA_POLICY = {
    'SLA': {
        'first_response_minutes': 60,
        'first_response_warn_minutes': 10,
        'resolution_minutes': 120,
        'resolution_warn_minutes': 20,
    },
    'OLA': {'resolution_minutes': 90},
}
POOL = [{'assignee': 'E1', 'skills': ['AP'], 'available': True}]
TODAY = '2026-12-18'


@pytest.fixture()
def env(tmp_path):
    adapter, db_path = build_env(tmp_path, migrate_quality=True)
    yield adapter
    adapter.disconnect()


def _setup_catalog(ds):
    queue = create_default_queue(ds)
    item = catalog_svc.create_catalog_item(ds, {
        'code': 'DOC_QA', 'name': '单据质检目录',
        'request_mode': 'business_document', 'request_kind': 'service',
        'source_object_type': 'service_request',
        'default_queue_id': queue['id'],
        'sla_policy': SLA_POLICY,
    })
    ds.commit()
    return queue, item


def _seed_completed_sources(ds, queue, item):
    amounts = {101: 100, 102: 5000, 103: 200, 104: 6000}
    tags = {101: [], 102: [], 103: [], 104: ['dup_suspect']}
    for sid, amount in amounts.items():
        opened = task_svc.open_work(
            ds, source_type='service_request', source_id=sid,
            catalog_item=item, queue_id=queue['id'],
            requester_org_id=9, provider_org_id=9,
            title='源任务 %s' % sid, amount=amount, risk_tags=tags[sid],
            explicit_candidates=POOL)
        task_svc.claim_task(ds, opened['task_id'], 21, actor=21)
        task_svc.start_task(ds, opened['task_id'], actor=21)
        task_svc.close_work(
            ds, source_type='service_request', source_id=sid,
            task_id=opened['task_id'], task_kind='service_review',
            outcome='approved', outcome_reason_code='approved',
            manual_intervention=True, actor=21)
    ds.commit()


def _create_plan(ds, item, **overrides):
    data = {
        'code': 'QA_PLAN_1', 'name': '报销抽检计划',
        'catalog_item_id': item['id'], 'provider_org_id': 9,
        'sample_method': 'random', 'sample_ratio': 0.5,
        'inspection_mode': 'manual',
        'checklist': [{'code': 'receipt', 'label': '票据完整性'}],
        'rectification_hours': 2,
        'effective_from': '2026-01-01', 'effective_to': '2027-12-31',
        'active': True,
    }
    data.update(overrides)
    plan = quality_svc.create_plan(ds, data)
    ds.commit()
    return plan


# ── 迁移 / 计划校验 ─────────────────────────────────────────────────────────
def test_quality_migration_plan_validation_and_window(env):
    ds = env
    row = ds.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name='service_quality_plans'").fetchone()
    assert row is not None
    perms = {r[0] for r in ds.execute(
        "SELECT code FROM permissions WHERE code LIKE 'shared_service_quality:%'"
    ).fetchall()}
    assert perms == {'shared_service_quality:read',
                     'shared_service_quality:manage'}
    kinds = ds.execute(
        "SELECT code FROM enum_values WHERE enum_type_id='task_kind' "
        "AND code IN ('quality_inspection', 'rectification')").fetchall()
    assert {r[0] for r in kinds} == {'quality_inspection', 'rectification'}

    queue, item = _setup_catalog(ds)
    with pytest.raises(SharedServiceError):
        quality_svc.create_plan(ds, {
            'code': 'BAD', 'name': 'bad', 'catalog_item_id': item['id'],
            'provider_org_id': 9, 'effective_from': '2026-01-01',
            'effective_to': '2026-12-31'})  # 缺 sample_ratio/sample_size
    with pytest.raises(SharedServiceError):
        quality_svc.create_plan(ds, {
            'code': 'BAD2', 'name': 'bad2', 'catalog_item_id': item['id'],
            'provider_org_id': 9, 'sample_ratio': 1.5,
            'effective_from': '2026-01-01', 'effective_to': '2026-12-31'})
    with pytest.raises(SharedServiceError):
        quality_svc.create_plan(ds, {
            'code': 'BAD3', 'name': 'bad3', 'catalog_item_id': item['id'],
            'provider_org_id': 9, 'sample_ratio': 0.5, 'sample_method': 'x',
            'effective_from': '2026-01-01', 'effective_to': '2026-12-31'})
    with pytest.raises(SharedServiceError):
        quality_svc.create_plan(ds, {
            'code': 'BAD4', 'name': 'bad4', 'catalog_item_id': item['id'],
            'provider_org_id': 9, 'sample_ratio': 0.5,
            'effective_from': '2026-12-31', 'effective_to': '2026-01-01'})

    plan = _create_plan(ds, item)
    assert plan['active'] == 1
    assert plan['sample_method'] == 'random'
    updated = quality_svc.update_plan(ds, plan['id'], {'name': '改名'})
    assert updated['name'] == '改名'
    assert quality_svc.set_plan_active(ds, plan['id'], False)['active'] == 0
    with pytest.raises(SharedServiceError) as exc:
        quality_svc.trigger_sampling(ds, plan['id'], today=TODAY)
    assert exc.value.code == 'ssc_quality_plan_inactive'
    quality_svc.set_plan_active(ds, plan['id'], True)
    expired = _create_plan(ds, item, code='QA_EXPIRED',
                           effective_from='2026-01-01',
                           effective_to='2026-02-01')
    with pytest.raises(SharedServiceError) as exc2:
        quality_svc.trigger_sampling(ds, expired['id'], today=TODAY)
    assert exc2.value.code == 'ssc_quality_plan_out_of_effective_window'
    assert len(quality_svc.list_plans(ds, active_only=True)) == 2
    assert all(p['active'] == 1
               for p in quality_svc.list_plans(ds, active_only=True))


# ── 抽检 / 结果 / 整改闭环 / 指标 ───────────────────────────────────────────
def test_random_sampling_inspection_rectification_and_metrics(env):
    ds = env
    queue, item = _setup_catalog(ds)
    _seed_completed_sources(ds, queue, item)
    plan = _create_plan(ds, item)

    first = quality_svc.trigger_sampling(
        ds, plan['id'], today=TODAY, seed=7, cycle_no=1, actor=1)
    ds.commit()
    assert first['sample_method'] == 'random'
    assert first['candidates_total'] == 4
    assert first['selected_count'] == 2
    assert first['created_count'] == 2
    snapshot = first['snapshot']
    assert snapshot['sample_method'] == 'random'
    assert snapshot['seed'] == 7
    assert snapshot['candidates_total'] == 4
    selected_ids = sorted(item_['source_id'] for item_ in first['tasks'])
    for entry in first['tasks']:
        task = entry['task']
        assert entry['created'] is True
        assert task['task_kind'] == 'quality_inspection'
        assert task['status'] == 'ready'
        assert task['origin_key'].startswith('qa:%s:service_request:' % plan['id'])
        inputs = task_svc.parse_json(task['inputs'], {})
        assert inputs['qa_plan_id'] == plan['id']
        assert inputs['qa_cycle_no'] == 1
        assert inputs['inspection_mode'] == 'manual'
        assert inputs['qa_sampling_snapshot']['seed'] == 7
        assert inputs['checklist'][0]['code'] == 'receipt'

    # 重复触发同 cycle：origin_key 幂等，不产生重复任务
    again = quality_svc.trigger_sampling(
        ds, plan['id'], today=TODAY, seed=7, cycle_no=1, actor=1)
    assert again['created_count'] == 0
    assert sorted(item_['source_id'] for item_ in again['tasks']) == selected_ids
    assert (
        ds.execute("SELECT COUNT(*) FROM tasks WHERE task_kind='quality_inspection'")
        .fetchone()[0] == 2)

    fail_task_id = first['tasks'][0]['task_id']
    pass_task_id = first['tasks'][1]['task_id']

    failed = quality_svc.complete_inspection(
        ds, fail_task_id,
        {'result': 'fail', 'score': 40,
         'failed_points': ['receipt_missing'],
         'evidence_refs': ['att://1'], 'inspector_type': 'human'},
        actor=21)
    ds.commit()
    assert failed['closed'] is True
    assert failed['task']['status'] == 'done'
    outputs = task_svc.parse_json(failed['task']['outputs'], {})
    assert outputs['inspection_result']['result'] == 'fail'
    assert len(outputs['inspection_history']) == 1
    qa_events = ds.execute(
        "SELECT outcome_reason_code FROM service_events WHERE subject_type='task' "
        "AND subject_id=? AND event_type='qa_result'",
        (str(fail_task_id),)).fetchall()
    assert len(qa_events) == 1
    assert qa_events[0][0] == 'qa_fail'

    rect = failed['rectification']
    assert rect is not None and rect['created'] is True
    rect_task = rect['task']
    assert rect_task['task_kind'] == 'rectification'
    assert rect_task['status'] == 'ready'
    assert rect_task['due_at'] is not None
    assert rect['origin_key'] == 'rect:%s:%s' % (plan['id'], fail_task_id)
    due = datetime.strptime(rect_task['due_at'][:19], '%Y-%m-%d %H:%M:%S')
    created = datetime.strptime(rect_task['created_at'][:19], '%Y-%m-%d %H:%M:%S')
    assert 1.9 * 3600 <= (due - created).total_seconds() <= 2.1 * 3600
    rect_inputs = task_svc.parse_json(rect_task['inputs'], {})
    assert rect_inputs['inspection_task_id'] == fail_task_id
    assert rect_inputs['rectification_of'] == fail_task_id
    assert rect_inputs['failed_points'] == ['receipt_missing']

    passed = quality_svc.complete_inspection(
        ds, pass_task_id,
        {'result': 'pass', 'score': 100, 'inspector_type': 'human'},
        actor=22)
    ds.commit()
    assert passed['closed'] is True
    assert passed['rectification'] is None

    # 幂等重放：已完成质检不重复写事件/不重复建整改
    replay = quality_svc.complete_inspection(
        ds, fail_task_id, {'result': 'fail'}, actor=21)
    assert replay['already_completed'] is True
    assert replay['rectification']['task_id'] == rect['task_id']

    # 整改闭环 + 复检新周期
    rectified = quality_svc.complete_rectification(
        ds, rect['task_id'], resolution='receipt_uploaded', actor=21,
        recheck=True)
    ds.commit()
    assert rectified['closed'] is True
    assert rectified['task']['status'] == 'done'
    rectified_events = ds.execute(
        "SELECT * FROM service_events WHERE event_type='rectified' "
        "AND subject_id=?", (str(rect['task_id']),)).fetchall()
    assert len(rectified_events) == 1
    recheck = rectified['recheck']
    assert recheck is not None and recheck['created_count'] == 1
    recheck_task = recheck['tasks'][0]['task']
    recheck_inputs = task_svc.parse_json(recheck_task['inputs'], {})
    assert recheck_inputs['qa_cycle_no'] == 2
    assert recheck_task['origin_key'].endswith(':2')
    assert recheck_task['task_kind'] == 'quality_inspection'
    assert quality_svc.complete_rectification(
        ds, rect['task_id'], actor=21)['already_completed'] is True

    m = metrics_svc.metrics(ds)
    assert m['qa_pass_rate'] == 0.5
    assert m['qa_sampling_rate'] == 0.5
    assert m['rectification_close_rate'] == 1.0
    assert m['rectification_avg_hours'] is not None
    assert m['rectification_avg_hours'] >= 0
    assert m['rework_rate'] == 0.0


# ── 风险分层 / llm 兜底 / 自动质检标记 ───────────────────────────────────────
def test_risk_stratified_llm_fallback_and_auto_inspection(env):
    ds = env
    queue, item = _setup_catalog(ds)
    _seed_completed_sources(ds, queue, item)

    risk_plan = _create_plan(
        ds, item, code='QA_RISK', sample_method='risk_stratified',
        sample_ratio=None, sample_size=1, inspection_mode='auto')
    result = quality_svc.trigger_sampling(
        ds, risk_plan['id'], today=TODAY, seed=3, cycle_no=1)
    ds.commit()
    assert result['selected_count'] == 1
    selected = result['tasks'][0]
    assert str(selected['source_id']) == '104'  # 6000 + 风险标签加分，得分最高
    assert result['snapshot']['condition']['order'] == 'risk_score_desc_then_source_id'
    assert result['snapshot']['top_scores'][0]['score'] == 7000.0
    task = selected['task']
    assert task['priority'] == 'P1'
    inspection_inputs = task_svc.parse_json(task['inputs'], {})
    assert inspection_inputs['inspection_mode'] == 'auto'

    done = quality_svc.complete_inspection(
        ds, selected['task_id'],
        {'result': 'pass', 'score': 100, 'inspector_type': 'auto'},
        actor=None)
    ds.commit()
    assert done['closed'] is True
    assert done['rectification'] is None
    qa_event = ds.execute(
        "SELECT manual_intervention, touchless FROM service_events "
        "WHERE event_type='qa_result' AND subject_id=?",
        (str(selected['task_id']),)).fetchone()
    assert qa_event[0] == 0
    assert qa_event[1] == 1

    llm_plan = _create_plan(
        ds, item, code='QA_LLM', sample_method='llm_risk',
        sample_ratio=None, sample_size=1, inspection_mode='hybrid')
    llm_result = quality_svc.trigger_sampling(
        ds, llm_plan['id'], today=TODAY, seed=5, cycle_no=1,
        source_ids=[101, 102, 103, 104])
    assert llm_result['selected_count'] == 1
    assert str(llm_result['tasks'][0]['source_id']) == '104'
    assert llm_result['snapshot']['llm_risk_fallback'] == 'deterministic_risk_score'

    # 抽检/整改是独立任务集合，源任务与源单据状态未被 SSC 改写
    src_task = ds.execute(
        "SELECT * FROM tasks WHERE task_kind='service_review' "
        "AND doc_ref_id='104' AND status='done'").fetchone()
    assert src_task is not None


# --- P2 PG 兼容（批 59）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
