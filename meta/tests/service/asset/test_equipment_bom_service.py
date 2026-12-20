# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例以最小 DDL 建设备/设计结构/装配行夹具表并写入夹具行。
"""设备装配 BOM（as-maintained）服务 / 守卫 / 动作 / API 测试（spec §8 共 19 项）。

覆盖：
  1  lineage 展开            2  基线生成            3  基线幂等
  4  设备守卫                5  结构解析            6  偏差
  7  换件时间链              8  换件校验            9  换件幂等/冲突
 10  序列号校验             11  拆除               12  直写拒绝
 13  状态/有效期不变量      14  diff 分类          15  换件/拆除后对账
 16  无库存副作用           17  元数据只读声明     18  动作 handler
 19  只读 API
"""

import os
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
import yaml
from flask import Flask

from meta.api import equipment_bom_api as api_mod
from meta.core.action_runtime_loader import load_declarations, resolve_handler
from meta.core.exceptions import ValidationFailedError
from meta.core.tenant_context import tenant_scope
from meta.services import auth_middleware as auth_mw
from meta.services import equipment_bom_actions as actions_mod
from meta.services import equipment_bom_guard_interceptor as guard_mod
from meta.services.equipment_bom_service import (
    SYSTEM_CHANNEL,
    EquipmentBomError,
    EquipmentBomService,
)
from meta.services.equipment_bom_guard_interceptor import EquipmentBomGuardInterceptor
from meta.services.item_structure_explode_service import ItemStructureExplodeService
from meta.tests import test_db_support as _tds

SCHEMA_PATH = (os.path.join(os.path.dirname(__file__), '..', '..', '..',
                            'schemas', 'equipment_bom_line.yaml'))

BASE_DATE = (date.today() - timedelta(days=30)).isoformat()
CHG_DATE = (date.today() - timedelta(days=5)).isoformat()
AS_OF_DATE = date.today().isoformat()
RETIRED_DATE = (date.today() + timedelta(days=366)).isoformat()


def _d(days):
    return (date.today() + timedelta(days=days)).isoformat()


MINIMAL_DDL = """
CREATE TABLE equipment (
    id INTEGER PRIMARY KEY,
    equipment_no VARCHAR(64),
    name VARCHAR(128),
    item_id INTEGER,
    quantity REAL DEFAULT 1,
    lifecycle_status VARCHAR(32) DEFAULT 'INSTALLED',
    org_id INTEGER,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE equipment_bom_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipment_id INTEGER NOT NULL,
    position_no VARCHAR(20) NOT NULL,
    item_id INTEGER NOT NULL,
    qty REAL NOT NULL DEFAULT 1,
    uom_id INTEGER,
    serial_number_id INTEGER,
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    source VARCHAR(20) NOT NULL DEFAULT 'MANUAL',
    source_structure_line_id INTEGER,
    deviation_reason VARCHAR(200),
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE',
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX uk_bom_pos ON equipment_bom_lines (equipment_id, position_no, valid_from);
CREATE TABLE item_structures (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL,
    usage VARCHAR(200) NOT NULL DEFAULT 'production',
    alternative_no INTEGER NOT NULL DEFAULT 1,
    revision VARCHAR(20) NOT NULL DEFAULT 'A',
    base_qty REAL NOT NULL DEFAULT 1,
    base_uom_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'active',
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE item_structure_lines (
    id INTEGER PRIMARY KEY,
    structure_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    component_item_id INTEGER NOT NULL,
    qty_per REAL,
    fixed_qty REAL,
    scrap_rate REAL DEFAULT 0,
    optional_flag INTEGER DEFAULT 0,
    default_flag INTEGER DEFAULT 0,
    default_qty REAL,
    valid_from DATETIME,
    valid_to DATETIME,
    operation_seq INTEGER,
    phantom_flag INTEGER DEFAULT 0,
    substitute_group_code VARCHAR(40),
    included_in_base_price INTEGER DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE items (
    id INTEGER PRIMARY KEY,
    code VARCHAR(64),
    name VARCHAR(128),
    base_uom INTEGER,
    status VARCHAR(20) DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE uoms (
    id INTEGER PRIMARY KEY,
    code VARCHAR(32),
    name VARCHAR(64),
    uom_group_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE uom_groups (
    id INTEGER PRIMARY KEY,
    code VARCHAR(32),
    base_uom_id INTEGER,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE uom_conversions (
    id INTEGER PRIMARY KEY,
    uom_group_id INTEGER,
    uom_id INTEGER,
    factor REAL,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE item_uom_conversions (
    id INTEGER PRIMARY KEY,
    item_id INTEGER,
    uom_id INTEGER,
    factor REAL,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE serial_numbers (
    id INTEGER PRIMARY KEY,
    serial_no VARCHAR(64),
    item_id INTEGER,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE inventory_balance (
    id INTEGER PRIMARY KEY, item_id INTEGER, qty REAL, tenant_id INTEGER DEFAULT 1);
CREATE TABLE inventory_transactions (
    id INTEGER PRIMARY KEY, item_id INTEGER, qty REAL, tenant_id INTEGER DEFAULT 1);
CREATE TABLE inventory_reservations (
    id INTEGER PRIMARY KEY, item_id INTEGER, qty REAL, tenant_id INTEGER DEFAULT 1);
"""

STRUCTURE_VALID_FROM = _d(-365)


def _insert(conn, table, data):
    cols = ', '.join(data.keys())
    marks = ', '.join('?' for _ in data)
    conn.execute(
        'INSERT INTO {0} ({1}) VALUES ({2})'.format(table, cols, marks),
        list(data.values()))


def _seed_design(conn):
    """SCN 场景：物料 1（设备）+ 结构 100（常规/可选默认/可选非默认/幻影/未来窗）。"""
    for item_id, base_uom in ((1, 1), (2, 1), (3, 1), (4, 1), (5, 1),
                              (6, 1), (7, 1), (8, 1)):
        _insert(conn, 'items', {
            'id': item_id, 'code': 'I-%03d' % item_id,
            'name': '物料%s' % item_id, 'base_uom': base_uom,
            'status': 'active', 'tenant_id': 1})
    _insert(conn, 'uom_groups', {'id': 1, 'code': 'CNT', 'base_uom_id': 1, 'tenant_id': 1})
    _insert(conn, 'uom_groups', {'id': 2, 'code': 'WGT', 'base_uom_id': 2, 'tenant_id': 1})
    _insert(conn, 'uoms', {'id': 1, 'code': 'PCS', 'name': '件', 'uom_group_id': 1, 'tenant_id': 1})
    _insert(conn, 'uoms', {'id': 2, 'code': 'KG', 'name': '千克', 'uom_group_id': 2, 'tenant_id': 1})
    _insert(conn, 'uom_conversions', {
        'id': 1, 'uom_group_id': 1, 'uom_id': 1, 'factor': 1, 'tenant_id': 1})
    # 主结构 100（item 1，production/active）
    _insert(conn, 'item_structures', {
        'id': 100, 'item_id': 1, 'usage': 'production', 'alternative_no': 1,
        'revision': 'A', 'base_qty': 1, 'base_uom_id': 1, 'status': 'active',
        'valid_from': STRUCTURE_VALID_FROM, 'valid_to': None, 'tenant_id': 1})
    line_specs = [
        (101, 100, 10, 2, {'qty_per': 2}),
        (102, 100, 20, 3, {'qty_per': 1}),
        (103, 100, 30, 4, {'qty_per': 1, 'optional_flag': 1, 'default_flag': 1}),
        (104, 100, 40, 5, {'qty_per': 1, 'optional_flag': 1, 'default_flag': 0}),
        (105, 100, 50, 6, {'qty_per': 1, 'phantom_flag': 1}),
        (106, 100, 60, 2, {'qty_per': 1}),
        (107, 100, 70, 8, {'qty_per': 1, 'valid_from': '2030-01-01'}),
    ]
    for line_id, structure_id, line_no, component_id, extra in line_specs:
        data = {
            'id': line_id, 'structure_id': structure_id, 'line_no': line_no,
            'component_item_id': component_id, 'qty_per': extra.get('qty_per'),
            'optional_flag': extra.get('optional_flag', 0),
            'default_flag': extra.get('default_flag', 0),
            'phantom_flag': extra.get('phantom_flag', 0),
            'valid_from': extra.get('valid_from'),
            'valid_to': None, 'tenant_id': 1,
        }
        _insert(conn, 'item_structure_lines', data)
    # 幻影件 6 的子结构 200 → 叶子行 201（line_no=51）
    _insert(conn, 'item_structures', {
        'id': 200, 'item_id': 6, 'usage': 'production', 'alternative_no': 1,
        'revision': 'A', 'base_qty': 1, 'base_uom_id': 1, 'status': 'active',
        'valid_from': STRUCTURE_VALID_FROM, 'valid_to': None, 'tenant_id': 1})
    _insert(conn, 'item_structure_lines', {
        'id': 201, 'structure_id': 200, 'line_no': 51, 'component_item_id': 7,
        'qty_per': 1, 'optional_flag': 0, 'default_flag': 0, 'phantom_flag': 0,
        'valid_from': None, 'valid_to': None, 'tenant_id': 1})
    # 设备 1
    _insert(conn, 'equipment', {
        'id': 1, 'equipment_no': 'EQ-BOM-001', 'name': '装配测试设备',
        'item_id': 1, 'quantity': 1, 'lifecycle_status': 'INSTALLED',
        'org_id': 1, 'tenant_id': 1})
    # 库存表夹具行（用于副作用断言）
    _insert(conn, 'inventory_balance', {'id': 1, 'item_id': 2, 'qty': 10, 'tenant_id': 1})
    _insert(conn, 'inventory_transactions', {'id': 1, 'item_id': 2, 'qty': 10, 'tenant_id': 1})
    _insert(conn, 'inventory_reservations', {'id': 1, 'item_id': 2, 'qty': 2, 'tenant_id': 1})
    conn.commit()


class _Env:
    def __init__(self, conn):
        self.conn = conn
        self.svc = EquipmentBomService(conn)

    def rows(self, sql, params=None):
        return self.conn.query(sql, params or [])

    def scalar(self, sql, params=None):
        rows = self.rows(sql, params)
        if not rows:
            return None
        return list(rows[0].values())[0]


def _build_env():
    conn = _tds.new_compat_conn()
    conn.executescript(MINIMAL_DDL)
    conn.commit()
    _seed_design(conn)
    return _Env(conn)


@pytest.fixture()
def env():
    return _build_env()


def _code(callable_obj):
    with pytest.raises(EquipmentBomError) as exc:
        callable_obj()
    return exc.value.code


def _baseline(env, **kwargs):
    kwargs.setdefault('effective_at', BASE_DATE)
    kwargs.setdefault('actor', 'tester')
    return env.svc.register_baseline(1, **kwargs)


def _snapshot(env, table):
    return env.rows('SELECT * FROM {0} ORDER BY id'.format(table))


# ------------------------------------------------------------------ 1
def test_explode_item_lineage(env):
    svc = ItemStructureExplodeService(env.conn)
    plain = svc.explode_item(1, as_of=AS_OF_DATE, include_optional_defaults=True)
    assert all('structure_line_id' not in row for row in plain['lines'])

    result = svc.explode_item(
        1, as_of=AS_OF_DATE, include_lineage=True, include_optional_defaults=True)
    by_path = {row['path']: row for row in result['lines']}
    assert set(by_path) == {'10', '20', '30', '50.51', '60'}
    assert (by_path['10']['structure_line_id'], by_path['10']['line_no']) == (101, 10)
    assert (by_path['50.51']['structure_line_id'],
            by_path['50.51']['line_no']) == (201, 51)
    # 幻影件不落行、可选非默认剔除、未来日期窗行剔除
    component_ids = {row['component_item_id'] for row in result['lines']}
    assert 6 not in component_ids
    assert 5 not in component_ids
    assert 8 not in component_ids
    assert 4 in component_ids

    # 未开启可选默认口径：可选默认行仍剔除（既有默认行为不变）
    default_off = svc.explode_item(
        1, as_of=AS_OF_DATE, include_lineage=True)
    assert 4 not in {row['component_item_id'] for row in default_off['lines']}


# ------------------------------------------------------------------ 2
def test_register_baseline_generates_rows(env):
    result = _baseline(env)
    assert result['idempotent'] is False
    assert result['created'] == 5
    assert result['structure_id'] == 100
    assert result['structure_revision'] == 'A'

    rows = env.rows(
        'SELECT * FROM equipment_bom_lines WHERE equipment_id = 1 ORDER BY position_no')
    by_pos = {row['position_no']: row for row in rows}
    assert set(by_pos) == {'10', '20', '30', '51', '60'}
    expected = {'10': (2, 2.0, 101), '20': (3, 1.0, 102),
                '30': (4, 1.0, 103), '51': (7, 1.0, 201), '60': (2, 1.0, 106)}
    for pos, (item_id, qty, line_id) in expected.items():
        row = by_pos[pos]
        assert row['item_id'] == item_id
        assert abs(row['qty'] - qty) < 1e-9
        assert row['source'] == 'ITEM_STRUCTURE'
        assert row['source_structure_line_id'] == line_id
        assert row['status'] == 'ACTIVE'
        assert row['valid_to'] is None
        assert row['valid_from'] == BASE_DATE
        assert row['uom_id'] == 1
        assert row['deviation_reason'] is None

    valid = env.svc.get_valid_rows(1, as_of=AS_OF_DATE)
    assert len(valid) == 5
    assert all(row['is_current'] for row in valid)


# ------------------------------------------------------------------ 3
def test_register_baseline_idempotent(env):
    first = _baseline(env)
    assert first['created'] == 5
    second = _baseline(env)
    assert second['idempotent'] is True
    assert second['created'] == 0
    assert len(second['existing']) == 5
    assert env.scalar('SELECT COUNT(*) FROM equipment_bom_lines') == 5
    # strict=True 时走显式错误
    assert _code(lambda: _baseline(env, strict=True)) == 'ALREADY_INITIALIZED'


# ------------------------------------------------------------------ 4
def test_register_baseline_equipment_guards(env):
    assert _code(lambda: env.svc.register_baseline(999)) == 'EQUIPMENT_NOT_FOUND'
    _insert(env.conn, 'equipment', {
        'id': 2, 'equipment_no': 'EQ-RET', 'item_id': 1, 'quantity': 1,
        'lifecycle_status': 'RETIRED', 'org_id': 1, 'tenant_id': 1})
    _insert(env.conn, 'equipment', {
        'id': 3, 'equipment_no': 'EQ-SCR', 'item_id': 1, 'quantity': 1,
        'lifecycle_status': 'SCRAPPED', 'org_id': 1, 'tenant_id': 1})
    _insert(env.conn, 'equipment', {
        'id': 4, 'equipment_no': 'EQ-NOITEM', 'item_id': None, 'quantity': 1,
        'lifecycle_status': 'INSTALLED', 'org_id': 1, 'tenant_id': 1})
    env.conn.commit()
    assert _code(lambda: env.svc.register_baseline(2)) == 'EQUIPMENT_NOT_ACTIVE'
    assert _code(lambda: env.svc.register_baseline(3)) == 'EQUIPMENT_NOT_ACTIVE'
    assert _code(lambda: env.svc.register_baseline(4)) == 'VALIDATION_ERROR'


# ------------------------------------------------------------------ 5
def test_register_baseline_structure_resolution(env):
    # 两条 active production 结构 → STRUCTURE_AMBIGUOUS
    _insert(env.conn, 'item_structures', {
        'id': 300, 'item_id': 1, 'usage': 'production', 'alternative_no': 1,
        'revision': 'B', 'base_qty': 1, 'base_uom_id': 1, 'status': 'active',
        'valid_from': STRUCTURE_VALID_FROM, 'valid_to': None, 'tenant_id': 1})
    env.conn.commit()
    assert _code(lambda: _baseline(env)) == 'STRUCTURE_AMBIGUOUS'

    # 无结构
    _insert(env.conn, 'items', {
        'id': 20, 'code': 'I-020', 'name': '无结构物料', 'base_uom': 1,
        'status': 'active', 'tenant_id': 1})
    _insert(env.conn, 'equipment', {
        'id': 20, 'equipment_no': 'EQ-020', 'item_id': 20, 'quantity': 1,
        'lifecycle_status': 'INSTALLED', 'org_id': 1, 'tenant_id': 1})
    # active 结构无行
    _insert(env.conn, 'items', {
        'id': 21, 'code': 'I-021', 'name': '空结构物料', 'base_uom': 1,
        'status': 'active', 'tenant_id': 1})
    _insert(env.conn, 'item_structures', {
        'id': 400, 'item_id': 21, 'usage': 'production', 'alternative_no': 1,
        'revision': 'A', 'base_qty': 1, 'base_uom_id': 1, 'status': 'active',
        'valid_from': STRUCTURE_VALID_FROM, 'valid_to': None, 'tenant_id': 1})
    _insert(env.conn, 'equipment', {
        'id': 21, 'equipment_no': 'EQ-021', 'item_id': 21, 'quantity': 1,
        'lifecycle_status': 'INSTALLED', 'org_id': 1, 'tenant_id': 1})
    env.conn.commit()
    assert _code(lambda: env.svc.register_baseline(20)) == 'STRUCTURE_NOT_FOUND'
    assert _code(lambda: env.svc.register_baseline(21)) == 'STRUCTURE_EMPTY'

    # 指定不属于设备物料的结构（200 属于幻影件 6）
    assert _code(
        lambda: env.svc.register_baseline(1, structure_id=200)) == 'STRUCTURE_NOT_FOUND'


# ------------------------------------------------------------------ 6
def test_register_baseline_deviations(env):
    result = _baseline(env, deviations=[
        {'position_no': '10', 'item_id': 8, 'deviation_reason': '替代料'},
        {'structure_line_id': 102, 'qty': 3, 'deviation_reason': '加装'},
    ])
    assert result['created'] == 5
    by_pos = {row['position_no']: row for row in result['rows']}
    swapped = by_pos['10']
    assert swapped['item_id'] == 8
    assert swapped['source'] == 'MANUAL'
    assert swapped['source_structure_line_id'] is None
    assert swapped['deviation_reason'] == '替代料'
    qty_dev = by_pos['20']
    assert qty_dev['qty'] == 3
    assert qty_dev['source'] == 'ITEM_STRUCTURE'
    assert qty_dev['source_structure_line_id'] == 102
    assert qty_dev['deviation_reason'] == '加装'

    # 改 item 缺 deviation_reason → DEVIATION_REASON_REQUIRED（整批不写）
    env2 = _build_env()
    code = _code(lambda: env2.svc.register_baseline(1, effective_at=BASE_DATE,
                                                    deviations=[{'position_no': '10', 'item_id': 8}]))
    assert code == 'DEVIATION_REASON_REQUIRED'
    # 仅改 qty 缺 deviation_reason → DEVIATION_REASON_REQUIRED
    code = _code(lambda: env2.svc.register_baseline(1, effective_at=BASE_DATE,
                                                    deviations=[{'position_no': '10', 'qty': 5}]))
    assert code == 'DEVIATION_REASON_REQUIRED'
    # 偏差目标未命中 → POSITION_NOT_FOUND
    code = _code(lambda: env2.svc.register_baseline(
        1, effective_at=BASE_DATE,
        deviations=[{'position_no': '999', 'qty': 2, 'deviation_reason': 'x'}]))
    assert code == 'POSITION_NOT_FOUND'
    assert env2.scalar('SELECT COUNT(*) FROM equipment_bom_lines') == 0


# ------------------------------------------------------------------ 7
def test_replace_component_time_chain(env):
    _baseline(env)
    old_id = env.scalar(
        "SELECT id FROM equipment_bom_lines WHERE equipment_id = 1 "
        "AND position_no = '20' AND valid_to IS NULL")
    result = env.svc.replace_component(
        1, '20', 8, source='MANUAL', deviation_reason='故障更换',
        effective_at=CHG_DATE, actor='tester')
    assert result['idempotent'] is False
    assert result['replaced_line_id'] == old_id
    assert result['position_no'] == '20'
    assert result['source'] == 'MANUAL'

    old = env.rows('SELECT * FROM equipment_bom_lines WHERE id = ?', [old_id])[0]
    assert old['status'] == 'REPLACED'
    assert old['valid_to'] == CHG_DATE
    new = env.rows('SELECT * FROM equipment_bom_lines WHERE id = ?',
                   [result['new_line_id']])[0]
    assert new['status'] == 'ACTIVE'
    assert new['valid_to'] is None
    assert new['valid_from'] == CHG_DATE
    assert new['item_id'] == 8
    assert new['position_no'] == '20'

    today_rows = env.svc.get_valid_rows(1, as_of=AS_OF_DATE)
    pos20_today = [r for r in today_rows if r['position_no'] == '20']
    assert len(pos20_today) == 1
    assert pos20_today[0]['is_current'] is True
    assert pos20_today[0]['item_id'] == 8

    past_rows = env.svc.get_valid_rows(1, as_of=_d(-15))
    pos20_past = [r for r in past_rows if r['position_no'] == '20']
    assert len(pos20_past) == 1
    assert pos20_past[0]['is_current'] is False
    assert pos20_past[0]['item_id'] == 3


# ------------------------------------------------------------------ 8
def test_replace_component_validations(env):
    _baseline(env)
    # 另一个物料的 active 结构行（父项 ≠ 设备物料）
    _insert(env.conn, 'item_structures', {
        'id': 500, 'item_id': 2, 'usage': 'production', 'alternative_no': 1,
        'revision': 'A', 'base_qty': 1, 'base_uom_id': 1, 'status': 'active',
        'valid_from': STRUCTURE_VALID_FROM, 'valid_to': None, 'tenant_id': 1})
    _insert(env.conn, 'item_structure_lines', {
        'id': 501, 'structure_id': 500, 'line_no': 1, 'component_item_id': 2,
        'qty_per': 1, 'valid_from': None, 'valid_to': None, 'tenant_id': 1})
    env.conn.commit()

    assert _code(lambda: env.svc.replace_component(
        1, '20', 2, source='ITEM_STRUCTURE', source_structure_line_id=501,
        deviation_reason='x', effective_at=CHG_DATE)) == 'ITEM_NOT_IN_STRUCTURE'
    assert _code(lambda: env.svc.replace_component(
        1, '20', 2, source='ITEM_STRUCTURE', source_structure_line_id=999,
        deviation_reason='x', effective_at=CHG_DATE)) == 'STRUCTURE_LINE_INVALID'
    assert _code(lambda: env.svc.replace_component(
        1, '20', 3, source='ITEM_STRUCTURE', source_structure_line_id=None,
        deviation_reason='x', effective_at=CHG_DATE)) == 'SOURCE_LINE_REQUIRED'
    assert _code(lambda: env.svc.replace_component(
        1, '20', 3, source='MANUAL', source_structure_line_id=102,
        deviation_reason='x', effective_at=CHG_DATE)) == 'SOURCE_LINE_FORBIDDEN'
    assert _code(lambda: env.svc.replace_component(
        1, '20', 3, qty=0, deviation_reason='x',
        effective_at=CHG_DATE)) == 'QTY_INVALID'
    assert _code(lambda: env.svc.replace_component(
        1, '20', 3, qty=1.12345, deviation_reason='x',
        effective_at=CHG_DATE)) == 'QTY_INVALID'
    assert _code(lambda: env.svc.replace_component(
        1, '20', 3, uom_id=2, deviation_reason='x',
        effective_at=CHG_DATE)) == 'UOM_INVALID'
    assert _code(lambda: env.svc.replace_component(
        1, '20', 3, deviation_reason='x',
        effective_at=_d(-40))) == 'EFFECTIVE_DATE_BEFORE_CURRENT'
    assert _code(lambda: env.svc.replace_component(
        1, '20', 3, deviation_reason='x',
        effective_at=RETIRED_DATE)) == 'EFFECTIVE_DATE_TOO_FAR'
    # 结构行组件与传入 item 不一致
    assert _code(lambda: env.svc.replace_component(
        1, '20', 3, source='ITEM_STRUCTURE', source_structure_line_id=101,
        deviation_reason='x', effective_at=CHG_DATE)) == 'ITEM_NOT_IN_STRUCTURE'
    # ITEM_STRUCTURE qty 与设计净需求不等且无差异原因
    assert _code(lambda: env.svc.replace_component(
        1, '20', 3, source='ITEM_STRUCTURE', source_structure_line_id=102,
        qty=2, effective_at=CHG_DATE)) == 'DEVIATION_REASON_REQUIRED'

    rows = env.rows(
        'SELECT status FROM equipment_bom_lines WHERE equipment_id = 1')
    assert len(rows) == 5
    assert all(row['status'] == 'ACTIVE' for row in rows)


# ------------------------------------------------------------------ 9
def test_replace_component_idempotent_and_conflict(env):
    _baseline(env)
    first = env.svc.replace_component(
        1, '20', 8, deviation_reason='换件', effective_at=CHG_DATE)
    second = env.svc.replace_component(
        1, '20', 8, deviation_reason='换件', effective_at=CHG_DATE)
    assert second['idempotent'] is True
    assert second['new_line_id'] == first['new_line_id']
    assert second['replaced_line_id'] == first['replaced_line_id']
    history = env.svc.list_history(1, position_no='20')
    assert len(history) == 2

    assert _code(lambda: env.svc.replace_component(
        1, '20', 2, deviation_reason='换件',
        effective_at=CHG_DATE)) == 'POSITION_CONFLICT'


# ------------------------------------------------------------------ 10
def test_replace_component_serial_checks(env):
    _insert(env.conn, 'serial_numbers', {
        'id': 5003, 'serial_no': 'SN-5003', 'item_id': 3, 'tenant_id': 1})
    _insert(env.conn, 'serial_numbers', {
        'id': 5004, 'serial_no': 'SN-5004', 'item_id': 8, 'tenant_id': 1})
    env.conn.commit()
    _baseline(env, deviations=[{'position_no': '20', 'serial_number_id': 5003}])

    assert _code(lambda: env.svc.replace_component(
        1, '20', 3, serial_number_id=9999, deviation_reason='x',
        effective_at=CHG_DATE)) == 'SERIAL_NOT_FOUND'
    assert _code(lambda: env.svc.replace_component(
        1, '10', 8, serial_number_id=5003, deviation_reason='x',
        effective_at=CHG_DATE)) == 'SERIAL_ITEM_MISMATCH'
    assert _code(lambda: env.svc.replace_component(
        1, '10', 3, serial_number_id=5003, deviation_reason='x',
        effective_at=CHG_DATE)) == 'SERIAL_ALREADY_ACTIVE'

    ok = env.svc.replace_component(
        1, '10', 8, serial_number_id=5004, deviation_reason='升级',
        effective_at=CHG_DATE)
    new_row = env.rows('SELECT * FROM equipment_bom_lines WHERE id = ?',
                       [ok['new_line_id']])[0]
    assert new_row['serial_number_id'] == 5004
    assert new_row['source'] == 'MANUAL'


# ------------------------------------------------------------------ 11
def test_remove_component(env):
    _baseline(env)
    result = env.svc.remove_component(
        1, '20', effective_at=CHG_DATE, reason='损坏拆除', actor='tester')
    assert result['status'] == 'REMOVED'
    assert result['position_no'] == '20'
    row = env.rows('SELECT * FROM equipment_bom_lines WHERE id = ?',
                   [result['line_id']])[0]
    assert row['status'] == 'REMOVED'
    assert row['valid_to'] == CHG_DATE
    assert row['note'].startswith('拆除原因：损坏拆除')

    assert _code(lambda: env.svc.replace_component(
        1, '20', 3, deviation_reason='x', effective_at=_d(-1))) == 'POSITION_NOT_FOUND'


# ------------------------------------------------------------------ 12
def test_direct_write_forbidden(env, monkeypatch):
    guard = EquipmentBomGuardInterceptor()

    def _ctx(action, system_service=None):
        return SimpleNamespace(
            meta_object=SimpleNamespace(id='equipment_bom_line'),
            action=action, params={}, old_data={},
            system_service=system_service, user={})

    for action in ('crud_create', 'crud_update', 'crud_delete'):
        context = _ctx(action)
        assert guard.should_execute(context) is True
        with pytest.raises(ValidationFailedError) as exc:
            guard.before_action(context)
        details = exc.value.details[0]
        assert details['code'] == 'DIRECT_WRITE_FORBIDDEN'
        assert '仅允许通过动作维护' in exc.value.args[0]

    # 读/列表/导出不拦截
    for action in ('crud_list', 'crud_read', 'export', 'query'):
        assert guard.should_execute(_ctx(action)) is False
    # 其它对象不拦截
    other = _ctx('crud_create')
    other.meta_object = SimpleNamespace(id='equipment')
    assert guard.should_execute(other) is False


# ------------------------------------------------------------------ 13
def test_status_valid_to_invariant(env, monkeypatch):
    _baseline(env)
    row = env.rows("SELECT * FROM equipment_bom_lines WHERE equipment_id = 1 "
                   "AND position_no = '20'")[0]

    # 服务校验单点：valid_to=NULL + REMOVED → CURRENT_ROW_CONFLICT
    bad = dict(row)
    bad['status'] = 'REMOVED'
    bad['valid_to'] = None
    assert _code(lambda: env.svc._validate_row(bad)) == 'CURRENT_ROW_CONFLICT'

    # 守卫系统通道同样拒绝（单一实现）
    monkeypatch.setattr(guard_mod, 'EquipmentBomService', lambda: env.svc)
    guard = EquipmentBomGuardInterceptor()
    context = SimpleNamespace(
        meta_object=SimpleNamespace(id='equipment_bom_line'),
        action='crud_update', params={'status': 'REMOVED', 'valid_to': None},
        old_data=dict(row), system_service=SYSTEM_CHANNEL, user={})
    with pytest.raises(ValidationFailedError) as exc:
        guard.before_action(context)
    assert exc.value.details[0]['code'] == 'CURRENT_ROW_CONFLICT'


# ------------------------------------------------------------------ 14
def test_diff_design_bom_classes(env):
    _baseline(env, deviations=[
        {'position_no': '10', 'qty': 5, 'deviation_reason': '加量'}])
    env.svc.replace_component(
        1, '20', 8, source='MANUAL', deviation_reason='替换', effective_at=CHG_DATE)
    env.svc.remove_component(1, '30', effective_at=CHG_DATE, reason='拆除')
    _insert(env.conn, 'equipment_bom_lines', {
        'equipment_id': 1, 'position_no': '99', 'item_id': 8, 'qty': 1, 'uom_id': 1,
        'valid_from': _d(-15), 'valid_to': None, 'source': 'MANUAL',
        'source_structure_line_id': None, 'deviation_reason': '额外加装',
        'status': 'ACTIVE', 'note': None, 'tenant_id': 1})
    env.conn.commit()

    diff = env.svc.diff_design_bom(1, as_of=AS_OF_DATE)
    assert diff['equipment_id'] == 1
    assert diff['as_of'] == AS_OF_DATE
    assert diff['structure_id'] == 100
    assert diff['structure_revision'] == 'A'
    by_pos = {row['position_no']: row for row in diff['rows']}
    assert by_pos['10']['diff'] == 'QTY_DIFF'
    assert by_pos['10']['deviation_reason'] == '加量'
    assert by_pos['20']['diff'] == 'ITEM_DIFF'
    assert by_pos['20']['design']['item_id'] == 3
    assert by_pos['20']['asset']['item_id'] == 8
    assert by_pos['30']['diff'] == 'MISSING_IN_ASSET'
    assert by_pos['30']['asset'] is None
    assert by_pos['51']['diff'] == 'OK'
    assert by_pos['60']['diff'] == 'OK'
    assert by_pos['99']['diff'] == 'EXTRA_IN_ASSET'
    assert by_pos['99']['design'] is None
    assert diff['summary'] == {
        'ok': 2, 'item_diff': 1, 'qty_diff': 1,
        'missing_in_asset': 1, 'extra_in_asset': 1, 'deviation_rows': 3}


# ------------------------------------------------------------------ 15
def test_diff_after_replace_and_remove(env):
    _baseline(env)
    env.svc.replace_component(
        1, '20', 8, source='MANUAL', deviation_reason='换件偏差', effective_at=CHG_DATE)
    env.svc.remove_component(1, '30', effective_at=CHG_DATE, reason='拆除')
    before = _snapshot(env, 'equipment_bom_lines')

    diff = env.svc.diff_design_bom(1, as_of=AS_OF_DATE)
    by_pos = {row['position_no']: row for row in diff['rows']}
    assert by_pos['20']['diff'] == 'ITEM_DIFF'
    assert by_pos['20']['deviation_reason'] == '换件偏差'
    assert by_pos['30']['diff'] == 'MISSING_IN_ASSET'
    assert diff['summary']['deviation_rows'] == 1

    after = _snapshot(env, 'equipment_bom_lines')
    assert before == after
    assert env.svc.list_history(1, position_no='20')[0]['status'] == 'REPLACED'


# ------------------------------------------------------------------ 16
def test_no_inventory_side_effects(env):
    tables = ('inventory_balance', 'inventory_transactions', 'inventory_reservations')
    before = {table: _snapshot(env, table) for table in tables}
    _baseline(env)
    env.svc.replace_component(
        1, '20', 8, source='MANUAL', deviation_reason='换件', effective_at=CHG_DATE)
    env.svc.remove_component(1, '30', effective_at=CHG_DATE, reason='拆除')
    after = {table: _snapshot(env, table) for table in tables}
    assert before == after
    assert env.scalar('SELECT COUNT(*) FROM inventory_balance') == 1


# ------------------------------------------------------------------ 17
def test_metadata_readonly_declared():
    raw = yaml.safe_load(open(SCHEMA_PATH, encoding='utf-8').read()) or {}
    fields = {field['id']: field for field in raw.get('fields') or []}
    for field_id in ('source_structure_line_id', 'status', 'valid_to', 'source'):
        field = fields[field_id]
        assert (field.get('semantics') or {}).get('readonly_always') is True, field_id
        assert (field.get('semantics') or {}).get('import_visible') is False, field_id
        assert (field.get('ui') or {}).get('editable') is False, field_id

    declarations = [item for item in load_declarations()
                    if item.object_type == 'equipment_bom_line']
    assert {item.action_ref for item in declarations} == {
        'equipment_bom_line.register_baseline',
        'equipment_bom_line.replace_component',
        'equipment_bom_line.remove_component',
    }
    for declaration in declarations:
        assert callable(resolve_handler(declaration.handler_ref)), declaration.action_ref
        assert declaration.kwargs.get('governance') == 'audit'
        assert declaration.kwargs.get('idempotent') is True
        assert declaration.kwargs.get('permission_required', '').startswith(
            'equipment_bom_line:')
        schema = declaration.kwargs.get('input_schema') or {}
        assert schema.get('type') == 'object', declaration.action_ref

    # 权限码由 PermissionSyncService 从 BO 注册表自动派生（MD-8：无需手工补种子）
    from meta.core.models import registry
    from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
    from meta.services.permission_sync_service import derive_object_permissions

    register_from_directory(get_yaml_schema_dir())
    bo = registry.get('equipment_bom_line')
    assert bo is not None
    derived = set(derive_object_permissions(bo))
    assert {'equipment_bom_line:create', 'equipment_bom_line:read',
            'equipment_bom_line:update', 'equipment_bom_line:delete'} <= derived
    for declaration in declarations:
        assert declaration.kwargs.get('permission_required') in derived


# ------------------------------------------------------------------ 18
def test_action_handlers_smoke(env, monkeypatch):
    monkeypatch.setattr(actions_mod, '_service', lambda: env.svc)

    baseline = actions_mod.register_baseline_handler(
        {'equipment_id': 1, 'effective_at': BASE_DATE, 'actor': 'tester'})
    assert baseline['success'] is True
    assert baseline['data']['created'] == 5
    assert '基线' in baseline['message']

    again = actions_mod.register_baseline_handler(
        {'equipment_id': 1, 'effective_at': BASE_DATE})
    assert again['success'] is True
    assert again['data']['idempotent'] is True
    assert '幂等' in again['message']

    replaced = actions_mod.replace_component_handler({
        'equipment_id': 1, 'position_no': '20', 'item_id': 8,
        'deviation_reason': '换件', 'effective_at': CHG_DATE})
    assert replaced['success'] is True
    assert replaced['data']['idempotent'] is False
    assert '换件完成' in replaced['message']

    failed = actions_mod.replace_component_handler({
        'equipment_id': 1, 'position_no': '999', 'item_id': 8,
        'deviation_reason': 'x'})
    assert failed['success'] is False
    assert failed['code'] == 'POSITION_NOT_FOUND'

    missing = actions_mod.remove_component_handler({'equipment_id': 1})
    assert missing['success'] is False
    assert missing['code'] == 'VALIDATION_ERROR'

    removed = actions_mod.remove_component_handler({
        'equipment_id': 1, 'position_no': '30',
        'effective_at': CHG_DATE, 'reason': '拆除'})
    assert removed['success'] is True
    assert removed['data']['status'] == 'REMOVED'
    assert '拆除完成' in removed['message']


# ------------------------------------------------------------------ 19
class _FakeBlacklist:
    def is_blacklisted(self, token):
        return False


class _FakeTokenService:
    @staticmethod
    def verify_token(token):
        return {'user_id': 1, 'username': 'tester'}


@pytest.fixture()
def api(monkeypatch):
    monkeypatch.setattr(auth_mw, '_extract_token', lambda: 'test-token')
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _FakeBlacklist())
    monkeypatch.setattr(auth_mw, 'TokenService', _FakeTokenService)
    permitted = set()
    monkeypatch.setattr(
        auth_mw, 'evaluate_code', lambda user, code: code in permitted)

    def build(conn, allowed=('equipment_bom_line:read',)):
        permitted.clear()
        permitted.update(allowed)
        api_mod.init_equipment_bom_ds(conn)
        app = Flask(__name__)
        app.config['TESTING'] = True
        app.register_blueprint(api_mod.equipment_bom_bp)
        return app.test_client()

    yield build
    api_mod._ds = None


def test_api_get_and_diff(env, api):
    _baseline(env)
    client = api(env.conn)

    resp = client.get('/api/v1/equipment-bom/1?as_of={0}'.format(AS_OF_DATE))
    body = resp.get_json()
    assert resp.status_code == 200, body
    data = body['data']
    assert data['equipment_id'] == 1
    assert data['as_of'] == AS_OF_DATE
    assert data['structure_id'] == 100
    assert data['structure_revision'] == 'A'
    assert len(data['rows']) == 5
    assert all(row['is_current'] for row in data['rows'])

    bad_date = client.get('/api/v1/equipment-bom/1?as_of=2026/12/20')
    assert bad_date.status_code == 400
    assert bad_date.get_json()['code'] == 'VALIDATION_ERROR'

    missing = client.get('/api/v1/equipment-bom/999')
    assert missing.status_code == 404
    assert missing.get_json()['code'] == 'EQUIPMENT_NOT_FOUND'

    diff_resp = client.get(
        '/api/v1/equipment-bom/1/diff?as_of={0}'.format(AS_OF_DATE))
    assert diff_resp.status_code == 200
    diff = diff_resp.get_json()['data']
    assert diff['structure_id'] == 100
    assert diff['summary']['ok'] == 5

    # 无结构 → 404 STRUCTURE_NOT_FOUND；多条 active → 409 STRUCTURE_AMBIGUOUS
    _insert(env.conn, 'items', {
        'id': 30, 'code': 'I-030', 'name': 'API 物料', 'base_uom': 1,
        'status': 'active', 'tenant_id': 1})
    _insert(env.conn, 'equipment', {
        'id': 30, 'equipment_no': 'EQ-030', 'item_id': 30, 'quantity': 1,
        'lifecycle_status': 'INSTALLED', 'org_id': 1, 'tenant_id': 1})
    env.conn.commit()
    no_struct = client.get('/api/v1/equipment-bom/30/diff')
    assert no_struct.status_code == 404
    assert no_struct.get_json()['code'] == 'STRUCTURE_NOT_FOUND'
    for sid in (600, 601):
        _insert(env.conn, 'item_structures', {
            'id': sid, 'item_id': 30, 'usage': 'production', 'alternative_no': 1,
            'revision': 'A', 'base_qty': 1, 'base_uom_id': 1, 'status': 'active',
            'valid_from': STRUCTURE_VALID_FROM, 'valid_to': None, 'tenant_id': 1})
    env.conn.commit()
    ambiguous = client.get('/api/v1/equipment-bom/30/diff')
    assert ambiguous.status_code == 409
    assert ambiguous.get_json()['code'] == 'STRUCTURE_AMBIGUOUS'

    # 权限：无 equipment_bom_line:read → 403
    denied_client = api(env.conn, allowed=('equipment:read',))
    denied = denied_client.get('/api/v1/equipment-bom/1')
    assert denied.status_code == 403

    # 租户隔离：其它租户视角看不到租户 1 的设备（服务层 404；API 跨租户被拒）
    with tenant_scope(2):
        assert _code(lambda: env.svc.get_valid_rows(1)) == 'EQUIPMENT_NOT_FOUND'
        isolated = client.get('/api/v1/equipment-bom/1')
    assert isolated.status_code in (403, 404)


# --- P2 PG 兼容（批 57）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
