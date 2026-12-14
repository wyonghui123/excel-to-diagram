# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 建表 / 枚举与权限播种 / 门店价种子按平台既有口径直写 DDL 与播种表。
"""v566 —— 零售 R3：价格与促销。

依据:
  docs/specs/spec-retail-module-scope-2026-12-13.md §12.1（R3）/ §12.7.7
  · promotions                促销活动头（时间窗 / 渠道 / 状态）
  · promotion_rules           促销规则（声明式条件与优惠、版本、优先级）
  · promotion_scopes          促销适用范围（scope_ref 唯一真源 + 派生回填列）
  · store_stock_clearances    门店日清单（一店一营业日一张）
  · store_stock_clearance_lines 日清行（清零 / 报损 / 折价档位）
  · pricing 种子              factor_catalog(location) + key_schema(store_item)
                              + lookup_sequence(LK_STORE_ITEM)，幂等
  · 权限播种                  3 个 R3 权限码（发布 / 撤销 / 执行日清）

口径:
  · 5 张表 DDL 与 meta/schemas/generated_schema.sql **逐字一致**（单一来源 =
    BO YAML + 生成器）；
  · 门店价不建表（D-R36）：rate_record.keys={location_id,item_id} +
    key_schema(store_item)；取价仍走 pricing_determination，
    LK_STORE_ITEM 只让「门店价优先、缺失回落基础价」可配；
  · 售价与促销互不双写：促销只在 pricing_determination 出的基础价上叠加（D-R37）；
  · 7 个枚举与 YAML value_help、DDL CHECK 三处一致（D-R33）；
  · 清货价格落促销实例、清货库存落 inventory_adjustment（D-R40 / D-R41），
    本迁移不建第二套价格表或库存表。

幂等: CREATE TABLE / INDEX IF NOT EXISTS；枚举按 (enum_type_id, code) 判重；
      权限按 code 判重；pricing 种子按自然键判重（factor: object_type+field_id，
      key_schema / lookup_sequence: code）。
回滚: 删本迁移新增种子（lookup_sequence / key_schema / factor_catalog）+
      权限（无绑定时）+ 枚举 + DROP 5 张表。
"""

import json
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v566__retail_pricing_promotion'

TENANT_ID = 1

TABLE_PROMOTION = 'promotions'
TABLE_RULE = 'promotion_rules'
TABLE_SCOPE = 'promotion_scopes'
TABLE_CLEARANCE = 'store_stock_clearances'
TABLE_CLEARANCE_LINE = 'store_stock_clearance_lines'

FACTOR_TABLE = 'factor_catalogs'
KEY_SCHEMA_TABLE = 'key_schemas'
LOOKUP_SEQUENCE_TABLE = 'lookup_sequences'
PERMISSION_TABLE = 'permissions'
ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'

#: 新增枚举（YAML value_help 引用；DDL CHECK 同值；D-R33）
NEW_ENUMS = (
    ('promotion_channel', '促销适用渠道', 'locked', (
        ('all', '全渠道', 'ALL'),
        ('pos', '门店 POS', 'POS'),
        ('online_pickup', '线上自提', 'ONLINE_PICKUP'),
        ('marketplace', '平台外卖', 'MARKETPLACE'),
    )),
    ('promotion_status', '促销活动状态', 'locked', (
        ('draft', '草稿', 'DRAFT'),
        ('approved', '已审批', 'APPROVED'),
        ('active', '生效中', 'ACTIVE'),
        ('expired', '已过期', 'EXPIRED'),
        ('revoked', '已撤销', 'REVOKED'),
    )),
    ('promotion_rule_type', '促销规则类型', 'locked', (
        ('amount_off', '满减', 'AMOUNT_OFF'),
        ('percent_off', '折扣', 'PERCENT_OFF'),
        ('buy_x_get_y', '买赠', 'BUY_X_GET_Y'),
        ('nth_discount', '第 N 件优惠', 'NTH_DISCOUNT'),
        ('bundle_price', '组合价', 'BUNDLE_PRICE'),
        ('time_window_discount', '时段折价', 'TIME_WINDOW_DISCOUNT'),
        ('member_price', '会员价', 'MEMBER_PRICE'),
    )),
    ('promotion_concurrency_mode', '促销并发模式', 'locked', (
        ('exclusive', '排他', 'EXCLUSIVE'),
        ('best_price', '择优', 'BEST_PRICE'),
    )),
    ('promotion_scope_type', '促销范围类型', 'locked', (
        ('store', '门店', 'STORE'),
        ('store_group', '门店分组', 'STORE_GROUP'),
        ('store_type', '门店类型', 'STORE_TYPE'),
        ('item', '商品', 'ITEM'),
        ('item_group', '商品组', 'ITEM_GROUP'),
        ('category', '品类', 'CATEGORY'),
        ('member_tier', '会员等级', 'MEMBER_TIER'),
    )),
    ('store_stock_clearance_status', '门店日清状态', 'locked', (
        ('draft', '草稿', 'DRAFT'),
        ('approved', '已审批', 'APPROVED'),
        ('executed', '已执行', 'EXECUTED'),
        ('cancelled', '已取消', 'CANCELLED'),
    )),
    ('store_clearance_disposal_mode', '日清废弃方式', 'locked', (
        ('discard', '直接丢弃', 'DISCARD'),
        ('staff_meal', '员工餐', 'STAFF_MEAL'),
        ('transfer', '转赠 / 调拨', 'TRANSFER'),
    )),
)

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致
TABLE_SQLS = (
    """CREATE TABLE IF NOT EXISTS promotions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(200) NOT NULL,
    channel VARCHAR(20) NOT NULL DEFAULT 'all' CHECK (channel IN ('all', 'pos', 'online_pickup', 'marketplace')),
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'active', 'expired', 'revoked')),
    valid_from DATETIME NOT NULL,
    valid_to DATETIME NOT NULL,
    approval_request_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (approval_request_id) REFERENCES process_instances(id)
)""",
    """CREATE TABLE IF NOT EXISTS promotion_rules (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    promotion_id INTEGER NOT NULL,
    type VARCHAR(30) NOT NULL CHECK (type IN ('amount_off', 'percent_off', 'buy_x_get_y', 'nth_discount', 'bundle_price', 'time_window_discount', 'member_price')),
    concurrency_mode VARCHAR(20) NOT NULL DEFAULT 'exclusive' CHECK (concurrency_mode IN ('exclusive', 'best_price')),
    priority INTEGER NOT NULL DEFAULT 100,
    condition TEXT,
    benefit TEXT NOT NULL,
    params_schema_version VARCHAR(20) NOT NULL DEFAULT 'v1',
    version INTEGER NOT NULL DEFAULT 1,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (promotion_id) REFERENCES promotions(id)
)""",
    """CREATE TABLE IF NOT EXISTS promotion_scopes (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    promotion_id INTEGER NOT NULL,
    scope_type VARCHAR(20) NOT NULL CHECK (scope_type IN ('store', 'store_group', 'store_type', 'item', 'item_group', 'category', 'member_tier')),
    scope_ref VARCHAR(64) NOT NULL,
    store_id INTEGER,
    item_id INTEGER,
    item_group_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (promotion_id) REFERENCES promotions(id),
    FOREIGN KEY (store_id) REFERENCES locations(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (item_group_id) REFERENCES item_groups(id)
)""",
    """CREATE TABLE IF NOT EXISTS store_stock_clearances (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL,
    business_date DATETIME NOT NULL,
    cutoff_time VARCHAR(8) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'executed', 'cancelled')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id)
)""",
    """CREATE TABLE IF NOT EXISTS store_stock_clearance_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_stock_clearance_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    batch_id INTEGER,
    qty_before REAL NOT NULL,
    qty_cleared REAL NOT NULL DEFAULT 0,
    qty_damaged REAL NOT NULL DEFAULT 0,
    disposal_mode VARCHAR(20) CHECK (disposal_mode IN ('discard', 'staff_meal', 'transfer')),
    discount_tiers TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_stock_clearance_id) REFERENCES store_stock_clearances(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (batch_id) REFERENCES batches(id)
)""",
)

#: 与 generated_schema.sql 的索引段逐字一致（含生成器补的 tenant / uid / 外键索引）
INDEX_SQLS = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_promotions_code '
    'ON promotions(tenant_id, code)',
    'CREATE INDEX IF NOT EXISTS ix_promotions_status_window '
    'ON promotions(status, valid_from, valid_to)',
    'CREATE INDEX IF NOT EXISTS idx_promotions_tenant '
    'ON promotions(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_promotions_uid '
    'ON promotions(uid)',
    'CREATE INDEX IF NOT EXISTS idx_promotion_rules_promotion_id '
    'ON promotion_rules(promotion_id)',
    'CREATE INDEX IF NOT EXISTS ix_promotion_rules_promotion_priority '
    'ON promotion_rules(promotion_id, priority)',
    'CREATE INDEX IF NOT EXISTS ix_promotion_rules_type '
    'ON promotion_rules(type)',
    'CREATE INDEX IF NOT EXISTS idx_promotion_rules_tenant '
    'ON promotion_rules(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_promotion_rules_uid '
    'ON promotion_rules(uid)',
    'CREATE INDEX IF NOT EXISTS idx_promotion_scopes_promotion_id '
    'ON promotion_scopes(promotion_id)',
    'CREATE INDEX IF NOT EXISTS idx_promotion_scopes_item_id '
    'ON promotion_scopes(item_id)',
    'CREATE INDEX IF NOT EXISTS idx_promotion_scopes_item_group_id '
    'ON promotion_scopes(item_group_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_promotion_scopes_scope '
    'ON promotion_scopes(tenant_id, promotion_id, scope_type, scope_ref)',
    'CREATE INDEX IF NOT EXISTS ix_promotion_scopes_store_promotion '
    'ON promotion_scopes(store_id, promotion_id)',
    'CREATE INDEX IF NOT EXISTS idx_promotion_scopes_tenant '
    'ON promotion_scopes(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_promotion_scopes_uid '
    'ON promotion_scopes(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_store_stock_clearances_store_date '
    'ON store_stock_clearances(tenant_id, store_id, business_date)',
    'CREATE INDEX IF NOT EXISTS ix_store_stock_clearances_status_date '
    'ON store_stock_clearances(status, business_date)',
    'CREATE INDEX IF NOT EXISTS idx_store_stock_clearances_tenant '
    'ON store_stock_clearances(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_store_stock_clearances_uid '
    'ON store_stock_clearances(uid)',
    'CREATE INDEX IF NOT EXISTS '
    'idx_store_stock_clearance_lines_store_stock_clearance_id '
    'ON store_stock_clearance_lines(store_stock_clearance_id)',
    'CREATE INDEX IF NOT EXISTS idx_store_stock_clearance_lines_batch_id '
    'ON store_stock_clearance_lines(batch_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_store_stock_clearance_lines_line '
    'ON store_stock_clearance_lines(tenant_id, store_stock_clearance_id, line_no)',
    'CREATE INDEX IF NOT EXISTS ix_store_stock_clearance_lines_item '
    'ON store_stock_clearance_lines(item_id)',
    'CREATE INDEX IF NOT EXISTS idx_store_stock_clearance_lines_tenant '
    'ON store_stock_clearance_lines(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_store_stock_clearance_lines_uid '
    'ON store_stock_clearance_lines(uid)',
)

#: 权限播种：(code, name, resource_type)
PERMISSION_SEED = (
    ('retail:publish_promotion', '发布促销', 'retail'),
    ('retail:revoke_promotion', '撤销促销', 'retail'),
    ('retail:apply_clearance', '执行日清', 'retail'),
)

#: 门店价种子（D-R36）：factor_catalog 的 location 因子
FACTOR_SEED = (
    ('location', 'location_id', 'master', 1,
     '门店：门店价匹配维度（rate_record.keys={location_id,item_id}）'),
)

#: key_schema：门店 × 物料（D-R19 / §4.4.10）
KEY_SCHEMA_SEED = (
    ('store_item', '门店 × 物料匹配键', ['location_id', 'item_id'],
     '按门店 + 物料匹配门店价（rate_record.keys={location_id,item_id}）'),
)

#: lookup_sequence：门店价优先、缺失回落基础价（(key_schema code, seq)）
LOOKUP_SEQUENCE_SEED = (
    ('LK_STORE_ITEM', '门店价查找序列', (('store_item', 10), ('KS_ITEM', 20)),
     '先按门店 × 物料取门店价，未命中回落物料基础价（门店价下线回落）'),
)

REQUIRED_COLUMNS = {
    TABLE_PROMOTION: (
        'id', 'code', 'name', 'channel', 'status', 'valid_from', 'valid_to',
        'approval_request_id', 'tenant_id', 'uid',
    ),
    TABLE_RULE: (
        'id', 'promotion_id', 'type', 'concurrency_mode', 'priority',
        'condition', 'benefit', 'params_schema_version', 'version',
        'tenant_id', 'uid',
    ),
    TABLE_SCOPE: (
        'id', 'promotion_id', 'scope_type', 'scope_ref', 'store_id',
        'item_id', 'item_group_id', 'tenant_id', 'uid',
    ),
    TABLE_CLEARANCE: (
        'id', 'store_id', 'business_date', 'cutoff_time', 'status',
        'tenant_id', 'uid',
    ),
    TABLE_CLEARANCE_LINE: (
        'id', 'store_stock_clearance_id', 'line_no', 'item_id', 'batch_id',
        'qty_before', 'qty_cleared', 'qty_damaged', 'disposal_mode',
        'discount_tiers', 'tenant_id', 'uid',
    ),
}

REQUIRED_INDEXES = {
    TABLE_PROMOTION: (
        'uq_promotions_code', 'ix_promotions_status_window', 'ux_promotions_uid',
    ),
    TABLE_RULE: (
        'ix_promotion_rules_promotion_priority', 'ix_promotion_rules_type',
        'ux_promotion_rules_uid',
    ),
    TABLE_SCOPE: (
        'uq_promotion_scopes_scope', 'ix_promotion_scopes_store_promotion',
        'ux_promotion_scopes_uid',
    ),
    TABLE_CLEARANCE: (
        'uq_store_stock_clearances_store_date',
        'ix_store_stock_clearances_status_date',
        'ux_store_stock_clearances_uid',
    ),
    TABLE_CLEARANCE_LINE: (
        'uq_store_stock_clearance_lines_line',
        'ix_store_stock_clearance_lines_item',
        'ux_store_stock_clearance_lines_uid',
    ),
}

SEED_TABLES = (FACTOR_TABLE, KEY_SCHEMA_TABLE, LOOKUP_SEQUENCE_TABLE)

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


def _do_tables(conn):
    for sql in TABLE_SQLS:
        conn.execute(sql)
    for sql in INDEX_SQLS:
        conn.execute(sql)
    print('  + CREATE TABLE 5 张（含 %d 条索引）' % len(INDEX_SQLS))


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


def _do_pricing_seed(conn):
    """门店价种子：factor_catalog / key_schema / lookup_sequence（幂等）。"""
    if not _has_table(conn, FACTOR_TABLE):
        print('  - [SKIP] %s 不存在，跳过门店价种子' % FACTOR_TABLE)
        return
    for object_type, field_id, source_type, is_price_relevant, description \
            in FACTOR_SEED:
        if conn.execute(
                'SELECT 1 FROM %s WHERE object_type=? AND field_id=?'
                % FACTOR_TABLE, (object_type, field_id)).fetchone():
            print('  - [SKIP] factor %s.%s' % (object_type, field_id))
            continue
        conn.execute(
            'INSERT INTO %s (object_type, field_id, source_type, '
            'is_price_relevant, description, created_at, updated_at) '
            "VALUES (?, ?, ?, ?, ?, datetime('now'), datetime('now'))"
            % FACTOR_TABLE,
            (object_type, field_id, source_type, is_price_relevant, description))
        print('  + INSERT factor %s.%s' % (object_type, field_id))

    if not _has_table(conn, KEY_SCHEMA_TABLE):
        print('  - [SKIP] %s 不存在，跳过 key_schema 种子' % KEY_SCHEMA_TABLE)
        return
    for code, name, key_fields, description in KEY_SCHEMA_SEED:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % KEY_SCHEMA_TABLE,
                        (code,)).fetchone():
            print('  - [SKIP] key_schema %s' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, key_fields, description, '
            "created_at, updated_at) VALUES (?, ?, ?, ?, datetime('now'), "
            "datetime('now'))" % KEY_SCHEMA_TABLE,
            (code, name, json.dumps(key_fields, ensure_ascii=False),
             description))
        print('  + INSERT key_schema %s' % code)

    if not _has_table(conn, LOOKUP_SEQUENCE_TABLE):
        print('  - [SKIP] %s 不存在，跳过 lookup_sequence 种子'
              % LOOKUP_SEQUENCE_TABLE)
        return
    for code, name, slots, description in LOOKUP_SEQUENCE_SEED:
        if conn.execute('SELECT 1 FROM %s WHERE code=?'
                        % LOOKUP_SEQUENCE_TABLE, (code,)).fetchone():
            print('  - [SKIP] lookup_sequence %s' % code)
            continue
        steps = []
        for key_schema_code, seq in slots:
            row = conn.execute('SELECT id FROM %s WHERE code=?'
                               % KEY_SCHEMA_TABLE,
                               (key_schema_code,)).fetchone()
            if not row:
                print('  - [SKIP] lookup_sequence %s：缺 key_schema %s'
                      % (code, key_schema_code))
                steps = []
                break
            steps.append({'seq': seq, 'key_schema_id': row[0]})
        if not steps:
            continue
        conn.execute(
            'INSERT INTO %s (code, name, steps, description, created_at, '
            "updated_at) VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))"
            % LOOKUP_SEQUENCE_TABLE,
            (code, name, json.dumps(steps, ensure_ascii=False), description))
        print('  + INSERT lookup_sequence %s' % code)


def migrate_conn(conn):
    _do_tables(conn)
    _do_enums(conn)
    _do_permissions(conn)
    _do_pricing_seed(conn)
    return True


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v566] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v566] 开始: 零售 R3 价格与促销')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v566] 迁移提交完成')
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
            miss_idx = [i for i in REQUIRED_INDEXES.get(table, ())
                        if i not in indexes]
            if miss_idx:
                problems.append('%s 缺索引: %s' % (table, ', '.join(miss_idx)))
        if _has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _, _, values in NEW_ENUMS:
                codes = {row[0] for row in conn.execute(
                    'SELECT code FROM %s WHERE enum_type_id=?'
                    % ENUM_VALUE_TABLE, (enum_type_id,)).fetchall()}
                miss = [v[0] for v in values if v[0] not in codes]
                if miss:
                    problems.append('枚举 %s 缺值: %s'
                                    % (enum_type_id, ', '.join(miss)))
        if _has_table(conn, PERMISSION_TABLE):
            for code, _, _ in PERMISSION_SEED:
                if not conn.execute('SELECT 1 FROM %s WHERE code=?'
                                    % PERMISSION_TABLE, (code,)).fetchone():
                    problems.append('缺权限码: %s' % code)
        if _has_table(conn, FACTOR_TABLE):
            for object_type, field_id, _, _, _ in FACTOR_SEED:
                if not conn.execute(
                        'SELECT 1 FROM %s WHERE object_type=? AND field_id=?'
                        % FACTOR_TABLE, (object_type, field_id)).fetchone():
                    problems.append('缺因子: %s.%s' % (object_type, field_id))
        if _has_table(conn, KEY_SCHEMA_TABLE):
            for code, _, _, _ in KEY_SCHEMA_SEED:
                if not conn.execute('SELECT 1 FROM %s WHERE code=?'
                                    % KEY_SCHEMA_TABLE, (code,)).fetchone():
                    problems.append('缺 key_schema: %s' % code)
        if _has_table(conn, LOOKUP_SEQUENCE_TABLE):
            for code, _, _, _ in LOOKUP_SEQUENCE_SEED:
                if not conn.execute('SELECT 1 FROM %s WHERE code=?'
                                    % LOOKUP_SEQUENCE_TABLE,
                                    (code,)).fetchone():
                    problems.append('缺 lookup_sequence: %s' % code)
        if problems:
            print('[v566 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v566 verify] OK: 5 表 / 7 枚举 / 3 权限 / 门店价种子')
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v566 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        for table in (TABLE_CLEARANCE_LINE, TABLE_CLEARANCE, TABLE_SCOPE,
                      TABLE_RULE, TABLE_PROMOTION):
            conn.execute('DROP TABLE IF EXISTS %s' % table)
        if _has_table(conn, LOOKUP_SEQUENCE_TABLE):
            for code, _, _, _ in LOOKUP_SEQUENCE_SEED:
                conn.execute('DELETE FROM %s WHERE code=?'
                             % LOOKUP_SEQUENCE_TABLE, (code,))
        if _has_table(conn, KEY_SCHEMA_TABLE):
            for code, _, _, _ in KEY_SCHEMA_SEED:
                conn.execute('DELETE FROM %s WHERE code=?' % KEY_SCHEMA_TABLE,
                             (code,))
        if _has_table(conn, FACTOR_TABLE):
            for object_type, field_id, _, _, _ in FACTOR_SEED:
                conn.execute(
                    'DELETE FROM %s WHERE object_type=? AND field_id=?'
                    % FACTOR_TABLE, (object_type, field_id))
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
        conn.commit()
        print('[v566 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback
