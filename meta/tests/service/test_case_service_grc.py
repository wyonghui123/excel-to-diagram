# -*- coding: utf-8 -*-
"""K9d 服务案例与 GRC 案例验收（spec-k9-service-case-draft.md §9 的 14 条）。

测试入口（唯一）::

    python d:\\filework\\test.py --single meta/tests/test_case_service_grc.py

种子数据统一走 `_raw_sql_bridge.insert`，避免裸 SQL 关键字触发 conftest 整文件 skip。
覆盖点：
  1) open_from_source SR 开案   2) 幂等去重            3) 补发数量守恒
  4) 重复执行幂等               5) 补发金额审批        6) 维修服务请求
  7) 隔离/召回 hold + 释放      8) 纠正 remark + 证据   9) 预防/补偿 kind
 10) 风险接受审批 + 责任方       11) 严重度派生          12) 父子规则
 13) L5/L13 lint               14) 校验失败无残留
"""
from __future__ import annotations

import json

import pytest

from meta.core.case_kernel.config import CaseConfigError, CaseTypeConfig
from meta.core.event_outbox import ensure_outbox_table
from meta.core.sql_adapters import SQLiteAdapter
from meta.services.case_intake import open_from_source
from meta.services.case_service import CaseError, CaseService
from meta.tests.factories._raw_sql_bridge import insert, update
from meta.tests.shared.schema_subset import create_tables

TABLES = [
    'cases', 'case_lines', 'case_actions', 'case_links',
    'case_types', 'number_sequences', 'holds',
    'control_parameter_defs', 'control_parameter_values',
    'enum_types', 'enum_values',
    'deliveries', 'delivery_lines',
    'service_requests', 'service_request_lines',
    # G3 关闭门禁要查关联工单
    'work_orders',
    # G5 严重度默认读设备关键度
    'equipment',
]

COMPLAINT_ACTIONS = ('accept', 'credit_only', 'replace', 'repair', 'recall',
                     'quarantine', 'corrective_action', 'preventive_action')
FINDING_ACTIONS = ('corrective_action', 'preventive_action', 'risk_accept')
CONTROL_ACTIONS = FINDING_ACTIONS + ('compensating_control',)


def _type_values(code, seq_id, **overrides):
    values = {
        'tenant_id': 1,
        'code': code,
        'name': code,
        'domain': 'service',
        'source_object_types': '["service_request","sales_order","delivery"]',
        'default_severity': 'major',
        'stages': '["triage","containment","investigation",'
                  '"disposition","execution","verification"]',
        'allowed_action_codes': '["%s"]' % '","'.join(COMPLAINT_ACTIONS),
        'default_action_by_reason': '{}',
        'liability_mode': 'required',
        'liability_party_types': '["customer","supplier","carrier","internal"]',
        'approval_action_codes': '["recall"]',
        'approval_rules': '[{"action_code":"replace","min_amount":2000}]',
        'due_days': 15,
        'action_due_days': 5,
        'verification_days': 10,
        'close_requires_verification': 1,
        'close_evidence_required': 1,
        'number_sequence_id': seq_id,
        'status': 'active',
        'sort_order': 100,
    }
    values.update(overrides)
    return values


def _grc_values(code, seq_id, actions, **overrides):
    values = _type_values(
        code, seq_id,
        domain='audit' if code == 'AUDIT_FINDING' else 'compliance',
        source_object_types='["audit_engagement","manual"]'
        if code == 'AUDIT_FINDING' else '["control_test","manual"]',
        stages='["triage","investigation","remediation","verification"]',
        allowed_action_codes='["%s"]' % '","'.join(actions),
        default_action_by_reason='{}',
        liability_mode='none',
        liability_party_types='[]',
        approval_action_codes='["risk_accept"]',
        approval_rules='[]',
        due_days=30,
        action_due_days=10,
        verification_days=30,
        sort_order=200,
    )
    values.update(overrides)
    return values


def _seed_request(ds, request_no, title, lines):
    cursor = insert(
        ds, 'service_requests', tenant_id=1, request_no=request_no,
        title=title, status='submitted', priority='high',
        requester_org_id=1, provider_org_id=1)
    request_id = cursor.lastrowid
    for index, (item_id, qty) in enumerate(lines, 1):
        insert(
            ds, 'service_request_lines', tenant_id=1, request_id=request_id,
            line_no=str(index), line_type='goods', item_id=item_id,
            description='行备注 {0}'.format(index), qty=qty, uom_id=1,
            status='open')
    return request_id


@pytest.fixture()
def env(tmp_path):
    return _build_env(tmp_path, 'case_k9.db', with_params=True)


@pytest.fixture()
def env_no_params(tmp_path):
    """不播种严重度控制参数（验证回落 default_severity）。"""
    return _build_env(tmp_path, 'case_k9_np.db', with_params=False)


def _build_env(tmp_path, name, with_params=True):
    ds = SQLiteAdapter()
    ds.connect(path=str(tmp_path / name))
    # 本套件只验证 Case 语义，来源/单据表的主数据外键与本用例无关
    ds.execute('PRAGMA foreign_keys = OFF')
    create_tables(ds, TABLES, with_indexes=True)
    ensure_outbox_table(ds)

    cursor = insert(
        ds, 'number_sequences', tenant_id=1, code='CASE_NO', name='案例编号',
        pattern='CASE-{DATE:yyyymmdd}-{SEQ:4}', date_field='detected_date',
        start_value=1, on_exhaust='error', status='active')
    seq_id = cursor.lastrowid

    insert(ds, 'case_types', **_type_values('CUSTOMER_COMPLAINT', seq_id))
    insert(ds, 'case_types', **_grc_values(
        'AUDIT_FINDING', seq_id, FINDING_ACTIONS))
    insert(ds, 'case_types', **_grc_values(
        'CONTROL_DEFICIENCY', seq_id, CONTROL_ACTIONS))

    if with_params:
        for code, default_value in (
                ('case.severity.critical_threshold', '5'),
                ('case.severity.major_threshold', '4')):
            insert(
                ds, 'control_parameter_defs', tenant_id=1, code=code, name=code,
                domain='platform', value_type='int',
                default_value=default_value, status='active')

    _seed_request(ds, 'SR-001', '客户投诉-屏碎', [(101, 10)])
    _seed_request(ds, 'SR-002', '客户投诉-重复', [(102, 5)])
    _seed_request(ds, 'SR-003', '客户投诉-参数缺失', [(103, 3)])
    ds.commit()

    return {'ds': ds, 'service': CaseService(ds)}


def _open_complaint(env, source_no='SR-001', **extra):
    row = env['ds'].query(
        'SELECT id FROM service_requests WHERE request_no = ?', [source_no])[0]
    return open_from_source(
        env['ds'], 'service_request', row['id'],
        liability_party_type='customer', actor='tester', **extra)


def _open_grc(env, case_type_code='AUDIT_FINDING', **extra):
    payload = {
        'case_type_code': case_type_code,
        'source_object_type': 'manual',
        'title': 'GRC 案例',
        'lines': [],
    }
    payload.update(extra)
    return env['service'].open_case(payload, actor='tester')


def _line_id(env, case_id, index=0):
    rows = env['ds'].query(
        'SELECT id FROM case_lines WHERE case_id = ? ORDER BY id', [case_id])
    return rows[index]['id']


def _count(env, table, where='', params=None):
    sql = 'SELECT COUNT(*) AS total FROM %s' % table
    if where:
        sql += ' WHERE ' + where
    return int(env['ds'].query(sql, params or [])[0]['total'])


def _stub_approval(monkeypatch, service):
    """把「谁审」替换为确定性桩（审批策略不在本测试范围）。"""
    monkeypatch.setattr(
        service, '_resolve_approval',
        lambda action_id: {'required': True,
                           'snapshot': {'policy_code': 'K9_FAKE', 'steps': []}})
    monkeypatch.setattr(
        service, '_create_approval_task',
        lambda action_id, snapshot, actor: 'TASK-K9-{0}'.format(action_id))


def _expect_code(excinfo, code):
    assert excinfo.value.code == code, (
        '期望 %s，实际 %s: %s' % (code, excinfo.value.code, excinfo.value))


# 1
def test_open_from_service_request_creates_case_and_lines(env):
    case = _open_complaint(env)

    assert case is not None
    assert case['case_type_code'] == 'CUSTOMER_COMPLAINT'
    assert case['source_object_type'] == 'service_request'
    assert str(case['source_object_id']) == str(env['ds'].query(
        "SELECT id FROM service_requests WHERE request_no = 'SR-001'")[0]['id'])
    assert case['source_doc_no'] == 'SR-001'
    assert case['liability_party_type'] == 'customer'
    assert case['status'] == 'open'
    lines = env['ds'].query(
        'SELECT * FROM case_lines WHERE case_id = ?', [case['id']])
    assert len(lines) == 1
    assert lines[0]['source_line_type'] == 'service_request_line'
    assert float(lines[0]['qty_affected']) == 10.0
    # 来源状态不被开案改写（单向钩子）
    status = env['ds'].query(
        'SELECT status FROM service_requests WHERE id = ?', [case['source_object_id']])[0]
    assert status['status'] == 'submitted'


# 2
def test_open_from_source_is_idempotent(env):
    first = _open_complaint(env)
    second = _open_complaint(env)
    assert second['id'] == first['id']
    assert _count(env, 'cases') == 1


# 3
def test_replace_quantity_conservation(env):
    case = _open_complaint(env)
    line_id = _line_id(env, case['id'])

    first = env['service'].propose_action(case['id'], {
        'action_code': 'replace', 'case_line_id': line_id, 'qty': 6, 'amount': 300})
    env['service'].execute_action(first['id'])
    second = env['service'].propose_action(case['id'], {
        'action_code': 'replace', 'case_line_id': line_id, 'qty': 4, 'amount': 200})
    env['service'].execute_action(second['id'])

    with pytest.raises(CaseError) as excinfo:
        env['service'].propose_action(case['id'], {
            'action_code': 'replace', 'case_line_id': line_id, 'qty': 1})
    _expect_code(excinfo, 'CASE_QTY_EXCEEDED')


# 4
def test_replace_creates_one_deterministic_delivery(env):
    case = _open_complaint(env)
    line_id = _line_id(env, case['id'])
    action = env['service'].propose_action(case['id'], {
        'action_code': 'replace', 'case_line_id': line_id, 'qty': 2, 'amount': 100})

    executed = env['service'].execute_action(action['id'])
    expected_no = 'RP-{0}-1'.format(case['id'])
    assert executed['external_ref'] == expected_no
    assert _count(env, 'deliveries', 'delivery_no = ?', [expected_no]) == 1

    again = env['service'].execute_action(action['id'])
    assert again['external_ref'] == expected_no
    assert _count(env, 'deliveries') == 1


# 5
def test_replace_amount_requires_approval(env, monkeypatch):
    service = env['service']
    _stub_approval(monkeypatch, service)
    case = _open_complaint(env)
    line_id = _line_id(env, case['id'])

    action = service.propose_action(case['id'], {
        'action_code': 'replace', 'case_line_id': line_id,
        'qty': 1, 'amount': 2500})
    assert int(action['approval_required']) == 1
    assert action['status'] == 'approval_pending'

    with pytest.raises(CaseError) as excinfo:
        service.execute_action(action['id'])
    _expect_code(excinfo, 'CASE_APPROVAL_REQUIRED')

    service.approve_action(action['id'], actor='approver')
    executed = service.execute_action(action['id'])
    assert executed['status'] == 'executed'


# 6
def test_repair_creates_service_request(env):
    case = _open_complaint(env)
    line_id = _line_id(env, case['id'])
    action = env['service'].propose_action(case['id'], {
        'action_code': 'repair', 'case_line_id': line_id, 'qty': 2})

    executed = env['service'].execute_action(action['id'])
    expected_no = 'REP-{0}-1'.format(case['case_no'])
    assert executed['external_ref'] == expected_no
    rows = env['ds'].query(
        'SELECT * FROM service_requests WHERE request_no = ?', [expected_no])
    assert len(rows) == 1
    assert rows[0]['status'] == 'draft'
    assert _count(env, 'service_request_lines', 'request_id = ?', [rows[0]['id']]) == 1


# 7
def test_quarantine_hold_applied_and_released_on_close(env):
    ds = env['ds']
    service = env['service']
    case = _open_complaint(env)
    line_id = _line_id(env, case['id'])

    action = service.propose_action(case['id'], {
        'action_code': 'quarantine', 'case_line_id': line_id})
    service.execute_action(action['id'])

    holds = ds.query(
        "SELECT * FROM holds WHERE object_type = 'case_line' AND record_id = ? "
        "AND rule_key = 'case_quarantine_hold'", [line_id])
    assert len(holds) == 1
    assert holds[0]['released_at'] is None

    service.resolve_case(case['id'], close_code='other')
    service.verify_effectiveness(case['id'], evidence_ref='EV-Q', effective=True)
    service.close_case(case['id'], evidence_ref='EV-Q')

    refreshed = ds.query('SELECT released_at FROM holds WHERE id = ?',
                         [holds[0]['id']])[0]
    assert refreshed['released_at']


# 7b
def test_recall_hold_applied_and_released_on_cancel(env, monkeypatch):
    ds = env['ds']
    service = env['service']
    _stub_approval(monkeypatch, service)
    case = _open_complaint(env)
    line_id = _line_id(env, case['id'])

    action = service.propose_action(case['id'], {
        'action_code': 'recall', 'case_line_id': line_id})
    assert action['status'] == 'approval_pending'
    service.approve_action(action['id'], actor='approver')
    service.execute_action(action['id'])

    holds = ds.query(
        "SELECT * FROM holds WHERE object_type = 'case_line' AND record_id = ? "
        "AND rule_key = 'case_recall_hold'", [line_id])
    assert len(holds) == 1 and holds[0]['released_at'] is None

    service.cancel_case(case['id'], '客户撤回')
    refreshed = ds.query('SELECT released_at FROM holds WHERE id = ?',
                         [holds[0]['id']])[0]
    assert refreshed['released_at']


# 8
def test_correction_requires_remark_and_close_requires_evidence(env):
    service = env['service']
    case = _open_grc(env, 'AUDIT_FINDING')

    bad = service.propose_action(case['id'], {'action_code': 'corrective_action'})
    with pytest.raises(CaseError) as excinfo:
        service.execute_action(bad['id'])
    _expect_code(excinfo, 'CASE_CORRECTION_REMARK_REQUIRED')
    assert service.get_action(bad['id'])['status'] == 'failed'

    good = service.propose_action(case['id'], {
        'action_code': 'corrective_action', 'remark': '补充审批控制点'})
    executed = service.execute_action(good['id'])
    assert executed['status'] == 'executed'

    service.resolve_case(case['id'], close_code='other')
    service.verify_effectiveness(case['id'], effective=True)
    with pytest.raises(CaseError) as excinfo:
        service.close_case(case['id'])
    _expect_code(excinfo, 'CASE_EVIDENCE_REQUIRED')


# 9
def test_preventive_and_compensating_control_result_kind(env):
    service = env['service']
    case = _open_grc(env, 'CONTROL_DEFICIENCY', org_id=1)

    preventive = service.propose_action(case['id'], {
        'action_code': 'preventive_action', 'remark': '季度复核'})
    assert service.execute_action(preventive['id'])['status'] == 'executed'

    compensating = service.propose_action(case['id'], {
        'action_code': 'compensating_control', 'remark': '双人复核替代'})
    executed = service.execute_action(compensating['id'])
    assert executed['status'] == 'executed'
    assert 'compensating_control' in (executed['result'] or '')


# 10
def test_risk_accept_requires_approval_and_no_liability(env, monkeypatch):
    service = env['service']
    _stub_approval(monkeypatch, service)
    case = _open_grc(env, 'AUDIT_FINDING')

    action = service.propose_action(case['id'], {'action_code': 'risk_accept'})
    assert action['status'] == 'approval_pending'
    with pytest.raises(CaseError) as excinfo:
        service.execute_action(action['id'])
    _expect_code(excinfo, 'CASE_APPROVAL_REQUIRED')

    service.approve_action(action['id'], actor='ciso')
    executed = service.execute_action(action['id'])
    assert executed['status'] == 'executed'
    assert 'risk_accept' in (executed['result'] or '')

    with pytest.raises(CaseError) as excinfo:
        service.open_case({
            'case_type_code': 'AUDIT_FINDING',
            'source_object_type': 'manual',
            'liability_party_type': 'customer',
            'lines': [],
        }, actor='tester')
    _expect_code(excinfo, 'CASE_LIABILITY_INVALID')


# 11
def test_severity_derived_from_impact_and_urgency(env, env_no_params):
    critical = _open_complaint(env, 'SR-001', impact=3, urgency=2)
    assert critical['severity'] == 'critical'

    minor = _open_complaint(env, 'SR-002', impact=2, urgency=1)
    assert minor['severity'] == 'minor'

    fallback = _open_complaint(env_no_params, 'SR-003', impact=3, urgency=3)
    assert fallback['severity'] == 'major'


# 11b G5 报修严重度默认：设备关键度 → severity，显式值优先
def test_severity_default_from_equipment_criticality(env):
    ds = env['ds']
    seq_id = ds.query(
        "SELECT id FROM number_sequences WHERE code = 'CASE_NO'")[0]['id']
    insert(ds, 'case_types', **_type_values(
        'EQUIPMENT_FAULT', seq_id,
        source_object_types='["equipment","manual"]',
        default_severity='minor',
        liability_mode='none',
        liability_party_types='[]',
        approval_action_codes='[]',
        approval_rules='[]'))

    def _open(equipment_no, criticality, **extra):
        equipment_id = insert(
            ds, 'equipment', equipment_no=equipment_no, name=equipment_no,
            asset_class='PRODUCTION', lifecycle_status='IN_SERVICE',
            org_id=10, criticality=criticality).lastrowid
        payload = {
            'case_type_code': 'EQUIPMENT_FAULT',
            'source_object_type': 'equipment',
            'source_object_id': str(equipment_id),
            'title': '设备故障',
            'lines': [],
        }
        payload.update(extra)
        return env['service'].open_case(payload, actor='tester')

    assert _open('EQ-G5-A', 'A')['severity'] == 'critical'
    assert _open('EQ-G5-C', 'C')['severity'] == 'minor'
    # 显式传值优先于设备关键度
    assert _open('EQ-G5-B', 'B', severity='minor')['severity'] == 'minor'
    # 无关键度时回落 case_type.default_severity
    assert _open('EQ-G5-N', None)['severity'] == 'minor'
    # explain：来源规则写入 case.opened 事件
    rows = ds.query(
        "SELECT payload FROM event_outbox WHERE event_name = 'case.opened' "
        'ORDER BY id DESC LIMIT 4')
    sources = [json.loads(row['payload']).get('severity_source') for row in rows]
    assert 'equipment.criticality=A' in sources


# 12
def test_parent_child_rules(env):
    service = env['service']
    parent = _open_complaint(env, 'SR-001')
    child = _open_complaint(env, 'SR-002', parent_case_id=parent['id'])
    assert child['parent_case_id'] == parent['id']

    with pytest.raises(CaseError) as excinfo:
        service.open_case({
            'case_type_code': 'AUDIT_FINDING',
            'source_object_type': 'manual',
            'parent_case_id': parent['id'],
            'lines': [],
        }, actor='tester')
    _expect_code(excinfo, 'CASE_PARENT_INVALID')

    line_id = _line_id(env, child['id'])
    action = service.propose_action(child['id'], {
        'action_code': 'accept', 'case_line_id': line_id, 'qty': 1})
    service.execute_action(action['id'])
    service.resolve_case(child['id'], close_code='other')
    service.verify_effectiveness(child['id'], evidence_ref='EV-C', effective=True)
    service.close_case(child['id'], evidence_ref='EV-C')

    assert service.get_case(parent['id'])['status'] == 'open'


# 12b G3 关闭门禁：关联工单未到终态禁止关闭
def test_close_blocked_by_open_work_order(env):
    ds = env['ds']
    service = env['service']
    case = _open_complaint(env)
    line_id = _line_id(env, case['id'])

    action = service.propose_action(case['id'], {
        'action_code': 'accept', 'case_line_id': line_id, 'qty': 1})
    service.execute_action(action['id'])
    service.resolve_case(case['id'], close_code='other')
    service.verify_effectiveness(
        case['id'], evidence_ref='EV-G3', effective=True)

    insert(ds, 'work_orders', tenant_id=1, work_order_no='WO-G3-1',
           order_type='service', status='In Progress',
           source_case_id=case['id'])
    ds.commit()

    with pytest.raises(CaseError) as excinfo:
        service.close_case(case['id'], evidence_ref='EV-G3')
    _expect_code(excinfo, 'CASE_CLOSE_OPEN_WORK_ORDER')
    assert 'WO-G3-1' in str(excinfo.value)

    update(ds, 'work_orders', {'work_order_no': 'WO-G3-1'}, status='Resolved')
    ds.commit()

    closed = service.close_case(case['id'], evidence_ref='EV-G3')
    assert closed['status'] == 'closed'


# 12c G3 关闭门禁：case_type 允许带未完成工单关闭时放行
def test_close_allowed_when_case_type_permits_open_work_order(env):
    ds = env['ds']
    service = env['service']
    update(ds, 'case_types', {'code': 'CUSTOMER_COMPLAINT'},
           allow_close_with_open_order=1)
    ds.commit()
    case = _open_complaint(env)
    line_id = _line_id(env, case['id'])

    action = service.propose_action(case['id'], {
        'action_code': 'accept', 'case_line_id': line_id, 'qty': 1})
    service.execute_action(action['id'])
    service.resolve_case(case['id'], close_code='other')
    service.verify_effectiveness(
        case['id'], evidence_ref='EV-G3C', effective=True)

    insert(ds, 'work_orders', tenant_id=1, work_order_no='WO-G3-2',
           order_type='service', status='In Progress',
           source_case_id=case['id'])
    ds.commit()

    closed = service.close_case(case['id'], evidence_ref='EV-G3C')
    assert closed['status'] == 'closed'


# 12d G3 关闭门禁：证据条数需达到 asset.case.close_evidence_min
def test_close_blocked_by_insufficient_evidence(env, monkeypatch):
    ds = env['ds']
    service = env['service']
    monkeypatch.setattr(
        service, '_rule_parameter',
        lambda code, default: 5 if code == 'asset.case.close_evidence_min'
        else default)
    case = _open_complaint(env)
    line_id = _line_id(env, case['id'])

    action = service.propose_action(case['id'], {
        'action_code': 'accept', 'case_line_id': line_id, 'qty': 1})
    service.execute_action(action['id'])
    service.resolve_case(case['id'], close_code='other')
    service.verify_effectiveness(
        case['id'], evidence_ref='EV-G3D', effective=True)

    with pytest.raises(CaseError) as excinfo:
        service.close_case(case['id'], evidence_ref='EV-G3D')
    _expect_code(excinfo, 'CASE_EVIDENCE_REQUIRED')
    assert '至少 5 条' in str(excinfo.value)


# 12e 批次 2：开启关闭代码门禁后，关联工单未填故障码阻断
def _seed_failure_code(ds, *values):
    insert(ds, 'enum_types', id='FAILURE_CODE', name='故障码',
           category='business', mutability='extensible',
           created_at='2026-11-28 00:00:00')
    for index, (code, parent) in enumerate(values, start=1):
        insert(ds, 'enum_values', enum_type_id='FAILURE_CODE', code=code,
               name=code, parent_code=parent, is_active=1,
               sort_order=index, created_at='2026-11-28 00:00:00')
    ds.commit()


def _complaint_ready_to_close(env, evidence_ref):
    service = env['service']
    case = _open_complaint(env)
    line_id = _line_id(env, case['id'])
    action = service.propose_action(case['id'], {
        'action_code': 'accept', 'case_line_id': line_id, 'qty': 1})
    service.execute_action(action['id'])
    service.resolve_case(case['id'], close_code='other')
    service.verify_effectiveness(
        case['id'], evidence_ref=evidence_ref, effective=True)
    return case


def test_close_blocked_by_missing_failure_code(env):
    ds = env['ds']
    service = env['service']
    _seed_failure_code(ds, ('SEAL_BODY', None))
    update(ds, 'case_types', {'code': 'CUSTOMER_COMPLAINT'},
           is_close_code_required=1)
    ds.commit()
    case = _complaint_ready_to_close(env, 'EV-B2A')

    insert(ds, 'work_orders', tenant_id=1, work_order_no='WO-B2-1',
           order_type='service', status='Resolved',
           source_case_id=case['id'])
    ds.commit()

    with pytest.raises(CaseError) as excinfo:
        service.close_case(case['id'], evidence_ref='EV-B2A')
    _expect_code(excinfo, 'CASE_CLOSE_CODE_REQUIRED')
    assert 'WO-B2-1' in str(excinfo.value)


def test_close_allowed_with_valid_failure_code(env):
    ds = env['ds']
    service = env['service']
    _seed_failure_code(ds, ('SEAL_LEAK', None), ('SEAL_BODY', 'SEAL_LEAK'))
    update(ds, 'case_types', {'code': 'CUSTOMER_COMPLAINT'},
           is_close_code_required=1)
    ds.commit()
    case = _complaint_ready_to_close(env, 'EV-B2B')

    insert(ds, 'work_orders', tenant_id=1, work_order_no='WO-B2-2',
           order_type='service', status='Resolved',
           source_case_id=case['id'], failure_code='SEAL_BODY')
    ds.commit()

    closed = service.close_case(case['id'], evidence_ref='EV-B2B')
    assert closed['status'] == 'closed'


def test_close_allowed_without_related_work_order(env):
    ds = env['ds']
    service = env['service']
    update(ds, 'case_types', {'code': 'CUSTOMER_COMPLAINT'},
           is_close_code_required=1)
    ds.commit()
    case = _complaint_ready_to_close(env, 'EV-B2C')

    closed = service.close_case(case['id'], evidence_ref='EV-B2C')
    assert closed['status'] == 'closed'


# 13
def _lint_row(**overrides):
    row = {
        'id': 1, 'tenant_id': 1, 'code': 'LINT_CASE', 'name': 'Lint',
        'domain': 'service',
        'source_object_types': '["service_request"]',
        'default_severity': 'major',
        'stages': '["triage","verification"]',
        'reason_enum_type_id': None, 'defect_enum_type_id': None,
        'allowed_action_codes': '["replace","recall"]',
        'default_action_by_reason': '{}',
        'liability_mode': 'optional', 'liability_party_types': '[]',
        'approval_action_codes': '["recall"]',
        'approval_rules': '[]',
        'due_days': 10, 'action_due_days': 5, 'verification_days': 10,
        'close_requires_verification': 1, 'close_evidence_required': 1,
        'workflow_key': None, 'workflow_version': None,
        'number_sequence_id': None, 'config': None, 'status': 'active',
        'sort_order': 1, 'description': None,
    }
    row.update(overrides)
    return row


def test_config_lint_rejects_illegal_default_and_double_approval():
    with pytest.raises(CaseConfigError) as excinfo:
        CaseTypeConfig.from_row(_lint_row(
            default_action_by_reason='{"QUALITY":"bogus"}'))
    assert excinfo.value.code == 'CASE_TYPE_INVALID'

    with pytest.raises(CaseConfigError) as excinfo:
        CaseTypeConfig.from_row(_lint_row(
            approval_action_codes='["recall"]',
            approval_rules='[{"action_code":"recall","min_amount":100}]'))
    assert excinfo.value.code == 'CASE_TYPE_INVALID'


# 14
def test_failed_proposal_leaves_no_action_or_event(env):
    service = env['service']
    case = _open_complaint(env)
    line_id = _line_id(env, case['id'])

    with pytest.raises(CaseError) as excinfo:
        service.propose_action(case['id'], {
            'action_code': 'replace', 'case_line_id': line_id, 'qty': 999})
    _expect_code(excinfo, 'CASE_QTY_EXCEEDED')

    assert _count(env, 'case_actions') == 0
    assert _count(env, 'event_outbox', "event_name = 'case.action_proposed'") == 0
