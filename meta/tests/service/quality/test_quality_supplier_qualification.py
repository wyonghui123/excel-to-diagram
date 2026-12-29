# -*- coding: utf-8 -*-
"""P2-2（T-Q7a）供应商资质门禁测试。

覆盖:
  · v641 权限码 + 4 参数种子（权限单源测试另测）
  · scope_map 单点解析与 fail-closed 缺失场景（SS-Q16）
  · 审批/收货时点与开关短路；qualified/conditional/not_qualified/expired 判定（SS-Q17）
  · 条件合格与例外放行审计留痕；无权限 403 / 无理由 400 / 有权限+理由放行
  · 收货 block / warn 模式；check_at=approve 时不阻断收货
  · BO 守卫 inspection_plan_scope_valid 条件调用
  · 未启用时零回归；resolve_inspection_required 边界（inspection_required=0 不触发）

# ALLOW_RAW_SQL: 本文件在临时库自建最小资质/往来/组织表并播种场景数据
"""
from __future__ import annotations

import itertools
import json
import logging
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.guard_registry import GuardContext, inspection_plan_scope_valid
from meta.services import quality_qualification_service as qq
from meta.services.quality_decision import QualityError
from meta.services.quality_inspection_service import QualityInspectionService
from meta.tests import test_db_support as _tds
from meta.tests.shared.quality_fixtures import (
    QUALITY_TABLES,
    receipt_line,
    seed_quality_fixture,
)
from meta.tests.shared.schema_subset import create_tables

EXTRA_TABLES = ('orgs', 'party_relations', 'supplier_qualification')
ALL_TABLES = tuple(QUALITY_TABLES) + EXTRA_TABLES

SCOPE_MAP = {
    'version': '2026.1',
    'orgs': {'1': 31},
    'groups': {'1': 21},
    'sites': {'7': 41},
    'accept_conditional': True,
    'allow_open_valid_to': False,
}

_QUAL_PARAMS = (
    (201, qq.PARAM_REQUIRE, 'bool', 'false'),
    (202, qq.PARAM_SCOPE_MAP, 'string', '{}'),
    (203, qq.PARAM_CHECK_AT, 'string', 'approve'),
    (204, qq.PARAM_BLOCK_MODE, 'string', 'block'),
)

_QSEQ = itertools.count(1)
_PSEQ = itertools.count(500)


@pytest.fixture(autouse=True)
def _ctx_and_user():
    from meta.core.tenant_context import tenant_scope
    from meta.core.user_context import clear_thread_user_id
    clear_thread_user_id()
    with tenant_scope(1):
        yield
    clear_thread_user_id()


@pytest.fixture()
def conn():
    connection = _tds.new_compat_conn()
    create_tables(connection, ALL_TABLES)
    seed_quality_fixture(connection)
    connection.executescript("""
        INSERT INTO orgs (id, name, code, org_type, status)
          VALUES (1, '公司主体', 'ORG-1', 'company', 'active'),
                 (2, '部门', 'ORG-2', 'department', 'active');
        INSERT INTO party_relations
          (id, party1_id, party2_id, role, internal_mark, status)
          VALUES (11, 1, 5, 'vendor', 'external', 'active');
        INSERT INTO items (id, code, name, item_type, item_group_id, base_uom)
          VALUES (3, 'IT-3', '实物3', 'goods', 1, 1),
                 (4, 'IT-4', '实物4', 'goods', 1, 1),
                 (5, 'IT-5', '实物5', 'goods', 1, 1),
                 (6, 'IT-6', '实物6', 'goods', 1, 1);
        INSERT INTO batches (id, batch_no, item_id, org_id, qty, qty_uom_id,
                             quality_status, source)
          VALUES (2, 'B-2', 1, 1, 100, 1, 'unrestricted', 'purchase'),
                 (3, 'B-3', 1, 1, 100, 1, 'unrestricted', 'purchase'),
                 (4, 'B-4', 1, 1, 100, 1, 'unrestricted', 'purchase'),
                 (5, 'B-5', 1, 1, 100, 1, 'unrestricted', 'purchase');
    """)
    for pid, code, value_type, default in _QUAL_PARAMS:
        connection.execute(
            'INSERT INTO control_parameter_defs '
            '(id, code, name, domain, value_type, enum_type_id, default_value, status) '
            "VALUES (?, ?, ?, 'inventory', ?, NULL, ?, 'active')",
            (pid, code, code, value_type, default))
        connection.execute(
            'INSERT INTO control_parameter_values '
            '(id, control_parameter_id, org_id, specificity_rank, value, status) '
            'VALUES (?, ?, NULL, 100, ?, ?)', (pid, pid, default, 'active'))
    connection.commit()
    yield connection
    connection.close()


def _set_param(conn, code, value):
    conn.execute(
        'UPDATE control_parameter_values SET value=? WHERE control_parameter_id='
        '(SELECT id FROM control_parameter_defs WHERE code=?)', (value, code))


def _enable(conn, scope_map=None, check_at='approve', block_mode='block'):
    _set_param(conn, qq.PARAM_REQUIRE, 'true')
    _set_param(conn, qq.PARAM_SCOPE_MAP,
               json.dumps(scope_map if scope_map is not None else SCOPE_MAP))
    _set_param(conn, qq.PARAM_CHECK_AT, check_at)
    _set_param(conn, qq.PARAM_BLOCK_MODE, block_mode)


def _add_qual(conn, **overrides):
    data = {
        'qualification_no': 'SQ-T-%04d' % next(_QSEQ),
        'relation_id': 11, 'category_id': 21, 'org_id': 31, 'site_id': None,
        'decision': 'qualified', 'status': 'active',
        'valid_from': '2026-01-01', 'valid_to': '2027-01-01',
        'source_process_id': 1, 'conditions': None, 'next_review_at': None,
        'evidence_ref': None, 'created_at': '2026-01-01 00:00:00',
    }
    data.update(overrides)
    keys = list(data)
    conn.execute(
        'INSERT INTO supplier_qualification (%s) VALUES (%s)'
        % (', '.join(keys), ', '.join('?' for _ in keys)),
        [data[key] for key in keys])
    return data


def _add_draft_plan(conn, item_id=3, **overrides):
    plan_id = next(_PSEQ)
    data = {
        'id': plan_id, 'plan_no': 'QPL-202611-%06d' % plan_id,
        'name': '资质草稿%d' % plan_id, 'inspection_type': 'receiving',
        'org_id': 1, 'item_id': item_id, 'supplier_id': 5,
        'supplier_site_id': None, 'priority': 100, 'version': 1,
        'status': 'draft',
    }
    data.update(overrides)
    keys = list(data)
    conn.execute(
        'INSERT INTO inspection_plans (%s) VALUES (%s)'
        % (', '.join(keys), ', '.join('?' for _ in keys)),
        [data[key] for key in keys])
    conn.execute(
        'INSERT INTO inspection_plan_lines '
        '(plan_id, line_no, characteristic_id, is_required) VALUES (?, 10, 1, NULL)',
        (plan_id,))
    conn.commit()
    return plan_id


class _GuardDS:
    dialect = 'sqlite'

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=()):
        return self.conn.execute(sql, tuple(params or ()))

    def query(self, sql, params=()):
        cursor = self.conn.execute(sql, tuple(params or ()))
        names = [item[0] for item in (cursor.description or [])]
        return [dict(zip(names, row)) for row in cursor.fetchall()]


def _capture_audit(monkeypatch):
    calls = []

    def fake(ds, object_type, object_id, action, **kwargs):
        calls.append({'object_type': object_type, 'object_id': object_id,
                      'action': action, **kwargs})
        return True

    monkeypatch.setattr('meta.core.domain_audit.write_domain_audit', fake)
    return calls


def _as_user(permissions):
    from contextlib import contextmanager
    from meta.core.user_context import set_thread_user, clear_thread_user_id

    @contextmanager
    def _scope():
        set_thread_user({'user_id': 7, 'permissions': list(permissions)})
        try:
            yield
        finally:
            clear_thread_user_id()
    return _scope()


# ── 开关短路 / 零回归 ────────────────────────────────────────────────

def test_disabled_switch_short_circuits(conn, monkeypatch):
    conn.commit()
    service = QualityInspectionService(conn)
    assert qq.is_qualification_required(conn) is False
    assert qq.should_check(conn, 1, 'approve') is False
    assert qq.should_check(conn, 1, 'receipt') is False
    plan_id = _add_draft_plan(conn)
    # 开关关闭：无资质记录、无映射也能批准
    approved = service.approve_plan(plan_id)
    assert approved['status'] == 'approved'
    # 收货也不因资质阻断
    created = service.create_from_receipt(100, lines=[receipt_line(
        supplier_id=5, net_qty=10)])
    assert len(created['created']) == 1


# ── scope_map 单点解析 ──────────────────────────────────────────────

def test_scope_mapping_resolution(conn):
    _enable(conn)
    scope = qq.resolve_qualification_scope(conn, {
        'org_id': 1, 'supplier_id': 5, 'item_id': 3})
    assert scope == {
        'version': '2026.1', 'supplier_id': 5, 'inventory_org_id': 1,
        'relation_id': 11, 'category_id': 21, 'org_id': 31, 'site_id': None,
        'accept_conditional': True, 'allow_open_valid_to': False,
    }
    with_site = qq.resolve_qualification_scope(conn, {
        'org_id': 1, 'supplier_id': 5, 'item_id': 3, 'supplier_site_id': 7})
    assert with_site['site_id'] == 41

    # 空 supplier_site_id 按空站点匹配
    assert scope['site_id'] is None


def test_scope_mapping_missing_fail_closed(conn):
    _enable(conn)
    # 无供应商
    with pytest.raises(QualityError) as exc:
        qq.resolve_qualification_scope(conn, {'org_id': 1, 'item_id': 3})
    assert exc.value.code == qq.CODE_MAPPING_MISSING and exc.value.field == 'supplier_id'
    # 无 vendor 往来关系
    with pytest.raises(QualityError) as exc:
        qq.resolve_qualification_scope(conn, {
            'org_id': 1, 'supplier_id': 99, 'item_id': 3})
    assert exc.value.code == qq.CODE_MAPPING_MISSING
    # 多条 vendor 往来关系冲突
    conn.execute(
        "INSERT INTO party_relations (id, party1_id, party2_id, role, "
        "internal_mark, status) VALUES (12, 2, 5, 'vendor', 'external', 'active')")
    with pytest.raises(QualityError) as exc:
        qq.resolve_qualification_scope(conn, {
            'org_id': 1, 'supplier_id': 5, 'item_id': 3})
    assert exc.value.code == qq.CODE_MAPPING_MISSING
    conn.execute('DELETE FROM party_relations WHERE id=12')
    # 物料组未映射
    bad = dict(SCOPE_MAP, groups={})
    _enable(conn, bad)
    with pytest.raises(QualityError) as exc:
        qq.resolve_qualification_scope(conn, {
            'org_id': 1, 'supplier_id': 5, 'item_id': 3})
    assert exc.value.field == 'item_category_id'
    # 站点未映射
    _enable(conn, dict(SCOPE_MAP, sites={}))
    with pytest.raises(QualityError) as exc:
        qq.resolve_qualification_scope(conn, {
            'org_id': 1, 'supplier_id': 5, 'item_id': 3, 'supplier_site_id': 7})
    assert exc.value.field == 'supplier_site_id'
    # 非法 JSON
    _set_param(conn, qq.PARAM_SCOPE_MAP, '{bad json')
    with pytest.raises(QualityError) as exc:
        qq.resolve_qualification_scope(conn, {
            'org_id': 1, 'supplier_id': 5, 'item_id': 3})
    assert exc.value.code == qq.CODE_MAPPING_MISSING

    # orgs 未配置映射：部门（非采购组织用途）拒绝；公司可同 id 接受
    bad_org = dict(SCOPE_MAP, orgs={})
    _enable(conn, bad_org)
    with pytest.raises(QualityError) as exc:
        qq.resolve_qualification_scope(conn, {
            'org_id': 2, 'supplier_id': 5, 'item_id': 3})
    assert exc.value.field == 'org_id'
    fallback = qq.resolve_qualification_scope(conn, {
        'org_id': 1, 'supplier_id': 5, 'item_id': 3})
    assert fallback['org_id'] == 1


# ── 审批判定 / 审计留痕 ─────────────────────────────────────────────

def test_approve_qualified_and_conditional_audit(conn, monkeypatch):
    _enable(conn)
    audit = _capture_audit(monkeypatch)
    service = QualityInspectionService(conn)
    conn.commit()

    # 合格：通过且无需专项审计
    _add_qual(conn, decision='qualified')
    plan_ok = _add_draft_plan(conn, item_id=3)
    assert service.approve_plan(plan_ok)['status'] == 'approved'
    assert audit == []

    # 条件合格：默认放行且必须审计（条件/复评日/作用域/映射版本）
    row = _add_qual(conn, decision='conditionally_qualified',
                    conditions='30 天内提交整改报告',
                    next_review_at='2027-02-01', evidence_ref='EVD-001')
    plan_cond = _add_draft_plan(conn, item_id=4)
    assert service.approve_plan(plan_cond)['status'] == 'approved'
    assert len(audit) == 1
    record = audit[0]
    assert record['object_type'] == 'inspection_plan'
    assert record['object_id'] == plan_cond
    assert record['action'] == 'approve'
    payload = record['extra_data']['supplier_qualification']
    assert payload['event'] == 'conditional_accept'
    assert payload['scope_map_version'] == '2026.1'
    assert payload['scope'] == {'relation_id': 11, 'category_id': 21,
                                'org_id': 31, 'site_id': None, 'supplier_id': 5}
    assert payload['qualification']['qualification_no'] == row['qualification_no']
    assert payload['qualification']['conditions'] == '30 天内提交整改报告'
    assert payload['qualification']['next_review_at'] == '2027-02-01'
    assert payload['qualification']['evidence_ref'] == 'EVD-001'
    assert payload['at_date']


def test_approve_not_qualified_expired_and_conditional_policy(conn):
    service = QualityInspectionService(conn)
    _enable(conn)
    conn.commit()

    def _expect(item_id, code, field='supplier_id', **qual_kw):
        conn.execute('DELETE FROM supplier_qualification')
        if qual_kw:
            _add_qual(conn, **qual_kw)
        plan_id = _add_draft_plan(conn, item_id=item_id)
        with pytest.raises(QualityError) as exc:
            service.approve_plan(plan_id)
        assert exc.value.code == code, (qual_kw, exc.value.code)
        assert exc.value.field == field

    # 无任何资质记录
    _expect(3, qq.CODE_NOT_QUALIFIED)
    # not_qualified 决定
    _expect(4, qq.CODE_NOT_QUALIFIED, decision='not_qualified')
    # 终态 revoked
    _expect(5, qq.CODE_EXPIRED, status='revoked')
    # 有效期已过
    _expect(6, qq.CODE_EXPIRED, valid_to='2026-01-02')
    # 尚未生效
    _expect(3, qq.CODE_EXPIRED, valid_from='2027-01-01')

    # valid_to 为空且 allow_open_valid_to=false → 失败
    conn.execute('DELETE FROM supplier_qualification')
    _add_qual(conn, decision='qualified', valid_to=None)
    plan_open = _add_draft_plan(conn, item_id=4)
    with pytest.raises(QualityError) as exc:
        service.approve_plan(plan_open)
    assert exc.value.code == qq.CODE_EXPIRED
    # allow_open_valid_to=true → 放行
    _enable(conn, dict(SCOPE_MAP, allow_open_valid_to=True))
    assert service.approve_plan(plan_open)['status'] == 'approved'

    # 条件合格但 accept_conditional=false → 不合格
    conn.execute('DELETE FROM supplier_qualification')
    _add_qual(conn, decision='conditionally_qualified')
    _enable(conn, dict(SCOPE_MAP, accept_conditional=False))
    plan_cond = _add_draft_plan(conn, item_id=5)
    with pytest.raises(QualityError) as exc:
        service.approve_plan(plan_cond)
    assert exc.value.code == qq.CODE_NOT_QUALIFIED

    # 映射缺失：批准直接失败
    _enable(conn, dict(SCOPE_MAP, groups={}))
    plan_map = _add_draft_plan(conn, item_id=6)
    with pytest.raises(QualityError) as exc:
        service.approve_plan(plan_map)
    assert exc.value.code == qq.CODE_MAPPING_MISSING


def test_override_permission_and_reason_flow(conn, monkeypatch):
    _enable(conn)
    audit = _capture_audit(monkeypatch)
    service = QualityInspectionService(conn)
    conn.commit()

    plan_denied = _add_draft_plan(conn, item_id=3)
    # 无用户上下文 → 403
    with pytest.raises(QualityError) as exc:
        service.approve_plan(plan_denied, user_id=7,
                             qualification_override_reason='紧急放行')
    assert exc.value.code == qq.CODE_OVERRIDE_FORBIDDEN
    assert exc.value.status == 403

    # 有 approve 无 override 权限 → 403
    with _as_user(['quality_plan:approve']):
        plan_noperm = _add_draft_plan(conn, item_id=3)
        with pytest.raises(QualityError) as exc:
            service.approve_plan(plan_noperm, user_id=7,
                                 qualification_override_reason='紧急放行')
        assert exc.value.code == qq.CODE_OVERRIDE_FORBIDDEN

    # 有权限但未填理由（空串）→ 400
    with _as_user([qq.OVERRIDE_PERMISSION]):
        with pytest.raises(QualityError) as exc:
            service.approve_plan(plan_denied, user_id=7,
                                 qualification_override_reason='')
        assert exc.value.code == qq.CODE_OVERRIDE_REASON_REQUIRED
        assert exc.value.field == 'qualification_override_reason'

    # 有权限 + 理由 → 放行并审计（含失败原因/作用域/映射版本/理由）
    with _as_user([qq.OVERRIDE_PERMISSION]):
        result = service.approve_plan(
            plan_denied, user_id=7, qualification_override_reason='客户紧急放行')
    assert result['status'] == 'approved'
    assert len(audit) == 1
    payload = audit[0]['extra_data']['supplier_qualification']
    assert payload['event'] == 'override'
    assert payload['override_reason'] == '客户紧急放行'
    assert payload['failure_code'] == qq.CODE_NOT_QUALIFIED
    assert payload['scope_map_version'] == '2026.1'
    assert audit[0]['reason'] == '客户紧急放行'

    # 管理员 '*' 通配天然可覆盖
    conn.execute('DELETE FROM supplier_qualification')
    plan_admin = _add_draft_plan(conn, item_id=4)
    with _as_user(['*']):
        assert service.approve_plan(
            plan_admin, user_id=1, qualification_override_reason='管理员放行'
        )['status'] == 'approved'


# ── 收货建检时点 ────────────────────────────────────────────────────

def test_receipt_check_at_policies(conn, caplog, monkeypatch):
    audit = _capture_audit(monkeypatch)
    service = QualityInspectionService(conn)

    # check_at=approve（默认）时，收货阶段不校验资质
    _enable(conn, SCOPE_MAP, check_at='approve')
    conn.commit()
    ok = service.create_from_receipt(100, lines=[receipt_line(
        supplier_id=5, net_qty=10, line_id=11, batch_id=2)])
    assert len(ok['created']) == 1

    # check_at=receipt + block：无资质 → 409 BLOCKED，且没有任何检验单写入
    _enable(conn, SCOPE_MAP, check_at='receipt', block_mode='block')
    conn.commit()
    with pytest.raises(QualityError) as exc:
        service.create_from_receipt(100, lines=[receipt_line(
            supplier_id=5, net_qty=10, line_id=12, batch_id=3)])
    assert exc.value.code == qq.CODE_BLOCKED
    assert exc.value.status == 409

    # block_mode=warn：仅记录告警，仍建单
    _enable(conn, SCOPE_MAP, check_at='receipt', block_mode='warn')
    conn.commit()
    caplog.clear()
    with caplog.at_level(logging.WARNING,
                         logger='meta.services.quality_inspection_service'):
        warned = service.create_from_receipt(100, lines=[receipt_line(
            supplier_id=5, net_qty=10, line_id=13, batch_id=3)])
    assert len(warned['created']) == 1
    assert any('warn 仅记录' in rec.getMessage() for rec in caplog.records)

    # check_at=both：批准与收货都校验
    _enable(conn, SCOPE_MAP, check_at='both')
    conn.commit()
    plan_id = _add_draft_plan(conn, item_id=5)
    with pytest.raises(QualityError) as exc:
        service.approve_plan(plan_id)
    assert exc.value.code == qq.CODE_NOT_QUALIFIED

    # 收货例外放行：无权限 403；有权限 + 理由放行并审计
    _enable(conn, SCOPE_MAP, check_at='receipt')
    conn.commit()
    with pytest.raises(QualityError) as exc:
        service.create_from_receipt(
            100, lines=[receipt_line(supplier_id=5, net_qty=10, line_id=14,
                                     batch_id=4)],
            qualification_override_reason='缺料特批')
    assert exc.value.code == qq.CODE_OVERRIDE_FORBIDDEN
    with _as_user([qq.OVERRIDE_PERMISSION]):
        overridden = service.create_from_receipt(
            100, lines=[receipt_line(supplier_id=5, net_qty=10, line_id=14,
                                     batch_id=4)],
            qualification_override_reason='缺料特批')
    assert len(overridden['created']) == 1
    assert audit and audit[-1]['extra_data']['supplier_qualification'][
        'event'] == 'override'


def test_receipt_not_required_line_skips_gate(conn):
    """inspection_required=0 的行不建检 → 资质门禁不触发（不改 resolve_inspection_required 语义）。"""
    _enable(conn, SCOPE_MAP, check_at='receipt', block_mode='block')
    conn.commit()
    service = QualityInspectionService(conn)
    result = service.create_from_receipt(100, lines=[receipt_line(
        supplier_id=5, net_qty=10, inspection_required=0, line_id=15)])
    assert result['created'] == []
    assert result['skipped'] == [15]


# ── BO 守卫条件调用 ─────────────────────────────────────────────────

def test_plan_scope_guard_conditionally_checks_qualification(conn):
    ds = _GuardDS(conn)
    base = {'org_id': 1, 'item_id': 3, 'supplier_id': 5,
            'inspection_type': 'receiving'}

    def _ctx():
        return GuardContext(object_id='inspection_plan', action='crud_create',
                            params=dict(base), old_data={}, data_source=ds,
                            meta_object=None)

    # 开关关闭：守卫不查资质
    conn.commit()
    assert inspection_plan_scope_valid(_ctx()).ok

    # 开关开启 + 无资质：守卫失败 QUALITY_SUPPLIER_NOT_QUALIFIED
    _enable(conn)
    conn.commit()
    failed = inspection_plan_scope_valid(_ctx())
    assert not failed.ok
    assert failed.rule == qq.CODE_NOT_QUALIFIED
    assert failed.field_name == 'supplier_id'

    # 资质合格：守卫通过
    _add_qual(conn, decision='qualified')
    conn.commit()
    assert inspection_plan_scope_valid(_ctx()).ok

# --- B1 供应商资格结论收口：写入方 supply → 质量读方消费（D-SS-1 = A） ---

def test_lifecycle_conclusion_feeds_quality_gate(conn):
    from meta.services.supplier_qualification_service import (
        SupplierQualificationService)
    from meta.tests.shared.crm_p0_support import SqliteDS

    _enable(conn)
    conn.execute(
        "UPDATE party_relations SET lifecycle_stage='qualified' WHERE id=11")
    ds = SqliteDS(conn)
    service = SupplierQualificationService(ds)
    plan = {'org_id': 1, 'item_id': 3, 'supplier_id': 5}

    before = qq.evaluate_supplier_qualification(
        conn, plan, at_date='2026-12-01')
    assert before['passed'] is False

    service.record_conclusion(
        11, 'qualified', actor='tester', valid_from='2026-01-01',
        valid_to='2027-01-01', category_id=21, org_id=31)
    after = qq.evaluate_supplier_qualification(
        conn, plan, at_date='2026-12-01')
    assert after['passed'] is True

    service.refresh_conclusion_status(today='2027-02-01')
    expired = qq.evaluate_supplier_qualification(
        conn, plan, at_date='2026-12-01')
    assert expired['passed'] is False


# --- P2 PG 兼容（批 60）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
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
