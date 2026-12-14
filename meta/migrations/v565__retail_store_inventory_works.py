# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 建表 / 加列 / 权限与参数播种迁移按平台既有口径直写 DDL 与播种表。
"""v565 —— 零售 R2：门店库存作业。

依据:
  docs/specs/spec-retail-module-scope-2026-12-13.md §12.1（R2）
  · store_receipt_notes      门店收货确认（薄，挂 receipt；1 张新表）
  · transfer_orders 扩列     source（manual / replenishment）+ replenishment_request_no
                             （门店要货复用调拨单，不建新单据类型，§4.4.13）
  · permissions 播种         9 个 R1 权限码 + 1 个 R2 权限码（retail:post_receipt_note）
  · control_parameter_defs   2 条门店补货开关（§4.4.11，不建门店策略表）

迁移号说明: spec 原写 v562，但 v562–v564 已被 HCM 招聘占用（并行批次），
  按 §12.1 注「若被并行占用则顺延」改为 v565，R3–R6 顺延为 v566–v569。

口径:
  · store_receipt_notes DDL 与 meta/schemas/generated_schema.sql **逐字一致**
    （单一来源 = BO YAML + 生成器）；唯一键 receipt_id 由 YAML indexes 生成
    uq_store_receipt_notes_receipt（tenant_id, receipt_id）；
  · dispute_task_id 为 VARCHAR(200)：tasks.id 是字符串主键，不另存整数代理键；
  · 收货数量事实仍在 receipts / receipt_lines，本表只存店侧确认与差异；
  · transfer_orders.source 只影响报表归集与自动生成入口，不改变单据语义；
  · 控制参数 domain 只能取 control_parameter_defs 既有域，故两条参数落
    `inventory` 域（不重建该表；参数 code 保持 retail.* 命名）。

幂等: CREATE TABLE / INDEX IF NOT EXISTS；加列先查 PRAGMA；权限按 code 判重；
      参数按 (tenant_id, code) 判重并回写定义。
回滚: 删本迁移新增参数与权限（无绑定时）+ 删 2 个新列 + DROP store_receipt_notes。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v565__retail_store_inventory_works'

TENANT_ID = 1

TABLE_NOTE = 'store_receipt_notes'
TABLE_TRANSFER = 'transfer_orders'
PERMISSION_TABLE = 'permissions'
PARAM_TABLE = 'control_parameter_defs'
PARAM_VALUE_TABLE = 'control_parameter_values'
ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'

#: 新增枚举：transfer_orders.source 走 DB 枚举（YAML value_help 引用；D-R33）
NEW_ENUMS = (
    ('transfer_order_source', '调拨单来源', 'locked', (
        ('manual', '人工', 'MANUAL'),
        ('replenishment', '自动补货', 'REPLENISHMENT'),
    )),
)

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致（YAML: store_receipt_notes.yaml）
TABLE_NOTE_SQL = """CREATE TABLE IF NOT EXISTS store_receipt_notes (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_id INTEGER NOT NULL,
    store_id INTEGER NOT NULL,
    received_by_employee_id INTEGER NOT NULL,
    received_at DATETIME NOT NULL,
    variance_qty REAL NOT NULL DEFAULT 0,
    variance_amount REAL NOT NULL DEFAULT 0,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'confirmed', 'disputed')),
    dispute_task_id VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id),
    FOREIGN KEY (received_by_employee_id) REFERENCES employees(id),
    FOREIGN KEY (dispute_task_id) REFERENCES tasks(id)
)"""

#: 与 generated_schema.sql 的索引段逐字一致（生成器已补 tenant / uid / received_at）
INDEX_SQLS = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_store_receipt_notes_receipt '
    'ON store_receipt_notes(tenant_id, receipt_id)',
    'CREATE INDEX IF NOT EXISTS ix_store_receipt_notes_store_status '
    'ON store_receipt_notes(store_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_store_receipt_notes_received_at '
    'ON store_receipt_notes(received_at)',
    'CREATE INDEX IF NOT EXISTS idx_store_receipt_notes_tenant '
    'ON store_receipt_notes(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_store_receipt_notes_uid '
    'ON store_receipt_notes(uid)',
)

#: transfer_orders 扩列：(列名, 声明)。声明与 generated_schema.sql 逐字一致。
COLUMN_ADDS = (
    ('source',
     "VARCHAR(20) NOT NULL DEFAULT 'manual' "
     "CHECK (source IN ('manual', 'replenishment'))"),
    ('replenishment_request_no', 'VARCHAR(40)'),
)

#: 权限播种：(code, name, resource_type)。9 个 R1 动作码（R1.5 只落 YAML）
#: + 1 个 R2 收货确认码。
PERMISSION_SEED = (
    ('retail:open_shift', '开班', 'retail'),
    ('retail:suspend_shift', '挂起班次', 'retail'),
    ('retail:resume_shift', '恢复班次', 'retail'),
    ('retail:blind_close_shift', '盲关班次', 'retail'),
    ('retail:close_shift', '关账班次', 'retail'),
    ('retail:void_shift', '作废班次', 'retail'),
    ('retail:add_declaration', '追加班次声明', 'retail'),
    ('retail:open_drawer', '开钱箱', 'retail'),
    ('retail:close_drawer', '关钱箱', 'retail'),
    ('retail:post_receipt_note', '店侧收货确认', 'retail'),
)

#: 控制参数播种：(code, name, domain, value_type, default_value, description)
PARAMS = (
    ('retail.restock_lead_days', '补货提前期（天）', 'inventory', 'number', '1',
     '门店补货提前期（天）；参与要货建议与自动补货（spec-retail §4.4.11）'),
    ('retail.auto_replenish', '自动补货', 'inventory', 'bool', 'false',
     '是否允许自动生成要货（transfer_orders.source=replenishment）（spec-retail §4.4.11）'),
)

REQUIRED_COLUMNS = (
    'id', 'receipt_id', 'store_id', 'received_by_employee_id', 'received_at',
    'variance_qty', 'variance_amount', 'status', 'dispute_task_id',
    'tenant_id', 'uid',
)
REQUIRED_TRANSFER_COLUMNS = ('source', 'replenishment_request_no')
REQUIRED_INDEXES = (
    'uq_store_receipt_notes_receipt', 'ix_store_receipt_notes_store_status',
)

_BINDING_TABLES = ('role_permissions', 'permission_set_permissions')


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone())


def _column_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("{0}")'.format(table)).fetchall()]


def _index_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA index_list("{0}")'.format(table)).fetchall()]


def _do_columns(conn):
    if not _has_table(conn, TABLE_TRANSFER):
        print('  - [SKIP] %s 不存在，跳过扩列' % TABLE_TRANSFER)
        return
    existing = set(_column_names(conn, TABLE_TRANSFER))
    for column, declaration in COLUMN_ADDS:
        if column in existing:
            print('  - [SKIP] %s.%s 已存在' % (TABLE_TRANSFER, column))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s'
                     % (TABLE_TRANSFER, column, declaration))
        print('  + ALTER %s ADD COLUMN %s' % (TABLE_TRANSFER, column))


def _do_enums(conn):
    if not (_has_table(conn, ENUM_TYPE_TABLE)
            and _has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在，跳过枚举播种')
        return
    for enum_type_id, enum_type_name, mutability, values in NEW_ENUMS:
        if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s' % enum_type_id)
        else:
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, '
                'dimension_schema, description, created_at) '
                "VALUES (?, ?, 'business', ?, NULL, ?, datetime('now'))"
                % ENUM_TYPE_TABLE,
                (enum_type_id, enum_type_name, mutability, enum_type_name))
            print('  + INSERT enum_type %s' % enum_type_id)
        row = conn.execute(
            'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
            % ENUM_VALUE_TABLE, (enum_type_id,)).fetchone()
        sort_order = int(row[0] or 0)
        for code, name, name_en in values:
            if conn.execute(
                    'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                    % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
                print('  - [SKIP] enum_value %s.%s' % (enum_type_id, code))
                continue
            sort_order += 1
            conn.execute(
                'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
                "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, "
                "datetime('now'))" % ENUM_VALUE_TABLE,
                (enum_type_id, code, name, name_en, sort_order))
            print('  + INSERT enum_value %s.%s' % (enum_type_id, code))


def _do_permissions(conn):
    if not _has_table(conn, PERMISSION_TABLE):
        print('  - [SKIP] %s 不存在，跳过权限播种' % PERMISSION_TABLE)
        return
    columns = set(_column_names(conn, PERMISSION_TABLE))
    for code, name, resource_type in PERMISSION_SEED:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                        (code,)).fetchone():
            print('  - [SKIP] 权限 %s' % code)
            continue
        values = {'code': code, 'name': name, 'resource_type': resource_type,
                  'action': code.split(':', 1)[1]}
        insert_cols = [c for c in ('code', 'name', 'resource_type', 'action')
                       if c in columns]
        conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (PERMISSION_TABLE, ', '.join(insert_cols),
               ', '.join('?' for _ in insert_cols)),
            [values[c] for c in insert_cols])
        print('  + INSERT 权限 %s' % code)


def _do_params(conn):
    if not _has_table(conn, PARAM_TABLE):
        print('  - [SKIP] %s 不存在，跳过参数播种' % PARAM_TABLE)
        return
    for code, name, domain, value_type, default_value, description in PARAMS:
        row = conn.execute(
            'SELECT id FROM %s WHERE tenant_id=? AND code=?' % PARAM_TABLE,
            (TENANT_ID, code)).fetchone()
        if row:
            conn.execute(
                'UPDATE %s SET name=?, domain=?, value_type=?, default_value=?, '
                "status='active', description=? WHERE id=?" % PARAM_TABLE,
                (name, domain, value_type, default_value, description, row[0]))
            print('  - [SKIP] 参数 %s 已存在（已对齐定义）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, domain, value_type, default_value, '
            "status, description, tenant_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, datetime('now'))"
            % PARAM_TABLE,
            (code, name, domain, value_type, default_value, description,
             TENANT_ID))
        print('  + INSERT 参数 %s' % code)


def migrate_conn(conn):
    conn.execute(TABLE_NOTE_SQL)
    for sql in INDEX_SQLS:
        conn.execute(sql)
    print('  + CREATE TABLE %s（含 %d 条索引）' % (TABLE_NOTE, len(INDEX_SQLS)))
    _do_columns(conn)
    _do_enums(conn)
    _do_permissions(conn)
    _do_params(conn)
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v565] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v565] 开始: 零售 R2 门店库存作业')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v565] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        if not _has_table(conn, TABLE_NOTE):
            print('[v565 verify] [SKIP] %s 不存在（快照库走 schema 建表）' % TABLE_NOTE)
            return True
        problems = []
        columns = set(_column_names(conn, TABLE_NOTE))
        missing = [c for c in REQUIRED_COLUMNS if c not in columns]
        if missing:
            problems.append('%s 缺列: %s' % (TABLE_NOTE, ', '.join(missing)))
        indexes = set(_index_names(conn, TABLE_NOTE))
        miss_idx = [i for i in REQUIRED_INDEXES if i not in indexes]
        if miss_idx:
            problems.append('%s 缺索引: %s' % (TABLE_NOTE, ', '.join(miss_idx)))
        if _has_table(conn, TABLE_TRANSFER):
            transfer_columns = set(_column_names(conn, TABLE_TRANSFER))
            missing = [c for c in REQUIRED_TRANSFER_COLUMNS
                       if c not in transfer_columns]
            if missing:
                problems.append('%s 缺列: %s'
                                % (TABLE_TRANSFER, ', '.join(missing)))
        if _has_table(conn, PERMISSION_TABLE):
            for code, _, _ in PERMISSION_SEED:
                if not conn.execute('SELECT 1 FROM %s WHERE code=?'
                                    % PERMISSION_TABLE, (code,)).fetchone():
                    problems.append('缺权限码: %s' % code)
        if _has_table(conn, PARAM_TABLE):
            for code, _, _, _, _, _ in PARAMS:
                if not conn.execute(
                        'SELECT 1 FROM %s WHERE code=?' % PARAM_TABLE,
                        (code,)).fetchone():
                    problems.append('缺控制参数: %s' % code)
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _, _, values in NEW_ENUMS:
                codes = {row[0] for row in conn.execute(
                    'SELECT code FROM %s WHERE enum_type_id=?'
                    % ENUM_VALUE_TABLE, (enum_type_id,)).fetchall()}
                miss = [v[0] for v in values if v[0] not in codes]
                if miss:
                    problems.append('枚举 %s 缺值: %s'
                                    % (enum_type_id, ', '.join(miss)))
        if problems:
            print('[v565 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v565 verify] OK: store_receipt_notes / 扩列 / 权限 / 参数')
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v565 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('DROP TABLE IF EXISTS %s' % TABLE_NOTE)
        if _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _, _, _ in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE enum_type_id=?'
                             % ENUM_VALUE_TABLE, (enum_type_id,))
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _, _, _ in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE id=?'
                             % ENUM_TYPE_TABLE, (enum_type_id,))
        if _has_table(conn, PARAM_TABLE):
            for code, _, _, _, _, _ in PARAMS:
                row = conn.execute(
                    'SELECT id FROM %s WHERE code=?' % PARAM_TABLE,
                    (code,)).fetchone()
                if not row:
                    continue
                if _has_table(conn, PARAM_VALUE_TABLE):
                    conn.execute(
                        'DELETE FROM %s WHERE control_parameter_id=?'
                        % PARAM_VALUE_TABLE, (row[0],))
                conn.execute('DELETE FROM %s WHERE id=?' % PARAM_TABLE,
                             (row[0],))
        if _has_table(conn, PERMISSION_TABLE):
            for code, _, _ in PERMISSION_SEED:
                row = conn.execute('SELECT id FROM %s WHERE code=?'
                                   % PERMISSION_TABLE, (code,)).fetchone()
                if not row:
                    continue
                bound = False
                for table in _BINDING_TABLES:
                    if not _has_table(conn, table):
                        continue
                    if conn.execute('SELECT 1 FROM %s WHERE permission_id=? '
                                    'LIMIT 1' % table, (row[0],)).fetchone():
                        bound = True
                        break
                if bound:
                    print('  - [KEEP] %s 已有角色绑定，保留' % code)
                    continue
                conn.execute('DELETE FROM %s WHERE id=?' % PERMISSION_TABLE,
                             (row[0],))
        if _has_table(conn, TABLE_TRANSFER):
            existing = set(_column_names(conn, TABLE_TRANSFER))
            for column, _ in COLUMN_ADDS:
                if column not in existing:
                    continue
                try:
                    conn.execute('ALTER TABLE %s DROP COLUMN %s'
                                 % (TABLE_TRANSFER, column))
                except sqlite3.OperationalError:
                    print('  - [KEEP] %s.%s 无法删除（SQLite 版本）'
                          % (TABLE_TRANSFER, column))
        conn.commit()
        print('[v565 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback
