# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 建表 / 视图 / 枚举与权限播种按平台既有口径直写 DDL 与播种表。
"""v570 —— 零售 R6：门店日结对账。

依据:
  docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.11 / §12.7.12
  · store_day_closes           日结头（门店 / 营业日 / 单状态机 / 四个汇总快照）
  · store_day_close_lines      日结行（逐 tender 期望 / 声明 / 差异，唯一快照）
  · 2 个 locked 枚举（YAML value_help + seed + DDL CHECK 三处一致，D-R33）
  · 3 个权限码（reconcile / close / approve_variance）
  · 控制参数 retail.cash_variance_threshold（默认 20，D-R28 / D-R66）
  · 2 个只读视图：v_retail_transaction_late_settlement（D-R55）/
    v_retail_day_close_payment_detail（D-R69）

口径:
  · 2 张表 DDL 与 meta/schemas/generated_schema.sql **逐字一致**（单一来源 =
    BO YAML + 生成器）；索引含生成器补的 tenant / uid / 外键索引；
  · 逐 tender 快照唯一落 store_day_close_lines（D-R58）；头不再存
    expected_by_tender / declared_by_tender / diff_by_tender / diff_total / is_locked；
  · 行不存 status（D-R72），tender_type 不生成 CHECK（值域只认 DB 枚举 tender_type，
    D-R70）；行集合 = 期望 ∪ 声明（D-R77）；
  · 视图不参与写路径；定义变更须 DROP + CREATE（本迁移幂等重建）。

幂等: CREATE TABLE / INDEX IF NOT EXISTS；枚举按 (enum_type_id, code) 判重；
      权限按 code 判重；参数按 (tenant_id, code) 更新 / 插入；视图 DROP + CREATE。
回滚: 删视图 + 删本迁移新增权限（无绑定时）+ 枚举 + 参数 + DROP 2 张表。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v570__retail_day_close'

TENANT_ID = 1

TABLE_HEAD = 'store_day_closes'
TABLE_LINE = 'store_day_close_lines'

PERMISSION_TABLE = 'permissions'
ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
PARAM_TABLE = 'control_parameter_defs'
PARAM_VALUE_TABLE = 'control_parameter_values'

VIEW_LATE = 'v_retail_transaction_late_settlement'
VIEW_DETAIL = 'v_retail_day_close_payment_detail'

#: 新增枚举（YAML value_help 引用；DDL CHECK 同值；D-R33）
NEW_ENUMS = (
    ('store_day_close_status', '门店日结状态', 'locked', (
        ('open', '待盘点', 'OPEN'),
        ('counting', '盘点中', 'COUNTING'),
        ('balanced', '已调平', 'BALANCED'),
        ('diff_pending', '差异待处理', 'DIFF_PENDING'),
        ('closed', '已关账', 'CLOSED'),
    )),
    ('store_day_close_diff_type', '门店日结差异类型', 'locked', (
        ('none', '无差异', 'NONE'),
        ('shortage', '短款', 'SHORTAGE'),
        ('overage', '长款', 'OVERAGE'),
        ('tender_mismatch', '支付方式串账', 'TENDER_MISMATCH'),
        ('other', '其他', 'OTHER'),
    )),
)

#: 权限播种：(code, name, resource_type)
PERMISSION_SEED = (
    ('retail:reconcile_day_close', '日结重算', 'retail'),
    ('retail:close_day', '门店关账', 'retail'),
    ('retail:approve_day_close_variance', '审批日结差异', 'retail'),
)

#: 控制参数播种：(code, name, domain, value_type, default_value, description)
PARAMS = (
    ('retail.cash_variance_threshold', '日结现金差异阈值', 'sales', 'number', '20',
     '现金差异超过该金额须差异任务审批完成才可关账（默认 20 元，D-R28 / D-R66）'),
)

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致
TABLE_SQLS = (
    """CREATE TABLE IF NOT EXISTS store_day_closes (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL,
    business_date DATETIME NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'counting', 'balanced', 'diff_pending', 'closed')),
    transaction_count INTEGER NOT NULL,
    sales_net_amount REAL NOT NULL,
    refund_amount REAL NOT NULL,
    discount_amount REAL NOT NULL,
    closed_by_employee_id INTEGER,
    closed_at DATETIME,
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id),
    FOREIGN KEY (closed_by_employee_id) REFERENCES employees(id)
)""",
    """CREATE TABLE IF NOT EXISTS store_day_close_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_day_close_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    tender_type VARCHAR(20) NOT NULL,
    expected_amount REAL NOT NULL,
    declared_amount REAL NOT NULL,
    diff_amount REAL,
    diff_type VARCHAR(20) NOT NULL DEFAULT 'none' CHECK (diff_type IN ('none', 'shortage', 'overage', 'tender_mismatch', 'other')),
    diff_reason TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_day_close_id) REFERENCES store_day_closes(id)
)""",
)

#: 与 generated_schema.sql 的索引段逐字一致（含生成器补的 tenant / uid / 外键索引）
INDEX_SQLS = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_store_day_close_store_date '
    'ON store_day_closes(tenant_id, store_id, business_date)',
    'CREATE INDEX IF NOT EXISTS ix_store_day_close_status '
    'ON store_day_closes(status)',
    'CREATE INDEX IF NOT EXISTS idx_store_day_closes_tenant '
    'ON store_day_closes(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_store_day_closes_uid '
    'ON store_day_closes(uid)',
    'CREATE INDEX IF NOT EXISTS idx_store_day_close_lines_store_day_close_id '
    'ON store_day_close_lines(store_day_close_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_store_day_close_line_tender '
    'ON store_day_close_lines(tenant_id, store_day_close_id, tender_type)',
    'CREATE INDEX IF NOT EXISTS ix_store_day_close_line_diff_type '
    'ON store_day_close_lines(diff_type)',
    'CREATE INDEX IF NOT EXISTS idx_store_day_close_lines_line_no '
    'ON store_day_close_lines(line_no)',
    'CREATE INDEX IF NOT EXISTS idx_store_day_close_lines_tenant '
    'ON store_day_close_lines(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_store_day_close_lines_uid '
    'ON store_day_close_lines(uid)',
)

#: 只读视图：迟到交易（D-R55）
VIEW_LATE_SQL = """
SELECT
    t.id                AS transaction_id,
    t.store_id          AS store_id,
    t.business_date     AS business_date,
    t.receipt_no        AS receipt_no,
    t.submitted_at      AS submitted_at,
    d.id                AS day_close_id,
    d.business_date     AS day_close_business_date,
    d.closed_at         AS closed_at,
    t.tenant_id         AS tenant_id
FROM retail_transactions t
JOIN store_day_closes d
  ON d.store_id = t.store_id
 AND d.status = 'closed'
 AND d.tenant_id = t.tenant_id
 AND (date(t.business_date) < date(d.business_date)
      OR (date(t.business_date) = date(d.business_date)
          AND t.submitted_at > d.closed_at))
WHERE t.status = 'posted'
""".strip()

#: 只读视图：日结 × tender × 支付行（D-R69）
VIEW_DETAIL_SQL = """
SELECT
    l.store_day_close_id    AS store_day_close_id,
    l.tender_type           AS tender_type,
    p.id                    AS payment_id,
    p.transaction_id        AS transaction_id,
    p.direction             AS direction,
    p.amount                AS amount,
    p.external_ref          AS external_ref,
    p.status                AS payment_status,
    t.receipt_no            AS receipt_no,
    t.business_date         AS business_date,
    t.occurred_at           AS occurred_at,
    t.rounding_amount       AS rounding_amount,
    t.net_amount            AS net_amount,
    t.status                AS transaction_status,
    t.posting_state         AS posting_state,
    l.expected_amount       AS expected_amount,
    l.declared_amount       AS declared_amount,
    l.diff_amount           AS diff_amount,
    l.diff_type             AS diff_type,
    l.tenant_id             AS tenant_id
FROM store_day_close_lines l
JOIN store_day_closes d
  ON d.id = l.store_day_close_id AND d.tenant_id = l.tenant_id
JOIN retail_transactions t
  ON t.store_id = d.store_id
 AND date(t.business_date) = date(d.business_date)
 AND t.status = 'posted'
 AND t.tenant_id = l.tenant_id
JOIN retail_payments p
  ON p.transaction_id = t.id
 AND p.tender_type = l.tender_type
 AND p.status = 'registered'
 AND p.tenant_id = l.tenant_id
""".strip()

REQUIRED_COLUMNS = {
    TABLE_HEAD: (
        'id', 'store_id', 'business_date', 'status', 'transaction_count',
        'sales_net_amount', 'refund_amount', 'discount_amount',
        'closed_by_employee_id', 'closed_at', 'note', 'tenant_id', 'uid',
    ),
    TABLE_LINE: (
        'id', 'store_day_close_id', 'line_no', 'tender_type',
        'expected_amount', 'declared_amount', 'diff_amount', 'diff_type',
        'diff_reason', 'tenant_id', 'uid',
    ),
}

REQUIRED_INDEXES = {
    TABLE_HEAD: (
        'uq_store_day_close_store_date', 'ix_store_day_close_status',
        'idx_store_day_closes_tenant', 'ux_store_day_closes_uid',
    ),
    TABLE_LINE: (
        'uq_store_day_close_line_tender', 'ix_store_day_close_line_diff_type',
        'idx_store_day_close_lines_tenant', 'ux_store_day_close_lines_uid',
    ),
}

_BINDING_TABLES = ('role_permissions', 'permission_set_permissions')


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone())


def _has_view(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='view' AND name=?",
        (name,)).fetchone())


def _column_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("{0}")'.format(table)).fetchall()]


def _index_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA index_list("{0}")'.format(table)).fetchall()]


def _do_tables(conn):
    for sql in TABLE_SQLS:
        conn.execute(sql)
    for sql in INDEX_SQLS:
        conn.execute(sql)
    print('  + CREATE TABLE 2 张（含 %d 条索引）' % len(INDEX_SQLS))


def _do_views(conn):
    for name, sql in ((VIEW_LATE, VIEW_LATE_SQL), (VIEW_DETAIL, VIEW_DETAIL_SQL)):
        conn.execute('DROP VIEW IF EXISTS %s' % name)
        conn.execute('CREATE VIEW %s AS\n%s' % (name, sql))
        print('  + CREATE VIEW %s' % name)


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
    _do_tables(conn)
    _do_enums(conn)
    _do_permissions(conn)
    _do_params(conn)
    _do_views(conn)
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v570] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v570] 开始: 零售 R6 门店日结对账')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v570] 迁移提交完成')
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
        problems = []
        for table, columns in REQUIRED_COLUMNS.items():
            if not _has_table(conn, table):
                problems.append('缺表 %s' % table)
                continue
            existing = set(_column_names(conn, table))
            missing = [c for c in columns if c not in existing]
            if missing:
                problems.append('%s 缺列: %s' % (table, ', '.join(missing)))
            indexes = set(_index_names(conn, table))
            missing_indexes = [name for name in REQUIRED_INDEXES.get(table, ())
                               if name not in indexes]
            if missing_indexes:
                problems.append('%s 缺索引: %s'
                                % (table, ', '.join(missing_indexes)))
        for name in (VIEW_LATE, VIEW_DETAIL):
            if not _has_view(conn, name):
                problems.append('缺视图 %s' % name)
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _, _, values in NEW_ENUMS:
                codes = {row[0] for row in conn.execute(
                    'SELECT code FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                    (enum_type_id,)).fetchall()}
                expected = {value[0] for value in values}
                if codes != expected:
                    problems.append('枚举 %s 值集漂移' % enum_type_id)
        if _has_table(conn, PERMISSION_TABLE):
            for code, _, _ in PERMISSION_SEED:
                if not conn.execute('SELECT 1 FROM %s WHERE code=?'
                                    % PERMISSION_TABLE, (code,)).fetchone():
                    problems.append('缺权限码: %s' % code)
        if _has_table(conn, PARAM_TABLE):
            for code, _, _, _, _, _ in PARAMS:
                if not conn.execute(
                        'SELECT 1 FROM %s WHERE tenant_id=? AND code=?'
                        % PARAM_TABLE, (TENANT_ID, code)).fetchone():
                    problems.append('缺控制参数: %s' % code)
        if problems:
            print('[v570 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v570 verify] OK: 2 张表 / 2 个枚举 / 3 个权限码 / 1 个参数 / 2 个视图')
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v570 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        for name in (VIEW_DETAIL, VIEW_LATE):
            conn.execute('DROP VIEW IF EXISTS %s' % name)
        for table in (TABLE_LINE, TABLE_HEAD):
            conn.execute('DROP TABLE IF EXISTS %s' % table)
        if _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _, _, _ in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE enum_type_id=?'
                             % ENUM_VALUE_TABLE, (enum_type_id,))
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _, _, _ in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE id=?'
                             % ENUM_TYPE_TABLE, (enum_type_id,))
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
        if _has_table(conn, PARAM_TABLE):
            for code, _, _, _, _, _ in PARAMS:
                row = conn.execute(
                    'SELECT id FROM %s WHERE tenant_id=? AND code=?'
                    % PARAM_TABLE, (TENANT_ID, code)).fetchone()
                if not row:
                    continue
                if _has_table(conn, PARAM_VALUE_TABLE):
                    conn.execute(
                        'DELETE FROM %s WHERE control_parameter_id=?'
                        % PARAM_VALUE_TABLE, (row[0],))
                conn.execute('DELETE FROM %s WHERE id=?' % PARAM_TABLE,
                             (row[0],))
        conn.commit()
        print('[v570 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
