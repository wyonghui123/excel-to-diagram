# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件在临时库用原始 SQL 构造设备/枚举/校准规格与记录场景。
# ALLOW_SQLITE_SYNTAX: 迁移断言用 PRAGMA table_info 查询列，经兼容连接翻译到 PG 目录
"""P2-4a 设备校准主数据测试。

覆盖:
  · v643 建表 + 4 枚举 + 2 编号序列 + 2 头类型（幂等 / verify / rollback）
  · compute_next_due 周期计算与月末截断（1-31 + 1 月、闰年 2-29、year 截断）
  · resolve_active_spec 设备专用优先 / 设备类型通用兜底
  · build_calibration_defaults 自动预填（规格/周期/标准/方法，不覆盖显式入参）
  · validate_equipment_calibration 门禁判定（REQUIRED/EXPIRED/FAILED/SPEC_MISSING）
  · 守卫 equipment_calibration_spec_scope_valid / equipment_calibration_dates_valid
  · 元数据契约（必备段 / UD 枚举绑定 / UI 字段引用 / document.numbering / 不引用 HCM 校准）
"""
from __future__ import annotations

import os
import sqlite3
from datetime import date

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services import equipment_calibration_service as svc
from meta.services.quality_decision import QualityError
from meta.tests import test_db_support as _tds
from meta.tests.shared.schema_subset import create_tables

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
SCHEMA_DIR = os.path.join(REPO_ROOT, 'meta', 'schemas')

TABLES = (
    'equipment',
    'enum_types', 'enum_values',
    'number_sequences', 'type_definitions',
    'equipment_calibration_specs', 'equipment_calibrations',
)


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture()
def conn():
    connection = _tds.new_compat_conn()
    create_tables(connection, TABLES)
    connection.execute(
        "INSERT INTO equipment (id, equipment_no, name, asset_class, "
        "equipment_kind, org_id, tenant_id) VALUES "
        "(1, 'EQ-001', '数显卡尺', 'PRODUCTION', 'INSPECTION', 1, 1), "
        "(2, 'EQ-002', '输送线', 'PRODUCTION', 'OTHER', 1, 1)")
    connection.execute(
        "INSERT INTO enum_types (id, name, category, mutability) "
        "VALUES ('equipment_kind', '设备类型', 'business', 'extensible')")
    for order, (code, name) in enumerate(
            (('INSPECTION', '检测设备'), ('OTHER', '其他')), start=1):
        connection.execute(
            'INSERT INTO enum_values (enum_type_id, code, name, sort_order, '
            'is_active, is_system) VALUES (?, ?, ?, ?, 1, 0)',
            ('equipment_kind', code, name, order))
    connection.commit()
    yield connection
    connection.close()


class _GuardDS:
    """守卫校验用极简 data_source（满足 query）。"""

    dialect = 'sqlite'

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=()):
        return self.conn.execute(sql, tuple(params or ()))

    def query(self, sql, params=()):
        cursor = self.conn.execute(sql, tuple(params or ()))
        names = [item[0] for item in (cursor.description or [])]
        return [dict(zip(names, row)) for row in cursor.fetchall()]


def _insert_spec(conn, spec_id, *, equipment_id=None, equipment_kind=None,
                 cycle_value=12, cycle_unit='month', is_required=1,
                 status='active', standard_ref=None, method=None):
    conn.execute(
        'INSERT INTO equipment_calibration_specs (id, spec_no, equipment_id, '
        'equipment_kind, cycle_value, cycle_unit, is_required, status, '
        'standard_ref, method, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)',
        (spec_id, 'CSP-202612-%04d' % spec_id, equipment_id, equipment_kind,
         cycle_value, cycle_unit, is_required, status, standard_ref, method))


def _insert_cal(conn, cal_id, *, equipment_id=1, calibrated_at,
                next_due_at, result='pass', status='active'):
    conn.execute(
        'INSERT INTO equipment_calibrations (id, calibration_no, equipment_id, '
        'calibrated_at, next_due_at, result, status, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 1)',
        (cal_id, 'CAL-202612-%04d' % cal_id, equipment_id, calibrated_at,
         next_due_at, result, status))


def _spec_row(**kw):
    payload = {
        'equipment_id': 1, 'equipment_kind': None, 'cycle_value': 12,
        'cycle_unit': 'month', 'is_required': True, 'status': 'active',
    }
    payload.update(kw)
    return payload


def _record_row(**kw):
    payload = {
        'equipment_id': 1, 'calibrated_at': '2026-02-01',
        'next_due_at': '2026-03-01', 'result': 'pass', 'status': 'active',
    }
    payload.update(kw)
    return payload


# ── v643 迁移 ────────────────────────────────────────────────────────

def test_v643_migration_idempotent_verify_rollback(tmp_path):
    from meta.migrations import v643__quality_calibration_tables as v643

    check = _tds.new_compat_conn('v643.db', tmp_path=tmp_path)
    try:
        create_tables(check, ('enum_types', 'enum_values', 'number_sequences',
                              'type_definitions', 'equipment'))
        check.commit()

        assert v643.verify_conn(check) is False
        assert v643.migrate_conn(check) is True
        check.commit()
        assert v643.verify_conn(check) is True
        assert v643.migrate_conn(check) is True
        check.commit()
        assert v643.verify_conn(check) is True

        spec_cols = {r[1] for r in check.execute(
            'PRAGMA table_info(equipment_calibration_specs)').fetchall()}
        assert {'spec_no', 'equipment_id', 'equipment_kind', 'cycle_value',
                'cycle_unit', 'is_required', 'status', 'tenant_id', 'uid'} <= spec_cols
        cal_cols = {r[1] for r in check.execute(
            'PRAGMA table_info(equipment_calibrations)').fetchall()}
        assert {'calibration_no', 'equipment_id', 'calibration_spec_id',
                'calibrated_at', 'next_due_at', 'result', 'status',
                'certificate_no', 'tenant_id'} <= cal_cols
        assert 'expired' not in {r[0] for r in check.execute(
            "SELECT code FROM enum_values WHERE enum_type_id="
            "'quality_calibration_status'").fetchall()}
        for type_id, codes in (
                ('quality_calibration_spec_status', {'active', 'inactive'}),
                ('quality_calibration_status', {'active', 'void'}),
                ('quality_calibration_result', {'pass', 'fail', 'limited'}),
                ('quality_calibration_cycle_unit',
                 {'day', 'week', 'month', 'year'})):
            actual = {r[0] for r in check.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=?',
                (type_id,)).fetchall()}
            assert actual == codes, (type_id, actual)
        seqs = dict(check.execute(
            'SELECT code, pattern FROM number_sequences WHERE code IN '
            "('EQP_CAL', 'EQP_CSPEC')").fetchall())
        assert seqs == {
            'EQP_CAL': 'CAL-{DATE:yyyymm}-{SEQ:4}',
            'EQP_CSPEC': 'CSP-{DATE:yyyymm}-{SEQ:4}',
        }
        headers = check.execute(
            "SELECT td.scope_bo, td.code, ns.code FROM type_definitions td "
            "JOIN number_sequences ns ON ns.id=td.number_sequence_id "
            "WHERE td.level='header' AND td.scope_bo IN "
            "('equipment_calibration', 'equipment_calibration_spec')").fetchall()
        assert {(r[0], r[1], r[2]) for r in headers} == {
            ('equipment_calibration', 'EQP_CAL_STD', 'EQP_CAL'),
            ('equipment_calibration_spec', 'EQP_CSPEC_STD', 'EQP_CSPEC'),
        }

        assert v643.rollback_conn(check) is True
        check.commit()
        assert v643.verify_conn(check) is False
        # 回滚后重新迁移可恢复
        assert v643.migrate_conn(check) is True
        check.commit()
        assert v643.verify_conn(check) is True
    finally:
        check.close()


# ── 周期计算（单一真源） ────────────────────────────────────────────

def test_compute_next_due_truncation():
    assert svc.compute_next_due('2026-01-31', 1, 'month') == date(2026, 2, 28)
    assert svc.compute_next_due('2024-01-31', 1, 'month') == date(2024, 2, 29)
    assert svc.compute_next_due('2024-02-29', 1, 'year') == date(2025, 2, 28)
    assert svc.compute_next_due('2024-02-29', 4, 'year') == date(2028, 2, 29)
    assert svc.compute_next_due('2026-12-01', 10, 'day') == date(2026, 12, 11)
    assert svc.compute_next_due('2026-12-01', 2, 'week') == date(2026, 12, 15)
    assert svc.compute_next_due(date(2026, 3, 15), 3, 'month') == date(2026, 6, 15)

    for bad in ((0, 'month'), (-1, 'day'), (1, 'hour')):
        with pytest.raises(QualityError) as exc:
            svc.compute_next_due('2026-01-01', bad[0], bad[1])
        assert exc.value.code == svc.CODE_SPEC_INVALID


# ── 规格解析与记录预填 ──────────────────────────────────────────────

def test_resolve_active_spec_priority(conn):
    _insert_spec(conn, 10, equipment_kind='INSPECTION', cycle_value=12,
                 cycle_unit='month')
    _insert_spec(conn, 11, equipment_id=1, cycle_value=1, cycle_unit='month',
                 standard_ref='JJG-1', method='比较法')
    conn.commit()

    specific = svc.resolve_active_spec(conn, 1)
    assert specific and specific['id'] == 11
    # 设备 2 的 kind=OTHER 无规格 → None；kind=INSPECTION 的通用规格兜底
    assert svc.resolve_active_spec(conn, 2) is None
    conn.execute(
        "INSERT INTO equipment (id, equipment_no, name, asset_class, "
        "equipment_kind, org_id, tenant_id) VALUES "
        "(3, 'EQ-003', '千分尺', 'PRODUCTION', 'INSPECTION', 1, 1)")
    conn.commit()
    common = svc.resolve_active_spec(conn, 3)
    assert common and common['id'] == 10

    # 设备专用规格停用后回落设备类型通用规格
    conn.execute("UPDATE equipment_calibration_specs SET status='inactive' "
                 "WHERE id=11")
    assert svc.resolve_active_spec(conn, 1)['id'] == 10


def test_build_calibration_defaults(conn):
    _insert_spec(conn, 11, equipment_id=1, cycle_value=1, cycle_unit='month',
                 standard_ref='JJG-1', method='比较法')
    conn.commit()
    filled = svc.build_calibration_defaults(
        conn, {'equipment_id': 1, 'calibrated_at': '2026-01-31'})
    assert filled['calibration_spec_id'] == 11
    assert filled['next_due_at'] == '2026-02-28'
    assert filled['standard_ref'] == 'JJG-1'
    assert filled['method'] == '比较法'

    # 显式入参不被覆盖（规格变更不回溯历史记录，SS-Q20）
    explicit = svc.build_calibration_defaults(
        conn, {'equipment_id': 1, 'calibrated_at': '2026-01-31',
               'next_due_at': '2026-03-15', 'standard_ref': 'JJG-X',
               'calibration_spec_id': 11})
    assert explicit['next_due_at'] == '2026-03-15'
    assert explicit['standard_ref'] == 'JJG-X'


# ── 门禁判定 ────────────────────────────────────────────────────────

def test_validate_equipment_calibration(conn):
    # 无规格：require_spec=True → SPEC_MISSING；False → REQUIRED
    assert svc.validate_equipment_calibration(conn, 1, '2026-06-01') == (
        False, svc.CODE_SPEC_MISSING, None)
    assert svc.validate_equipment_calibration(
        conn, 1, '2026-06-01', require_spec=False) == (
        False, svc.CODE_REQUIRED, None)

    # 规格非强制且无记录 → 放行
    _insert_spec(conn, 20, equipment_id=2, cycle_value=1, cycle_unit='year',
                 is_required=0)
    conn.commit()
    assert svc.validate_equipment_calibration(conn, 2, '2026-06-01') == (
        True, '', None)

    # 有强制规格、无记录 → REQUIRED
    _insert_spec(conn, 11, equipment_id=1, cycle_value=1, cycle_unit='year')
    conn.commit()
    assert svc.validate_equipment_calibration(conn, 1, '2026-06-01') == (
        False, svc.CODE_REQUIRED, None)

    # 有效记录：next_due_at 当日有效、次日过期
    _insert_cal(conn, 1, equipment_id=1, calibrated_at='2025-06-01',
                next_due_at='2026-06-01', result='pass')
    conn.commit()
    assert svc.validate_equipment_calibration(conn, 1, '2026-06-01') == (
        True, '', '2026-06-01')
    assert svc.validate_equipment_calibration(conn, 1, '2026-06-02') == (
        False, svc.CODE_EXPIRED, '2026-06-01')

    # 最新 active 为 fail / limited → FAILED
    _insert_cal(conn, 2, equipment_id=2, calibrated_at='2026-01-01',
                next_due_at='2027-01-01', result='pass')
    _insert_cal(conn, 3, equipment_id=2, calibrated_at='2026-02-01',
                next_due_at='2027-02-01', result='fail')
    conn.commit()
    assert svc.validate_equipment_calibration(conn, 2, '2026-03-01') == (
        False, svc.CODE_FAILED, '2027-02-01')
    conn.execute("UPDATE equipment_calibrations SET result='limited' WHERE id=3")
    conn.commit()
    assert svc.validate_equipment_calibration(conn, 2, '2026-03-01')[1] == \
        svc.CODE_FAILED

    # void 记录不计入：设备 1 记录作废后 → REQUIRED；设备 2 规格非强制 → 放行
    conn.execute("UPDATE equipment_calibrations SET status='void' "
                 "WHERE equipment_id=1")
    conn.execute("UPDATE equipment_calibrations SET status='void' "
                 "WHERE equipment_id=2")
    conn.commit()
    assert svc.validate_equipment_calibration(conn, 1, '2026-03-01') == (
        False, svc.CODE_REQUIRED, None)
    assert svc.validate_equipment_calibration(conn, 2, '2026-03-01') == (
        True, '', None)


# ── 守卫：规格适用范围 ──────────────────────────────────────────────

def test_spec_scope_guard(conn):
    from meta.core.guard_registry import (
        GuardContext,
        equipment_calibration_spec_scope_valid,
    )

    ds = _GuardDS(conn)

    def _run(params, action='crud_create', old_data=None, row_id=None):
        return equipment_calibration_spec_scope_valid(GuardContext(
            object_id='equipment_calibration_spec', action=action,
            params=params, old_data=old_data or {}, data_source=ds,
            row_id=row_id))

    both = _run(_spec_row(equipment_id=1, equipment_kind='INSPECTION'))
    assert not both.ok and both.rule == svc.CODE_SPEC_SCOPE_INVALID
    assert both.field_name == 'equipment_kind'

    neither = _run(_spec_row(equipment_id=None, equipment_kind=None))
    assert not neither.ok and neither.field_name == 'equipment_id'

    missing_eq = _run(_spec_row(equipment_id=999))
    assert not missing_eq.ok and missing_eq.field_name == 'equipment_id'

    bad_kind = _run(_spec_row(equipment_id=None, equipment_kind='NOPE'))
    assert not bad_kind.ok and bad_kind.field_name == 'equipment_kind'

    bad_cycle = _run(_spec_row(cycle_value=0))
    assert not bad_cycle.ok and bad_cycle.rule == svc.CODE_SPEC_INVALID
    bad_unit = _run(_spec_row(cycle_unit='hour'))
    assert not bad_unit.ok and bad_unit.field_name == 'cycle_unit'

    assert _run(_spec_row(equipment_id=1, equipment_kind=None)).ok

    # 已有 active + is_required 规格 → 同设备冲突
    _insert_spec(conn, 30, equipment_id=1, cycle_value=1, cycle_unit='year')
    conn.commit()
    conflict = _run(_spec_row(equipment_id=1, equipment_kind=None))
    assert not conflict.ok and conflict.rule == svc.CODE_SPEC_CONFLICT
    assert conflict.field_name == 'equipment_id'
    # 更新自身不算冲突
    assert _run(_spec_row(equipment_id=1, equipment_kind=None),
                action='crud_update', row_id=30).ok
    # 非强制 / 停用不冲突
    assert _run(_spec_row(equipment_id=1, equipment_kind=None,
                          is_required=False)).ok
    assert _run(_spec_row(equipment_id=1, equipment_kind=None,
                          status='inactive')).ok

    # 设备类型维度冲突
    _insert_spec(conn, 31, equipment_kind='INSPECTION', cycle_value=1,
                 cycle_unit='year')
    conn.commit()
    kind_conflict = _run(_spec_row(equipment_id=None, equipment_kind='INSPECTION'))
    assert not kind_conflict.ok and kind_conflict.rule == svc.CODE_SPEC_CONFLICT
    assert kind_conflict.field_name == 'equipment_kind'


# ── 守卫：记录日期 / 规格匹配 / 同日唯一 ────────────────────────────

def test_calibration_dates_guard(conn):
    from meta.core.guard_registry import (
        GuardContext,
        equipment_calibration_dates_valid,
    )

    ds = _GuardDS(conn)
    _insert_spec(conn, 11, equipment_id=1, cycle_value=1, cycle_unit='year')
    _insert_spec(conn, 12, equipment_id=2, cycle_value=1, cycle_unit='year')
    _insert_cal(conn, 1, equipment_id=1, calibrated_at='2026-01-31',
                next_due_at='2027-01-31', result='pass')
    conn.commit()

    def _run(params, action='crud_create', old_data=None, row_id=None):
        return equipment_calibration_dates_valid(GuardContext(
            object_id='equipment_calibration', action=action,
            params=params, old_data=old_data or {}, data_source=ds,
            row_id=row_id))

    assert _run(_record_row()).ok

    bad_order = _run(_record_row(calibrated_at='2026-02-28',
                                 next_due_at='2026-02-28'))
    assert not bad_order.ok and bad_order.rule == svc.CODE_DATES_INVALID
    assert bad_order.field_name == 'next_due_at'

    bad_format = _run(_record_row(calibrated_at='2026/01/31'))
    assert not bad_format.ok and bad_format.rule == svc.CODE_DATES_INVALID

    bad_result = _run(_record_row(result='unknown'))
    assert not bad_result.ok and bad_result.rule == svc.CODE_SPEC_INVALID
    assert bad_result.field_name == 'result'

    bad_status = _run(_record_row(status='expired'))
    assert not bad_status.ok and bad_status.field_name == 'status'

    no_eq = _run(_record_row(equipment_id=999))
    assert not no_eq.ok and no_eq.rule == svc.CODE_EQUIPMENT_NOT_FOUND

    # 规格与设备不匹配
    mismatch = _run(_record_row(equipment_id=1, calibration_spec_id=12))
    assert not mismatch.ok and mismatch.rule == svc.CODE_SPEC_MISMATCH
    assert mismatch.field_name == 'calibration_spec_id'

    # 同日重复
    dup = _run(_record_row(equipment_id=1, calibrated_at='2026-01-31',
                           next_due_at='2027-01-31'))
    assert not dup.ok and dup.rule == svc.CODE_DUPLICATE
    assert dup.field_name == 'calibrated_at'
    # 更新自身允许
    assert _run(_record_row(equipment_id=1, calibrated_at='2026-01-31',
                            next_due_at='2027-01-31'),
                action='crud_update', row_id=1).ok


# ── 元数据契约 ──────────────────────────────────────────────────────

def test_schema_metadata_contract():
    from meta.core import yaml_compat as yaml
    from meta.core.guard_registry import all_names

    specs = {
        'equipment_calibration.yaml': {
            'id': 'equipment_calibration',
            'table': 'equipment_calibrations',
            'auth_perms': {'quality_calibration:read', 'quality_calibration:manage'},
            'enum_fields': {
                'result': 'quality_calibration_result',
                'status': 'quality_calibration_status',
            },
            'guard': 'equipment_calibration_dates_valid',
            'number_field': 'calibration_no',
            'relations': {'equipment', 'equipment_calibration_spec'},
        },
        'equipment_calibration_spec.yaml': {
            'id': 'equipment_calibration_spec',
            'table': 'equipment_calibration_specs',
            'auth_perms': {'quality_calibration_spec:read',
                           'quality_calibration_spec:manage'},
            'enum_fields': {
                'equipment_kind': 'equipment_kind',
                'cycle_unit': 'quality_calibration_cycle_unit',
                'status': 'quality_calibration_spec_status',
            },
            'guard': 'equipment_calibration_spec_scope_valid',
            'number_field': 'spec_no',
            'relations': {'equipment'},
        },
    }
    registered_guards = all_names()
    for filename, expect in specs.items():
        data = yaml.safe_load(open(os.path.join(SCHEMA_DIR, filename),
                                   encoding='utf-8').read())
        assert data['id'] == expect['id']
        assert data['table_name'] == expect['table']
        assert data.get('authorization', {}).get('check') is True
        auth_perms = set((data.get('authorization') or {}).get('permissions', {}).values())
        assert auth_perms == expect['auth_perms']
        assert data.get('semantics', {}).get('meaning')
        display_field = data.get('display_name_field')
        assert display_field
        assert (data.get('audit') or {}).get('enabled') is True
        deleting = data.get('deletion_policy') or {}
        assert deleting.get('mode') == 'restrict'
        assert (data.get('document') or {}).get('number_field') == \
            expect['number_field']
        assert (data.get('document') or {}).get('numbering', {}).get('id') == 'default'
        assert (data.get('seeds') or {}).get('numbering', {}).get('pattern')

        fields = {f['id']: f for f in data.get('fields') or []}
        assert display_field in fields
        for field_id, enum_type_id in expect['enum_fields'].items():
            field = fields[field_id]
            assert field.get('value_help', {}).get('source', {}).get('type') == 'enum'
            assert field['value_help']['source'].get('enum_type_id') == enum_type_id
            assert field['value_help']['behavior']['validation'] is True
            assert 'expired' not in {
                item['value'] for item in field.get('enum_values') or []}

        guards = [g['name'] for g in data.get('guards') or []]
        assert expect['guard'] in guards
        assert expect['guard'] in registered_guards

        relation_targets = {r['target'] for r in data.get('relations') or []}
        assert relation_targets == expect['relations']

        ui = data.get('ui_view_config') or {}
        assert ui.get('skip_auto_menu') is True
        column_fields = {c['field'] for c in (ui.get('list') or {}).get('columns', [])}
        assert column_fields <= set(fields)
        assert (ui.get('list') or {}).get('searchFields')
        assert {f for f in (ui.get('list') or {}).get('searchFields', [])} <= set(fields)
        form_fields = {
            fid
            for section in (ui.get('form') or {}).get('sections', [])
            for column_set in section.get('columns', [])
            for fid in column_set.get('fields', [])
        }
        assert form_fields <= set(fields)
        detail_fields = {
            fid
            for tab in (ui.get('detail') or {}).get('tabs', [])
            for fid in tab.get('fields', [])
        }
        assert detail_fields <= set(fields) | {'created_at', 'updated_at'}

        # 反向断言：不与 HCM 绩效校准对象混淆
        text = open(os.path.join(SCHEMA_DIR, filename), encoding='utf-8').read()
        assert 'calibration_session' not in text
        assert 'calibration_placement' not in text
