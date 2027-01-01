# -*- coding: utf-8 -*-
"""供应商品类上线导入脚本（T4-2）：幂等、dry-run、回滚。"""
# ALLOW_SQLITE_SYNTAX: 夹具 DDL 保留 SQLite 建表语法，兼容连接在 PG 模式自动翻译
# ALLOW_RAW_SQL: 直接断言导入脚本的落库副作用（品类/物料组最小列桩）。

import csv
import json

import pytest

from meta.scripts.import_supplier_category_launch import (
    ASL_TEMPLATE_HEADERS,
    ImportAbort,
    SqliteDS,
    import_categories,
    import_item_groups,
    main,
    read_csv,
    rollback,
    write_asl_template,
)
from meta.tests.shared import crm_p0_support
from meta.tests.shared.schema_subset import create_tables

CATEGORY_HEADERS = ['code', 'name', 'parent_code', 'category_type',
                    'is_contract_required', 'is_temporary_vendor_allowed',
                    'description']
ITEM_HEADERS = ['item_group_code', 'supplier_category_code']


@pytest.fixture(autouse=True)
def _p2_relax_tenant_guard(monkeypatch):
    # 夹具表无 tenant_id，PG 模式放开严格租户守卫并注入默认租户上下文
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture()
def env():
    conn = crm_p0_support.new_connection()
    create_tables(conn, ['supplier_categories', 'item_groups'])
    ds = SqliteDS(conn)
    yield conn, ds
    conn.close()


def _rows(*items):
    return [dict(zip(CATEGORY_HEADERS, item)) for item in items]


def _count(ds, table):
    return int(ds.query('SELECT COUNT(*) AS cnt FROM %s' % table)[0]['cnt'])


def test_categories_import_builds_tree_and_is_idempotent(env):
    _, ds = env
    rows = _rows(
        ('IT', '信息技术', '', 'indirect', '', '', ''),
        ('HW', '硬件', 'IT', 'indirect', '1', '', ''),
        ('SRV', '服务器', 'HW', 'indirect', '', '0', ''),
    )

    manifest = import_categories(ds, CATEGORY_HEADERS, rows)
    assert len(manifest['created']) == 3
    paths = {row['code']: row['path'] for row in ds.query(
        'SELECT code, path FROM supplier_categories')}
    assert paths == {'IT': 'IT', 'HW': 'IT/HW', 'SRV': 'IT/HW/SRV'}

    again = import_categories(ds, CATEGORY_HEADERS, rows)
    assert again['created'] == []
    assert again['updated'] == []
    assert sorted(again['unchanged']) == ['HW', 'IT', 'SRV']
    assert _count(ds, 'supplier_categories') == 3


def test_categories_update_and_rollback_restore(env):
    _, ds = env
    import_categories(ds, CATEGORY_HEADERS, _rows(
        ('IT', '信息技术', '', 'indirect', '', '', ''),
        ('HW', '硬件', 'IT', 'indirect', '', '', ''),
        ('SRV', '服务器', 'HW', 'indirect', '', '', ''),
    ))

    manifest = import_categories(ds, CATEGORY_HEADERS, _rows(
        ('HW', '硬件设备', 'IT', 'indirect', '', '', ''),
        ('SRV', '服务器', 'IT', 'indirect', '', '', ''),
    ))
    assert len(manifest['updated']) == 2
    hw = ds.query("SELECT name FROM supplier_categories WHERE code = 'HW'")[0]
    assert hw['name'] == '硬件设备'
    srv = ds.query(
        "SELECT parent_id, path FROM supplier_categories WHERE code = 'SRV'")[0]
    it = ds.query("SELECT id FROM supplier_categories WHERE code = 'IT'")[0]
    assert srv['parent_id'] == it['id']
    assert srv['path'] == 'IT/SRV'

    summary = rollback(ds, manifest)
    assert summary['failed'] == []
    hw = ds.query("SELECT name FROM supplier_categories WHERE code = 'HW'")[0]
    srv = ds.query(
        "SELECT parent_id, path FROM supplier_categories WHERE code = 'SRV'")[0]
    hw_id = ds.query("SELECT id FROM supplier_categories WHERE code = 'HW'")[0]
    assert hw['name'] == '硬件'
    assert srv['parent_id'] == hw_id['id']
    assert srv['path'] == 'IT/HW/SRV'


def test_dry_run_writes_nothing(env):
    _, ds = env
    manifest = import_categories(ds, CATEGORY_HEADERS, _rows(
        ('IT', '信息技术', '', 'indirect', '', '', ''),
    ), dry_run=True)
    assert manifest['dry_run'] is True
    assert len(manifest['created']) == 1
    assert _count(ds, 'supplier_categories') == 0


def test_cycle_is_rejected_without_writes(env):
    _, ds = env
    with pytest.raises(ImportAbort) as excinfo:
        import_categories(ds, CATEGORY_HEADERS, _rows(
            ('A', '甲', 'B', 'direct', '', '', ''),
            ('B', '乙', 'A', 'direct', '', '', ''),
        ))
    assert '成环' in excinfo.value.errors[0]
    assert _count(ds, 'supplier_categories') == 0


def test_item_groups_import_and_validation(env):
    conn, ds = env
    import_categories(ds, CATEGORY_HEADERS, _rows(
        ('IT', '信息技术', '', 'indirect', '', '', ''),
        ('IT-OFF', '办公', 'IT', 'indirect', '', '', ''),
    ))
    conn.execute(
        "INSERT INTO item_groups (code, name, tenant_id) VALUES ('G01', '主机', 1)")
    conn.execute(
        "INSERT INTO item_groups (code, name, tenant_id) VALUES ('G02', '显示器', 1)")
    conn.commit()

    manifest = import_item_groups(ds, ITEM_HEADERS, [
        {'item_group_code': 'G01', 'supplier_category_code': 'IT'},
    ])
    assert len(manifest['updated']) == 1
    it_id = ds.query("SELECT id FROM supplier_categories WHERE code = 'IT'")[0]
    mapping = ds.query(
        "SELECT supplier_category_id FROM item_groups WHERE code = 'G01'")[0]
    assert mapping['supplier_category_id'] == it_id['id']

    again = import_item_groups(ds, ITEM_HEADERS, [
        {'item_group_code': 'G01', 'supplier_category_code': 'IT'},
    ])
    assert again['unchanged'] == ['G01']

    with pytest.raises(ImportAbort):
        import_item_groups(ds, ITEM_HEADERS, [
            {'item_group_code': 'G02', 'supplier_category_code': 'NOT-EXIST'},
        ])
    unmapped = ds.query(
        'SELECT supplier_category_id FROM item_groups WHERE code = ?', ['G02'])[0]
    assert unmapped['supplier_category_id'] is None


def test_rollback_removes_created_categories(env):
    _, ds = env
    manifest = import_categories(ds, CATEGORY_HEADERS, _rows(
        ('IT', '信息技术', '', 'indirect', '', '', ''),
        ('HW', '硬件', 'IT', 'indirect', '', '', ''),
    ))
    summary = rollback(ds, manifest)
    assert summary['failed'] == []
    assert sorted(summary['removed']) == ['HW', 'IT']
    assert _count(ds, 'supplier_categories') == 0


def test_asl_template_header(tmp_path):
    target = tmp_path / 'asl.csv'
    assert write_asl_template(str(target)) == str(target)
    with open(target, 'r', encoding='utf-8-sig', newline='') as handle:
        rows = list(csv.reader(handle))
    assert rows == [list(ASL_TEMPLATE_HEADERS)]


def test_cli_end_to_end_import_and_rollback(tmp_path, monkeypatch):
    from meta.scripts import import_supplier_category_launch as launch_mod
    from meta.tests import test_db_support as _tds

    db_path = tmp_path / 'launch.db'
    raw_conn = _tds.new_compat_conn('launch.db', tmp_path=tmp_path)
    create_tables(raw_conn, ['supplier_categories', 'item_groups'])
    raw_conn.commit()

    class _NoCloseConn:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def close(self):
            pass

    monkeypatch.setattr(
        launch_mod, '_open_ds',
        lambda _path: (_NoCloseConn(raw_conn), SqliteDS(raw_conn)))

    csv_path = tmp_path / 'categories.csv'
    with open(csv_path, 'w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.writer(handle)
        writer.writerow(CATEGORY_HEADERS)
        writer.writerow(['IT', '信息技术', '', 'indirect', '', '', ''])
    manifest_path = tmp_path / 'manifest.json'

    assert main(['--db', str(db_path), 'categories', '--file', str(csv_path),
                 '--manifest', str(manifest_path)]) == 0
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    assert len(manifest['created']) == 1

    assert main(['--db', str(db_path), 'rollback',
                 '--manifest', str(manifest_path)]) == 0
    count = raw_conn.execute(
        'SELECT COUNT(*) FROM supplier_categories').fetchone()[0]
    raw_conn.close()
    assert count == 0


def test_read_csv_skips_blank_rows(tmp_path):
    target = tmp_path / 'categories.csv'
    target.write_text(
        'code,name,parent_code,category_type,is_contract_required,'
        'is_temporary_vendor_allowed,description\n'
        'IT,信息技术,,,,,\n'
        ',,,,,,\n', encoding='utf-8-sig')
    headers, rows = read_csv(str(target))
    assert headers == CATEGORY_HEADERS
    assert rows == [{'code': 'IT', 'name': '信息技术', 'parent_code': '',
                     'category_type': '', 'is_contract_required': '',
                     'is_temporary_vendor_allowed': '', 'description': ''}]