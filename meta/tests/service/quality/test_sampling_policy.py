# -*- coding: utf-8 -*-
"""P2-1（T-Q8 P2-A）质量抽样策略测试。

覆盖:
  · v638 枚举 + 控制参数种子（幂等 / verify / rollback）
  · v639 计划头行扩列（幂等 / verify / rollback）
  · effective_sampling_methods / resolve_sampling（full / fixed / percentage / aql 拒绝）
  · 三级优先级（显式或行 > 计划头 > 控制参数）与夹紧/拒绝策略
  · 检验类型白名单 force_full / reject
  · validate_plan_sampling / validate_line_sampling 与守卫（approved 后改抽样被拒）
  · QualityInspectionService 快照单点写入（fixed/percentage/行覆盖/显式覆盖/冻结）
  · 接收判定语义不变（任一必需行失败即整批 rejected）

# ALLOW_RAW_SQL: 本文件用原始 SQL 构造 v639 旧版表结构与参数覆写场景
"""
from __future__ import annotations

import logging
import re
from decimal import Decimal

import pytest

pytestmark = pytest.mark.unit

from meta.services.quality_decision import QualityError
from meta.services.quality_inspection_service import QualityInspectionService
from meta.services import sampling_policy_service as sp
from meta.tests.shared.quality_fixtures import (
    QUALITY_TABLES,
    batch_quality_status,
    manual_payload,
    receipt_line,
    seed_quality_fixture,
)
from meta.tests.shared.schema_subset import create_tables
from meta.tests import test_db_support as _tds

SEED_TABLES = tuple(QUALITY_TABLES) + ('enum_types', 'enum_values')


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
    connection.commit()
    yield connection
    connection.close()


class _GuardDS:
    """守卫校验用极简 data_source（满足 query + execute）。"""

    dialect = 'sqlite'

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=()):
        return self.conn.execute(sql, tuple(params or ()))

    def query(self, sql, params=()):
        cursor = self.conn.execute(sql, tuple(params or ()))
        names = [item[0] for item in (cursor.description or [])]
        return [dict(zip(names, row)) for row in cursor.fetchall()]


def _set_param(conn, code, value):
    conn.execute(
        'UPDATE control_parameter_values SET value=? WHERE control_parameter_id='
        '(SELECT id FROM control_parameter_defs WHERE code=?)', (value, code))


def _add_draft_plan(conn, plan_id, *, item_id=1, lines=((1,),), **sampling):
    columns = ['id', 'plan_no', 'name', 'inspection_type', 'org_id', 'item_id',
               'priority', 'version', 'status']
    values = [plan_id, 'QPL-202611-%06d' % plan_id, '抽样草稿%d' % plan_id,
              'receiving', 1, item_id, 100, 1, 'draft']
    for key in sp.SAMPLING_FIELDS:
        if key in sampling and sampling[key] is not None:
            columns.append(key)
            values.append(sampling[key])
    conn.execute(
        'INSERT INTO inspection_plans (%s) VALUES (%s)'
        % (', '.join(columns), ', '.join('?' for _ in columns)), values)
    for index, row in enumerate(lines, start=1):
        line_cols = ['plan_id', 'line_no', 'characteristic_id', 'is_required']
        line_vals = [plan_id, index * 10, row[0], None]
        if len(row) > 1 and isinstance(row[1], dict):
            for key, val in row[1].items():
                line_cols.append(key)
                line_vals.append(val)
        conn.execute(
            'INSERT INTO inspection_plan_lines (%s) VALUES (%s)'
            % (', '.join(line_cols), ', '.join('?' for _ in line_cols)), line_vals)


# ── 迁移：种子与扩列 ────────────────────────────────────────────────

def test_v638_seed_idempotent_verify_rollback(tmp_path):
    from meta.migrations import v638__quality_sampling_policy_seed as v638

    connection = _tds.new_compat_conn('v638.db', tmp_path=tmp_path)
    create_tables(connection, ('enum_types', 'enum_values',
                               'control_parameter_defs', 'control_parameter_values'))
    connection.commit()

    try:
        assert v638.migrate_conn(connection) is True
        connection.commit()
        assert v638.verify_conn(connection) is True
        assert v638.migrate_conn(connection) is True
        connection.commit()
        assert v638.verify_conn(connection) is True

        codes = {r[0] for r in connection.execute(
            "SELECT code FROM enum_values WHERE enum_type_id=?",
            (v638.SAMPLING_METHOD_ENUM,)).fetchall()}
        assert codes == {'full', 'fixed', 'percentage', 'aql'}
        defs = connection.execute(
            "SELECT code, default_value FROM control_parameter_defs "
            "WHERE code LIKE 'quality.sampling.%'").fetchall()
        assert len(defs) == len(v638.PARAM_DEFS)
        defaults = dict(defs)
        assert defaults['quality.sampling.enabled_methods'] == 'full,fixed,percentage'
        assert defaults['quality.sampling.default_method'] == 'full'
        assert defaults['quality.sampling.default_percentage'] == '10'
        assert defaults['quality.sampling.over_lot_policy'] == 'clamp'
        assert defaults['quality.sampling.disallowed_type_policy'] == 'force_full'

        assert v638.rollback_conn(connection) is True
        connection.commit()
        assert v638.verify_conn(connection) is False
        assert v638.rollback_conn(connection) is True  # 幂等回滚
        connection.commit()
    finally:
        connection.close()


def test_v639_ddl_extend_idempotent_verify_rollback(tmp_path):
    from meta.migrations import v639__quality_sampling_columns as v639

    connection = _tds.new_compat_conn('v639.db', tmp_path=tmp_path)
    connection.executescript("""
        CREATE TABLE inspection_plans (
            id INTEGER PRIMARY KEY, plan_no TEXT, note TEXT);
        CREATE TABLE inspection_plan_lines (
            id INTEGER PRIMARY KEY, plan_id INTEGER, note TEXT);
    """)
    connection.commit()
    try:
        assert v639.verify_conn(connection) is False
        assert v639.migrate_conn(connection) is True
        connection.commit()
        assert v639.verify_conn(connection) is True
        assert v639.migrate_conn(connection) is True  # 幂等：列已存在跳过
        connection.commit()
        assert v639.verify_conn(connection) is True
        assert v639.rollback_conn(connection) is True
        connection.commit()
        assert v639.verify_conn(connection) is False
    finally:
        connection.close()


# ── 方法可用性 ──────────────────────────────────────────────────────

def test_effective_methods_default_and_override(conn):
    # 夹具无 enum_values 种子 → 回落枚举兜底；参数读 control_parameter_defs
    assert sp.effective_sampling_methods(conn) == ('full', 'fixed', 'percentage')

    _set_param(conn, sp.PARAM_ENABLED_METHODS, 'full,fixed,unknown_method')
    assert sp.effective_sampling_methods(conn) == ('full', 'fixed')

    _set_param(conn, sp.PARAM_ENABLED_METHODS, 'full,fixed,percentage,aql')
    assert 'aql' in sp.effective_sampling_methods(conn)

    _set_param(conn, sp.PARAM_ENABLED_METHODS, ' , ')
    _set_param(conn, sp.PARAM_DEFAULT_METHOD, 'percentage')
    assert sp.effective_sampling_methods(conn) == ('percentage',)


# ── resolve_sampling 矩阵 ────────────────────────────────────────────

def test_resolve_full_and_fixed_priority(conn):
    full = sp.resolve_sampling(conn, lot_qty=10, inspection_type='receiving')
    assert full['sampling_method'] == 'full'
    assert full['sample_size'] == Decimal('10')
    assert full['sample_qty_per_unit'] == Decimal('1')
    assert full['sampling_percentage'] is None
    assert full['source_level'] == 'parameter'
    assert full['forced_full'] is False
    assert 'sampling_quantity' not in full  # 派生列由 YAML formula 提供

    # 显式覆盖（source_level=line）
    fixed = sp.resolve_sampling(conn, lot_qty=10, method='fixed', sample_size=3)
    assert fixed['sampling_method'] == 'fixed'
    assert fixed['sample_size'] == Decimal('3')
    assert fixed['source_level'] == 'line'

    # 计划头默认
    header = {'sampling_method': 'fixed', 'sample_size': 4, 'sample_qty_per_unit': 2}
    from_header = sp.resolve_sampling(conn, lot_qty=10, header=header)
    assert from_header['sample_size'] == Decimal('4')
    assert from_header['sample_qty_per_unit'] == Decimal('2')
    assert from_header['source_level'] == 'header'

    # 行覆盖 > 计划头
    from_line = sp.resolve_sampling(
        conn, lot_qty=10, header=header,
        line={'sampling_method': 'fixed', 'sample_size': 2})
    assert from_line['sample_size'] == Decimal('2')
    assert from_line['sample_qty_per_unit'] == Decimal('2')
    assert from_line['source_level'] == 'line'

    # 显式入参 > 行覆盖
    explicit = sp.resolve_sampling(
        conn, lot_qty=10, method='fixed', sample_size=6, line={'sample_size': 2})
    assert explicit['sample_size'] == Decimal('6')

    # fixed 缺省参数回退 default_sample_size=1；over_lot clamp
    param_fixed = sp.resolve_sampling(conn, lot_qty=10, method='fixed')
    assert param_fixed['sample_size'] == Decimal('1')
    clamped = sp.resolve_sampling(conn, lot_qty=10, method='fixed', sample_size=20)
    assert clamped['sample_size'] == Decimal('10')

    _set_param(conn, sp.PARAM_OVER_LOT_POLICY, 'reject')
    with pytest.raises(QualityError) as exc:
        sp.resolve_sampling(conn, lot_qty=10, method='fixed', sample_size=11)
    assert exc.value.code == 'QUALITY_SAMPLING_INVALID'
    assert exc.value.field == 'sample_size'


def test_resolve_percentage_and_invalid(conn):
    pct = sp.resolve_sampling(conn, lot_qty=25, method='percentage',
                              percentage=10, sample_qty_per_unit=2)
    # ceil(25 * 10 / 100) = ceil(2.5) = 3
    assert pct['sampling_method'] == 'percentage'
    assert pct['sample_size'] == Decimal('3')
    assert pct['sample_qty_per_unit'] == Decimal('2')
    assert pct['sampling_percentage'] == Decimal('10')
    assert pct['source_level'] == 'line'

    # 参数默认比例 10%
    from_param = sp.resolve_sampling(conn, lot_qty=25, method='percentage')
    assert from_param['sample_size'] == Decimal('3')
    assert from_param['source_level'] == 'line'

    # lot 10 * 10% = 1；100% → 10；下限 1
    assert sp.resolve_sampling(
        conn, lot_qty=10, method='percentage', percentage=10)['sample_size'] == Decimal('1')
    assert sp.resolve_sampling(
        conn, lot_qty=10, method='percentage', percentage=100)['sample_size'] == Decimal('10')
    assert sp.resolve_sampling(
        conn, lot_qty=10, method='percentage', percentage=0.01)['sample_size'] == Decimal('1')
    # 超 100 拒绝
    with pytest.raises(QualityError) as exc:
        sp.resolve_sampling(conn, lot_qty=10, method='percentage', percentage=101)
    assert exc.value.code == 'QUALITY_SAMPLING_INVALID'
    assert exc.value.field == 'sampling_percentage'
    # fixed 小数样本量拒绝
    with pytest.raises(QualityError) as exc:
        sp.resolve_sampling(conn, lot_qty=10, method='fixed', sample_size=2.5)
    assert exc.value.code == 'QUALITY_SAMPLING_INVALID'
    assert exc.value.field == 'sample_size'
    # 非法方式
    with pytest.raises(QualityError) as exc:
        sp.resolve_sampling(conn, lot_qty=10, method='bogus')
    assert exc.value.code == 'QUALITY_SAMPLING_INVALID'
    assert exc.value.field == 'sampling_method'
    # aql 在 P2-A 未启用
    with pytest.raises(QualityError) as exc:
        sp.resolve_sampling(conn, lot_qty=10, method='aql')
    assert exc.value.code == 'QUALITY_SAMPLING_NOT_SUPPORTED'
    assert exc.value.field == 'sampling_method'


def test_resolve_allowed_inspection_types_policy(conn):
    _set_param(conn, sp.PARAM_ALLOWED_TYPES, 'receiving')
    forced = sp.resolve_sampling(
        conn, lot_qty=10, method='fixed', sample_size=3,
        inspection_type='inventory')
    assert forced['sampling_method'] == 'full'
    assert forced['sample_size'] == Decimal('10')
    assert forced['sample_qty_per_unit'] == Decimal('1')
    assert forced['forced_full'] is True

    _set_param(conn, sp.PARAM_DISALLOWED_TYPE_POLICY, 'reject')
    with pytest.raises(QualityError) as exc:
        sp.resolve_sampling(
            conn, lot_qty=10, method='fixed', sample_size=3,
            inspection_type='inventory')
    assert exc.value.code == 'QUALITY_SAMPLING_NOT_ALLOWED_FOR_TYPE'
    assert exc.value.field == 'inspection_type'

    # 白名单内正常
    ok = sp.resolve_sampling(
        conn, lot_qty=10, method='fixed', sample_size=3, inspection_type='receiving')
    assert ok['sampling_method'] == 'fixed'


def test_sampling_quantity_formula_consistency():
    import os
    import yaml

    root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..', '..'))
    with open(os.path.join(root, 'meta', 'schemas', 'inspection.yaml'),
              encoding='utf-8') as handle:
        schema = yaml.safe_load(handle)
    field = [f for f in schema['fields'] if f.get('id') == 'sampling_quantity'][0]
    assert field.get('db_column') is None
    formula = str((field.get('computation') or {}).get('formula') or '')
    assert formula.replace(' ', '') == 'sample_size*sample_qty_per_unit'
    # 与 resolve_sampling 结果一致
    sample_size, qty_per_unit = 3, 2
    assert eval(formula, {'__builtins__': {}}, {
        'sample_size': sample_size, 'sample_qty_per_unit': qty_per_unit}) == 6


# ── 字段校验 + 守卫 ─────────────────────────────────────────────────

def test_validate_plan_sampling_rules(conn):
    sp.validate_plan_sampling(conn, {'inspection_type': 'receiving'})
    sp.validate_plan_sampling(
        conn, {'inspection_type': 'receiving', 'sampling_method': 'full'})
    sp.validate_plan_sampling(
        conn, {'inspection_type': 'receiving', 'sampling_method': 'fixed',
               'sample_size': 5})
    sp.validate_plan_sampling(
        conn, {'inspection_type': 'receiving', 'sampling_method': 'percentage',
               'sampling_percentage': 15})

    cases = [
        ({'sampling_method': 'fixed'}, 'sample_size'),
        ({'sampling_method': 'full', 'sample_size': 2}, 'sample_size'),
        ({'sampling_method': 'full', 'sampling_percentage': 10}, 'sampling_percentage'),
        ({'sampling_method': 'percentage'}, 'sampling_percentage'),
        ({'sampling_method': 'percentage', 'sample_size': 2}, 'sample_size'),
        ({'sampling_method': 'fixed', 'sample_size': 2,
          'sampling_percentage': 10}, 'sampling_percentage'),
        ({'sampling_method': 'fixed', 'sample_size': 2.5}, 'sample_size'),
        ({'sampling_method': 'fixed', 'sample_size': 0}, 'sample_size'),
        ({'sampling_method': 'fixed', 'sample_size': 2, 'sample_qty_per_unit': 0},
         'sample_qty_per_unit'),
        ({'sampling_method': 'percentage', 'sampling_percentage': 120},
         'sampling_percentage'),
        ({'sampling_method': 'bogus'}, 'sampling_method'),
        ({'sample_size': 2}, 'sampling_method'),
    ]
    for payload, field in cases:
        with pytest.raises(QualityError) as exc:
            sp.validate_plan_sampling(conn, payload)
        assert exc.value.code == 'QUALITY_SAMPLING_INVALID', payload
        assert exc.value.field == field, payload

    with pytest.raises(QualityError) as exc:
        sp.validate_plan_sampling(conn, {'sampling_method': 'aql'})
    assert exc.value.code == 'QUALITY_SAMPLING_NOT_SUPPORTED'

    # 类型白名单 reject 策略在保存/审批阶段即拒绝
    _set_param(conn, sp.PARAM_ALLOWED_TYPES, 'receiving')
    _set_param(conn, sp.PARAM_DISALLOWED_TYPE_POLICY, 'reject')
    with pytest.raises(QualityError) as exc:
        sp.validate_plan_sampling(conn, {'inspection_type': 'inventory',
                                         'sampling_method': 'fixed',
                                         'sample_size': 2})
    assert exc.value.code == 'QUALITY_SAMPLING_NOT_ALLOWED_FOR_TYPE'
    assert exc.value.field == 'inspection_type'


def test_validate_line_sampling_inheritance(conn):
    fixed_header = {'sampling_method': 'fixed', 'sample_size': 5}
    # 行只写方式：从计划头继承 sample_size
    sp.validate_line_sampling({'sampling_method': 'fixed'}, header=fixed_header, conn=conn)
    # 行 override 为 percentage：可自带比例
    sp.validate_line_sampling(
        {'sampling_method': 'percentage', 'sampling_percentage': 20},
        header=fixed_header, conn=conn)
    # 行只覆盖 sample_size：方法继承计划头 fixed
    sp.validate_line_sampling({'sample_size': 2}, header=fixed_header, conn=conn)
    # 空行 = 继承，直接通过
    sp.validate_line_sampling({}, header=fixed_header, conn=conn)

    cases = [
        ({'sampling_method': 'fixed'}, None, 'sample_size'),
        ({'sampling_method': 'full', 'sample_size': 2}, None, 'sample_size'),
        ({'sampling_method': 'percentage', 'sample_size': 2},
         {'sampling_method': 'percentage', 'sampling_percentage': 10}, 'sample_size'),
        ({'sample_size': 2}, None, 'sampling_method'),
    ]
    for payload, header, field in cases:
        with pytest.raises(QualityError) as exc:
            sp.validate_line_sampling(payload, header=header, conn=conn)
        assert exc.value.code == 'QUALITY_SAMPLING_INVALID', payload
        assert exc.value.field == field, payload


def test_guards_and_approved_plan_rejects_sampling_change(conn):
    from meta.core.guard_registry import (
        GuardContext,
        inspection_plan_line_parent_draft,
        inspection_plan_line_sampling_valid,
        inspection_plan_sampling_valid,
    )

    ds = _GuardDS(conn)

    def _ctx(object_id, action, params, old_data=None):
        return GuardContext(object_id=object_id, action=action, params=params,
                            old_data=old_data or {}, data_source=ds,
                            meta_object=None)

    bad = inspection_plan_sampling_valid(_ctx(
        'inspection_plan', 'crud_create',
        {'org_id': 1, 'inspection_type': 'receiving',
         'sampling_method': 'fixed'}))
    assert not bad.ok and bad.rule == 'QUALITY_SAMPLING_INVALID'
    assert bad.field_name == 'sample_size'

    aql = inspection_plan_sampling_valid(_ctx(
        'inspection_plan', 'crud_create', {'sampling_method': 'aql'}))
    assert not aql.ok and aql.rule == 'QUALITY_SAMPLING_NOT_SUPPORTED'

    good = inspection_plan_sampling_valid(_ctx(
        'inspection_plan', 'crud_create',
        {'org_id': 1, 'inspection_type': 'receiving',
         'sampling_method': 'percentage', 'sampling_percentage': 10}))
    assert good.ok

    # 计划行守卫：继承已批准计划（id=1）头方式与字段
    conn.execute("UPDATE inspection_plans SET sampling_method='fixed', "
                 "sample_size=4 WHERE id=1")
    ok_line = inspection_plan_line_sampling_valid(_ctx(
        'inspection_plan_line', 'crud_create',
        {'plan_id': 1, 'line_no': 30, 'characteristic_id': 1,
         'sampling_method': 'fixed'}))
    assert ok_line.ok
    bad_line = inspection_plan_line_sampling_valid(_ctx(
        'inspection_plan_line', 'crud_create',
        {'plan_id': 1, 'line_no': 30, 'characteristic_id': 1,
         'sampling_method': 'full', 'sample_size': 2}))
    assert not bad_line.ok and bad_line.rule == 'QUALITY_SAMPLING_INVALID'

    # approved 计划行改抽样字段 → parent_draft 守卫拒绝
    rejected = inspection_plan_line_parent_draft(_ctx(
        'inspection_plan_line', 'crud_update',
        {'plan_id': 1, 'sampling_method': 'fixed', 'sample_size': 2},
        old_data={'plan_id': 1, 'line_no': 10, 'characteristic_id': 1}))
    assert not rejected.ok and rejected.rule == 'QUALITY_PLAN_IMMUTABLE'

    # draft 计划行可写
    _add_draft_plan(conn, 60, lines=((1,),))
    allowed = inspection_plan_line_parent_draft(_ctx(
        'inspection_plan_line', 'crud_update',
        {'plan_id': 60, 'sampling_method': 'fixed', 'sample_size': 2},
        old_data={'plan_id': 60, 'line_no': 10, 'characteristic_id': 1}))
    assert allowed.ok


# ── 服务联动：快照单点写入 + 冻结 + 判定语义 ────────────────────────

def test_create_manual_snapshot_uses_plan_sampling_and_overrides(conn):
    service = QualityInspectionService(conn)
    # 手工建单（batch=1）命中库存计划 id=2；设头 fixed/4，行覆盖 fixed/2
    conn.execute("UPDATE inspection_plans SET sampling_method='fixed', "
                 "sample_size=4, sample_qty_per_unit=2 WHERE id=2")
    conn.execute("UPDATE inspection_plan_lines SET sampling_method='fixed', "
                 "sample_size=2 WHERE id=3")

    snapshot = service.resolve_plan(org_id=1, item_id=1, inspection_type='inventory')
    assert snapshot['sampling_source'] == 'line'
    # 行覆盖 sample_size；sample_qty_per_unit 仍继承计划头
    assert snapshot['sampling'] == {'sampling_method': 'fixed', 'sample_size': 2,
                                    'sample_qty_per_unit': 2.0}

    created = service.create_manual(manual_payload())
    inspection = service._require_inspection(created['inspection_id'])
    assert inspection['sampling_method'] == 'fixed'
    assert float(inspection['sample_size']) == 2.0
    assert float(inspection['sample_qty_per_unit']) == 2.0
    conn.commit()
    # 计划/参数后续变化不影响已建检验单快照
    conn.execute("UPDATE inspection_plans SET sampling_method='percentage', "
                 "sampling_percentage=50 WHERE id=2")
    _set_param(conn, sp.PARAM_DEFAULT_METHOD, 'percentage')
    again = service._require_inspection(created['inspection_id'])
    assert again['sampling_method'] == 'fixed'
    assert float(again['sample_size']) == 2.0
    conn.commit()

    # 释放未完结键后：显式入参覆盖计划快照
    service.cancel(created['inspection_id'], 'test override')
    overridden = service.create_manual(manual_payload(
        sampling_method='percentage', sampling_percentage=20))
    row = service._require_inspection(overridden['inspection_id'])
    # lot_qty=10 → ceil(10*20/100)=2
    assert row['sampling_method'] == 'percentage'
    assert float(row['sample_size']) == 2.0


def test_receipt_uses_plan_header_sampling_and_aql_rejected(conn):
    conn.execute("UPDATE inspection_plans SET sampling_method='percentage', "
                 "sampling_percentage=25 WHERE id=1")
    conn.commit()
    service = QualityInspectionService(conn)
    created = service.create_from_receipt(100, lines=[receipt_line(net_qty=20)])
    assert len(created['created']) == 1
    inspection = service._require_inspection(created['created'][0])
    assert inspection['sampling_method'] == 'percentage'
    # ceil(20 * 25 / 100) = 5
    assert float(inspection['sample_size']) == 5.0


def test_manual_aql_sampling_rejected(conn):
    service = QualityInspectionService(conn)
    with pytest.raises(QualityError) as exc:
        service.create_manual(manual_payload(sampling_method='aql'))
    assert exc.value.code == 'QUALITY_SAMPLING_NOT_SUPPORTED'
    assert exc.value.field == 'sampling_method'


def test_receipt_decision_semantics_unchanged_with_sampling(conn):
    """fixed 抽样下：任一必需检验行失败 → 整批判定 rejected（P0 矩阵不变）。"""
    # 手工建单命中库存计划 id=2；补第二行文本检验项，验证“任一行失败即整批不合格”
    conn.execute("UPDATE inspection_plans SET sampling_method='fixed', "
                 "sample_size=3 WHERE id=2")
    conn.execute("INSERT INTO inspection_plan_lines "
                 "(plan_id, line_no, characteristic_id, is_required) "
                 "VALUES (2, 20, 2, NULL)")
    conn.commit()
    service = QualityInspectionService(conn)
    inspection_id = service.create_manual(manual_payload())['inspection_id']
    inspection = service._require_inspection(inspection_id)
    assert inspection['sampling_method'] == 'fixed'
    assert float(inspection['sample_size']) == 3.0

    service.start(inspection_id)
    lines = service._lines(inspection_id)
    assert {line['characteristic_id'] for line in lines} == {1, 2}
    values = {1: '5', 2: 'wrong-coa'}
    service.save_results(inspection_id, [
        {'id': line['id'], 'result_value': values[line['characteristic_id']],
         'result_state': 'fail' if line['characteristic_id'] == 2 else None}
        for line in lines])
    verdict = service.complete(inspection_id, 'return', '批量不合格')
    assert verdict['status'] == 'rejected'
    assert verdict['result'] == 'fail'
    assert batch_quality_status(conn) == 'blocked'


def test_approve_plan_validates_sampling(conn):
    service = QualityInspectionService(conn)
    _add_draft_plan(conn, 70, lines=((1,),), sampling_method='fixed')
    conn.commit()
    with pytest.raises(QualityError) as exc:
        service.approve_plan(70)
    assert exc.value.code == 'QUALITY_SAMPLING_INVALID'
    assert exc.value.field == 'sample_size'

    _add_draft_plan(conn, 71, lines=((1,),), sampling_method='percentage',
                    sampling_percentage=150)
    conn.commit()
    with pytest.raises(QualityError) as exc:
        service.approve_plan(71)
    assert exc.value.code == 'QUALITY_SAMPLING_INVALID'
    assert exc.value.field == 'sampling_percentage'

    _add_draft_plan(conn, 72, lines=((1,),), sampling_method='aql')
    conn.commit()
    with pytest.raises(QualityError) as exc:
        service.approve_plan(72)
    assert exc.value.code == 'QUALITY_SAMPLING_NOT_SUPPORTED'

    # 行级覆盖不合法（fixed 但 sample_size=0）→ 审批拒绝
    _add_draft_plan(
        conn, 73, lines=((1, {'sampling_method': 'fixed', 'sample_size': 0}),),
        sampling_method='full')
    conn.commit()
    with pytest.raises(QualityError) as exc:
        service.approve_plan(73)
    assert exc.value.code == 'QUALITY_SAMPLING_INVALID'
    assert exc.value.field == 'sample_size'

    # plan 74 与既有生效计划同范围：先挂起 plan 1 释放 approved_scope_key
    service.hold_plan(1)
    _add_draft_plan(conn, 74, lines=((1, {'sampling_method': 'percentage',
                                          'sampling_percentage': 10}),),
                    sampling_method='fixed', sample_size=3)
    conn.commit()
    approved = service.approve_plan(74)
    assert approved['status'] == 'approved'


def test_cross_uom_and_over_lot_only_logged(conn, caplog):
    service = QualityInspectionService(conn)
    conn.commit()
    with caplog.at_level(logging.WARNING, logger='meta.services.quality_inspection_service'):
        created = service.create_manual(manual_payload(
            sampling_method='fixed', sample_size=10, sample_qty_per_unit=5, lot_qty=10))
    inspection = service._require_inspection(created['inspection_id'])
    assert inspection['sampling_method'] == 'fixed'
    assert float(inspection['sample_size']) == 10.0
    assert float(inspection['sample_qty_per_unit']) == 5.0
    assert any('抽样总量' in rec.getMessage() for rec in caplog.records)
    conn.commit()

    # 跨 UOM 仅记录不换算（sample_uom=2 ≠ uom_id=1），不报错
    service.cancel(created['inspection_id'], 'reset')
    caplog.clear()
    with caplog.at_level(logging.INFO, logger='meta.services.quality_inspection_service'):
        other = service.create_manual(manual_payload(
            sampling_method='fixed', sample_size=4, sample_qty_per_unit=3,
            sample_uom=2))
    row = service._require_inspection(other['inspection_id'])
    assert float(row['sample_size']) == 4.0
    assert float(row['sample_qty_per_unit']) == 3.0
    assert any('不做换算' in rec.getMessage() for rec in caplog.records)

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
