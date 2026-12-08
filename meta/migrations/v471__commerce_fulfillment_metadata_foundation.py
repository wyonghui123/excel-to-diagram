"""v471 — 门店自提 / 配送时段 / 承运能力 / 组合品履约元数据地基

依据:
  docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md
  §2.7.21.9（D 表元数据落点） / §9.2.3（v471 净增量）

范围（仅元数据地基，服务层不动）:
  · item_structures           + bundle_fulfillment_policy / bundle_ship_mode
                                （默认 explode_only / ship_independent，存量零回填）
  · change_requests           + external_ref_no / external_status
                                （外部回执镜像，只读；不新增 cutoff_at）
  · deliveries                + delivery_slot_id（配送时段引用，可空）
  · delivery_slots            新表（门店 / 配送中心预约时段与容量）
  · fulfillment_pickups       新表（履约单 1:1 提货头）
  · fulfillment_pickup_lines  新表（多次部分提货核销流水）
  · carrier_capability        新表（承运商 × 服务等级能力配置，缺配置 fail-closed）
  · 枚举种子: bundle_fulfillment_policy / bundle_ship_mode /
    change_request_external_status / fulfillment_pickup_mode /
    fulfillment_pickup_status / carrier_capability_status
  · demand_object_type 追加 stock_display / stock_safety / quality_hold

幂等:
  · 加列前查 PRAGMA table_info；已存在跳过
  · CHECK 补齐走 rebuild_table_with_checks（值域一致时自动 no-op）
  · 建表 / 索引全部 IF NOT EXISTS；枚举按 (enum_type_id, code) 判存在
  · inventory_reservations.demand_object_type 只扩展枚举元数据，不重建 CHECK：
    运行时另有 work_order_component / wave_line 等值，重建 CHECK 会中断写入

回滚:
  删除本迁移新增的 4 张表与索引，并尽力删除新增列（SQLite >= 3.35；
  带 CHECK 的列若被约束引用会保留并打印提示），同时移除本迁移播种的枚举值。
"""
import sqlite3
from pathlib import Path

from meta.core.schema_generator import rebuild_table_with_checks

# ==================== 增量列 ====================

ITEM_STRUCTURE_COLUMNS = (
    ('bundle_fulfillment_policy', "VARCHAR(30) NOT NULL DEFAULT 'explode_only'"),
    ('bundle_ship_mode', "VARCHAR(20) NOT NULL DEFAULT 'ship_independent'"),
)

CHANGE_REQUEST_COLUMNS = (
    ('external_ref_no', 'VARCHAR(64)'),
    ('external_status', 'VARCHAR(20)'),
)

DELIVERY_COLUMNS = (
    ('delivery_slot_id', 'INTEGER'),
)

BUNDLE_FULFILLMENT_POLICY_VALUES = [
    'explode_only', 'pre_packed_or_explode', 'pre_packed_or_backorder',
]
BUNDLE_SHIP_MODE_VALUES = ['ship_independent', 'ship_together']
CHANGE_REQUEST_EXTERNAL_STATUS_VALUES = [
    'requested', 'accepted', 'completed', 'rejected', 'expired',
]
DEMAND_OBJECT_TYPE_NEW_VALUES = ['stock_display', 'stock_safety', 'quality_hold']
DEMAND_OBJECT_TYPE_ALL_VALUES = [
    'sales_order_line', 'project_task', 'work_order', 'service_order',
    'forecast',
] + DEMAND_OBJECT_TYPE_NEW_VALUES

# ==================== 新表 ====================

NEW_TABLES = (
    (
        'carrier_capability',
        """
        CREATE TABLE IF NOT EXISTS carrier_capability (
            created_by VARCHAR(200),
            updated_by VARCHAR(200),
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            carrier_name VARCHAR(80) NOT NULL,
            service_level VARCHAR(40) NOT NULL,
            capability VARCHAR(40) NOT NULL,
            effective_from DATETIME NOT NULL,
            effective_to DATETIME,
            status VARCHAR(20) NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'inactive')),
            created_at DATETIME,
            updated_at DATETIME,
            tenant_id INTEGER NOT NULL DEFAULT 1,
            uid TEXT(40)
        )
        """,
    ),
    (
        'delivery_slots',
        """
        CREATE TABLE IF NOT EXISTS delivery_slots (
            created_by VARCHAR(200),
            updated_by VARCHAR(200),
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            location_id INTEGER NOT NULL,
            window_start DATETIME NOT NULL,
            window_end DATETIME NOT NULL,
            capacity INTEGER NOT NULL DEFAULT 0,
            reserved_qty INTEGER NOT NULL DEFAULT 0,
            cutoff_at DATETIME,
            created_at DATETIME,
            updated_at DATETIME,
            tenant_id INTEGER NOT NULL DEFAULT 1,
            uid TEXT(40),
            FOREIGN KEY (location_id) REFERENCES locations(id)
        )
        """,
    ),
    (
        'fulfillment_pickups',
        """
        CREATE TABLE IF NOT EXISTS fulfillment_pickups (
            created_by VARCHAR(200),
            updated_by VARCHAR(200),
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fulfillment_order_id INTEGER NOT NULL,
            pickup_code VARCHAR(40) NOT NULL,
            pickup_mode VARCHAR(20) NOT NULL DEFAULT 'in_store'
                CHECK (pickup_mode IN ('in_store', 'curbside', 'locker')),
            pickup_location_id INTEGER,
            authorized_pickup_name VARCHAR(60),
            authorized_pickup_phone VARCHAR(30),
            ready_at DATETIME,
            pickup_expires_at DATETIME,
            picked_up_at DATETIME,
            pickup_operator_id VARCHAR(60),
            status VARCHAR(20) NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'ready', 'completed', 'expired', 'cancelled')),
            created_at DATETIME,
            updated_at DATETIME,
            tenant_id INTEGER NOT NULL DEFAULT 1,
            uid TEXT(40),
            UNIQUE (tenant_id, pickup_code),
            FOREIGN KEY (pickup_location_id) REFERENCES locations(id)
        )
        """,
    ),
    (
        'fulfillment_pickup_lines',
        """
        CREATE TABLE IF NOT EXISTS fulfillment_pickup_lines (
            created_by VARCHAR(200),
            updated_by VARCHAR(200),
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fulfillment_pickup_id INTEGER NOT NULL,
            fulfillment_line_id INTEGER NOT NULL,
            seq INTEGER NOT NULL DEFAULT 1,
            qty_picked REAL NOT NULL,
            picked_at DATETIME NOT NULL,
            operator_id VARCHAR(60),
            idempotency_key VARCHAR(80) NOT NULL,
            created_at DATETIME,
            tenant_id INTEGER NOT NULL DEFAULT 1,
            UNIQUE (tenant_id, idempotency_key),
            FOREIGN KEY (fulfillment_pickup_id) REFERENCES fulfillment_pickups(id),
            FOREIGN KEY (fulfillment_line_id) REFERENCES fulfillment_order_lines(id)
        )
        """,
    ),
)

NEW_INDEXES = (
    # carrier_capability
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_carrier_capability "
    "ON carrier_capability(tenant_id, carrier_name, service_level, capability, effective_from)",
    "CREATE INDEX IF NOT EXISTS idx_carrier_capability_window "
    "ON carrier_capability(status, effective_from, effective_to)",
    "CREATE INDEX IF NOT EXISTS idx_carrier_capability_tenant "
    "ON carrier_capability(tenant_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_carrier_capability_uid "
    "ON carrier_capability(uid)",
    # delivery_slots
    "CREATE INDEX IF NOT EXISTS idx_delivery_slots_location_id "
    "ON delivery_slots(location_id)",
    "CREATE INDEX IF NOT EXISTS idx_delivery_slots_location_window "
    "ON delivery_slots(location_id, window_start)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_slots_window "
    "ON delivery_slots(tenant_id, location_id, window_start, window_end)",
    "CREATE INDEX IF NOT EXISTS idx_delivery_slots_tenant "
    "ON delivery_slots(tenant_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_delivery_slots_uid "
    "ON delivery_slots(uid)",
    # fulfillment_pickups
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_fulfillment_pickups_order "
    "ON fulfillment_pickups(tenant_id, fulfillment_order_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_fulfillment_pickups_code "
    "ON fulfillment_pickups(tenant_id, pickup_code)",
    "CREATE INDEX IF NOT EXISTS idx_fulfillment_pickups_expiry "
    "ON fulfillment_pickups(status, pickup_expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_fulfillment_pickups_tenant "
    "ON fulfillment_pickups(tenant_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_fulfillment_pickups_uid "
    "ON fulfillment_pickups(uid)",
    # fulfillment_pickup_lines
    "CREATE INDEX IF NOT EXISTS idx_fulfillment_pickup_lines_fulfillment_pickup_id "
    "ON fulfillment_pickup_lines(fulfillment_pickup_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_fulfillment_pickup_lines_seq "
    "ON fulfillment_pickup_lines(tenant_id, fulfillment_pickup_id, fulfillment_line_id, seq)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_fulfillment_pickup_lines_idem "
    "ON fulfillment_pickup_lines(tenant_id, idempotency_key)",
    "CREATE INDEX IF NOT EXISTS idx_fulfillment_pickup_lines_picked_at "
    "ON fulfillment_pickup_lines(picked_at)",
    "CREATE INDEX IF NOT EXISTS idx_fulfillment_pickup_lines_tenant "
    "ON fulfillment_pickup_lines(tenant_id)",
)

# ==================== 枚举种子 ====================

#: (enum_type_id, 名称, 描述, [(code, 中文名, 英文名), ...])
ENUM_SEEDS = (
    ('bundle_fulfillment_policy', '组合品履约策略',
     '组合品的履约展开策略（仅展开子件 / 预包优先不足展开 / 预包优先不足缺货）',
     (('explode_only', '仅展开子件', 'Explode Only'),
      ('pre_packed_or_explode', '预包优先，不足展开', 'Pre-packed or Explode'),
      ('pre_packed_or_backorder', '预包优先，不足缺货', 'Pre-packed or Backorder'))),
    ('bundle_ship_mode', '组合品发运方式',
     '组合品发运方式（子件独立发运 / 整包同发）',
     (('ship_independent', '子件独立发运', 'Ship Independently'),
      ('ship_together', '整包同发', 'Ship Together'))),
    ('change_request_external_status', '变更单外部状态',
     '外部系统回执状态镜像（不参与主状态机）',
     (('requested', '已请求', 'Requested'),
      ('accepted', '已受理', 'Accepted'),
      ('completed', '已完成', 'Completed'),
      ('rejected', '已拒绝', 'Rejected'),
      ('expired', '已过期', 'Expired'))),
    ('fulfillment_pickup_mode', '提货形态',
     '门店自提形态（到店 / 车内取货 / 智能柜）',
     (('in_store', '到店提货', 'In Store'),
      ('curbside', '车内取货', 'Curbside'),
      ('locker', '智能柜', 'Locker'))),
    ('fulfillment_pickup_status', '提货单状态',
     '履约单提货头状态（待备货 / 待提货 / 已提货 / 已过期 / 已取消）',
     (('pending', '待备货', 'Pending'),
      ('ready', '待提货', 'Ready'),
      ('completed', '已提货', 'Completed'),
      ('expired', '已过期', 'Expired'),
      ('cancelled', '已取消', 'Cancelled'))),
    ('carrier_capability_status', '承运能力状态',
     '承运商能力配置状态（启用 / 停用）',
     (('active', '启用', 'Active'),
      ('inactive', '停用', 'Inactive'))),
)

#: demand_object_type 仅追加 3 个门店冻结口径值
DEMAND_OBJECT_TYPE_SEED = (
    'demand_object_type', '需求对象类型',
    '需求节点对象类型（门店陈列 / 安全库存 / 质量冻结）',
    (('stock_display', '陈列占用', 'Stock Display'),
     ('stock_safety', '安全库存', 'Stock Safety'),
     ('quality_hold', '质量冻结', 'Quality Hold')),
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
        print('[v471] DB 不存在: %s' % db_path)
        return False

    print('[v471] 开始: 门店自提 / 配送时段 / 承运能力 / 组合品履约元数据地基')

    # 1) 增量加列（需先提交，rebuild 使用独立 autocommit 连接）
    conn = sqlite3.connect(str(db_path))
    try:
        _add_columns(conn, 'item_structures', ITEM_STRUCTURE_COLUMNS)
        _add_columns(conn, 'change_requests', CHANGE_REQUEST_COLUMNS)
        _add_columns(conn, 'deliveries', DELIVERY_COLUMNS)
        conn.commit()
    except Exception as exc:
        conn.rollback()
        print('[v471] 加列失败: %s' % exc)
        raise
    finally:
        conn.close()

    # 2) 补齐列级 CHECK（新列默认值均在值域内；无实际变化时自动 no-op）
    if rebuild_table_with_checks(
            str(db_path), 'item_structures',
            {'bundle_fulfillment_policy': BUNDLE_FULFILLMENT_POLICY_VALUES,
             'bundle_ship_mode': BUNDLE_SHIP_MODE_VALUES}):
        print('  - [REBUILD] item_structures 已补 bundle_* CHECK')
    if rebuild_table_with_checks(
            str(db_path), 'change_requests',
            {'external_status': CHANGE_REQUEST_EXTERNAL_STATUS_VALUES}):
        print('  - [REBUILD] change_requests 已补 external_status CHECK')

    # 3) 新表 / 索引 / 枚举种子
    conn = sqlite3.connect(str(db_path))
    try:
        _create_tables(conn)
        for type_id, type_name, description, values in ENUM_SEEDS:
            _seed_enum(conn, type_id, type_name, description, values)
        _seed_enum(conn, *DEMAND_OBJECT_TYPE_SEED)
        conn.commit()
        print('[v471] 迁移提交完成')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v471] migrate 失败: %s' % exc)
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v471 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        problems = []
        for table, columns in (
                ('item_structures', ITEM_STRUCTURE_COLUMNS),
                ('change_requests', CHANGE_REQUEST_COLUMNS),
                ('deliveries', DELIVERY_COLUMNS)):
            if not _table_exists(conn, table):
                problems.append('缺表 %s' % table)
                continue
            have = _columns(conn, table)
            problems.extend('缺列 %s.%s' % (table, col)
                            for col, _ddl in columns if col not in have)
        for table, _ddl in NEW_TABLES:
            if not _table_exists(conn, table):
                problems.append('缺表 %s' % table)
        expected_enums = list(ENUM_SEEDS) + [DEMAND_OBJECT_TYPE_SEED]
        for type_id, _name, _desc, values in expected_enums:
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=?', (type_id,))}
            problems.extend('缺枚举值 %s.%s' % (type_id, code)
                            for code, _n, _e in values if code not in codes)
        if problems:
            print('[v471 verify] FAIL: %s' % '; '.join(problems))
            return False
        print('[v471 verify] OK: 3 张增量列 + 4 张新表 + 枚举种子已就位')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v471 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        # 先按依赖逆序删表（同时删索引）
        for table in ('fulfillment_pickup_lines', 'fulfillment_pickups',
                      'delivery_slots', 'carrier_capability'):
            if _table_exists(conn, table):
                conn.execute('DROP TABLE %s' % table)
                print('  - [DROP] %s' % table)
        # 再尽力删除新增列
        _drop_columns(conn, 'deliveries', DELIVERY_COLUMNS)
        _drop_columns(conn, 'change_requests', CHANGE_REQUEST_COLUMNS)
        _drop_columns(conn, 'item_structures', ITEM_STRUCTURE_COLUMNS)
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
        for code in DEMAND_OBJECT_TYPE_NEW_VALUES:
            conn.execute(
                'DELETE FROM enum_values WHERE enum_type_id=? AND code=?',
                ('demand_object_type', code))
        conn.commit()
        print('[v471 rollback] 完成')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v471 rollback] 失败: %s' % exc)
        raise
    finally:
        conn.close()