# ALLOW_RAW_SQL: 本文件在 tmp_path 临时库上执行 DDL 并直接读种子表，守卫豁免。
# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批224 双后端化：SQLite 专有用例已显式 PG skip，保留 SQLite 基线夹具
"""[Spec §16/§17.7] pricing 域种子：声明校验 / check / 生成器测试。"""
import copy
import importlib.util
import sqlite3

import pytest
import yaml

from meta.core.pricing_seed import (
    CONFIG_OBJECTS,
    DECLARATION_PATH,
    check_pricing,
    inventory,
    load_declaration,
    render_migration,
    validate,
)

DDL = (
    "CREATE TABLE factor_catalogs (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "object_type TEXT NOT NULL, field_id TEXT NOT NULL, "
    "source_type TEXT NOT NULL DEFAULT 'master', "
    "is_price_relevant INTEGER NOT NULL DEFAULT 1, description TEXT, "
    "tenant_id INTEGER NOT NULL DEFAULT 1, "
    "created_at TEXT, updated_at TEXT, UNIQUE (tenant_id, object_type, field_id))",
    "CREATE TABLE key_schemas (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT NOT NULL, name TEXT NOT NULL, key_fields TEXT NOT NULL, "
    "description TEXT, tenant_id INTEGER NOT NULL DEFAULT 1, "
    "created_at TEXT, updated_at TEXT, UNIQUE (tenant_id, code))",
    "CREATE TABLE lookup_sequences (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT NOT NULL, name TEXT NOT NULL, steps TEXT NOT NULL, "
    "description TEXT, tenant_id INTEGER NOT NULL DEFAULT 1, "
    "created_at TEXT, updated_at TEXT, UNIQUE (tenant_id, code))",
    "CREATE TABLE rate_types (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT NOT NULL, name TEXT NOT NULL, rate_class TEXT NOT NULL, "
    "calc_type TEXT NOT NULL DEFAULT 'percent', "
    "rate_source TEXT NOT NULL DEFAULT 'rate_record', "
    "sign TEXT NOT NULL DEFAULT '+', rounding TEXT, numeric_field TEXT, "
    "display_scale TEXT, exclusion_group_id INTEGER, "
    "manual_allowed INTEGER NOT NULL DEFAULT 0, "
    "mandatory INTEGER NOT NULL DEFAULT 0, "
    "statistical INTEGER NOT NULL DEFAULT 0, lookup_sequence_id INTEGER, "
    "description TEXT, tenant_id INTEGER NOT NULL DEFAULT 1, "
    "created_at TEXT, updated_at TEXT, UNIQUE (tenant_id, code))",
    "CREATE TABLE exclusion_groups (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT NOT NULL, name TEXT NOT NULL, members TEXT NOT NULL, "
    "resolution TEXT NOT NULL, description TEXT, "
    "tenant_id INTEGER NOT NULL DEFAULT 1, "
    "created_at TEXT, updated_at TEXT, UNIQUE (tenant_id, code))",
    "CREATE TABLE rate_tables (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT NOT NULL, name TEXT NOT NULL, type TEXT, "
    "currency TEXT NOT NULL, owner_org_id INTEGER, "
    "status TEXT NOT NULL DEFAULT 'draft', description TEXT, "
    "tenant_id INTEGER NOT NULL DEFAULT 1, "
    "created_at TEXT, updated_at TEXT, UNIQUE (tenant_id, code))",
    "CREATE TABLE calc_procedures (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT NOT NULL, name TEXT NOT NULL, "
    "procedure_type TEXT NOT NULL DEFAULT 'pricing', "
    "result_semantic TEXT NOT NULL DEFAULT 'price', currency TEXT, "
    "subtotal_keys TEXT, description TEXT, tenant_id INTEGER NOT NULL DEFAULT 1, "
    "created_at TEXT, updated_at TEXT, UNIQUE (tenant_id, code))",
    "CREATE TABLE calc_procedure_steps (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "calc_procedure_id INTEGER NOT NULL, seq INTEGER NOT NULL, "
    "element_type TEXT NOT NULL, rate_type_id INTEGER, condition INTEGER, "
    "params TEXT, rolling INTEGER NOT NULL DEFAULT 0, base_step INTEGER, "
    "subtotal_key TEXT, description TEXT, tenant_id INTEGER NOT NULL DEFAULT 1, "
    "created_at TEXT, updated_at TEXT, UNIQUE (tenant_id, calc_procedure_id, seq))",
    "CREATE TABLE pricing_determinations (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT NOT NULL, name TEXT NOT NULL, sales_org_id INTEGER, "
    "order_type_id INTEGER, rate_table_id INTEGER, "
    "calc_procedure_id INTEGER NOT NULL, lookup_sequence_id INTEGER, "
    "currency TEXT, seq INTEGER NOT NULL DEFAULT 100, valid_from TEXT, "
    "valid_to TEXT, status TEXT NOT NULL DEFAULT 'draft', description TEXT, "
    "tenant_id INTEGER NOT NULL DEFAULT 1, "
    "created_at TEXT, updated_at TEXT, UNIQUE (tenant_id, code))",
    "CREATE TABLE rate_records (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT NOT NULL, rate_table_id INTEGER, rate_type_id INTEGER, "
    "keys TEXT, rate REAL, status TEXT NOT NULL DEFAULT 'active', "
    "tenant_id INTEGER NOT NULL DEFAULT 1, UNIQUE (tenant_id, code))",
    "CREATE TABLE items (id INTEGER PRIMARY KEY, code TEXT, name TEXT, "
    "tenant_id INTEGER NOT NULL DEFAULT 1)",
    "CREATE TABLE calc_results (id INTEGER PRIMARY KEY AUTOINCREMENT)",
    "CREATE TABLE calc_details (id INTEGER PRIMARY KEY AUTOINCREMENT)",
    "CREATE TABLE adjustments (id INTEGER PRIMARY KEY AUTOINCREMENT)",
    "CREATE TABLE allocation_results (id INTEGER PRIMARY KEY AUTOINCREMENT)",
    "CREATE TABLE cumulative_usages (id INTEGER PRIMARY KEY AUTOINCREMENT)",
)


@pytest.fixture()
def db(tmp_path):
    import pytest
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='用例夹具自建 sqlite3 文件库验证定价种子迁移，PG profile 禁止 sqlite3')
    path = tmp_path / 'pricing.db'
    conn = sqlite3.connect(str(path))
    for sql in DDL:
        conn.execute(sql)
    conn.commit()
    conn.close()
    return path


@pytest.fixture(scope='module')
def decl():
    return load_declaration()


@pytest.fixture()
def raw():
    return copy.deepcopy(
        yaml.safe_load(DECLARATION_PATH.read_text(encoding='utf-8')))


def _load_module(source, tmp_path, name):
    path = tmp_path / (name + '.py')
    path.write_text(source, encoding='utf-8')
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _migrate(decl, db, tmp_path, name='pricing_seed'):
    module = _load_module(render_migration(decl), tmp_path, name)
    assert module.migrate(db, skip_backup=True) is True
    return module


def _counts(db):
    conn = sqlite3.connect(str(db))
    try:
        return {
            table: conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
            for table in ('factor_catalogs', 'key_schemas', 'lookup_sequences',
                          'rate_types', 'rate_tables', 'calc_procedures',
                          'calc_procedure_steps', 'pricing_determinations',
                          'rate_records')
        }
    finally:
        conn.close()


# ── P1 声明 ─────────────────────────────────────────────────────────────────

def test_declaration_covers_13_config_objects(decl):
    # calc_procedure_step 内嵌在 calc_procedure.steps，不单独成节
    assert set(decl.records) == set(CONFIG_OBJECTS) - {'calc_procedure_step'}
    assert len(decl.steps) == 10
    for bo in ('exclusion_group', 'allocation_rule', 'usage_group',
               'pricing_period', 'external_rate_source'):
        assert decl.records[bo] == (), bo


def test_declaration_has_no_runtime_or_rate_record(decl):
    assert 'rate_record' not in decl.records
    for bo in ('calc_result', 'calc_detail', 'adjustment',
               'allocation_result', 'cumulative_usage'):
        assert bo not in decl.records


# ── P2 生成 ─────────────────────────────────────────────────────────────────

def test_generated_sql_is_create_only(decl):
    source = render_migration(decl)
    assert 'UPDATE ' not in source
    assert 'DELETE ' not in source
    assert 'date.today' not in source
    for forbidden in ('rate_records', 'calc_results', 'calc_details',
                      'adjustments', 'allocation_results', 'cumulative_usages'):
        assert forbidden not in source


def test_generated_source_is_deterministic(decl):
    assert render_migration(decl) == render_migration(decl)
    assert "DECLARED_AT = '2026-11-18'" in render_migration(decl)


def test_generate_then_check_has_no_error(db, decl, tmp_path):
    _migrate(decl, db, tmp_path)
    conn = sqlite3.connect(str(db))
    try:
        issues = check_pricing(conn, decl)
    finally:
        conn.close()
    assert [i.message for i in issues if i.level == 'ERROR'] == []


def test_second_run_is_idempotent(db, decl, tmp_path):
    module = _migrate(decl, db, tmp_path)
    before = _counts(db)
    assert module.migrate(db, skip_backup=True) is True
    assert _counts(db) == before
    assert before == {
        'factor_catalogs': 6,
        'key_schemas': 3,
        'lookup_sequences': 3,
        'rate_types': 7,
        'rate_tables': 1,
        'calc_procedures': 3,
        'calc_procedure_steps': 10,
        'pricing_determinations': 1,
        'rate_records': 0,
    }


def test_rerun_preserves_customer_edits_on_template_tenant(db, decl, tmp_path):
    """D3 升级不覆盖：重跑种子保留模板租户上的客户改值（确定规则/过程/步骤）。"""
    module = _migrate(decl, db, tmp_path)
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            "UPDATE pricing_determinations SET seq=250, name='客户确定规则' "
            "WHERE tenant_id=1 AND code='PD_STD'")
        conn.execute(
            "UPDATE calc_procedures SET name='客户定价过程' "
            "WHERE tenant_id=1 AND code='PRICE_STD'")
        conn.execute(
            "UPDATE calc_procedure_steps SET params=?, description='客户步骤' "
            "WHERE tenant_id=1 AND seq=10", ('{"expr": "base * 2"}',))
        conn.commit()

        assert module.migrate(db, skip_backup=True) is True

        determination = conn.execute(
            "SELECT seq, name FROM pricing_determinations "
            "WHERE tenant_id=1 AND code='PD_STD'").fetchone()
        procedure = conn.execute(
            "SELECT name FROM calc_procedures "
            "WHERE tenant_id=1 AND code='PRICE_STD'").fetchone()
        step = conn.execute(
            "SELECT params, description FROM calc_procedure_steps "
            "WHERE tenant_id=1 AND seq=10").fetchone()
    finally:
        conn.close()
    assert determination == (250, '客户确定规则')
    assert procedure == ('客户定价过程',)
    assert step == ('{"expr": "base * 2"}', '客户步骤')


def test_rerun_restores_template_defaults_despite_customer_tenant_same_code(
        db, decl, tmp_path):
    """D3 仅模板租户：客户租户同码/同键定义不阻塞模板缺省补回，也不被改写。"""
    module = _migrate(decl, db, tmp_path)
    conn = sqlite3.connect(str(db))
    try:
        # 客户租户 2 持有同码确定规则、同自然键因子、同步骤号
        conn.execute(
            "UPDATE pricing_determinations SET tenant_id=2, seq=777, "
            "name='租户2确定规则' WHERE tenant_id=1 AND code='PD_STD'")
        conn.execute(
            "UPDATE factor_catalogs SET tenant_id=2 "
            "WHERE tenant_id=1 AND object_type='sales_order_line' "
            "AND field_id='item_id'")
        conn.execute(
            "UPDATE calc_procedure_steps SET tenant_id=2 "
            "WHERE tenant_id=1 AND seq=20")
        conn.commit()

        assert module.migrate(db, skip_backup=True) is True

        template_det = conn.execute(
            "SELECT seq, name FROM pricing_determinations "
            "WHERE tenant_id=1 AND code='PD_STD'").fetchone()
        customer_det = conn.execute(
            "SELECT seq, name FROM pricing_determinations "
            "WHERE tenant_id=2 AND code='PD_STD'").fetchone()
        template_factor = conn.execute(
            "SELECT COUNT(*) FROM factor_catalogs WHERE tenant_id=1").fetchone()[0]
        customer_factor = conn.execute(
            "SELECT COUNT(*) FROM factor_catalogs WHERE tenant_id=2").fetchone()[0]
        template_step_seqs = [
            row[0] for row in conn.execute(
                "SELECT seq FROM calc_procedure_steps WHERE tenant_id=1 "
                "ORDER BY seq").fetchall()]
        customer_steps = conn.execute(
            "SELECT COUNT(*) FROM calc_procedure_steps WHERE tenant_id=2").fetchone()[0]
    finally:
        conn.close()
    assert template_det == (100, '标准定价确定规则')
    assert customer_det == (777, '租户2确定规则')
    assert template_factor == 6
    assert customer_factor == 1
    # 三个过程共 10 个步骤（PRICE_STD 2 + PRICE_TRANSPORT 6 + PRICE_MIN_FREIGHT 2）
    assert template_step_seqs == [10, 10, 10, 20, 20, 20, 30, 40, 50, 90]
    # 迁移把同 seq=20 的三条客户租户步骤保留在 tenant=2
    assert customer_steps == 3


def test_references_are_resolved_to_ids(db, decl, tmp_path):
    _migrate(decl, db, tmp_path)
    conn = sqlite3.connect(str(db))
    try:
        key_schema_id = conn.execute(
            "SELECT id FROM key_schemas WHERE code='KS_ITEM'").fetchone()[0]
        sequence_id = conn.execute(
            "SELECT id FROM lookup_sequences WHERE code='LK_ITEM_STD'").fetchone()[0]
        rate_type_id = conn.execute(
            "SELECT id FROM rate_types WHERE code='RT_LIST_PRICE'").fetchone()[0]

        slots = conn.execute(
            'SELECT steps FROM lookup_sequences WHERE id=?', (sequence_id,)).fetchone()[0]
        import json
        assert json.loads(slots)[0]['key_schema_id'] == key_schema_id

        bound = conn.execute(
            'SELECT lookup_sequence_id FROM rate_types WHERE id=?',
            (rate_type_id,)).fetchone()[0]
        assert bound == sequence_id

        steps = conn.execute(
            "SELECT s.seq, s.rate_type_id FROM calc_procedure_steps s "
            "JOIN calc_procedures p ON p.id = s.calc_procedure_id "
            "WHERE p.code = 'PRICE_STD' ORDER BY s.seq").fetchall()
        assert steps == [(10, rate_type_id), (20, None)]
        # 运输过程与最低收费过程也已落库并绑定对应费率类型
        procedure_codes = {
            row[0] for row in conn.execute(
                'SELECT code FROM calc_procedures').fetchall()}
        assert {'PRICE_TRANSPORT', 'PRICE_MIN_FREIGHT'}.issubset(
            procedure_codes)
        min_rate_type = conn.execute(
            "SELECT id FROM rate_types WHERE code = 'RT_MIN_FREIGHT'"
        ).fetchone()
        assert min_rate_type is not None
    finally:
        conn.close()


def test_publish_state_and_pinned_date(db, decl, tmp_path):
    _migrate(decl, db, tmp_path)
    conn = sqlite3.connect(str(db))
    try:
        status = conn.execute(
            "SELECT status FROM rate_tables WHERE code='PL_STD'").fetchone()[0]
        assert status == 'approved'
        row = conn.execute(
            "SELECT status, valid_from FROM pricing_determinations WHERE code='PD_STD'"
        ).fetchone()
        assert row == ('active', '2026-01-01')
    finally:
        conn.close()


def test_check_on_empty_db_reports_declared_rows(db, decl):
    conn = sqlite3.connect(str(db))
    try:
        issues = check_pricing(conn, decl)
    finally:
        conn.close()
    errors = [i for i in issues if i.level == 'ERROR']
    # 6 因子（含零售门店维度）+ 3 键（含 store_item）+ 3 序列（含 LK_STORE_ITEM）
    # + 2 类别 + 7 费率类型（含 RT_MIN_FREIGHT）+ 价目表 + 3 过程 + 确定规则
    assert len(errors) == 24, [i.item for i in errors]


def test_rate_record_reference_integrity(db, decl):
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            "INSERT INTO rate_records (code, keys, status) VALUES "
            "('PT_ITEM_999', '{\"item_id\": 999}', 'active')")
        conn.commit()
        issues = check_pricing(conn, decl)
    finally:
        conn.close()
    assert any(i.bo == 'rate_record' and i.level == 'ERROR' for i in issues)


def test_inventory_layers(db, decl, tmp_path):
    _migrate(decl, db, tmp_path)
    conn = sqlite3.connect(str(db))
    try:
        rows = inventory(handle=conn, decl=decl)
    finally:
        conn.close()
    assert len(rows) == 19
    assert sum(1 for r in rows if r['layer'] == 'config') == 13
    assert sum(1 for r in rows if r['layer'] == 'business') == 1
    assert sum(1 for r in rows if r['layer'] == 'result') == 5
    by_bo = {r['bo']: r for r in rows}
    assert by_bo['calc_procedure_step']['declared'] == 10
    assert by_bo['calc_procedure_step']['db_rows'] == 10
    assert by_bo['allocation_rule']['declared'] == 0
    assert by_bo['calc_result']['declared'] is None


# ── 声明校验拒绝 ─────────────────────────────────────────────────────────────

# (变异函数, 期望报错片段) —— 声明校验拒绝矩阵；raw 为每个用例独立 deepcopy
VALIDATION_ERROR_CASES = [
    (lambda r: r['records'].__setitem__('calc_result', []), 'D 类'),
    (lambda r: r['records'].__setitem__('rate_record', []), 'rate_record'),
    (lambda r: r['records']['rate_type'][0].__setitem__(
        'lookup_sequence', 1), r'\{bo, code\}'),
    (lambda r: r['records']['pricing_determination'][0].pop('valid_from'),
     'valid_from'),
    (lambda r: r['records']['rate_table'][0].__setitem__('status', 'draft'),
     'approved'),
    (lambda r: r['records']['calc_procedure'][0]['steps'][0].__setitem__(
        'element_type', 'bogus'), '算子'),
    (lambda r: r['records'].__setitem__(
        'allocation_rule', [{'code': 'AR_X'}]), '显式空'),
    (lambda r: r['records']['rate_table'].append(
        dict(r['records']['rate_table'][0])), '自然键重复'),
    (lambda r: r.pop('declared_at'), 'declared_at'),
]


@pytest.mark.parametrize("mutate,match", VALIDATION_ERROR_CASES)
def test_validation_rejects(raw, mutate, match):
    mutate(raw)
    with pytest.raises(ValueError, match=match):
        validate(raw)

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
