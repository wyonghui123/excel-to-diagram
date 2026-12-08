"""v477 — 订单行开票计划空表（T12 / S0）

依据:
  docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md
  §0.19 / §6.9（新对象 sales_order_billing_plan，挂订单行）
  §9.2 T12（S0：YAML + 空表，flag off）
  §6.9 末段（建表 + T13 迁移保留原 sales_order_schedules.id + 只读投影 billed_amount）

范围（仅空表，不改任何存量表 / 不搬数据）:
  · sales_order_billing_plans 新表（父级 order_line_id → sales_order_lines）
  · 索引: (tenant_id, order_line_id, plan_no) 唯一 / (billing_status, due_date) / tenant_id
  · 枚举种子: sales_order_billing_plan_billing_basis /
             sales_order_billing_plan_billing_status

S0 边界:
  · 不读不写 sales_order_schedules，不建兼容视图，不加服务层代码；
  · 是否启用由 flag（oms_split_billing）控制，默认 off，存量行为不变；
  · 数据搬迁 / 原 id 保留 / billed_amount 回填在 T13（历史代号 v472）完成。

幂等:
  · 建表 / 索引全部 IF NOT EXISTS；
  · 枚举按 (enum_type_id, code) 判存在后插入。

回滚:
  · 空表可直接 DROP（S0 无数据依赖）；
  · 同步删除本迁移播种的枚举值 / 类型。
"""
import sqlite3
from pathlib import Path

NEW_TABLES = (
    (
        'sales_order_billing_plans',
        """CREATE TABLE IF NOT EXISTS sales_order_billing_plans (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_line_id INTEGER NOT NULL,
    plan_no INTEGER NOT NULL,
    milestone_code VARCHAR(64),
    billing_basis VARCHAR(32) NOT NULL DEFAULT 'percent' CHECK (billing_basis IN ('percent', 'fixed_amount')),
    billing_percent REAL,
    billing_fixed_amount REAL,
    billing_amount REAL,
    due_date DATETIME NOT NULL,
    billing_status VARCHAR(16) NOT NULL DEFAULT 'planned' CHECK (billing_status IN ('planned', 'billed', 'cancelled')),
    billed_amount REAL NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (order_line_id) REFERENCES sales_order_lines(id)
)""",
    ),
)

NEW_INDEXES = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_sales_order_billing_plans_line_no '
    'ON sales_order_billing_plans(tenant_id, order_line_id, plan_no)',
    'CREATE INDEX IF NOT EXISTS idx_sales_order_billing_plans_status_due '
    'ON sales_order_billing_plans(billing_status, due_date)',
    'CREATE INDEX IF NOT EXISTS idx_sales_order_billing_plans_tenant '
    'ON sales_order_billing_plans(tenant_id)',
)

ENUM_SEEDS = (
    (
        'sales_order_billing_plan_billing_basis',
        '开票计划金额依据',
        '订单行开票计划的金额来源（按比例 / 固定金额）',
        (
            ('percent', '按比例', 'percent'),
            ('fixed_amount', '固定金额', 'fixed_amount'),
        ),
    ),
    (
        'sales_order_billing_plan_billing_status',
        '开票计划状态',
        '订单行开票计划状态（计划中 / 已开票 / 已取消）',
        (
            ('planned', '计划中', 'planned'),
            ('billed', '已开票', 'billed'),
            ('cancelled', '已取消', 'cancelled'),
        ),
    ),
)

REQUIRED_COLUMNS = (
    'id',
    'order_line_id',
    'plan_no',
    'milestone_code',
    'billing_basis',
    'billing_percent',
    'billing_fixed_amount',
    'billing_amount',
    'due_date',
    'billing_status',
    'billed_amount',
    'created_at',
    'updated_at',
    'tenant_id',
)


def _table_exists(conn, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _seed_enum(conn, type_id: str, type_name: str, description: str, values) -> None:
    if not (_table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values')):
        print('  - enum_types / enum_values 不存在, 跳过枚举种子')
        return
    exists = conn.execute(
        'SELECT 1 FROM enum_types WHERE id=?', (type_id,)).fetchone()
    if not exists:
        conn.execute(
            "INSERT INTO enum_types (id, name, category, mutability, "
            "dimension_schema, description, created_at) "
            "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
            (type_id, type_name, description))
        print('  - [NEW] 枚举类型 %s (%s)' % (type_id, type_name))
    row = conn.execute(
        'SELECT COALESCE(MAX(sort_order), 0) FROM enum_values WHERE enum_type_id=?',
        (type_id,)).fetchone()
    sort_order = row[0] if row else 0
    for code, value_name, name_en in values:
        if conn.execute(
                'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                (type_id, code)).fetchone():
            continue
        sort_order += 1
        conn.execute(
            "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
            "sort_order, is_active, is_system, created_at) "
            "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
            (type_id, code, value_name, name_en, sort_order))
        print('    - [NEW] 枚举值 %s.%s' % (type_id, code))


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v477] DB 不存在: %s' % db_path)
        return False

    print('[v477] 开始: 订单行开票计划空表（S0，不搬数据）')
    conn = sqlite3.connect(str(db_path))
    try:
        for table, ddl in NEW_TABLES:
            conn.execute(ddl)
            print('  = [TABLE] %s' % table)
        for sql in NEW_INDEXES:
            conn.execute(sql)
        print('  = [INDEX] 已确保 %d 条索引存在' % len(NEW_INDEXES))
        for type_id, type_name, description, values in ENUM_SEEDS:
            _seed_enum(conn, type_id, type_name, description, values)
        conn.commit()
        print('[v477] 迁移提交完成（空表，flag off）')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v477] migrate 失败: %s' % exc)
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v477 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        problems = []
        for table, _ddl in NEW_TABLES:
            if not _table_exists(conn, table):
                problems.append('缺表 %s' % table)
                continue
            have = _columns(conn, table)
            problems.extend('缺列 %s.%s' % (table, col)
                            for col in REQUIRED_COLUMNS if col not in have)
        for type_id, _name, _desc, values in ENUM_SEEDS:
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=?', (type_id,))}
            problems.extend('缺枚举值 %s.%s' % (type_id, code)
                            for code, _n, _e in values if code not in codes)
        if problems:
            print('[v477 verify] FAIL: %s' % '; '.join(problems))
            return False
        print('[v477 verify] OK: sales_order_billing_plans 空表 + 2 组枚举已就位')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v477 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        for table, _ddl in NEW_TABLES:
            rows = conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0] \
                if _table_exists(conn, table) else 0
            if rows:
                print('[v477 rollback] %s 非空（%d 行），S0 拒绝删除' % (table, rows))
                conn.rollback()
                return False
            if _table_exists(conn, table):
                conn.execute('DROP TABLE %s' % table)
                print('  - [DROP] %s' % table)
        for type_id, _name, _desc, values in ENUM_SEEDS:
            for code, _n, _e in values:
                conn.execute(
                    'DELETE FROM enum_values WHERE enum_type_id=? AND code=?',
                    (type_id, code))
            conn.execute(
                'DELETE FROM enum_types WHERE id=? AND NOT EXISTS '
                '(SELECT 1 FROM enum_values WHERE enum_type_id=?)',
                (type_id, type_id))
        conn.commit()
        print('[v477 rollback] 完成')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v477 rollback] 失败: %s' % exc)
        raise
    finally:
        conn.close()