"""v474 — 全渠道销售 / 退货换货 / 履约跟踪 / 库存配额元数据补齐

依据:
  docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md
  §9.2.3（v471 净增量余下批次，元数据层）

范围（仅元数据，服务层不动）:
  · sales_orders        + channel / order_source / source_order_no / source_order_id /
                          refund_mode / refund_channel / exchange_mode
                        + 部分唯一索引 uidx_sales_order_source_no
  · sales_order_lines   + qty_authorized / credit_action / inventory_disposition /
                          replacement_action
  · sales_order_schedules + promise_type；promised_date 放宽为可空；
                          delivered_qty 补声明（v160 已有列）
  · fulfillment_order_lines + schedule_line_id / allocated_available_qty + 索引
  · delivery_lines      + fulfillment_line_id + 部分索引
  · handling_units      + delivery_id / tracking_no / carrier_name
  · handling_unit_items + delivery_line_id + 部分索引
  · type_definitions.document_category 枚举追加 exchange（YAML 侧，无 DDL 变更）
  · inventory_allocation_rules  新表（渠道 / 品类 / 物料粒度配额规则）
  · inventory_quota_ledger      新表（配额占用流水，append-only）
  · 枚举种子 10 个（sales_order_channel / refund_mode / refund_channel /
    exchange_mode / line_credit_action / line_inventory_disposition /
    line_replacement_action / schedule_promise_type /
    allocation_rule_scope_level / quota_ledger_status）

幂等:
  · 加列前查 PRAGMA table_info；已存在跳过
  · CHECK 补齐 / promised_date 放宽走 rebuild_table_with_checks（一致时 no-op）
  · 建表 / 索引 / 触发器全部 IF NOT EXISTS；枚举按 (enum_type_id, code) 判存在

回滚:
  删除本迁移新增的 2 张表（含索引 / 触发器）与部分索引，尽力删除新增列
  （SQLite >= 3.35），并移除本迁移播种的枚举值。
  注意：sold_order_schedules.promised_date 的可空放宽不反向恢复 NOT NULL。
"""
import sqlite3
from pathlib import Path

from meta.core.schema_generator import rebuild_table_with_checks

# ==================== 增量列 ====================

SALES_ORDER_COLUMNS = (
    ('channel', 'VARCHAR(20)'),
    ('order_source', 'VARCHAR(40)'),
    ('source_order_no', 'VARCHAR(64)'),
    ('source_order_id', 'INTEGER'),
    ('refund_mode', 'VARCHAR(20)'),
    ('refund_channel', 'VARCHAR(30)'),
    ('exchange_mode', 'VARCHAR(20)'),
)

SALES_ORDER_LINE_COLUMNS = (
    ('qty_authorized', 'REAL'),
    ('credit_action', 'VARCHAR(20)'),
    ('inventory_disposition', 'VARCHAR(30)'),
    ('replacement_action', 'VARCHAR(20)'),
)

SALES_ORDER_SCHEDULE_COLUMNS = (
    ('promise_type', 'VARCHAR(20)'),
    ('delivered_qty', 'REAL NOT NULL DEFAULT 0'),
)

FULFILLMENT_ORDER_LINE_COLUMNS = (
    ('schedule_line_id', 'INTEGER'),
    ('allocated_available_qty', 'REAL'),
)

DELIVERY_LINE_COLUMNS = (
    ('fulfillment_line_id', 'INTEGER'),
)

HANDLING_UNIT_COLUMNS = (
    ('delivery_id', 'INTEGER'),
    ('tracking_no', 'VARCHAR(64)'),
    ('carrier_name', 'VARCHAR(80)'),
)

HANDLING_UNIT_ITEM_COLUMNS = (
    ('delivery_line_id', 'INTEGER'),
)

# ==================== 列级 CHECK ====================

SALES_ORDER_CHANNEL_VALUES = ['b2b', 'retail', 'ecommerce']
SALES_ORDER_REFUND_MODE_VALUES = ['physical', 'credit_only']
SALES_ORDER_REFUND_CHANNEL_VALUES = ['original_payment', 'store_credit', 'none']
SALES_ORDER_EXCHANGE_MODE_VALUES = ['advance', 'after_receipt']
SALES_ORDER_LINE_CREDIT_ACTION_VALUES = ['credit', 'no_credit']
SALES_ORDER_LINE_INVENTORY_DISPOSITION_VALUES = [
    'restock', 'scrap', 'repair', 'return_to_vendor', 'return_to_customer', 'none',
]
SALES_ORDER_LINE_REPLACEMENT_ACTION_VALUES = ['replace', 'none']
SALES_ORDER_SCHEDULE_PROMISE_TYPE_VALUES = ['stock', 'preorder', 'backorder']
INVENTORY_ALLOCATION_RULE_SCOPE_LEVEL_VALUES = ['item', 'category', 'channel']
INVENTORY_QUOTA_LEDGER_STATUS_VALUES = ['active', 'released', 'consumed']

# ==================== 新表 ====================

NEW_TABLES = (
    (
        'inventory_allocation_rules',
        """
        CREATE TABLE IF NOT EXISTS inventory_allocation_rules (
            created_by VARCHAR(200),
            updated_by VARCHAR(200),
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            channel VARCHAR(20) NOT NULL
                CHECK (channel IN ('b2b', 'retail', 'ecommerce')),
            scope_level VARCHAR(20) NOT NULL
                CHECK (scope_level IN ('item', 'category', 'channel')),
            scope_id INTEGER,
            location_group_id INTEGER,
            cap_qty REAL,
            used_qty REAL NOT NULL DEFAULT 0,
            priority INTEGER NOT NULL DEFAULT 100,
            valid_from DATETIME NOT NULL,
            valid_to DATETIME,
            created_at DATETIME,
            updated_at DATETIME,
            tenant_id INTEGER NOT NULL DEFAULT 1
        )
        """,
    ),
    (
        'inventory_quota_ledger',
        """
        CREATE TABLE IF NOT EXISTS inventory_quota_ledger (
            created_by VARCHAR(200),
            updated_by VARCHAR(200),
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rule_id INTEGER NOT NULL,
            schedule_id INTEGER,
            seq INTEGER NOT NULL,
            qty REAL NOT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'released', 'consumed')),
            expires_at DATETIME,
            created_at DATETIME,
            tenant_id INTEGER NOT NULL DEFAULT 1
        )
        """,
    ),
)

NEW_INDEXES = (
    # 销售订单：外部来源单号部分唯一
    "CREATE UNIQUE INDEX IF NOT EXISTS uidx_sales_order_source_no "
    "ON sales_orders(tenant_id, order_source, source_order_no) "
    "WHERE source_order_no IS NOT NULL",
    # 履约行：订单计划行引用
    "CREATE INDEX IF NOT EXISTS idx_fulfillment_order_line_schedule "
    "ON fulfillment_order_lines(schedule_line_id)",
    # 交付行：履约行引用（部分索引）
    "CREATE INDEX IF NOT EXISTS idx_delivery_line_fulfillment "
    "ON delivery_lines(fulfillment_line_id) "
    "WHERE fulfillment_line_id IS NOT NULL",
    # 容器内容：交付行引用（部分索引）
    "CREATE INDEX IF NOT EXISTS idx_hu_item_delivery_line "
    "ON handling_unit_items(delivery_line_id) "
    "WHERE delivery_line_id IS NOT NULL",
    # 库存分配规则
    "CREATE INDEX IF NOT EXISTS idx_inventory_allocation_rule_scope "
    "ON inventory_allocation_rules(channel, scope_level, scope_id)",
    "CREATE INDEX IF NOT EXISTS idx_inventory_allocation_rule_location_group "
    "ON inventory_allocation_rules(location_group_id) "
    "WHERE location_group_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_inventory_allocation_rules_tenant "
    "ON inventory_allocation_rules(tenant_id)",
    # 库存配额流水
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_inventory_quota_ledger_seq "
    "ON inventory_quota_ledger(tenant_id, rule_id, seq)",
    "CREATE INDEX IF NOT EXISTS idx_inventory_quota_ledger_schedule "
    "ON inventory_quota_ledger(rule_id, schedule_id)",
    "CREATE INDEX IF NOT EXISTS idx_inventory_quota_ledger_tenant "
    "ON inventory_quota_ledger(tenant_id)",
)

#: 配额流水 append-only：拦截 UPDATE / DELETE
APPEND_ONLY_TRIGGERS = (
    (
        'trg_inventory_quota_ledger_no_update',
        """
        CREATE TRIGGER IF NOT EXISTS trg_inventory_quota_ledger_no_update
        BEFORE UPDATE ON inventory_quota_ledger
        BEGIN
            SELECT RAISE(ABORT, 'inventory_quota_ledger is append-only');
        END
        """,
    ),
    (
        'trg_inventory_quota_ledger_no_delete',
        """
        CREATE TRIGGER IF NOT EXISTS trg_inventory_quota_ledger_no_delete
        BEFORE DELETE ON inventory_quota_ledger
        BEGIN
            SELECT RAISE(ABORT, 'inventory_quota_ledger is append-only');
        END
        """,
    ),
)

# ==================== 枚举种子 ====================

#: (enum_type_id, 名称, 描述, [(code, 中文名, 英文名), ...])
ENUM_SEEDS = (
    ('sales_order_channel', '销售渠道',
     '订单所属销售渠道（B2B / 门店零售 / 电商）',
     (('b2b', 'B2B', 'B2B'),
      ('retail', '门店零售', 'Retail'),
      ('ecommerce', '电商', 'E-commerce'))),
    ('sales_order_refund_mode', '退款形态',
     '退款是否物理收货（物理退货 / 仅信用）',
     (('physical', '物理退货', 'Physical'),
      ('credit_only', '仅信用', 'Credit Only'))),
    ('sales_order_refund_channel', '退款去向',
     '退款资金去向（原路退回 / 店铺信用 / 不退款）',
     (('original_payment', '原路退回', 'Original Payment'),
      ('store_credit', '店铺信用', 'Store Credit'),
      ('none', '不退款', 'None'))),
    ('sales_order_exchange_mode', '换货模式',
     '换货补发的发货时点（先发后收 / 先收后发）',
     (('advance', '先发后收', 'Advance'),
      ('after_receipt', '先收后发', 'After Receipt'))),
    ('sales_order_line_credit_action', '信用处理',
     '退款 / 信用处理动作（退款 / 不退款）',
     (('credit', '退款', 'Credit'),
      ('no_credit', '不退款', 'No Credit'))),
    ('sales_order_line_inventory_disposition', '库存处置',
     '退货入库后的库存处置（重上架 / 报废 / 维修 / 退供 / 退客 / 不处置）',
     (('restock', '重上架', 'Restock'),
      ('scrap', '报废', 'Scrap'),
      ('repair', '维修', 'Repair'),
      ('return_to_vendor', '退回供应商', 'Return to Vendor'),
      ('return_to_customer', '退回客户', 'Return to Customer'),
      ('none', '不处置', 'None'))),
    ('sales_order_line_replacement_action', '换货动作',
     '换货执行动作（补发换货 / 不换货）',
     (('replace', '补发换货', 'Replace'),
      ('none', '不换货', 'None'))),
    ('sales_order_schedule_promise_type', '承诺类型',
     '计划行的承诺性质（现货 / 预售 / 缺货补发）',
     (('stock', '现货承诺', 'Stock'),
      ('preorder', '预售承诺', 'Pre-order'),
      ('backorder', '缺货补发', 'Backorder'))),
    ('inventory_allocation_rule_scope_level', '配额作用层级',
     '库存配额规则的作用层级（物料 / 品类 / 渠道）',
     (('item', '物料', 'Item'),
      ('category', '品类', 'Category'),
      ('channel', '渠道', 'Channel'))),
    ('inventory_quota_ledger_status', '配额流水状态',
     '配额占用流水状态（占用中 / 已释放 / 已消耗）',
     (('active', '占用中', 'Active'),
      ('released', '已释放', 'Released'),
      ('consumed', '已消耗', 'Consumed'))),
)


def _table_exists(conn, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _add_columns(conn, table: str, columns) -> None:
    if not _table_exists(conn, table):
        print('  - %s 不存在, 跳过加列' % table)
        return
    have = _columns(conn, table)
    for column, ddl in columns:
        if column in have:
            print('  - [SKIP] %s.%s 已存在' % (table, column))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, ddl))
        print('  - [NEW] %s.%s' % (table, column))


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


def _create_tables(conn) -> None:
    for _table, ddl in NEW_TABLES:
        conn.execute(ddl)
        print('  = [TABLE] %s' % _table)
    for sql in NEW_INDEXES:
        conn.execute(sql)
    print('  = [INDEX] 已确保 %d 条索引存在' % len(NEW_INDEXES))
    for _name, sql in APPEND_ONLY_TRIGGERS:
        conn.execute(sql)
    print('  = [TRIGGER] 已确保 %d 条 append-only 触发器存在' % len(APPEND_ONLY_TRIGGERS))


def _drop_columns(conn, table: str, columns) -> None:
    if not _table_exists(conn, table):
        return
    have = _columns(conn, table)
    for column, _ddl in columns:
        if column not in have:
            continue
        try:
            conn.execute('ALTER TABLE %s DROP COLUMN %s' % (table, column))
            print('  - [DROP] %s.%s' % (table, column))
        except sqlite3.OperationalError as exc:
            print('  ! 无法删除 %s.%s（%s），保留' % (table, column, exc))


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v474] DB 不存在: %s' % db_path)
        return False

    print('[v474] 开始: 全渠道销售 / 退货换货 / 履约跟踪 / 库存配额元数据补齐')

    # 1) 增量加列（先提交，rebuild 使用独立 autocommit 连接）
    conn = sqlite3.connect(str(db_path))
    try:
        _add_columns(conn, 'sales_orders', SALES_ORDER_COLUMNS)
        _add_columns(conn, 'sales_order_lines', SALES_ORDER_LINE_COLUMNS)
        _add_columns(conn, 'sales_order_schedules', SALES_ORDER_SCHEDULE_COLUMNS)
        _add_columns(conn, 'fulfillment_order_lines', FULFILLMENT_ORDER_LINE_COLUMNS)
        _add_columns(conn, 'delivery_lines', DELIVERY_LINE_COLUMNS)
        _add_columns(conn, 'handling_units', HANDLING_UNIT_COLUMNS)
        _add_columns(conn, 'handling_unit_items', HANDLING_UNIT_ITEM_COLUMNS)
        conn.commit()
    except Exception as exc:
        conn.rollback()
        print('[v474] 加列失败: %s' % exc)
        raise
    finally:
        conn.close()

    # 2) 补齐列级 CHECK（新列默认值均在值域内；无实际变化时自动 no-op）
    if rebuild_table_with_checks(
            str(db_path), 'sales_orders',
            {'channel': SALES_ORDER_CHANNEL_VALUES,
             'refund_mode': SALES_ORDER_REFUND_MODE_VALUES,
             'refund_channel': SALES_ORDER_REFUND_CHANNEL_VALUES,
             'exchange_mode': SALES_ORDER_EXCHANGE_MODE_VALUES}):
        print('  - [REBUILD] sales_orders 已补渠道 / 退款 / 换货 CHECK')
    if rebuild_table_with_checks(
            str(db_path), 'sales_order_lines',
            {'credit_action': SALES_ORDER_LINE_CREDIT_ACTION_VALUES,
             'inventory_disposition': SALES_ORDER_LINE_INVENTORY_DISPOSITION_VALUES,
             'replacement_action': SALES_ORDER_LINE_REPLACEMENT_ACTION_VALUES}):
        print('  - [REBUILD] sales_order_lines 已补退货 / 换货 CHECK')
    if rebuild_table_with_checks(
            str(db_path), 'sales_order_schedules',
            {'promise_type': SALES_ORDER_SCHEDULE_PROMISE_TYPE_VALUES},
            nullable_columns=['promised_date']):
        print('  - [REBUILD] sales_order_schedules 已补 promise_type CHECK / 放宽 promised_date')

    # 3) 新表 / 索引 / 触发器 / 枚举种子
    conn = sqlite3.connect(str(db_path))
    try:
        _create_tables(conn)
        for type_id, type_name, description, values in ENUM_SEEDS:
            _seed_enum(conn, type_id, type_name, description, values)
        conn.commit()
        print('[v474] 迁移提交完成')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v474] migrate 失败: %s' % exc)
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v474 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        problems = []
        for table, columns in (
                ('sales_orders', SALES_ORDER_COLUMNS),
                ('sales_order_lines', SALES_ORDER_LINE_COLUMNS),
                ('sales_order_schedules', SALES_ORDER_SCHEDULE_COLUMNS),
                ('fulfillment_order_lines', FULFILLMENT_ORDER_LINE_COLUMNS),
                ('delivery_lines', DELIVERY_LINE_COLUMNS),
                ('handling_units', HANDLING_UNIT_COLUMNS),
                ('handling_unit_items', HANDLING_UNIT_ITEM_COLUMNS)):
            if not _table_exists(conn, table):
                problems.append('缺表 %s' % table)
                continue
            have = _columns(conn, table)
            problems.extend('缺列 %s.%s' % (table, col)
                            for col, _ddl in columns if col not in have)
        for table, _ddl in NEW_TABLES:
            if not _table_exists(conn, table):
                problems.append('缺表 %s' % table)
        # promised_date 必须已放宽为可空
        if _table_exists(conn, 'sales_order_schedules'):
            info = {row[1]: row for row in conn.execute(
                'PRAGMA table_info(sales_order_schedules)')}
            if info.get('promised_date') and info['promised_date'][3]:
                problems.append('sales_order_schedules.promised_date 仍为 NOT NULL')
        expected_enums = list(ENUM_SEEDS)
        for type_id, _name, _desc, values in expected_enums:
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=?', (type_id,))}
            problems.extend('缺枚举值 %s.%s' % (type_id, code)
                            for code, _n, _e in values if code not in codes)
        if problems:
            print('[v474 verify] FAIL: %s' % '; '.join(problems))
            return False
        print('[v474 verify] OK: 7 张增量列 + 2 张新表 + 10 组枚举种子已就位')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v474 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        # 先删触发器与新表（索引随表删除）
        for name, _sql in APPEND_ONLY_TRIGGERS:
            conn.execute('DROP TRIGGER IF EXISTS %s' % name)
        for table, _ddl in reversed(NEW_TABLES):
            if _table_exists(conn, table):
                conn.execute('DROP TABLE %s' % table)
                print('  - [DROP] %s' % table)
        # 再删部分索引（引用新增列）
        for index in ('uidx_sales_order_source_no',
                      'idx_fulfillment_order_line_schedule',
                      'idx_delivery_line_fulfillment',
                      'idx_hu_item_delivery_line'):
            conn.execute('DROP INDEX IF EXISTS %s' % index)
        # 尽力删除新增列
        _drop_columns(conn, 'handling_unit_items', HANDLING_UNIT_ITEM_COLUMNS)
        _drop_columns(conn, 'handling_units', HANDLING_UNIT_COLUMNS)
        _drop_columns(conn, 'delivery_lines', DELIVERY_LINE_COLUMNS)
        _drop_columns(conn, 'fulfillment_order_lines', FULFILLMENT_ORDER_LINE_COLUMNS)
        _drop_columns(conn, 'sales_order_schedules', SALES_ORDER_SCHEDULE_COLUMNS)
        _drop_columns(conn, 'sales_order_lines', SALES_ORDER_LINE_COLUMNS)
        _drop_columns(conn, 'sales_orders', SALES_ORDER_COLUMNS)
        # 移除枚举种子（先值后类型）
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
        print('[v474 rollback] 完成（promised_date 的可空放宽不反向恢复）')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v474 rollback] 失败: %s' % exc)
        raise
    finally:
        conn.close()