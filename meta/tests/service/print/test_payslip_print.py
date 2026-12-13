# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 端到端用例直接播种工资条发布快照与明细（发布/撤销动作由 T4 服务覆盖）。
"""B6/T6 工资条打印模板：种子、模板命中、PDF 归档与 REVOKED 水印。

依据: docs/specs/spec-hcm-payroll-result-payslip-2026-12-13.md §4.3 / §7 / §8-11
  · 首装种子：payslip/payslip 标准模板（active）+ system 默认绑定，幂等
  · 变量白名单：根字段收窄为期间/币种/三项汇总，身份证/银行卡等 PII 不出现
  · 打印链路：模板命中 → 正式件序号 → PDF 归档到附件 → print_runs 留痕
  · REVOKED：由 NON_FORMAL_STATES 接管，非正式件（is_formal=0）+ DRAFT 水印
"""

import json

import pytest

from meta.core import data_source_access
from meta.core.bo_framework import bo_framework
from meta.core.tenant_context import tenant_scope
from meta.services import attachment_service, attachment_storage
from meta.services import payslip_templates
from meta.services import print_repository as repo
from meta.services import print_service
from meta.services import print_template_service

TENANT = 1

PAYSLIP_PUBLISHED = 81
PAYSLIP_REVOKED = 82


def _seed_payslips(db):
    """两条工资条快照 + 明细：81=PUBLISHED，82=REVOKED（同一员工口径）。

    唯一键 (tenant_id, batch_id, employee_id) 要求两条快照各挂不同批次。
    """
    for batch_id, (payslip_id, status) in enumerate(
            ((PAYSLIP_PUBLISHED, 'PUBLISHED'),
             (PAYSLIP_REVOKED, 'REVOKED')), start=7):
        db.conn.execute(
            "INSERT INTO payslips (id, batch_id, employee_id, period_code,"
            " period_start, period_end, currency, gross_amount, deduction_amount,"
            " net_amount, status, published_at, org_id, tenant_id)"
            " VALUES (?, ?, 21, '2026-11', '2026-11-01', '2026-11-30', 'CNY',"
            " 1000.00, 200.00, 800.00, ?, '2026-12-01 10:00:00', 3, ?)",
            (payslip_id, batch_id, status, TENANT))
        db.conn.execute(
            "INSERT INTO payroll_result_lines (batch_id, employee_id, employee_no,"
            " item_code, item_name, category, quantity, unit, amount, currency,"
            " payslip_id, source_line_no, tenant_id)"
            " VALUES (?, 21, 'E021', 'BASE_SALARY', '基本工资', 'EARNING',"
            " 1, 'AMOUNT', 1000.00, 'CNY', ?, 1, ?)",
            (batch_id, payslip_id, TENANT))
        db.conn.execute(
            "INSERT INTO payroll_result_lines (batch_id, employee_id, employee_no,"
            " item_code, item_name, category, quantity, unit, amount, currency,"
            " payslip_id, source_line_no, tenant_id)"
            " VALUES (?, 21, 'E021', 'SOCIAL_INSURANCE', '社保个人', 'DEDUCTION',"
            " 1, 'AMOUNT', 200.00, 'CNY', ?, 2, ?)",
            (batch_id, payslip_id, TENANT))
    db.conn.commit()


@pytest.fixture()
def payslip_world(db, tmp_path, monkeypatch):
    """打印链路接线：数据源/打印仓储/附件存储全部指向本用例独立库。"""
    monkeypatch.setattr(data_source_access, '_data_source_instance', db.ds)
    monkeypatch.setattr(bo_framework, '_data_source', db.ds, raising=False)
    monkeypatch.setenv('ATTACHMENT_STORAGE_ROOT', str(tmp_path / 'uploads'))
    attachment_storage.reset()
    monkeypatch.setattr(attachment_service, '_table_cache', {})
    repo.init_print_repository(db.ds)
    attachment_service.init_attachment_service(db.ds)
    _seed_payslips(db)
    with tenant_scope(TENANT):
        seeded = payslip_templates.ensure_default_template(db.ds)
    return db, seeded


def test_seed_creates_standard_template_and_system_binding(payslip_world):
    db, seeded = payslip_world
    assert seeded == 2  # 模板 1 + 绑定 1

    template = repo.find_template('payslip', 'payslip',
                                  payslip_templates.PAYSLIP_TEMPLATE_CODE)
    assert template is not None
    assert template['status'] == 'active'
    assert template['field_set'] == payslip_templates.PAYSLIP_FIELD_SET
    assert template['variables_json']

    variables = json.loads(template['variables_json'])
    expected = print_template_service.derive_variables(
        'payslip', payslip_templates.PAYSLIP_FIELD_SET)
    assert variables == expected, '模板变量快照必须与元数据派生结果一致（否则会 stale）'
    assert set(variables['fields']) == {
        'period_code', 'period_start', 'period_end', 'currency',
        'gross_amount', 'deduction_amount', 'net_amount'}
    assert 'payroll_result_line' in variables['collections']

    # 白名单无 PII（身份证 / 银行卡口径），工号来自明细快照。
    flat = json.dumps(variables, ensure_ascii=False).lower()
    for pii in ('id_card', 'identity_card', 'idcard', 'bank_account',
                'bank_card', '银行卡', '身份证'):
        assert pii not in flat
    assert 'employee_no' in variables['collections']['payroll_result_line']['fields']

    bindings = repo.list_bindings('payslip', 'payslip')
    assert len(bindings) == 1
    assert bindings[0]['template_id'] == template['id']
    assert bindings[0]['scope_type'] == 'system'
    assert int(bindings[0]['is_default']) == 1


def test_seed_is_idempotent(payslip_world):
    db, _ = payslip_world
    with tenant_scope(TENANT):
        assert payslip_templates.ensure_default_template(db.ds) == 0
    count = db.conn.execute(
        "SELECT COUNT(*) AS n FROM print_templates"
        " WHERE bo_code='payslip' AND type_code='payslip'").fetchone()['n']
    assert count == 1
    binding_count = db.conn.execute(
        "SELECT COUNT(*) AS n FROM print_bindings"
        " WHERE bo_code='payslip' AND type_code='payslip'").fetchone()['n']
    assert binding_count == 1


def test_published_payslip_hits_template_and_archives_pdf(payslip_world):
    db, _ = payslip_world
    with tenant_scope(TENANT):
        result = print_service.print_document(
            'payslip', 'payslip', str(PAYSLIP_PUBLISHED),
            trigger='download', engine='stub')

    template = result['template']
    assert template['code'] == payslip_templates.PAYSLIP_TEMPLATE_CODE
    run = result['run']
    assert run['status'] == 'succeeded'
    assert run['is_formal'] == 1
    assert run['print_seq'] == 1
    assert run['watermark'] == 'NONE'
    assert result['attachment_id']
    # self_service_api 的 PDF 下载直接取 result['pdf']（不存在的键会让真实下载 500）
    assert result['pdf'].startswith(b'%PDF')

    # print_runs 只追加一条；PDF 归档到附件并回链到 print_run。
    runs = db.conn.execute('SELECT * FROM print_runs').fetchall()
    assert len(runs) == 1
    assert runs[0]['attachment_id'] == result['attachment_id']
    link = db.conn.execute(
        "SELECT * FROM attachment_links WHERE target_type='print_run'"
        " AND target_id=?", (runs[0]['id'],)).fetchone()
    assert link is not None
    assert link['attachment_id'] == result['attachment_id']
    attachment = db.conn.execute(
        'SELECT * FROM attachments WHERE id=?',
        (result['attachment_id'],)).fetchone()
    assert attachment is not None
    assert attachment['mime_type'] == 'application/pdf'
    assert int(attachment['size_bytes']) > 0


def test_published_payslip_renders_template_content(payslip_world):
    db, _ = payslip_world
    with tenant_scope(TENANT):
        rendered = print_service.render_document(
            'payslip', 'payslip', str(PAYSLIP_PUBLISHED), mode='print',
            engine='stub')
    assert rendered['template']['code'] == payslip_templates.PAYSLIP_TEMPLATE_CODE
    html = rendered['html']
    assert '工资条' in html
    assert '2026-11' in html
    assert '1,000.00' in html and '200.00' in html and '800.00' in html
    assert 'E021' in html and '基本工资' in html
    assert rendered['is_formal'] == 1
    assert 'DRAFT' not in html


def test_revoked_payslip_is_not_formal_and_watermarked(payslip_world):
    db, _ = payslip_world
    with tenant_scope(TENANT):
        result = print_service.print_document(
            'payslip', 'payslip', str(PAYSLIP_REVOKED),
            trigger='download', engine='stub')
        rendered = print_service.render_document(
            'payslip', 'payslip', str(PAYSLIP_REVOKED), mode='print',
            engine='stub')

    run = result['run']
    assert run['is_formal'] == 0
    assert run['print_seq'] == 0
    assert run['watermark'] == 'DRAFT'
    assert rendered['is_formal'] == 0
    assert rendered['watermark'] == 'DRAFT'
    assert 'DRAFT' in rendered['html']
    assert result['attachment_id'], '撤销工资条也需归档，供审计追溯'