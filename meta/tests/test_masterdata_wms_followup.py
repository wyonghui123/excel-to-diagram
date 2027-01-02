# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema（DDL 由 compat 翻译），SQLite 走 :memory:/临时库
# ALLOW_RAW_SQL: 夹具自建最小主数据表并直查断言（不触碰真实库）
"""WM 主数据待办 followup 测试（MD-F1~F9）。

依据: docs/specs/spec-wms-masterdata-followup-2026-12-18.md
覆盖:
  F1 种子清单单一事实 + v613 幂等/verify/rollback + BO 枚举一致性
  F2 check_digit 固定向量 / 写入拦截器 / RF 回扫兼容
  F3 编码纯渲染 + 预览 action 服务函数（不落库）
  F4 容器类型允许组（允许/拒绝/停用/无白名单）
  F5 混组织（库位 + HU + 上架入口）
  F6 hu_policy 策略表 + forbidden 自动拆包与审计
  F8 MD-28 lint（正常通过 + 违规失败）
  F9 inventory_lock.serial_id 外键与元数据驱动守卫
"""
import json
import sqlite3
import types
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

from meta.core.guard_registry import GuardContext, relation_target_exists  # noqa: E402
from meta.core.wms_masterdata_seed import (  # noqa: E402
    get_records,
    validate_seed_against_schemas,
)
from meta.services.location_check_digit_interceptor import (  # noqa: E402
    LocationCheckDigitInterceptor,
)
from meta.services.location_masterdata_service import (  # noqa: E402
    CONTAINER_TYPE_INACTIVE,
    HU_MIXED_ORG_FORBIDDEN,
    HU_POLICY_STRATEGIES,
    LOCATION_CONTAINER_TYPE_NOT_ALLOWED,
    LOCATION_FORMAT_NOT_FOUND,
    LOCATION_FORMAT_VALUE_INVALID,
    LOCATION_GENERATE_LIMIT_EXCEEDED,
    LOCATION_MIXED_ORG_FORBIDDEN,
    LOCATION_ORG_MISMATCH,
    LOCATION_SCAN_MISMATCH,
    assert_hu_line_org,
    assert_location_org_allowed,
    compute_location_check_digit,
    get_location_hu_policy,
    hu_policy_requires_unpack,
    location_format_preview_generate,
    location_generate_code,
    render_location_format,
    verify_location_scan,
)
from meta.tests import test_db_support as _tds  # noqa: E402
from meta.tests.hu_test_doubles import (  # noqa: E402
    add_serial,
    build_db as build_hu_db,
    ds as hu_ds,
    service as hu_service,
)
from meta.tests.shared.mocks import MemDataSource  # noqa: E402
from meta.tests.shared.schema_subset import create_tables  # noqa: E402

_SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'


def _load_schema(name):
    return yaml.safe_load((_SCHEMA_DIR / (name + '.yaml')).read_text(
        encoding='utf-8'))


def _enum_values(field):
    return [item.get('value') for item in field.get('enum_values') or []]


def _ds_with(conn, tables):
    create_tables(conn, list(tables))
    ids = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert set(tables) <= ids
    return MemDataSource(conn)


@pytest.fixture(autouse=True)
def _tenant_guard_relaxed(monkeypatch):
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')
    monkeypatch.setenv('TENANT_REQUIRE_CONTEXT', '0')


def _new_memory_conn():
    if _tds.is_backend('pg'):
        return _tds.new_compat_conn()
    return sqlite3.connect(':memory:', isolation_level=None)


# ════════════════════════════════════════
# MD-F1 种子清单 + 迁移
# ════════════════════════════════════════
def test_seed_manifest_matches_bo_schema():
    assert validate_seed_against_schemas() == []
    classes = get_records('location_class')
    locks = get_records('lock_code')
    assert {row['code'] for row in classes} == {
        'RECEIVING', 'PICK', 'RESERVE', 'STAGING', 'QUARANTINE', 'RETURNS'}
    assert {row['code'] for row in locks} == {
        'QUALITY', 'RECALL', 'CUSTOMER_HOLD'}
    # hu_policy 策略表必须覆盖 BO YAML 声明的全部枚举值（R8）
    class_schema = _load_schema('location_class')
    hu_policy_field = next(
        item for item in class_schema['fields'] if item['id'] == 'hu_policy')
    assert set(_enum_values(hu_policy_field)) == set(HU_POLICY_STRATEGIES)


def test_seed_check_digit_metadata_is_derived():
    schema = _load_schema('location')
    field = next(item for item in schema['fields']
                 if item['id'] == 'check_digit')
    assert field['semantics'].get('derived') is True
    assert field['semantics'].get('readonly') is True
    assert 'immutable' not in field['semantics']


def test_v613_migration_idempotent_verify_rollback(tmp_path):
    from meta.migrations import v613__wms_masterdata_seeds as migration

    conn = _tds.new_compat_conn('v613.db', tmp_path=tmp_path)
    try:
        create_tables(conn, ['location_classes', 'lock_codes',
                             'locations', 'inventory_locks'])
        ds = MemDataSource(conn)
        # 租户 2 已有同名 code，不得被迁移覆盖
        ds.insert('location_classes', {
            'tenant_id': 2, 'code': 'RECEIVING', 'name': '租户2收货区',
            'hu_policy': 'optional', 'status': 'active'})
        conn.commit()

        assert migration.migrate_conn(conn) is True
        assert migration.migrate_conn(conn) is True  # 幂等
        assert conn.execute(
            'SELECT COUNT(*) FROM location_classes WHERE tenant_id = 1'
        ).fetchone()[0] == 6
        assert conn.execute(
            'SELECT COUNT(*) FROM lock_codes WHERE tenant_id = 1'
        ).fetchone()[0] == 3
        assert conn.execute(
            'SELECT name FROM location_classes WHERE tenant_id = 2 '
            "AND code = 'RECEIVING'").fetchone()[0] == '租户2收货区'
        assert migration.verify_conn(conn) is True

        receiving_id = conn.execute(
            'SELECT id FROM location_classes WHERE tenant_id = 1 '
            "AND code = 'RECEIVING'").fetchone()[0]
        quality_id = conn.execute(
            "SELECT id FROM lock_codes WHERE tenant_id = 1 AND code = 'QUALITY'"
        ).fetchone()[0]
        ds.insert('locations', {
            'code': 'L-RECEIVING', 'name': '收货库位',
            'location_type': 'bin', 'location_class_id': receiving_id})
        ds.insert('inventory_locks', {
            'lock_code_id': quality_id, 'org_id': 1, 'item_id': 1,
            'reason': 'v613 rollback 保护'})
        conn.commit()

        assert migration.rollback_conn(conn) is True
        assert conn.execute(
            'SELECT COUNT(*) FROM location_classes WHERE tenant_id = 1'
        ).fetchone()[0] == 1
        assert conn.execute(
            'SELECT COUNT(*) FROM lock_codes WHERE tenant_id = 1'
        ).fetchone()[0] == 1
        assert conn.execute(
            'SELECT code FROM lock_codes WHERE tenant_id = 1'
        ).fetchone()[0] == 'QUALITY'
        assert conn.execute(
            'SELECT code FROM location_classes WHERE tenant_id = 1'
        ).fetchone()[0] == 'RECEIVING'
    finally:
        conn.close()


# ════════════════════════════════════════
# MD-F2 check_digit + RF 回扫
# ════════════════════════════════════════
def test_check_digit_fixed_vectors():
    # 公式 Σ((i+1)*ord(ch)) % 97：WH01=571%97=86，A-01=495%97=10
    assert compute_location_check_digit('WH01') == '86'
    assert compute_location_check_digit('A-01') == '10'
    assert compute_location_check_digit(' wh01 ') == '86'


def _ctx(action, params, old=None, object_id=None, ds=None):
    return types.SimpleNamespace(
        meta_object=types.SimpleNamespace(id='location'),
        action=action, params=params, old_data=old or {},
        object_id=object_id, data_source=ds)


def test_check_digit_interceptor_recomputes_and_overrides():
    interceptor = LocationCheckDigitInterceptor()
    ctx = _ctx('crud_create', {'code': 'WH01', 'check_digit': '99'})
    assert interceptor.should_execute(ctx) is True
    interceptor.before_action(ctx)
    assert ctx.params['check_digit'] == '86'

    ctx = _ctx('crud_update', {'code': 'A-01', 'check_digit': '86'},
               old={'code': 'WH01', 'check_digit': '86'})
    interceptor.before_action(ctx)
    assert ctx.params['check_digit'] == '10'

    # code 未变且旧行已有校验位 → 不重复写
    ctx = _ctx('crud_update', {'name': '改名'},
               old={'code': 'WH01', 'check_digit': '86'})
    interceptor.before_action(ctx)
    assert 'check_digit' not in ctx.params

    # 历史空值在更新其他字段时补算
    ctx = _ctx('crud_update', {'name': '改名'},
               old={'code': 'A-01', 'check_digit': ''})
    interceptor.before_action(ctx)
    assert ctx.params['check_digit'] == '10'

    other = types.SimpleNamespace(
        meta_object=types.SimpleNamespace(id='items'), action='crud_create')
    assert interceptor.should_execute(other) is False


def test_verify_location_scan_and_legacy_audit():
    conn = _new_memory_conn()
    ds = _ds_with(conn, ['locations', 'audit_logs'])
    ds.insert('locations', {
        'code': 'WH01', 'name': '库位1', 'location_type': 'bin',
        'status': 'active', 'check_digit': '86'})
    ds.insert('locations', {
        'code': 'OLD1', 'name': '旧库位', 'location_type': 'bin',
        'status': 'active', 'check_digit': None})
    conn.commit()

    assert verify_location_scan(ds, 'WH01')['ok'] is True
    assert verify_location_scan(ds, 'wh0186')['ok'] is True
    with pytest.raises(Exception) as error:
        verify_location_scan(ds, 'WH0199')
    assert getattr(error.value, 'code', '') == LOCATION_SCAN_MISMATCH

    legacy = verify_location_scan(ds, 'OLD1')
    assert legacy['legacy'] is True
    rows = ds.query(
        "SELECT object_type, action FROM audit_logs "
        "WHERE action = 'scan_legacy_check_digit'")
    assert len(rows) == 1 and rows[0]['object_type'] == 'location'


# ════════════════════════════════════════
# MD-F3 编码预览
# ════════════════════════════════════════
def _seed_format_ds():
    conn = _new_memory_conn()
    ds = _ds_with(conn, [
        'location_formats', 'location_format_segments', 'locations'])
    ds.insert('location_formats', {
        'id': 1, 'code': 'BIN_4SEG', 'name': '四段编码',
        'warehouse_id': None, 'status': 'active'})
    ds.insert('location_formats', {
        'id': 2, 'code': 'WH_FMT', 'name': '仓库专属',
        'warehouse_id': 12, 'status': 'active'})
    for seq, label, separator in (
            (1, 'A', '-'), (2, 'R', '-'), (3, 'C', '-'), (4, 'L', '')):
        ds.insert('location_format_segments', {
            'format_id': 1, 'seq': seq, 'label': label, 'length': 2,
            'separator': separator, 'pad_char': '0'})
    ds.insert('location_format_segments', {
        'format_id': 2, 'seq': 1, 'label': 'A', 'length': 3,
        'separator': '', 'pad_char': '0'})
    conn.commit()
    return conn, ds


def test_render_location_format_is_pure():
    result = render_location_format(
        {'separator': '-'},
        [{'seq': 2, 'label': 'R', 'length': 2, 'separator': '-'},
         {'seq': 1, 'label': 'A', 'length': 2, 'separator': '-'}],
        {'A': '1', 'R': '2'})
    assert result[0]['code'] == '01-02'
    assert result[0]['check_digit'] == compute_location_check_digit('01-02')
    with pytest.raises(Exception) as error:
        render_location_format(
            {}, [{'seq': 1, 'label': 'A', 'length': 2}], {'A': '123'})
    assert getattr(error.value, 'code', '') == LOCATION_FORMAT_VALUE_INVALID


def test_location_format_preview_and_generate_code():
    conn, ds = _seed_format_ds()
    payload = {'format_code': 'BIN_4SEG',
               'values': {'A': '1', 'R': '2', 'C': '3', 'L': '4'}}
    preview = location_format_preview_generate(ds, payload)
    assert preview['format']['code'] == 'BIN_4SEG'
    assert preview['candidates'][0]['code'] == '01-02-03-04'
    assert preview['candidates'][0]['check_digit'] == \
        compute_location_check_digit('01-02-03-04')

    # 不因 locations 已存在而失败，但标记 exists；不写库
    before = conn.execute('SELECT COUNT(*) FROM locations').fetchone()[0]
    ds.insert('locations', {
        'code': '01-02-03-04', 'name': '已存在库位',
        'location_type': 'bin', 'status': 'active'})
    generated = location_generate_code(ds, payload)
    assert generated['candidates'][0]['exists'] is True
    assert conn.execute('SELECT COUNT(*) FROM locations').fetchone()[0] == \
        before + 1

    # 仓库专属优先；无专属回退全局
    wh = location_generate_code(ds, {
        'warehouse_id': 12, 'values': {'A': '7'}})
    assert wh['format']['code'] == 'WH_FMT'
    assert wh['candidates'][0]['code'] == '007'
    fallback = location_format_preview_generate(ds, {
        'warehouse_id': 99,
        'values': {'A': '1', 'R': '2', 'C': '3', 'L': '4'}})
    assert fallback['format']['code'] == 'BIN_4SEG'

    with pytest.raises(Exception) as error:
        location_format_preview_generate(ds, {
            'format_code': 'NO_SUCH', 'values': {}})
    assert getattr(error.value, 'code', '') == LOCATION_FORMAT_NOT_FOUND
    with pytest.raises(Exception) as error:
        location_format_preview_generate(ds, {
            'format_code': 'BIN_4SEG',
            'values': {'A': '123', 'R': '1', 'C': '1', 'L': '1'}})
    assert getattr(error.value, 'code', '') == LOCATION_FORMAT_VALUE_INVALID
    with pytest.raises(Exception) as error:
        location_format_preview_generate(ds, {
            'format_code': 'BIN_4SEG', 'count': 51,
            'values': {'A': '1', 'R': '2', 'C': '3', 'L': '4'}})
    assert getattr(error.value, 'code', '') == \
        LOCATION_GENERATE_LIMIT_EXCEEDED


# ════════════════════════════════════════
# MD-F4/F5/F6 服务层校验
# ════════════════════════════════════════
def _hu_extra_ds():
    conn = build_hu_db()
    ds = hu_ds(conn)
    create_tables(conn, ['container_types', 'location_classes',
                         'location_class_container_types', 'audit_logs'])
    columns = [row[1] for row in conn.execute(
        'PRAGMA table_info(locations)').fetchall()]
    if 'location_class_id' not in columns:
        conn.execute(
            'ALTER TABLE locations ADD COLUMN location_class_id INTEGER')
    conn.commit()
    return conn, ds


def test_container_type_allowed_group_and_inactive():
    from meta.services.handling_unit_service import (
        HandlingUnitError, HandlingUnitService,
    )
    conn, ds = _hu_extra_ds()
    ds.insert('location_classes', {
        'id': 50, 'code': 'LC50', 'name': '分类50',
        'hu_policy': 'optional', 'allow_mixed_org': 1})
    ds.insert('container_types', {
        'id': 10, 'code': 'CT10', 'name': '托盘', 'category': 'pallet',
        'status': 'active'})
    ds.insert('container_types', {
        'id': 11, 'code': 'CT11', 'name': '纸箱', 'category': 'carton',
        'status': 'active'})
    ds.insert('container_types', {
        'id': 12, 'code': 'CT12', 'name': '停用箱', 'category': 'carton',
        'status': 'inactive'})
    ds.insert('location_class_container_types', {
        'location_class_id': 50, 'container_type_id': 10})
    ds.update('locations', 7, {'location_class_id': 50})
    conn.commit()
    svc = HandlingUnitService(ds)

    ok = svc.create_hu({'hu_no': 'HU-CT-OK', 'org_id': 1, 'location_id': 7,
                        'container_type_id': 10})
    assert ok['status'] == 'open'

    with pytest.raises(HandlingUnitError) as error:
        svc.create_hu({'hu_no': 'HU-CT-BAD', 'org_id': 1, 'location_id': 7,
                       'container_type_id': 11})
    assert error.value.rule == LOCATION_CONTAINER_TYPE_NOT_ALLOWED
    assert error.value.rule == 'LOCATION_CONTAINER_TYPE_NOT_ALLOWED'

    with pytest.raises(HandlingUnitError) as error:
        svc.create_hu({'hu_no': 'HU-CT-OFF', 'org_id': 1, 'location_id': 7,
                       'container_type_id': 12})
    assert error.value.rule == CONTAINER_TYPE_INACTIVE

    # 无白名单分类不限制
    ds.insert('location_classes', {
        'id': 51, 'code': 'LC51', 'name': '分类51',
        'hu_policy': 'optional', 'allow_mixed_org': 1})
    ds.update('locations', 8, {'location_class_id': 51})
    conn.commit()
    free = svc.create_hu({'hu_no': 'HU-CT-FREE', 'org_id': 1, 'location_id': 8,
                          'container_type_id': 11})
    assert free['status'] == 'open'


def test_location_and_hu_mixed_org_rules():
    conn = _new_memory_conn()
    ds = _ds_with(conn, ['location_classes', 'locations',
                         'inventory_balances'])
    ds.insert('location_classes', {
        'id': 50, 'code': 'LC50', 'name': '禁混组织',
        'hu_policy': 'optional', 'allow_mixed_org': 0})
    ds.insert('location_classes', {
        'id': 51, 'code': 'LC51', 'name': '允许混组织',
        'hu_policy': 'optional', 'allow_mixed_org': 1})
    ds.insert('locations', {
        'id': 10, 'code': 'L10', 'name': '库位10', 'location_type': 'bin',
        'status': 'active', 'org_id': 1, 'location_class_id': 50})
    ds.insert('locations', {
        'id': 11, 'code': 'L11', 'name': '共享库位', 'location_type': 'bin',
        'status': 'active', 'org_id': None, 'location_class_id': 50})
    ds.insert('locations', {
        'id': 12, 'code': 'L12', 'name': '混组织库位', 'location_type': 'bin',
        'status': 'active', 'org_id': None, 'location_class_id': 51})
    conn.commit()

    with pytest.raises(Exception) as error:
        assert_location_org_allowed(ds, 10, 2)
    assert getattr(error.value, 'code', '') == LOCATION_ORG_MISMATCH

    # 已有其他组织库存（二 org 余额）→ 拒绝
    ds.insert('inventory_balances', {
        'org_id': 1, 'location_id': 11, 'item_id': 1, 'batch_id': 0,
        'qty_on_hand': 5, 'qty_reserved': 0})
    conn.commit()
    with pytest.raises(Exception) as error:
        assert_location_org_allowed(ds, 11, 2)
    assert getattr(error.value, 'code', '') == LOCATION_MIXED_ORG_FORBIDDEN

    # 余额清零（全 0 行）后允许其他 org
    ds.update('inventory_balances', 1, {'qty_on_hand': 0, 'qty_reserved': 0})
    conn.commit()
    assert_location_org_allowed(ds, 11, 2)

    # allow_mixed_org=true 允许任意 org
    ds.insert('inventory_balances', {
        'org_id': 1, 'location_id': 12, 'item_id': 1, 'batch_id': 0,
        'qty_on_hand': 9, 'qty_reserved': 0})
    conn.commit()
    assert_location_org_allowed(ds, 12, 2)

    # HU 级混组织
    with pytest.raises(Exception) as error:
        assert_hu_line_org(1, 2)
    assert getattr(error.value, 'code', '') == HU_MIXED_ORG_FORBIDDEN
    assert_hu_line_org(1, 1)
    assert_hu_line_org(1, None)


def test_pack_rejects_mixed_org_lines():
    from meta.services.handling_unit_service import (
        HandlingUnitError, HandlingUnitService,
    )
    conn, ds = _hu_extra_ds()
    svc = HandlingUnitService(ds)
    hu = svc.create_hu({'hu_no': 'HU-ORG-PACK', 'org_id': 1, 'location_id': 7})
    with pytest.raises(HandlingUnitError) as error:
        svc.pack(hu['id'], [{'org_id': 2}])
    assert error.value.rule == HU_MIXED_ORG_FORBIDDEN


def test_forbidden_location_auto_unpack_and_audit():
    from meta.services.handling_unit_service import (
        HandlingUnitService,
    )
    conn, ds = _hu_extra_ds()
    ds.insert('location_classes', {
        'id': 50, 'code': 'LC50', 'name': '禁止容器',
        'hu_policy': 'forbidden', 'allow_mixed_org': 1})
    ds.insert('location_classes', {
        'id': 51, 'code': 'LC51', 'name': '允许容器',
        'hu_policy': 'optional', 'allow_mixed_org': 1})
    ds.update('locations', 8, {'location_class_id': 50})
    ds.update('locations', 9, {'location_class_id': 51, 'org_id': 1})
    conn.commit()
    assert get_location_hu_policy(ds, 8) == 'forbidden'
    assert hu_policy_requires_unpack(ds, 8) is True
    assert hu_policy_requires_unpack(ds, 9) is False

    svc = HandlingUnitService(ds)
    serial_id = add_serial(conn, 'SN-AUTO-1', org_id=1, location_id=7)
    hu = svc.create_hu({'hu_no': 'HU-AUTO', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'serial_id': serial_id}])

    result = svc.move(hu['id'], 8)
    assert result['auto_unpacked'] == 1
    left = ds.query(
        'SELECT COUNT(*) AS n FROM handling_unit_items WHERE hu_id = ?',
        [hu['id']])
    assert left[0]['n'] == 0
    audits = ds.query(
        "SELECT action, extra_data FROM audit_logs WHERE object_type = "
        "'handling_unit' AND object_id = ? AND action = 'auto_unpack'",
        [hu['id']])
    assert len(audits) == 1
    extra = audits[0]['extra_data']
    if isinstance(extra, str):
        extra = json.loads(extra)
    assert extra['location_id'] == 8

    # optional 库位不触发自动拆包
    serial_id2 = add_serial(conn, 'SN-AUTO-2', org_id=1, location_id=7)
    hu2 = svc.create_hu({'hu_no': 'HU-AUTO2', 'org_id': 1, 'location_id': 7})
    svc.pack(hu2['id'], [{'serial_id': serial_id2}])
    result2 = svc.move(hu2['id'], 9)
    assert 'auto_unpacked' not in result2
    left2 = ds.query(
        'SELECT COUNT(*) AS n FROM handling_unit_items WHERE hu_id = ?',
        [hu2['id']])
    assert left2[0]['n'] == 1


def _putaway_ds_with_mixed_org():
    from meta.core.feature_flags import clear_cache, set_flag
    from meta.tests.inventory_test_doubles import MemDS, OTHER_ORG_ID
    from meta.tests.shared.work_execution_fixtures import (
        PUTAWAY_CLASS_ID, TO_LOCATION_ID, build_putaway_db,
        set_location_class,
    )
    set_flag('ENABLE_WMS_WORK_EXECUTION', True)
    conn = build_putaway_db()
    set_location_class(conn, PUTAWAY_CLASS_ID, allow_mixed_org=0)
    ds = MemDS(conn)
    ds.insert('inventory_balances', {
        'org_id': OTHER_ORG_ID, 'location_id': TO_LOCATION_ID,
        'item_id': 900, 'batch_id': 0, 'qty_on_hand': 5.0})
    conn.commit()
    return conn, ds, clear_cache


def test_putaway_entry_rejects_mixed_org_location():
    from meta.services.inventory_guard_service import InventoryError
    from meta.services.work_execution_service import WorkExecutionService
    from meta.tests.shared.work_execution_fixtures import PUTAWAY_TASK_ID
    conn, ds, clear_cache = _putaway_ds_with_mixed_org()
    try:
        with pytest.raises(InventoryError) as error:
            WorkExecutionService(ds).confirm_task(
                PUTAWAY_TASK_ID,
                {'client_token': 'tok-mixed-org',
                 'lines': [{'seq': 1, 'qty': 1}]},
                'tester')
        assert error.value.code == LOCATION_MIXED_ORG_FORBIDDEN
    finally:
        clear_cache()


# ════════════════════════════════════════
# MD-F8 MD-28 lint + restrict_on
# ════════════════════════════════════════
def _write_lint_root(tmp_path, location_yaml, task_yaml, sql_text):
    schema_dir = tmp_path / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True, exist_ok=True)
    (schema_dir / 'location.yaml').write_text(location_yaml, encoding='utf-8')
    (schema_dir / 'warehouse_task.yaml').write_text(
        task_yaml, encoding='utf-8')
    (schema_dir / 'generated_schema.sql').write_text(sql_text,
                                                     encoding='utf-8')
    return tmp_path


def test_wms_masterdata_lint_passes_repository_and_fails_violations(tmp_path):
    from meta.tools.wms_masterdata_lint import run_lint

    assert run_lint() == []

    clean_location = (
        'id: location\nfields:\n  - id: code\n    db_column: code\n')
    clean_task = (
        'id: warehouse_task\nfields:\n  - id: work_area_id\n'
        '    db_column: work_area_id\nrelations:\n'
        '  - id: warehouse_task_to_work_area\n    target: work_area\n'
        '    source_field: work_area_id\n')
    clean_sql = (
        'CREATE TABLE IF NOT EXISTS locations (\n'
        '    id INTEGER PRIMARY KEY,\n    code TEXT\n);\n')
    ok_root = _write_lint_root(
        tmp_path / 'ok', clean_location, clean_task, clean_sql)
    assert run_lint(ok_root) == []

    bad_location = (
        'id: location\nfields:\n  - id: work_area_id\n'
        '    db_column: work_area_id\n')
    bad_task = (
        'id: warehouse_task\nfields:\n  - id: work_area_id\n'
        '    db_column: work_area_id\n')
    bad_sql = (
        'CREATE TABLE IF NOT EXISTS locations (\n'
        '    id INTEGER PRIMARY KEY,\n    work_area_id INTEGER\n);\n')
    bad_root = _write_lint_root(
        tmp_path / 'bad', bad_location, bad_task, bad_sql)
    problems = run_lint(bad_root)
    assert len(problems) == 3
    joined = '；'.join(problems)
    assert 'location.yaml' in joined
    assert 'warehouse_task.yaml' in joined
    assert 'generated_schema.sql' in joined

    # 真实 schema 的 restrict_on 声明
    for name in ('warehouse_task', 'task_group'):
        schema = _load_schema(name)
        policy = schema['deletion_policy']
        assert policy['mode'] == 'restrict'
        refs = {(item['table'], item['foreign_key'])
                for item in policy.get('restrict_on') or []}
        assert ('work_areas', 'work_area_id') in refs


# ════════════════════════════════════════
# MD-F9 inventory_lock.serial_id
# ════════════════════════════════════════
def test_inventory_lock_serial_fk_metadata_and_generated_sql():
    schema = _load_schema('inventory_lock')
    relations = {item['id']: item for item in schema['relations']}
    relation = relations['inventory_lock_to_serial']
    assert relation['target'] == 'serial_number'
    assert relation['source_field'] == 'serial_id'
    assert relation['target_field'] == 'id'
    guards = {item['name'] for item in schema.get('guards') or []}
    assert 'relation_target_exists' in guards

    sql = (_SCHEMA_DIR / 'generated_schema.sql').read_text(encoding='utf-8')
    start = sql.index('CREATE TABLE IF NOT EXISTS inventory_locks')
    end = sql.find('\n)\n', start)
    ddl = sql[start:end if end > start else start + 3000]
    assert 'FOREIGN KEY (serial_id) REFERENCES serial_numbers(id)' in ddl


def test_relation_target_exists_guard_is_metadata_driven():
    conn = _new_memory_conn()
    ds = _ds_with(conn, ['serial_numbers'])
    serial_id = ds.insert('serial_numbers', {
        'item_id': 1, 'org_id': 1, 'serial_no': 'SN-GUARD-1',
        'source_type': 'received'})
    conn.commit()
    meta_object = types.SimpleNamespace(
        id='inventory_lock',
        relations=[types.SimpleNamespace(
            id='inventory_lock_to_serial', source_field='serial_id',
            target_object='serial_number', target_field='id')])

    def ctx_for(params):
        return GuardContext(
            object_id='inventory_lock', action='crud_create',
            params=params, old_data={}, data_source=ds,
            meta_object=meta_object,
            declaration={'params': {'relation_id': 'inventory_lock_to_serial'}})

    assert relation_target_exists(ctx_for({'serial_id': serial_id})).ok is True
    assert relation_target_exists(ctx_for({'serial_id': None})).ok is True
    failed = relation_target_exists(ctx_for({'serial_id': 99999}))
    assert failed.ok is False
    assert failed.field_name == 'serial_id'
    assert failed.rule == 'RELATION_TARGET_MISSING'
