# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 守卫测试只含 SQL 关键字用于扫描器正反例，不执行任何 SQL
"""PTOM-04/08/OC-07/OC-09/OC-10 边界守卫（M2 T2-05/T2-07/T2-08/T2-10）。"""
from pathlib import Path

from meta.governance import runtime
from meta.tools import ptom_gate

_ROOT = Path(__file__).resolve().parents[3]


def test_m2_check_set_passes_on_repo():
    report = ptom_gate.run_gate(
        _ROOT,
        checks=['PTOM-04', 'PTOM-08', 'OC-07', 'OC-09', 'OC-10'],
        strict=True,
    )
    assert report['ok'], [
        (i.get('rule_id'), i.get('file'), i.get('field'), i.get('message'))
        for i in report.get('issues') or []
        if i.get('severity') == 'ERROR'
    ]


def test_case_totals_writer_scan_detects_only_allowed():
    writers = ptom_gate._scan_case_totals_writers(_ROOT)
    cfg = runtime.load_yaml_file(_ROOT / 'meta/config/ptom_governance.yaml')
    allowed = set(cfg['case_posting_sources']['totals_writers'])
    assert set(writers) <= allowed, writers


def test_case_totals_writer_scan_positive_and_negative(tmp_path):
    svc = tmp_path / 'meta' / 'services'
    svc.mkdir(parents=True)
    (svc / 'bad.py').write_text(
        "def f(ds):\n"
        "    ds.execute('UPDATE cases SET total_qty = ? WHERE id = ?', [1, 2])\n",
        encoding='utf-8')
    (svc / 'ok.py').write_text(
        "def f(ds):\n"
        "    ds.execute('UPDATE cases SET owner_user_id = ? WHERE id = ?', ['u', 2])\n",
        encoding='utf-8')
    assert ptom_gate._scan_case_totals_writers(tmp_path) == ['meta/services/bad.py']


def test_workflow_key_decision_is_closed_and_marked_deprecated():
    cfg = runtime.load_yaml_file(_ROOT / 'meta/config/ptom_governance.yaml')
    assert cfg['case_workflow_binding']['case_type.workflow_key'] == 'deprecated'
    schema = (_ROOT / 'meta/schemas/case_type.yaml').read_text(encoding='utf-8')
    assert 'deprecated: true' in schema
    # 仍保留列声明（零 DDL），只是标废弃
    assert 'id: workflow_key' in schema


def test_process_instance_service_keeps_approval_boundary():
    text = (_ROOT / 'meta/services/process_instance_service.py').read_text(
        encoding='utf-8')
    # 保留自审：不建审批任务、不调 workflow 引擎
    assert 'ApprovalTaskService' not in text
    assert 'workflow_engine' not in text
    assert 'INSERT INTO tasks' not in text
    assert 'task_events' not in text


def test_group_kind_matrix_matches_task_group_enum():
    cfg = runtime.load_yaml_file(_ROOT / 'meta/config/ptom_governance.yaml')
    group_types = set(cfg['group_kind_matrix']['group_types'])
    schema = (_ROOT / 'meta/schemas/task_group.yaml').read_text(encoding='utf-8')
    for value in group_types:
        assert 'value: %s' % value in schema, value


def test_task_kind_buckets_cover_schema_enum_exactly():
    cfg = runtime.load_yaml_file(_ROOT / 'meta/config/ptom_governance.yaml')
    policy = cfg['task_kind_policy']
    buckets = policy['buckets']
    # S5：channel_alert 桶随 24 告警值退役同步移除
    assert set(buckets) == {
        'operation', 'store', 'performance', 'shared_service'}
    assert 'channel_alert' not in buckets
    assert 'channel_prefix' not in policy
    assert policy['frozen_buckets'] == ['performance']
    seen = []
    for values in buckets.values():
        seen.extend(values)
    assert len(seen) == 29
    assert len(seen) == len(set(seen)), '任务类型桶必须互斥'
    schema = (_ROOT / 'meta/schemas/task.yaml').read_text(encoding='utf-8')
    for value in seen:
        assert '- value: %s\n' % value in schema, value
    assert not [v for v in seen if v.startswith('channel_')]
    assert policy['uppercase_legacy'] == []
    assert set(buckets['performance']) == {
        'performance_self_eval', 'performance_manager_eval',
        'performance_participant_feedback', 'performance_ack',
        'performance_approval'}
    # 旧大写值仅存在于历史迁移；legacy_renamed 映射目标必须在桶内
    for old, new in policy['legacy_renamed'].items():
        assert old.isupper()
        assert new in buckets['performance']


def test_services_never_write_retired_task_kind_to_tasks():
    """S5：24 告警值退役后不得再以 task_kind 写入 tasks（唯一入口为告警写侧）。"""
    from meta.core.alert_type_profile import ALERT_TYPE_CODES
    hits = ptom_gate._scan_retired_task_kind_writers(_ROOT)
    assert hits == [], hits
    assert len(ALERT_TYPE_CODES) == 24


def test_retired_task_kind_writer_scan_positive_and_negative(tmp_path):
    svc = tmp_path / 'meta' / 'services'
    svc.mkdir(parents=True)
    (svc / 'bad_sql.py').write_text(
        "def f(ds):\n"
        "    ds.execute(\"INSERT INTO tasks (id, task_kind) \"\n"
        "               \"VALUES (?, 'channel_off_shelf')\", ['t1'])\n",
        encoding='utf-8')
    (svc / 'bad_row.py').write_text(
        "def f(ds):\n"
        "    row = {'title': 'x', 'task_kind': 'atp_calibrate'}\n"
        "    return row\n",
        encoding='utf-8')
    (svc / 'ok_alert.py').write_text(
        "def f(ds):\n"
        "    return {'alert_type': 'channel_off_shelf',\n"
        "            'title': 'x'}\n",
        encoding='utf-8')
    (svc / 'ok_rule_param.py').write_text(
        "def f(ds):\n"
        "    return {'type': 'hold_order',\n"
        "            'params': {'reason_code': 'r',\n"
        "                       'task_kind': 'channel_order_exception'}}\n",
        encoding='utf-8')
    (svc / 'ok_retained.py').write_text(
        "def f(ds):\n"
        "    row = {'title': 'x', 'task_kind': 'wms_pick'}\n"
        "    return row\n",
        encoding='utf-8')
    hits = ptom_gate._scan_retired_task_kind_writers(tmp_path)
    assert hits == [
        'meta/services/bad_row.py', 'meta/services/bad_sql.py'], hits


def test_journey_task_uses_is_blocking_only():
    text = (_ROOT / 'meta/schemas/journey_task.yaml').read_text(encoding='utf-8')
    assert 'blocking_flag' not in text
    assert 'is_blocking' in text


def test_journey_task_declared_as_checklist_item_not_execution_task():
    text = (_ROOT / 'meta/schemas/journey_task.yaml').read_text(encoding='utf-8')
    assert '流程清单项' in text
    assert '非执行任务，不挂执行器/工序' in text
    cfg = runtime.load_yaml_file(_ROOT / 'meta/config/ptom_governance.yaml')
    assert 'journey_task_blocking_flag_desc' not in cfg['step_terms']
    # PTOM J5：journey_task 归 process_checklist 并移出 legacy_aux_tasks
    assert cfg['objects']['journey_task']['archetype'] == 'process_checklist'
    assert 'process_checklist' in cfg['object_contract']['archetypes']
    assert 'journey_task' not in cfg['object_contract']['legacy_aux_tasks']
    entry = cfg['object_contract']['process_checklists']['journey_task']
    assert set(entry['forbidden_fields']) == {
        'executor_type', 'assignee_user_id', 'task_kind'}


def test_oc08_rejects_execution_kernel_fields_on_journey_task():
    import copy
    import datetime as dt
    from meta.governance.schema_index import SchemaIndex

    cfg = copy.deepcopy(runtime.load_yaml_file(
        _ROOT / 'meta/config/ptom_governance.yaml'))
    cfg['object_contract']['process_checklists']['journey_task'][
        'forbidden_fields'] = ['executor_type', 'task_name']
    issues = ptom_gate._check_oc08(
        _ROOT, SchemaIndex(_ROOT), cfg, dt.date(2026, 12, 25), True)
    hits = [i for i in issues
            if i.get('object') == 'journey_task'
            and i.get('field') == 'task_name'
            and i.get('severity') == 'ERROR']
    assert hits, issues
    assert all(i.get('field') != 'executor_type' for i in issues)


def test_oc08_process_checklists_guard_registration_and_writers():
    import copy
    import datetime as dt
    from meta.governance.schema_index import SchemaIndex

    base = runtime.load_yaml_file(_ROOT / 'meta/config/ptom_governance.yaml')
    cfg = copy.deepcopy(base)
    cfg['object_contract']['process_checklists'].pop('journey_task')
    issues = ptom_gate._check_oc08(
        _ROOT, SchemaIndex(_ROOT), cfg, dt.date(2026, 12, 25), True)
    assert any(
        i.get('object') == 'journey_task'
        and i.get('field') == 'process_checklists' for i in issues)

    cfg = copy.deepcopy(base)
    cfg['object_contract']['process_checklists']['journey_task']['writers'] = []
    issues = ptom_gate._check_oc08(
        _ROOT, SchemaIndex(_ROOT), cfg, dt.date(2026, 12, 25), True)
    assert any(
        i.get('object') == 'journey_task' and i.get('field') == 'writers'
        and i.get('file') == 'meta/services/journey_service.py'
        for i in issues)


def test_step_terms_description_banned_word_absent():
    schemas = _ROOT / 'meta/schemas'
    offenders = [p.name for p in schemas.glob('*.yaml')
                 if '步骤号' in p.read_text(encoding='utf-8', errors='replace')]
    assert offenders == []


def test_oc08_rejects_incomplete_legacy_decision():
    import copy
    from meta.governance.schema_index import SchemaIndex

    cfg = copy.deepcopy(runtime.load_yaml_file(
        _ROOT / 'meta/config/ptom_governance.yaml'))
    entry = dict(cfg['object_contract']['legacy_aux_tasks']['background_tasks'])
    entry.pop('owner', None)
    entry['legacy_target'] = 'unknown_target'
    cfg['object_contract']['legacy_aux_tasks']['background_tasks'] = entry
    import datetime as dt
    issues = ptom_gate._check_oc08(
        _ROOT, SchemaIndex(_ROOT), cfg, dt.date(2026, 12, 25), True)
    fields = {i.get('field') for i in issues if i.get('severity') == 'ERROR'}
    assert 'owner' in fields
    assert 'legacy_target' in fields


def test_redundancy_declared_for_case_line_and_schedule():
    case_line = (_ROOT / 'meta/schemas/case_line.yaml').read_text(encoding='utf-8')
    assert 'qty_dispositioned:' in case_line
    assert 'case_service._recompute_line_dispositioned' in case_line
    schedule = (_ROOT / 'meta/schemas/sales_order_schedule.yaml').read_text(
        encoding='utf-8')
    assert 'accepted_qty:' in schedule
    assert 'ServiceAcceptanceService' in schedule


def test_legacy_aux_writer_guard_and_background_tasks_retired():
    cfg = runtime.load_yaml_file(_ROOT / 'meta/config/ptom_governance.yaml')
    legacy = cfg['object_contract']['legacy_aux_tasks']
    # P3：project_task 已定为计划层对象（plan_node），不再属于旁支任务表
    assert 'project_task' not in legacy
    assert cfg['objects']['project_task']['archetype'] == 'plan_node'
    # PTOM J5：journey_task 已归 process_checklist，不再属于旁支任务表
    assert 'journey_task' not in legacy
    assert cfg['objects']['journey_task']['archetype'] == 'process_checklist'
    checklists = cfg['object_contract']['process_checklists']
    assert checklists['journey_task']['writers'] == [
        'meta/services/journey_service.py']
    assert legacy['background_tasks']['writers'] == []
    assert legacy['background_tasks']['legacy_target'] == 'retire'
    deletion = (_ROOT / 'meta/services/deletion_service.py').read_text(
        encoding='utf-8')
    assert 'INSERT INTO background_tasks' not in deletion
    # 停写回归：meta/services 不再直写 project_tasks
    hits = ptom_gate._scan_legacy_aux_writers(_ROOT, ['project_tasks'])
    assert hits == {'project_tasks': []}


def test_oc08_rejects_service_direct_write_to_plan_project_tasks(tmp_path):
    import datetime as dt
    from meta.governance.schema_index import SchemaIndex
    svc = tmp_path / 'meta' / 'services'
    svc.mkdir(parents=True)
    (svc / 'bad.py').write_text(
        "def f(ds):\n"
        "    ds.execute('INSERT INTO project_tasks (project_id) VALUES (?)', [1])\n",
        encoding='utf-8')
    cfg = runtime.load_yaml_file(_ROOT / 'meta/config/ptom_governance.yaml')
    issues = ptom_gate._check_oc08(
        tmp_path, SchemaIndex(tmp_path), cfg, dt.date(2026, 12, 25), True)
    assert any(
        i.get('object') == 'project_task' and i.get('file') == 'meta/services/bad.py'
        for i in issues)


def test_legacy_aux_writer_scan_positive_and_negative(tmp_path):
    svc = tmp_path / 'meta' / 'services'
    svc.mkdir(parents=True)
    (svc / 'bad.py').write_text(
        "def f(ds):\n"
        "    ds.execute('INSERT INTO project_tasks (project_id) VALUES (?)', [1])\n",
        encoding='utf-8')
    (svc / 'ok.py').write_text(
        "def f(ds):\n"
        "    return ds.query('SELECT id FROM project_tasks WHERE id = ?', [1])\n",
        encoding='utf-8')
    hits = ptom_gate._scan_legacy_aux_writers(tmp_path, ['project_tasks'])
    assert hits == {'project_tasks': ['meta/services/bad.py']}
