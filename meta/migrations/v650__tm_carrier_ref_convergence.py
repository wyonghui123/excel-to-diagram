# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移对象（生产不执行 down migration）。
"""v615：承运商身份收敛（carrier_id 列 + 按名称/party 精确回填 + 能力唯一键迁移）。

依据：docs/specs/spec-tm-masterdata-followup-2026-12-18.md MD-T3
覆盖表：
  · carrier_capability.carrier_id + 唯一索引切换到 (tenant_id, carrier_id, ...)
  · freight_orders.carrier_id
  · transport_handovers.actual_carrier_id
  · deliveries.carrier_id（shipments / transfer_shipments 视图重建）
回填口径：逐表按 tenant 精确匹配，能唯一命中 carriers（name 或 party_id）才回填；
          回填不改快照名；不唯一 / 不匹配保持 NULL；不覆盖既有值。
"""
import sqlite3
import sys
from pathlib import Path

import yaml

from meta.migrations._migration_schema import (
    all_trigger_sqls,
    has_table,
    has_view,
    index_names,
    rebuild_sqlite_table,
    table_columns,
    table_info_dict,
    trigger_exists,
)

MIGRATION_NAME = 'v650__tm_carrier_ref_convergence'
MARKER = 'migration:v615'

COLUMN_ADDITIONS = (
    ('carrier_capability', 'carrier_id'),
    ('freight_orders', 'carrier_id'),
    ('transport_handovers', 'actual_carrier_id'),
    ('deliveries', 'carrier_id'),
)

NEW_INDEXES = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_carrier_capability_carrier '
    'ON carrier_capability(tenant_id, carrier_id, service_level, capability, '
    'effective_from)',
    'CREATE INDEX IF NOT EXISTS idx_carrier_capability_name '
    'ON carrier_capability(carrier_name, service_level)',
    'CREATE INDEX IF NOT EXISTS idx_freight_order_carrier '
    'ON freight_orders(carrier_id)',
    'CREATE INDEX IF NOT EXISTS idx_delivery_carrier '
    'ON deliveries(carrier_id)',
)

OLD_UNIQUE_INDEX = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_carrier_capability '
    'ON carrier_capability(tenant_id, carrier_name, service_level, capability, '
    'effective_from)')


def _schema_dir() -> Path:
    return Path(__file__).resolve().parents[1] / 'schemas'


def _recreate_view(conn, schema_file: str, view_name: str) -> None:
    yaml_path = _schema_dir() / schema_file
    if not yaml_path.exists():
        return
    data = yaml.safe_load(yaml_path.read_text(encoding='utf-8')) or {}
    definition = str(data.get('view_definition') or '').strip()
    if not definition:
        return
    try:
        if has_view(conn, view_name):
            conn.execute('DROP VIEW IF EXISTS "%s"' % view_name)
        conn.execute('CREATE VIEW "%s" AS %s' % (view_name, definition))
        print('  - [VIEW] 重建 %s' % view_name)
    except Exception as exc:  # noqa: BLE001 - 精简夹具缺依赖表时跳过
        print('  - [SKIP] 重建视图 %s 失败: %s' % (view_name, exc))


def _unique_maps(conn):
    """返回 (name_map, party_map)：key=(tenant_id, 名称/party) -> carrier id（仅唯一）。"""
    name_map = {}
    party_map = {}
    if not has_table(conn, 'carriers'):
        return name_map, party_map
    cols = set(table_columns(conn, 'carriers'))
    tenant_expr = 'tenant_id' if 'tenant_id' in cols else '1'
    if 'name' in cols:
        active_clause = ("AND status = 'active'" if 'status' in cols else '')
        rows = conn.execute(
            'SELECT %s, TRIM(name), COUNT(*), MIN(id) FROM carriers '
            "WHERE name IS NOT NULL AND TRIM(name) <> '' %s "
            'GROUP BY %s, TRIM(name)'
            % (tenant_expr, active_clause, tenant_expr)).fetchall()
        for tenant_id, name, count, min_id in rows:
            if int(count or 0) == 1:
                name_map[(str(tenant_id), str(name))] = min_id
    if 'party_id' in cols:
        rows = conn.execute(
            'SELECT %s, party_id, COUNT(*), MIN(id) FROM carriers '
            'WHERE party_id IS NOT NULL GROUP BY %s, party_id'
            % (tenant_expr, tenant_expr)).fetchall()
        for tenant_id, party_id, count, min_id in rows:
            if int(count or 0) == 1:
                party_map[(str(tenant_id), str(party_id))] = min_id
    return name_map, party_map


def _backfill_table(conn, table: str, id_column: str,
                    name_column: str = '', party_column: str = '',
                    sync_name: bool = False) -> int:
    if not has_table(conn, table):
        return 0
    cols = set(table_columns(conn, table))
    if id_column not in cols:
        return 0
    name_map, party_map = _unique_maps(conn)
    if not name_map and not party_map:
        return 0
    has_tenant = 'tenant_id' in cols
    select_cols = ['id', id_column]
    if has_tenant:
        select_cols.append('tenant_id')
    if name_column and name_column in cols:
        select_cols.append(name_column)
    if party_column and party_column in cols:
        select_cols.append(party_column)
    rows = conn.execute(
        'SELECT %s FROM %s WHERE %s IS NULL'
        % (', '.join(select_cols), table, id_column)).fetchall()
    names = list(select_cols)
    updated = 0
    for raw in rows:
        row = dict(zip(names, raw))
        tenant_key = str(row.get('tenant_id') if has_tenant else 1)
        carrier_id = None
        if party_column and party_column in cols:
            party_value = row.get(party_column)
            if party_value not in (None, ''):
                carrier_id = party_map.get((tenant_key, str(party_value)))
        if carrier_id is None and name_column and name_column in cols:
            name_value = row.get(name_column)
            if name_value not in (None, ''):
                carrier_id = name_map.get((tenant_key, str(name_value).strip()))
        if carrier_id is None:
            continue
        if sync_name and name_column and name_column in cols:
            carrier_row = conn.execute(
                'SELECT name FROM carriers WHERE id = ?', (carrier_id,)).fetchone()
            if carrier_row and carrier_row[0]:
                conn.execute(
                    'UPDATE %s SET %s = ?, %s = ? WHERE id = ?'
                    % (table, id_column, name_column),
                    (carrier_id, carrier_row[0], row.get('id')))
                updated += 1
                continue
        conn.execute(
            'UPDATE %s SET %s = ? WHERE id = ?' % (table, id_column),
            (carrier_id, row.get('id')))
        updated += 1
    return updated


CARRIER_CAPABILITY_DDL = """CREATE TABLE __TABLE__ (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    carrier_id INTEGER,
    carrier_name VARCHAR(80),
    service_level VARCHAR(40) NOT NULL,
    capability VARCHAR(40) NOT NULL,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (carrier_id) REFERENCES carriers(id)
)"""


def _normalize_carrier_capability(conn):
    if not has_table(conn, 'carrier_capability'):
        return
    info = table_info_dict(conn, 'carrier_capability')
    if not info.get('carrier_name', {}).get('notnull'):
        return
    if rebuild_sqlite_table(conn, 'carrier_capability', CARRIER_CAPABILITY_DDL):
        print('  - [REBUILD] carrier_capability 对齐 carrier_name 可空定义')


def migrate_conn(conn: sqlite3.Connection) -> bool:
    for table, column in COLUMN_ADDITIONS:
        if not has_table(conn, table):
            print('  - [SKIP] 缺表 %s' % table)
            continue
        cols = set(table_columns(conn, table))
        if column in cols:
            print('  - [SKIP] %s.%s 已存在' % (table, column))
        else:
            conn.execute('ALTER TABLE %s ADD COLUMN %s INTEGER'
                         % (table, column))
            print('  - [ADD] %s.%s' % (table, column))

    updated = 0
    updated += _backfill_table(
        conn, 'carrier_capability', 'carrier_id', 'carrier_name',
        sync_name=True)
    updated += _backfill_table(
        conn, 'freight_orders', 'carrier_id',
        'carrier_name', 'carrier_party_id')
    updated += _backfill_table(
        conn, 'transport_handovers', 'actual_carrier_id',
        '', 'actual_carrier_party_id')
    updated += _backfill_table(
        conn, 'deliveries', 'carrier_id', 'carrier_name')

    if isinstance(conn, sqlite3.Connection):
        _normalize_carrier_capability(conn)

    if has_table(conn, 'carrier_capability'):
        try:
            conn.execute('DROP INDEX IF EXISTS uq_carrier_capability')
        except Exception as exc:  # noqa: BLE001
            print('  - [SKIP] 删除旧索引失败: %s' % exc)
        for statement in NEW_INDEXES:
            table_name = statement.split(' ON ')[1].split('(')[0].strip()
            if not has_table(conn, table_name):
                continue
            try:
                conn.execute(statement)
            except Exception as exc:  # noqa: BLE001
                print('  - [SKIP] 创建索引失败: %s' % exc)

    triggers_before = all_trigger_sqls(conn)
    _recreate_view(conn, 'shipment.yaml', 'shipments')
    _recreate_view(conn, 'transfer_shipment.yaml', 'transfer_shipments')
    if isinstance(conn, sqlite3.Connection):
        from meta.migrations.v182__time_entry_labor_view import (
            create_views as _create_labor_views,
        )
        _create_labor_views(conn)
    for trigger_name, trigger_sql in triggers_before:
        if not trigger_exists(conn, trigger_name):
            conn.execute(trigger_sql)
    if isinstance(conn, sqlite3.Connection) and has_view(conn, 'shipment_lines'):
        from meta.migrations.v508__transport_fulfillment_alignment import (
            LINE_DELETE_TRIGGER, LINE_INSERT_TRIGGER, LINE_UPDATE_TRIGGER,
        )
        for trigger_name, trigger_sql in (
                ('shipment_lines_ins', LINE_INSERT_TRIGGER),
                ('shipment_lines_upd', LINE_UPDATE_TRIGGER),
                ('shipment_lines_del', LINE_DELETE_TRIGGER)):
            if not trigger_exists(conn, trigger_name):
                conn.execute(trigger_sql)
    print('  - [v615] 回填 carrier_id 行数 %d' % updated)
    return True


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v615] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v615] 开始: 承运商身份收敛')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v615] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn: sqlite3.Connection) -> bool:
    problems = []
    for table, column in COLUMN_ADDITIONS:
        if not has_table(conn, table):
            continue
        cols = set(table_columns(conn, table))
        if column not in cols:
            problems.append('缺列 %s.%s' % (table, column))

    if has_table(conn, 'carriers'):
        carrier_ids = {str(row[0]) for row in conn.execute(
            'SELECT id FROM carriers').fetchall()}
        for table, column in COLUMN_ADDITIONS:
            if not has_table(conn, table):
                continue
            cols = set(table_columns(conn, table))
            if column not in cols:
                continue
            bad = conn.execute(
                'SELECT COUNT(*) FROM %s WHERE %s IS NOT NULL AND '
                'CAST(%s AS TEXT) NOT IN (%s)'
                % (table, column, column,
                   ', '.join("'%s'" % cid.replace("'", "''")
                             for cid in carrier_ids) or "''")).fetchone()[0]
            if int(bad or 0) > 0:
                problems.append('%s.%s 存在 %d 条无效承运商引用'
                                % (table, column, bad))

    # 可匹配行不应残留空 carrier_id
    name_map, party_map = _unique_maps(conn)
    targets = (
        ('carrier_capability', 'carrier_id', 'carrier_name', ''),
        ('freight_orders', 'carrier_id', 'carrier_name', 'carrier_party_id'),
        ('transport_handovers', 'actual_carrier_id', '',
         'actual_carrier_party_id'),
        ('deliveries', 'carrier_id', 'carrier_name', ''),
    )
    for table, id_column, name_column, party_column in targets:
        if not has_table(conn, table):
            continue
        cols = set(table_columns(conn, table))
        if id_column not in cols:
            continue
        select_cols = ['id']
        if 'tenant_id' in cols:
            select_cols.append('tenant_id')
        if name_column and name_column in cols:
            select_cols.append(name_column)
        if party_column and party_column in cols:
            select_cols.append(party_column)
        rows = conn.execute(
            'SELECT %s FROM %s WHERE %s IS NULL'
            % (', '.join(select_cols), table, id_column)).fetchall()
        names = list(select_cols)
        unresolved = 0
        for raw in rows:
            row = dict(zip(names, raw))
            tenant_key = str(row.get('tenant_id') or 1)
            match = None
            if party_column and row.get(party_column) not in (None, ''):
                match = party_map.get((tenant_key, str(row.get(party_column))))
            if match is None and name_column \
                    and row.get(name_column) not in (None, ''):
                match = name_map.get(
                    (tenant_key, str(row.get(name_column)).strip()))
            if match is not None:
                unresolved += 1
        if unresolved:
            problems.append('%s 仍有 %d 条可匹配行未回填 %s'
                            % (table, unresolved, id_column))

    if has_table(conn, 'carrier_capability'):
        indexes = set(index_names(conn, 'carrier_capability'))
        if 'uq_carrier_capability_carrier' not in indexes:
            problems.append('缺少唯一索引 uq_carrier_capability_carrier')

    if problems:
        print('[v615 verify] FAIL: ' + '；'.join(problems[:8]))
        return False
    print('[v615 verify] OK: carrier_id 列/回填/索引')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def _rollback_conn(conn: sqlite3.Connection) -> bool:
    """回滚：只删本迁移创建的索引（保留新增列与回填数据）。

    这些表是 C 类业务表，无 created_by 无法区分回填值与用户后续写入，
    盲删列会丢数据；策略与 spec MD-T3 总契约一致。
    """
    for name in ('uq_carrier_capability_carrier',
                 'idx_carrier_capability_name',
                 'idx_freight_order_carrier',
                 'idx_delivery_carrier'):
        try:
            conn.execute('DROP INDEX IF EXISTS %s' % name)
        except Exception:  # noqa: BLE001
            pass
    if has_table(conn, 'carrier_capability'):
        try:
            conn.execute(OLD_UNIQUE_INDEX)
        except Exception:  # noqa: BLE001
            pass
    return True


def rollback(target) -> bool:
    conn = None
    close_after = False
    if isinstance(target, sqlite3.Connection):
        conn = target
    else:
        path = Path(target)
        if not path.exists():
            print('[v615 rollback] DB 不存在')
            return False
        conn = sqlite3.connect(str(path), timeout=60)
        close_after = True
    try:
        print('[v615] 开始回滚: 承运商身份收敛')
        if close_after:
            conn.execute('BEGIN IMMEDIATE')
        _rollback_conn(conn)
        if close_after:
            conn.commit()
        print('[v615 rollback] 完成')
        return True
    except Exception:
        if conn is not None and close_after:
            conn.rollback()
        raise
    finally:
        if close_after and conn is not None:
            conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


if __name__ == '__main__':  # coverage: no cover
    if len(sys.argv) >= 2:
        print(migrate(sys.argv[1]))
