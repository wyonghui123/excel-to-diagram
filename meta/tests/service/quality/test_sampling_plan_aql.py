# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移断言用 PRAGMA table_info 查询列，经兼容连接翻译到 PG 目录
"""P2-5（T-Q8 P2-B1）AQL 抽样方案主数据 / 解析 / 快照测试。

覆盖:
  · v647 建表/扩列/枚举/75 行基线种子（幂等 / verify / rollback）
  · 基线种子锚点与区间连续、无重叠
  · validate_sampling_plan（区间重叠 / 上下界 / Ac/Re / 水平枚举）
  · sampling_plan_interval_valid 守卫
  · resolve_sampling 的 aql 分支（enabled_methods 开关 / NOT_FOUND / AMBIGUOUS /
    批量闭区间与末区间 / 样本量夹紧保留码字 / 行覆盖头 / 显式覆盖）
  · validate_plan_sampling / validate_line_sampling 的 AQL 选择器与互斥校验
  · QualityInspectionService 建检快照单点写入（不回读计划/主数据；只读）
  · 静态一致性：类型白名单 / 枚举绑定 / UI 引用 / 服务列清单 / 权限契约

# ALLOW_RAW_SQL: 测试用原始 SQL 造计划/方案/参数覆写场景
"""
from __future__ import annotations

import json
import os
from decimal import Decimal

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v647__quality_aql_sampling_plans as v647
from meta.services import sampling_policy_service as sp
from meta.services.quality_decision import QualityError
from meta.services.quality_inspection_service import QualityInspectionService
from meta.tests.shared.quality_fixtures import (
    QUALITY_TABLES,
    manual_payload,
    seed_quality_fixture,
)
from meta.tests.shared.schema_subset import create_tables
from meta.tests import test_db_support as _tds

SEED_TABLES = tuple(QUALITY_TABLES) + (
    'enum_types', 'enum_values', 'sampling_plans')
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
SCHEMA_DIR = os.path.join(REPO_ROOT, 'meta', 'schemas')


def _enable_aql(conn):
    conn.execute(
        "UPDATE control_parameter_values SET value='full,fixed,percentage,aql' "
        "WHERE control_parameter_id=(SELECT id FROM control_parameter_defs "
        "WHERE code=?)", (sp.PARAM_ENABLED_METHODS,))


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


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture()
def conn():
    connection = _tds.new_compat_conn()
    create_tables(connection, SEED_TABLES)
    seed_quality_fixture(connection)
    v647._do_enums(connection)
    v647._do_seed(connection)
    connection.commit()
    yield connection
    connection.close()


# ── v647 迁移 ────────────────────────────────────────────────────────

def test_v647_migrate_columns_enum_seed_idempotent_rollback(tmp_path):
    connection = _tds.new_compat_conn('v647.db', tmp_path=tmp_path)
    try:
        create_tables(connection, ('enum_types', 'enum_values'))
        connection.executescript("""
            CREATE TABLE inspection_plans (id INTEGER PRIMARY KEY, plan_no TEXT);
            CREATE TABLE inspection_plan_lines (id INTEGER PRIMARY KEY, plan_id INTEGER);
            CREATE TABLE inspections (id INTEGER PRIMARY KEY, inspection_no TEXT);
        """)
        connection.commit()

        assert v647.verify_conn(connection) is False
        assert v647.migrate_conn(connection) is True
        connection.commit()
        assert v647.verify_conn(connection) is True
        assert v647.migrate_conn(connection) is True
        connection.commit()
        assert v647.verify_conn(connection) is True

        count = connection.execute('SELECT COUNT(*) FROM sampling_plans').fetchone()[0]
        assert count == len(v647.SEED_ROWS) == 75
        codes = {row[0] for row in connection.execute(
            'SELECT code FROM enum_values WHERE enum_type_id=?',
            ('quality_aql_inspection_level',)).fetchall()}
        assert codes == {'I', 'II', 'III', 'S1', 'S2', 'S3', 'S4'}
        plan_cols = {row[1] for row in connection.execute(
            'PRAGMA table_info(inspection_plans)').fetchall()}
        assert {'sampling_standard_code', 'sampling_standard_edition',
                'inspection_level', 'aql'} <= plan_cols
        insp_cols = {row[1] for row in connection.execute(
            'PRAGMA table_info(inspections)').fetchall()}
        assert {'sampling_standard_code', 'sampling_standard_edition',
                'inspection_level', 'aql', 'sample_size_code', 'accept_number',
                'reject_number'} <= insp_cols

        assert v647.rollback_conn(connection) is True
        connection.commit()
        # 表非空保留；枚举被清除 -> verify 失败
        assert v647.verify_conn(connection) is False
        assert v647._table_exists(connection, 'sampling_plans') is True
        assert connection.execute(
            "SELECT COUNT(*) FROM enum_types WHERE id='quality_aql_inspection_level'"
        ).fetchone()[0] == 0
    finally:
        connection.close()


def test_seed_baseline_anchors_intervals_and_consistency():
    rows = v647.SEED_ROWS
    assert len(rows) == 75
    by_key = {(r['lot_qty_min'], r['aql']): r for r in rows}
    # 外部锚点：J/1.0=2/3（n=80）、K/2.5=7/8、K/4.0=10/11、L/2.5=10/11、L/4.0=14/15
    j = by_key[(501, 1.0)]
    assert (j['sample_size_code'], j['sample_size'], j['accept_number'],
            j['reject_number']) == ('J', 80, 2, 3)
    assert (by_key[(1201, 2.5)]['sample_size_code'],
            by_key[(1201, 2.5)]['accept_number'],
            by_key[(1201, 2.5)]['reject_number']) == ('K', 7, 8)
    assert (by_key[(1201, 4.0)]['accept_number'],
            by_key[(1201, 4.0)]['reject_number']) == (10, 11)
    assert (by_key[(3201, 2.5)]['accept_number'],
            by_key[(3201, 2.5)]['reject_number']) == (10, 11)
    assert (by_key[(3201, 4.0)]['accept_number'],
            by_key[(3201, 4.0)]['reject_number']) == (14, 15)
    # 箭头下跳：A/4.0 → D（n=8, Ac=0/Re=1）
    a4 = by_key[(2, 4.0)]
    assert (a4['sample_size_code'], a4['sample_size'], a4['accept_number'],
            a4['reject_number']) == ('D', 8, 0, 1)
    # 末区间无上限；每个 AQL 的批量区间闭区间连续无缺口
    for aql in v647.AQL_BASELINE:
        ordered = sorted((r for r in rows if r['aql'] == float(aql)),
                         key=lambda r: r['lot_qty_min'])
        assert ordered[0]['lot_qty_min'] == 2
        assert ordered[-1]['lot_qty_max'] is None
        for prev, cur in zip(ordered, ordered[1:]):
            assert cur['lot_qty_min'] == prev['lot_qty_max'] + 1
    assert all(r['status'] == 'active' and '待业务复核' in r['note'] for r in rows)
    assert all(r['reject_number'] > r['accept_number'] for r in rows)


# ── 主数据校验 / 守卫 ───────────────────────────────────────────────

def _plan_row(**overrides):
    row = {
        'standard_code': v647.STANDARD_CODE,
        'standard_edition': v647.STANDARD_EDITION,
        'inspection_level': 'II',
        'aql': 10.0,
        'lot_qty_min': 1,
        'lot_qty_max': None,
        'sample_size_code': 'H',
        'sample_size': 50,
        'accept_number': 3,
        'reject_number': 4,
        'status': 'active',
    }
    row.update(overrides)
    return row


def test_validate_sampling_plan_and_guard(conn):
    from types import SimpleNamespace
    sp.validate_sampling_plan(conn, _plan_row())
    # 相邻粘贴区间合法（[1,100] 与 [101,None]）
    sp.validate_sampling_plan(conn, _plan_row(aql=40.0, lot_qty_min=1,
                                              lot_qty_max=100))
    sp.validate_sampling_plan(conn, _plan_row(aql=40.0, lot_qty_min=101,
                                              lot_qty_max=None))
    # 守卫职责边界：仅跨字段/跨行不变量；结构约束由元数据引擎（YAML constraints/enum）负责
    cases = [
        ({'lot_qty_min': 50, 'lot_qty_max': 10}, 'QUALITY_SAMPLING_INVALID',
         'lot_qty_max'),
        ({'accept_number': 5, 'reject_number': 5}, 'QUALITY_SAMPLING_INVALID',
         'reject_number'),
    ]
    for overrides, code, field in cases:
        with pytest.raises(QualityError) as exc:
            sp.validate_sampling_plan(conn, _plan_row(**overrides))
        assert exc.value.code == code and exc.value.field == field, overrides
    # 与基线种子区间重叠 → 歧义
    with pytest.raises(QualityError) as exc:
        sp.validate_sampling_plan(conn, _plan_row(aql=1.0, lot_qty_min=2,
                                                  lot_qty_max=100))
    assert exc.value.code == 'QUALITY_SAMPLING_PLAN_AMBIGUOUS'
    # 守卫注册并返回冲突码；状态默认值来自元数据字段 default（meta_object）
    from meta.core.guard_registry import (
        GUARDS, GuardContext, sampling_plan_interval_valid)
    assert 'sampling_plan_interval_valid' in GUARDS
    ds = _GuardDS(conn)
    bad = sampling_plan_interval_valid(GuardContext(
        object_id='sampling_plan', action='crud_create',
        params=_plan_row(aql=1.0, lot_qty_min=2, lot_qty_max=100),
        old_data={}, data_source=ds, meta_object=None))
    assert not bad.ok and bad.rule == 'QUALITY_SAMPLING_PLAN_AMBIGUOUS'
    good = sampling_plan_interval_valid(GuardContext(
        object_id='sampling_plan', action='crud_create', params=_plan_row(),
        old_data={}, data_source=ds, meta_object=None))
    assert good.ok
    # 新增未带 status：从元数据 default=active 取默认后仍执行重叠校验
    meta_obj = SimpleNamespace(fields=[
        SimpleNamespace(id='status', db_column='status', default='active')])
    no_status = dict(_plan_row(aql=40.0, lot_qty_min=1, lot_qty_max=100))
    no_status.pop('status')
    first = sampling_plan_interval_valid(GuardContext(
        object_id='sampling_plan', action='crud_create', params=no_status,
        old_data={}, data_source=ds, meta_object=meta_obj))
    assert first.ok  # 尚无同维度 active 区间
    conn.execute(
        'INSERT INTO sampling_plans (standard_code, standard_edition, '
        'inspection_level, aql, lot_qty_min, lot_qty_max, sample_size_code, '
        'sample_size, accept_number, reject_number) '
        "VALUES ('ANSI_Z1_4', '2003', 'II', 40.0, 1, 100, 'H', 50, 1, 2)")
    # 再写同维度重叠行（仍不带 status，靠元数据默认 active）→ 拒绝
    conflict = sampling_plan_interval_valid(GuardContext(
        object_id='sampling_plan', action='crud_create', params=dict(
            no_status, lot_qty_min=50, lot_qty_max=200),
        old_data={}, data_source=ds, meta_object=meta_obj))
    assert not conflict.ok and conflict.rule == 'QUALITY_SAMPLING_PLAN_AMBIGUOUS'
    # 静态源码守护：禁止在服务中硬编码 AQL 数值表 / 枚举值域副本
    service_path = os.path.join(REPO_ROOT, 'meta', 'services',
                                'sampling_policy_service.py')
    source = open(service_path, encoding='utf-8').read()
    assert 'AQL_INSPECTION_LEVELS' not in source
    assert 'AQL_PLAN_STATUSES' not in source
    assert "(S1, S2, S3, S4)" not in source
    assert 'ANSI_Z1_4' not in source
    # 元数据声明保留结构约束（元数据模型驱动）
    data = _load_yaml('sampling_plan.yaml')
    fields = {f['id']: f for f in data['fields']}
    assert fields['reject_number']['constraints'][0]['gte'] == 1
    assert fields['inspection_level']['value_help']['source']['enum_type_id'] == \
        sp.AQL_LEVEL_ENUM
    assert fields['status']['default'] == 'active'


# ── resolve_sampling（aql） ──────────────────────────────────────────

_AQL_SELECTORS = {
    'sampling_standard_code': v647.STANDARD_CODE,
    'sampling_standard_edition': v647.STANDARD_EDITION,
    'inspection_level': 'II',
    'aql': 1.0,
}


def test_resolve_aql_requires_enabled_and_reports_errors(conn):
    with pytest.raises(QualityError) as exc:
        sp.resolve_sampling(conn, lot_qty=1000, method='aql', **_AQL_SELECTORS)
    assert exc.value.code == 'QUALITY_SAMPLING_NOT_SUPPORTED'
    _enable_aql(conn)

    resolved = sp.resolve_sampling(conn, lot_qty=1000, method='aql',
                                   **_AQL_SELECTORS)
    assert resolved['sampling_method'] == 'aql'
    assert resolved['sample_size'] == Decimal('80')
    assert resolved['sample_size_code'] == 'J'
    assert resolved['accept_number'] == 2
    assert resolved['reject_number'] == 3
    assert resolved['sampling_standard_code'] == v647.STANDARD_CODE
    assert resolved['sampling_standard_edition'] == v647.STANDARD_EDITION
    assert resolved['inspection_level'] == 'II'
    assert resolved['aql'] == Decimal('1.0')
    assert resolved['sampling_percentage'] is None

    # 批量闭区间：8 → A 段；9 → B 段；500001 → 末区间无上限
    code_a = sp.resolve_sampling(conn, lot_qty=8, method='aql',
                                 **dict(_AQL_SELECTORS, aql=4.0))
    assert (code_a['sample_size_code'], code_a['sample_size']) == ('D', Decimal('8'))
    code_b = sp.resolve_sampling(conn, lot_qty=9, method='aql',
                                 **dict(_AQL_SELECTORS, aql=4.0))
    assert (code_b['sample_size_code'], code_b['sample_size']) == ('D', Decimal('8'))
    tail = sp.resolve_sampling(conn, lot_qty=500001, method='aql', **dict(
        _AQL_SELECTORS, aql=2.5))
    assert tail['sample_size_code'] == 'Q'
    assert tail['sample_size'] == Decimal('1250')
    assert (tail['accept_number'], tail['reject_number']) == (44, 45)

    # 缺行 → NOT_FOUND；批量低于最小下界 2 也缺行
    with pytest.raises(QualityError) as exc:
        sp.resolve_sampling(conn, lot_qty=1000, method='aql',
                            **dict(_AQL_SELECTORS, aql=9.99))
    assert exc.value.code == 'QUALITY_SAMPLING_PLAN_NOT_FOUND'
    with pytest.raises(QualityError) as exc:
        sp.resolve_sampling(conn, lot_qty=1, method='aql', **_AQL_SELECTORS)
    assert exc.value.code == 'QUALITY_SAMPLING_PLAN_NOT_FOUND'

    # 多条命中 → AMBIGUOUS（同维度区间重叠）
    conn.execute(
        'INSERT INTO sampling_plans (standard_code, standard_edition, '
        'inspection_level, aql, lot_qty_min, lot_qty_max, sample_size_code, '
        'sample_size, accept_number, reject_number, status) '
        "VALUES ('ANSI_Z1_4', '2003', 'II', 9.99, 1, NULL, 'H', 50, 1, 2, 'active')")
    conn.execute(
        'INSERT INTO sampling_plans (standard_code, standard_edition, '
        'inspection_level, aql, lot_qty_min, lot_qty_max, sample_size_code, '
        'sample_size, accept_number, reject_number, status) '
        "VALUES ('ANSI_Z1_4', '2003', 'II', 9.99, 100, 2000, 'H', 50, 1, 2, 'active')")
    with pytest.raises(QualityError) as exc:
        sp.resolve_sampling(conn, lot_qty=1000, method='aql',
                            **dict(_AQL_SELECTORS, aql=9.99))
    assert exc.value.code == 'QUALITY_SAMPLING_PLAN_AMBIGUOUS'


def test_resolve_aql_clamp_keeps_code_and_overrides(conn):
    _enable_aql(conn)
    # lot=3 -> A 段（2-8），AQL 4.0 箭头下跳 D（n=8）；样本量夹紧为 3，码字 D 保留
    clamped = sp.resolve_sampling(conn, lot_qty=3, method='aql', **dict(
        _AQL_SELECTORS, aql=4.0))
    assert clamped['sample_size'] == Decimal('3')
    assert clamped['sample_size_code'] == 'D'
    assert clamped['accept_number'] == 0
    assert clamped['reject_number'] == 1
    assert clamped['sample_qty_per_unit'] == Decimal('1')

    # 行覆盖 > 计划头（头 aql=1.0 → 行 aql=2.5）
    header = dict(_AQL_SELECTORS, sampling_method='aql')
    line = {'sampling_method': 'aql', 'aql': 2.5}
    from_line = sp.resolve_sampling(conn, lot_qty=1000, header=header, line=line)
    assert from_line['aql'] == Decimal('2.5')
    assert (from_line['accept_number'], from_line['reject_number']) == (5, 6)
    assert from_line['source_level'] == 'line'

    # 显式覆盖 > 行覆盖
    explicit = sp.resolve_sampling(
        conn, lot_qty=1000, method='aql', line=line, **dict(
            _AQL_SELECTORS, aql=4.0))
    assert explicit['aql'] == Decimal('4.0')
    assert explicit['accept_number'] == 7
    assert explicit['reject_number'] == 8


def test_validate_sampling_fields_for_aql(conn):
    _enable_aql(conn)
    header_ok = dict(_AQL_SELECTORS, sampling_method='aql')
    sp.validate_plan_sampling(conn, header_ok)
    sp.validate_line_sampling({'sampling_method': 'aql'}, header=header_ok, conn=conn)
    sp.validate_line_sampling({'aql': 2.5}, header=header_ok, conn=conn)

    with pytest.raises(QualityError) as exc:
        sp.validate_plan_sampling(conn, {'sampling_method': 'aql', 'aql': 1.0})
    assert exc.value.code == 'QUALITY_SAMPLING_INVALID'
    assert exc.value.field == 'sampling_standard_code'
    with pytest.raises(QualityError) as exc:
        sp.validate_plan_sampling(conn, dict(
            header_ok, sample_size=10))
    assert exc.value.code == 'QUALITY_SAMPLING_INVALID'
    assert exc.value.field == 'sample_size'
    with pytest.raises(QualityError) as exc:
        sp.validate_line_sampling({'sampling_method': 'aql',
                                   'sampling_percentage': 10}, header=header_ok, conn=conn)
    assert exc.value.code == 'QUALITY_SAMPLING_INVALID'
    assert exc.value.field == 'sampling_percentage'


def test_line_guard_inherits_aql_selectors_from_header(conn):
    _enable_aql(conn)
    from meta.core.guard_registry import GuardContext, inspection_plan_line_sampling_valid
    conn.execute(
        'UPDATE inspection_plans SET sampling_method=?, sampling_standard_code=?, '
        'sampling_standard_edition=?, inspection_level=?, aql=? WHERE id=1',
        ('aql', v647.STANDARD_CODE, v647.STANDARD_EDITION, 'II', 1.0))
    ds = _GuardDS(conn)
    ok = inspection_plan_line_sampling_valid(GuardContext(
        object_id='inspection_plan_line', action='crud_create',
        params={'plan_id': 1, 'line_no': 30, 'characteristic_id': 1,
                'sampling_method': 'aql'},
        old_data={}, data_source=ds, meta_object=None))
    assert ok.ok
    bad = inspection_plan_line_sampling_valid(GuardContext(
        object_id='inspection_plan_line', action='crud_create',
        params={'plan_id': 1, 'line_no': 30, 'characteristic_id': 1,
                'sampling_method': 'fixed'},
        old_data={}, data_source=ds, meta_object=None))
    assert not bad.ok and bad.rule == 'QUALITY_SAMPLING_INVALID'


# ── 建检快照（单点写入 / 不回读） ─────────────────────────────────

def test_manual_inspection_aql_snapshot_frozen(conn):
    _enable_aql(conn)
    conn.execute(
        'UPDATE inspection_plans SET sampling_method=?, sampling_standard_code=?, '
        'sampling_standard_edition=?, inspection_level=?, aql=? WHERE id=2',
        ('aql', v647.STANDARD_CODE, v647.STANDARD_EDITION, 'II', 1.0))
    service = QualityInspectionService(conn)
    result = service.create_manual(manual_payload(
        lot_qty=1000, inspection_date='2026-12-21'))
    row = conn.execute(
        'SELECT sampling_method, sample_size, sample_qty_per_unit, '
        'sampling_standard_code, sampling_standard_edition, inspection_level, '
        'aql, sample_size_code, accept_number, reject_number '
        'FROM inspections WHERE id=?', (result['inspection_id'],)).fetchone()
    assert row[:3] == ('aql', 80.0, 1.0)
    assert row[3:5] == (v647.STANDARD_CODE, v647.STANDARD_EDITION)
    assert row[5] == 'II'
    assert row[6] == 1.0
    assert row[7:] == ('J', 2, 3)

    # 建单后改计划/主数据，不回读已建检验单快照
    conn.execute('UPDATE inspection_plans SET aql=2.5 WHERE id=2')
    conn.execute(
        "UPDATE sampling_plans SET sample_size=999, sample_size_code='Z', "
        "accept_number=99, reject_number=100 WHERE standard_code='ANSI_Z1_4' "
        "AND inspection_level='II' AND aql=1.0 AND lot_qty_min=501")
    again = conn.execute(
        'SELECT aql, sample_size, sample_size_code, accept_number, reject_number '
        'FROM inspections WHERE id=?', (result['inspection_id'],)).fetchone()
    assert again == (1.0, 80.0, 'J', 2, 3)


def test_line_override_and_explicit_override_in_manual_inspection(conn):
    _enable_aql(conn)
    conn.execute(
        'UPDATE inspection_plans SET sampling_method=?, sampling_standard_code=?, '
        'sampling_standard_edition=?, inspection_level=?, aql=? WHERE id=2',
        ('aql', v647.STANDARD_CODE, v647.STANDARD_EDITION, 'II', 1.0))
    # 行覆盖 aql=2.5
    conn.execute(
        'UPDATE inspection_plan_lines SET sampling_method=?, aql=? '
        'WHERE plan_id=2', ('aql', 2.5))
    service = QualityInspectionService(conn)
    payload = manual_payload(lot_qty=1000, inspection_type='inventory',
                             inspection_date='2026-12-21')
    first = service.create_manual(payload)
    row = conn.execute(
        'SELECT aql, sample_size_code, accept_number, reject_number '
        'FROM inspections WHERE id=?', (first['inspection_id'],)).fetchone()
    assert row == (2.5, 'J', 5, 6)

    # 另一批次显式覆盖 aql=4.0（高于行/头）
    conn.execute(
        "INSERT INTO batches (id, batch_no, item_id, org_id, qty, qty_uom_id, "
        "quality_status, source) VALUES (5, 'B-5', 1, 1, 1000, 1, "
        "'unrestricted', 'purchase')")
    second = service.create_manual(manual_payload(
        batch_id=5, lot_qty=1000, inspection_type='inventory',
        inspection_date='2026-12-21', sampling_method='aql', aql=4.0))
    row2 = conn.execute(
        'SELECT aql, sample_size_code, accept_number, reject_number '
        'FROM inspections WHERE id=?', (second['inspection_id'],)).fetchone()
    assert row2 == (4.0, 'J', 7, 8)


# ── 静态一致性 ──────────────────────────────────────────────────────

def _load_yaml(name):
    from meta.core import yaml_compat as yaml
    return yaml.safe_load(open(os.path.join(SCHEMA_DIR, name), encoding='utf-8').read())


def test_sampling_plan_schema_metadata_contract(conn):
    data = _load_yaml('sampling_plan.yaml')
    assert data['id'] == 'sampling_plan'
    assert data['table_name'] == 'sampling_plans'
    assert data['display_name_field'] == 'standard_code'
    assert data['semantics']['display_name_field'] == 'standard_code'
    fields = {f['id']: f for f in data['fields']}
    allowed_types = {'string', 'integer', 'number', 'text', 'boolean', 'datetime',
                     'date', 'json'}
    assert {f['type'] for f in data['fields']} <= allowed_types
    required_fields = {
        'standard_code', 'standard_edition', 'inspection_level', 'aql',
        'lot_qty_min', 'lot_qty_max', 'sample_size_code', 'sample_size',
        'accept_number', 'reject_number', 'status', 'note',
    }
    assert required_fields <= set(fields)
    # 枚举绑定 = UD 枚举值域（DB 播种与 YAML 同源）
    level_codes = [item['value'] for item in fields['inspection_level']['enum_values']]
    status_codes = [item['value'] for item in fields['status']['enum_values']]
    assert fields['inspection_level']['value_help']['source']['enum_type_id'] == \
        sp.AQL_LEVEL_ENUM
    assert fields['status']['value_help']['source']['enum_type_id'] == \
        sp.AQL_PLAN_STATUS_ENUM
    db_levels = {row[0] for row in conn.execute(
        'SELECT code FROM enum_values WHERE enum_type_id=?', (sp.AQL_LEVEL_ENUM,))}
    db_statuses = {row[0] for row in conn.execute(
        'SELECT code FROM enum_values WHERE enum_type_id=?', (sp.AQL_PLAN_STATUS_ENUM,))}
    assert set(level_codes) == db_levels == {
        v[0] for v in v647.ENUM_TYPES[0]['values']}
    assert set(status_codes) == db_statuses == {'active', 'inactive'}
    # 授权码与 v648 权限一致
    auth = data['authorization']['permissions']
    assert auth['read'] == 'quality_sampling_plan:read'
    assert auth['create'] == auth['update'] == auth['delete'] == \
        'quality_sampling_plan:manage'
    # 守卫与唯一索引声明
    assert [g['name'] for g in data['guards']] == ['sampling_plan_interval_valid']
    unique_idx = [i for i in data['indexes'] if i.get('unique')]
    assert unique_idx and unique_idx[0]['name'] == 'uq_sampling_plan_interval'
    # UI 引用字段全部存在
    for column in data['ui_view_config']['list']['columns']:
        assert column['field'] in fields, column
    for section in data['ui_view_config']['form']['sections']:
        for group in section['columns']:
            for field in group['fields']:
                assert field in fields, field
    detail_fields = data['ui_view_config']['detail']['tabs'][0]['fields']
    assert required_fields <= set(detail_fields)


def test_inspection_snapshot_schema_metadata_contract():
    from meta.core import yaml_compat as yaml
    from meta.services import quality_inspection_service as qis
    inspection = _load_yaml('inspection.yaml')
    insp_fields = {f['id']: f for f in inspection['fields']}
    snapshot_fields = (
        'sampling_standard_code', 'sampling_standard_edition', 'inspection_level',
        'aql', 'sample_size_code', 'accept_number', 'reject_number')
    for name in snapshot_fields:
        assert name in insp_fields
        assert insp_fields[name].get('semantics', {}).get('readonly_always') is True
        assert insp_fields[name].get('ui', {}).get('editable') is False
    policies = {p['id']: p for p in inspection['field_policies']}
    assert len(policies) == 5
    for policy in policies.values():
        for name in snapshot_fields:
            assert name in policy['fields'], (policy['id'], name)
    # 服务列清单与 YAML 增量一致
    for name in snapshot_fields:
        assert name in qis.INSPECTION_COLUMNS
    plan = _load_yaml('inspection_plan.yaml')
    plan_fields = {f['id'] for f in plan['fields']}
    selector_fields = ('sampling_standard_code', 'sampling_standard_edition',
                       'inspection_level', 'aql')
    for name in selector_fields:
        assert name in plan_fields
        assert name in qis.PLAN_COLUMNS
    plan_policies = {p['id']: p for p in plan['field_policies']}
    for policy in plan_policies.values():
        if policy['id'] == 'inspection_plan_draft_readonly':
            continue
        for name in selector_fields:
            assert name in policy['fields'], (policy['id'], name)
    line = _load_yaml('inspection_plan_line.yaml')
    line_fields = {f['id'] for f in line['fields']}
    for name in selector_fields:
        assert name in line_fields
    assert 'sampling_plan' not in plan_fields
    # sampling_plans 在 tenancy 生成清单与漂移豁免中
    from meta.core import tenant_tables_generated as ttg
    assert 'sampling_plans' in ttg.SCHEMA_TENANT_TABLES
    allow = json.load(open(os.path.join(SCHEMA_DIR, 'drift_allowlist.json'),
                           encoding='utf-8'))
    assert 'sampling_plans.uid' in allow


def test_aql_plan_errors_expose_fix_hint(conn):
    with pytest.raises(QualityError) as exc_info:
        sp.find_aql_plan(
            conn, standard_code='NO-SUCH-STANDARD', standard_edition='2003',
            inspection_level='II', aql=Decimal('0.65'), lot_qty=100)
    exc = exc_info.value
    assert exc.code == sp._PLAN_NOT_FOUND
    assert exc.status == 422
    assert exc.details.get('fix_hint')
    with pytest.raises(QualityError) as exc_info:
        sp.find_aql_plan(
            conn, standard_code='', standard_edition='', inspection_level='',
            aql=None, lot_qty=0)
    assert exc_info.value.details.get('fix_hint')
