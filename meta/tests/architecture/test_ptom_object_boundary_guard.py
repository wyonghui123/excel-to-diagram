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
