# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 测试在临时库手写 enum_values / 明细表最小结构。
"""[B1-T3] 工资项字典服务 + 导出金额规则收敛。

依据: docs/specs/spec-hcm-payroll-b1-2026-12-12.md §3.1
  · 字典为唯一可写源；字典不可用（旧库 / 最小夹具）才回退历史集合
  · FIXED / COMPUTED 必带 amount；INPUT 禁带 amount
"""

from pathlib import Path

import pytest

from meta.migrations import v537__hcm_payroll_item as v537
from meta.migrations import v545__hcm_benefits_p0 as v545
from meta.services import attendance_payroll_export_service as export
from meta.services import payroll_item_service as svc
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

_LINES_DDL = """CREATE TABLE IF NOT EXISTS attendance_payroll_input_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    batch_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    item_code VARCHAR(64) NOT NULL,
    quantity REAL NOT NULL,
    unit VARCHAR(16) NOT NULL,
    amount REAL,
    source_type VARCHAR(32),
    source_id INTEGER,
    social_insurance_city VARCHAR(40),
    payroll_profile_code VARCHAR(40),
    created_at DATETIME,
    updated_at DATETIME
)"""


def _conn():
    conn = _p2_mem_conn()
    conn.execute('CREATE TABLE enum_types (id TEXT PRIMARY KEY, name TEXT, '
                 'category TEXT, mutability TEXT, dimension_schema TEXT, '
                 'description TEXT, created_at TEXT)')
    conn.execute('CREATE TABLE enum_values (enum_type_id TEXT, code TEXT, name TEXT, '
                 'name_en TEXT, sort_order INTEGER, is_active INTEGER, '
                 'is_system INTEGER, created_at TEXT)')
    conn.execute(_LINES_DDL)
    conn.commit()
    return conn


def _seed_dict(conn):
    # payroll_items 由 v537 建表（含 name/uid 索引），再补 is_pre_tax 列 + 福利种子
    assert v537.migrate_conn(conn) is True
    v545._ensure_is_pre_tax(conn)
    # B5-T8：福利 4 项种子与考勤 13 项共同构成字典全集
    v545._do_seeds(conn)
    conn.commit()


def test_无字典时回退历史集合():
    conn = _p2_mem_conn()
    rules = svc.load_item_rules(conn, 1)
    assert rules['source_codes'] == set(export.ITEM_CODES)
    assert rules['calc_types']['ATT_PIECE_RATE_AMOUNT'] == 'COMPUTED'
    assert svc.load_unit_codes(conn) == ('MINUTE', 'HOUR', 'DAY', 'AMOUNT', 'PIECE')
    conn.close()


def test_字典播种后集合与常量相等():
    conn = _conn()
    _seed_dict(conn)
    rules = svc.load_item_rules(conn, 1)
    assert rules['source_codes'] == set(export.ITEM_CODES)
    assert len(rules['source_codes']) == 17
    assert rules['calc_types']['LATE_DEDUCTION'] == 'FIXED'
    assert rules['calc_types']['ATT_WORK_MINUTES'] == 'INPUT'
    assert rules['calc_types']['BENEFIT_EE_PRE_TAX'] == 'FIXED'
    conn.close()


def test_三类金额规则():
    conn = _conn()
    _seed_dict(conn)

    with pytest.raises(ValueError) as err:
        export.add_payroll_line(conn, 1, 9, 1, 'ATT_FULL_ATTENDANCE', 1, 'AMOUNT')
    assert str(err.value) == 'PAYROLL_AMOUNT_REQUIRED'

    with pytest.raises(ValueError) as err:
        export.add_payroll_line(conn, 1, 9, 1, 'ATT_OT_WEEKDAY', 60, 'MINUTE', 100)
    assert str(err.value) == 'PAYROLL_AMOUNT_FORBIDDEN'

    with pytest.raises(ValueError) as err:
        export.add_payroll_line(conn, 1, 9, 1, 'ATT_PIECE_RATE_AMOUNT', 10, 'AMOUNT')
    assert str(err.value) == 'PAYROLL_AMOUNT_REQUIRED'

    line = export.add_payroll_line(conn, 1, 9, 1, 'ATT_OT_WEEKDAY', 60, 'MINUTE')
    assert line['amount'] is None
    line = export.add_payroll_line(conn, 1, 9, 1, 'ATT_FULL_ATTENDANCE', 1, 'AMOUNT', 200)
    assert line['amount'] == 200
    conn.close()


def test_未知内部项非法():
    conn = _conn()
    _seed_dict(conn)
    with pytest.raises(ValueError) as err:
        export.add_payroll_line(conn, 1, 9, 1, 'NOT_EXIST', 1, 'AMOUNT')
    assert str(err.value) == 'INVALID_ITEM_CODE'
    conn.close()


def test_导出服务不再持有历史金额常量():
    source = Path(export.__file__).read_text(encoding='utf-8')
    assert 'FIXED_AMOUNT_ITEMS' not in source
    assert 'COMPUTED_WITH_AMOUNT_ITEMS' not in source
    assert 'UNITS = frozenset' not in source
    assert 'ITEM_CODES = frozenset' in source


# ---------------------------------------------------------------- [B1-T9] 回退守卫

_SCHEMA_DIR = Path(__file__).resolve().parents[3] / 'schemas'


def _yaml_enum_values(schema_name, field_id):
    import yaml
    data = yaml.safe_load((_SCHEMA_DIR / schema_name).read_text(encoding='utf-8'))
    for field in data['fields']:
        if field['id'] == field_id:
            return [item['value'] for item in field['enum_values']]
    raise AssertionError('字段 %s 未声明枚举' % field_id)


def test_字典表已有其他租户行时本租户缺项显式失败():
    conn = _p2_mem_conn()
    conn.execute(
        'CREATE TABLE payroll_items (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'tenant_id INTEGER NOT NULL, code TEXT, source_item_code TEXT, '
        'calc_type TEXT, status TEXT)')
    conn.execute(
        "INSERT INTO payroll_items (tenant_id, code, source_item_code, calc_type, status) "
        "VALUES (2, 'ATT_WORK_MINUTES', 'ATT_WORK_MINUTES', 'INPUT', 'active')")
    conn.commit()
    with pytest.raises(ValueError) as err:
        svc.load_item_rules(conn, 1)
    assert str(err.value).startswith(svc.CODE_DICTIONARY_EMPTY)
    conn.close()


def test_字典表整体为空仍按旧库回退():
    conn = _p2_mem_conn()
    conn.execute(
        'CREATE TABLE payroll_items (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'tenant_id INTEGER NOT NULL, code TEXT, source_item_code TEXT, '
        'calc_type TEXT, status TEXT)')
    rules = svc.load_item_rules(conn, 1)
    assert rules['source_codes'] == set(svc._LEGACY_CALC_TYPES)
    conn.close()


def test_单位枚举已声明但无值显式失败():
    conn = _conn()
    conn.execute("INSERT INTO enum_types (id, name, category, mutability) "
                 "VALUES ('payroll_line_unit', '计量单位', 'business', 'locked')")
    conn.commit()
    with pytest.raises(ValueError) as err:
        svc.load_unit_codes(conn)
    assert str(err.value).startswith(svc.CODE_UNIT_ENUM_EMPTY)
    conn.close()


def _check_line(sql, table_name, column):
    """取 generated_schema.sql 中某表某列的 CHECK 行（列类型含括号，不能按 ')' 切块）。"""
    block = sql.split('CREATE TABLE IF NOT EXISTS %s' % table_name)[1]
    block = block.split('CREATE TABLE IF NOT EXISTS')[0]
    for line in block.splitlines():
        if column in line:
            return line
    raise AssertionError('%s 未找到列 %s 的 CHECK 行' % (table_name, column))


def test_item_code_四源集合相等():
    yaml_codes = set(_yaml_enum_values('attendance_payroll_input_line.yaml', 'item_code'))
    # 种子两批：v537 考勤来源 13 项 + v545 福利 4 项（B5-T8）
    seed_codes = {seed[0] for seed in v537.SEEDS} | {seed[0] for seed in v545.PAYROLL_ITEM_SEEDS}
    assert yaml_codes == set(export.ITEM_CODES) == seed_codes == set(svc._LEGACY_CALC_TYPES)
    sql = (_SCHEMA_DIR / 'generated_schema.sql').read_text(encoding='utf-8')
    check = _check_line(sql, 'attendance_payroll_input_lines', 'item_code VARCHAR')
    for code in yaml_codes:
        assert "'%s'" % code in check, '列级 CHECK 缺 %s' % code


def test_计量单位枚举与回退集合相等():
    yaml_units = set(_yaml_enum_values('attendance_payroll_input_line.yaml', 'unit'))
    assert yaml_units == set(svc._LEGACY_UNITS)
    sql = (_SCHEMA_DIR / 'generated_schema.sql').read_text(encoding='utf-8')
    for table in ('payroll_items', 'attendance_payroll_input_lines'):
        check = _check_line(sql, table, 'unit VARCHAR')
        for unit in yaml_units:
            assert "'%s'" % unit in check, '%s.unit CHECK 缺 %s' % (table, unit)


def test_导出服务不以常量兜底():
    source = Path(export.__file__).read_text(encoding='utf-8')
    assert "rules['source_codes'] or ITEM_CODES" not in source

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
