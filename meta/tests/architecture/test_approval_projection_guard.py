# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 守卫测试只含 SQL 关键字用于扫描器/写模式验证，不执行任何 SQL
"""PTOM-09 / G9：审批豁免与 approval_status 投影读写纪律（T1-06）。"""
import copy
import datetime as _dt
import shutil
from pathlib import Path

from meta.governance import runtime
from meta.governance.schema_index import SchemaIndex
from meta.tools import ptom_gate

_ROOT = Path(__file__).resolve().parents[3]
_CONFIG = 'meta/config/ptom_governance.yaml'
_DOMAIN_CONFIG = 'meta/config/domain_tx_bo_governance.yaml'


def _cfg():
    return runtime.load_yaml_file(_ROOT / _CONFIG)


def _tmp_with_domain(tmp_path: Path) -> None:
    target = tmp_path / _DOMAIN_CONFIG
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(_ROOT / _DOMAIN_CONFIG, target)


def test_ptom09_passes_on_repo():
    report = ptom_gate.run_gate(_ROOT, checks=['PTOM-09'], strict=True)
    assert report['ok'], [
        (i.get('file'), i.get('field'), i.get('message'))
        for i in report.get('issues') or []
        if i.get('severity') == 'ERROR' and not i.get('baseline_hit')
    ]


def test_approval_status_scanner_classifies_read_and_write(tmp_path):
    svc = tmp_path / 'meta' / 'services'
    svc.mkdir(parents=True)
    (svc / 'reader.py').write_text(
        "def f(row):\n    return row.get('approval_status')\n", encoding='utf-8')
    (svc / 'writer.py').write_text(
        "def f(data):\n    data['approval_status'] = 'approved'\n", encoding='utf-8')
    scanned = ptom_gate._scan_approval_status_files(tmp_path)
    assert scanned == {
        'meta/services/reader.py': False,
        'meta/services/writer.py': True,
    }


def test_unregistered_reader_rejected(tmp_path):
    _tmp_with_domain(tmp_path)
    svc = tmp_path / 'meta' / 'services'
    svc.mkdir(parents=True)
    (svc / 'new_reader.py').write_text(
        "def f(row):\n    return row.get('approval_status')\n", encoding='utf-8')
    cfg = copy.deepcopy(_cfg())
    cfg['projection_fields']['approval_status']['allowed_writers'] = []
    cfg['projection_fields']['approval_status']['allowed_readers'] = []
    issues = ptom_gate._check_ptom09(
        tmp_path, SchemaIndex(tmp_path), cfg, _dt.date.today(), False)
    assert any(
        i.get('file') == 'meta/services/new_reader.py'
        and i.get('field') == 'unregistered-reader'
        for i in issues
    )


def test_unregistered_writer_rejected(tmp_path):
    _tmp_with_domain(tmp_path)
    svc = tmp_path / 'meta' / 'services'
    svc.mkdir(parents=True)
    rel = 'meta/services/new_writer.py'
    (svc / 'new_writer.py').write_text(
        "def f(data):\n    data['approval_status'] = 'approved'\n", encoding='utf-8')
    cfg = copy.deepcopy(_cfg())
    proj = cfg['projection_fields']['approval_status']
    proj['allowed_writers'] = []
    proj['allowed_readers'] = [rel]
    issues = ptom_gate._check_ptom09(
        tmp_path, SchemaIndex(tmp_path), cfg, _dt.date.today(), False)
    assert any(
        i.get('file') == rel and i.get('field') == 'unregistered-writer'
        for i in issues
    )


def test_process_instance_mode_must_be_declared():
    cfg = copy.deepcopy(_cfg())
    cfg['process_instance']['approval_mode'] = 'bogus'
    issues = ptom_gate._check_ptom09(
        _ROOT, SchemaIndex(_ROOT), cfg, _dt.date.today(), False)
    assert any(
        i.get('object') == 'process_instance' and i.get('field') == 'approval_mode'
        for i in issues
    )


def test_waiver_source_is_single_fact_not_duplicated():
    cfg = _cfg()
    waivers = cfg['approval_waivers']
    assert waivers.get('source_key') == 'approval.decision_exemptions'
    assert 'dispositions' in waivers and 'valid_decisions' in waivers
    # 旧复制清单字段不应存在（避免 17/18 双份漂移）
    for key in ('benefit_enrollment', 'org_adjustment'):
        assert key not in waivers


def test_governance_approval_imports_passes_on_repo():
    """[AC-13] 业务域服务无未登记的 approval_service 直接 import"""
    report = ptom_gate.run_gate(_ROOT, checks=['PTOM-09'], strict=True)
    offenders = [
        i for i in report.get('issues') or []
        if i.get('field') == 'forbidden-approval-import'
        and not i.get('baseline_hit')
    ]
    assert offenders == []


def test_governance_approval_import_scan_positive_and_negative(tmp_path):
    """扫描器命中直接 import，豁免 import 名提及（字符串/注释不误报）"""
    svc = tmp_path / 'meta' / 'services'
    svc.mkdir(parents=True)
    (svc / 'bad_importer.py').write_text(
        "from meta.services.approval_service import ApprovalService\n"
        "def f():\n    return ApprovalService\n", encoding='utf-8')
    (svc / 'good_adapter.py').write_text(
        "# 参考 meta.services.approval_service 适配器协议\n"
        "from meta.services.approval_workflow_service import submit\n"
        "def f(ds):\n    return submit(ds)\n", encoding='utf-8')
    assert ptom_gate._scan_governance_approval_imports(tmp_path) == [
        'meta/services/bad_importer.py']


def test_governance_approval_import_unregistered_rejected(tmp_path):
    """白名单不含的 import 文件被判违规（守卫生效；白名单空声明亦报错）"""
    svc = tmp_path / 'meta' / 'services'
    svc.mkdir(parents=True)
    (svc / 'rogue.py').write_text(
        "from meta.services.approval_service import ApprovalService\n"
        "def f():\n    return ApprovalService\n", encoding='utf-8')
    cfg = copy.deepcopy(_cfg())
    cfg['governance_approval_imports']['allowed_importers'] = []
    issues = ptom_gate._check_ptom09(
        tmp_path, SchemaIndex(tmp_path), cfg, _dt.date.today(), False)
    assert any(
        i.get('file') == 'meta/services/rogue.py'
        and i.get('field') == 'forbidden-approval-import'
        for i in issues
    )
    # 白名单未声明本身也是违规
    assert any(
        i.get('field') == 'governance-approval-imports' for i in issues)
