# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 新建 BO 表按平台既有迁移口径直写 DDL + 索引 + 枚举/权限/控制参数种子，
# 建表语句与 meta/schemas/generated_schema.sql 逐字一致。
"""[客户信用 P0] 客户信用管理 Phase 0 元数据迁移（v617）。

依据: docs/specs/spec-customer-credit-realtime-exposure-2026-12-18.md §6 / §12.2 / §12.3
覆盖:
  1. customer_credit_profiles（信用档案：作用域/状态/额度/币种/容忍度/单笔限额/逾期阈值/控制强度）；
  2. customer_credit_check_logs（检查日志：不可变决策快照，append-only，仅内部写入）；
  3. customer_credit_release_requests（特批申请：审批任务缓存 + 指纹 + 一次性消费）；
  4. 枚举组/枚举值、权限种子、控制参数种子（credit.enforcement_mode 等 4 项）。

幂等: CREATE TABLE/INDEX IF NOT EXISTS；种子按业务键判重。
回滚: 仅当三张新表均为空时删除表与种子。
PG: 目标表已进 PG 基线；migrate_pg 以 IF NOT EXISTS 幂等确保建表/索引与种子。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    index_names as _ms_index_names,
    sqlite_ddl_with_autoincrement as _ms_ddl,
    table_columns as _ms_table_columns,
)

TABLES: Tuple[str, ...] = (
    'customer_credit_profiles',
    'customer_credit_check_logs',
    'customer_credit_release_requests',
)

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
PERMISSION_TABLE = 'permissions'

TABLE_DDL: Dict[str, str] = {
    'customer_credit_profiles': """
CREATE TABLE IF NOT EXISTS customer_credit_profiles (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    customer_account_id INTEGER NOT NULL,
    sales_org_id INTEGER,
    scope_key VARCHAR(64) NOT NULL,
    credit_status VARCHAR(20) NOT NULL DEFAULT 'normal' CHECK (credit_status IN ('normal', 'frozen', 'exempt')),
    credit_currency_id INTEGER NOT NULL,
    credit_limit REAL NOT NULL DEFAULT 0,
    tolerance_pct REAL NOT NULL DEFAULT 0,
    single_order_limit REAL,
    overdue_days_threshold REAL,
    control_strength VARCHAR(20) NOT NULL DEFAULT 'block' CHECK (control_strength IN ('warn', 'special_approval', 'block')),
    description TEXT,
    next_review_date DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (sales_org_id) REFERENCES orgs(id),
    FOREIGN KEY (credit_currency_id) REFERENCES currencies(id)
)""",
    'customer_credit_check_logs': """
CREATE TABLE IF NOT EXISTS customer_credit_check_logs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    check_no VARCHAR(64) NOT NULL,
    customer_account_id INTEGER NOT NULL,
    sales_org_id INTEGER,
    profile_id INTEGER,
    profile_scope VARCHAR(16) NOT NULL CHECK (profile_scope IN ('SALES_ORG', 'GLOBAL', 'NONE')),
    source_doc_type VARCHAR(32) NOT NULL CHECK (source_doc_type IN ('sales_order', 'customer_invoice')),
    source_doc_id INTEGER NOT NULL,
    source_fingerprint VARCHAR(128) NOT NULL,
    check_stage VARCHAR(32) NOT NULL CHECK (check_stage IN ('order_submit', 'order_confirm', 'invoice_post', 'simulate')),
    as_of_date DATETIME NOT NULL,
    decision VARCHAR(24) NOT NULL CHECK (decision IN ('pass', 'warn', 'block', 'require_approval', 'released')),
    reason_code VARCHAR(40) CHECK (reason_code IN ('FROZEN', 'EXEMPT', 'NO_PROFILE', 'CREDIT_LIMIT_EXCEEDED', 'SINGLE_ORDER_LIMIT_EXCEEDED', 'OVERDUE_DAYS', 'CURRENCY_RATE_MISSING', 'RELEASED')),
    enforcement_mode VARCHAR(16) NOT NULL CHECK (enforcement_mode IN ('off', 'shadow', 'enforce')),
    is_action_allowed INTEGER NOT NULL,
    credit_currency_id INTEGER,
    credit_limit_snapshot REAL,
    tolerance_pct_snapshot REAL,
    effective_limit_base REAL,
    current_exposure_base REAL,
    projected_exposure_base REAL,
    projected_available_credit_base REAL,
    doc_amount_base REAL,
    overdue_days_max REAL,
    overdue_amount_base REAL,
    rule_results_json TEXT NOT NULL,
    exposure_detail_json TEXT NOT NULL,
    release_request_id INTEGER,
    operator_id INTEGER,
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, check_no),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (profile_id) REFERENCES customer_credit_profiles(id)
)""",
    'customer_credit_release_requests': """
CREATE TABLE IF NOT EXISTS customer_credit_release_requests (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    request_no VARCHAR(64) NOT NULL,
    customer_account_id INTEGER NOT NULL,
    sales_org_id INTEGER,
    source_doc_type VARCHAR(32) NOT NULL CHECK (source_doc_type IN ('sales_order', 'customer_invoice')),
    source_doc_id INTEGER NOT NULL,
    source_fingerprint VARCHAR(128) NOT NULL,
    check_log_id INTEGER NOT NULL,
    requested_amount_base REAL,
    projected_exposure_base REAL,
    reason TEXT NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'cancelled', 'consumed')),
    approval_task_id VARCHAR(64),
    approver_id INTEGER,
    approved_at DATETIME,
    reject_reason TEXT,
    valid_until DATETIME,
    consumed_at DATETIME,
    consumed_by_action VARCHAR(32) CHECK (consumed_by_action IN ('order_confirm', 'invoice_post')),
    snapshot_json TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, request_no),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (check_log_id) REFERENCES customer_credit_check_logs(id)
)""",
}

INDEX_SQLS: Tuple[str, ...] = (
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_profiles_customer_account_id '
    'ON customer_credit_profiles(customer_account_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_customer_credit_profile_scope '
    'ON customer_credit_profiles(tenant_id, customer_account_id, scope_key)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_profile_org_status '
    'ON customer_credit_profiles(sales_org_id, credit_status)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_profiles_id '
    'ON customer_credit_profiles(id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_profiles_tenant '
    'ON customer_credit_profiles(tenant_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_check_logs_customer_account_id '
    'ON customer_credit_check_logs(customer_account_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_credit_check_no '
    'ON customer_credit_check_logs(tenant_id, check_no)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_check_customer '
    'ON customer_credit_check_logs(customer_account_id, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_check_source '
    'ON customer_credit_check_logs(source_doc_type, source_doc_id, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_check_decision '
    'ON customer_credit_check_logs(decision, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_check_profile '
    'ON customer_credit_check_logs(profile_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_check_logs_tenant '
    'ON customer_credit_check_logs(tenant_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_release_requests_customer_account_id '
    'ON customer_credit_release_requests(customer_account_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_credit_release_no '
    'ON customer_credit_release_requests(tenant_id, request_no)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_release_source '
    'ON customer_credit_release_requests(source_doc_type, source_doc_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_release_customer '
    'ON customer_credit_release_requests(customer_account_id, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_release_requests_tenant '
    'ON customer_credit_release_requests(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_customer_credit_release_requests_uid '
    'ON customer_credit_release_requests(uid)',
)

EXPECTED_COLUMNS: Dict[str, Tuple[str, ...]] = {
    'customer_credit_profiles': (
        'created_by', 'updated_by', 'id', 'customer_account_id', 'sales_org_id',
        'scope_key', 'credit_status', 'credit_currency_id', 'credit_limit',
        'tolerance_pct', 'single_order_limit', 'overdue_days_threshold',
        'control_strength', 'description', 'next_review_date', 'created_at',
        'updated_at', 'tenant_id',
    ),
    'customer_credit_check_logs': (
        'created_by', 'updated_by', 'id', 'check_no', 'customer_account_id',
        'sales_org_id', 'profile_id', 'profile_scope', 'source_doc_type',
        'source_doc_id', 'source_fingerprint', 'check_stage', 'as_of_date',
        'decision', 'reason_code', 'enforcement_mode', 'is_action_allowed',
        'credit_currency_id', 'credit_limit_snapshot', 'tolerance_pct_snapshot',
        'effective_limit_base', 'current_exposure_base', 'projected_exposure_base',
        'projected_available_credit_base', 'doc_amount_base', 'overdue_days_max',
        'overdue_amount_base', 'rule_results_json', 'exposure_detail_json',
        'release_request_id', 'operator_id', 'created_at', 'tenant_id',
    ),
    'customer_credit_release_requests': (
        'created_by', 'updated_by', 'id', 'request_no', 'customer_account_id',
        'sales_org_id', 'source_doc_type', 'source_doc_id', 'source_fingerprint',
        'check_log_id', 'requested_amount_base', 'projected_exposure_base',
        'reason', 'status', 'approval_task_id', 'approver_id', 'approved_at',
        'reject_reason', 'valid_until', 'consumed_at', 'consumed_by_action',
        'snapshot_json', 'created_at', 'updated_at', 'tenant_id', 'uid',
    ),
}

EXPECTED_INDEXES: Tuple[str, ...] = (
    'uq_customer_credit_profile_scope',
    'idx_customer_credit_profile_org_status',
    'uidx_customer_credit_check_no',
    'idx_customer_credit_check_customer',
    'idx_customer_credit_check_source',
    'idx_customer_credit_check_decision',
    'idx_customer_credit_check_profile',
    'uidx_customer_credit_release_no',
    'idx_customer_credit_release_source',
    'idx_customer_credit_release_customer',
    'ux_customer_credit_release_requests_uid',
)

NEW_ENUMS: Tuple[Tuple[str, str, Sequence[Tuple[str, str, str]]], ...] = (
    ('customer_credit_profile_credit_status', '客户信用状态', (
        ('normal', '正常', 'Normal'),
        ('frozen', '冻结', 'Frozen'),
        ('exempt', '豁免', 'Exempt'),
    )),
    ('customer_credit_profile_control_strength', '客户信用控制强度', (
        ('warn', '仅警告', 'Warn'),
        ('special_approval', '特批放行', 'Special Approval'),
        ('block', '阻断', 'Block'),
    )),
    ('customer_credit_check_profile_scope', '信用档案作用域', (
        ('SALES_ORG', '销售组织档案', 'Sales Org'),
        ('GLOBAL', '全局档案', 'Global'),
        ('NONE', '无档案', 'None'),
    )),
    ('customer_credit_check_source_doc_type', '信用检查源单类型', (
        ('sales_order', '销售订单', 'Sales Order'),
        ('customer_invoice', '客户发票', 'Customer Invoice'),
    )),
    ('customer_credit_check_stage', '信用检查阶段', (
        ('order_submit', '订单提交', 'Order Submit'),
        ('order_confirm', '订单确认', 'Order Confirm'),
        ('invoice_post', '发票过账', 'Invoice Post'),
        ('simulate', '试算', 'Simulate'),
    )),
    ('customer_credit_check_decision', '信用检查决策', (
        ('pass', '通过', 'Pass'),
        ('warn', '警告', 'Warn'),
        ('block', '阻断', 'Block'),
        ('require_approval', '需特批', 'Require Approval'),
        ('released', '特批放行', 'Released'),
    )),
    ('customer_credit_check_reason_code', '信用检查原因码', (
        ('FROZEN', '客户冻结', 'Frozen'),
        ('EXEMPT', '客户豁免', 'Exempt'),
        ('NO_PROFILE', '无信用档案', 'No Profile'),
        ('CREDIT_LIMIT_EXCEEDED', '超出信用额度', 'Credit Limit Exceeded'),
        ('SINGLE_ORDER_LIMIT_EXCEEDED', '超出单笔订单限额', 'Single Order Limit Exceeded'),
        ('OVERDUE_DAYS', '逾期天数超阈值', 'Overdue Days'),
        ('CURRENCY_RATE_MISSING', '汇率缺失', 'Currency Rate Missing'),
        ('RELEASED', '特批放行', 'Released'),
    )),
    ('customer_credit_check_enforcement_mode', '信用检查执行模式', (
        ('off', '关闭', 'Off'),
        ('shadow', '影子', 'Shadow'),
        ('enforce', '强制', 'Enforce'),
    )),
    ('customer_credit_release_source_doc_type', '信用特批源单类型', (
        ('sales_order', '销售订单', 'Sales Order'),
        ('customer_invoice', '客户发票', 'Customer Invoice'),
    )),
    ('customer_credit_release_status', '信用特批状态', (
        ('pending', '待审批', 'Pending'),
        ('approved', '已批准', 'Approved'),
        ('rejected', '已驳回', 'Rejected'),
        ('cancelled', '已撤销', 'Cancelled'),
        ('consumed', '已消费', 'Consumed'),
    )),
    ('customer_credit_release_consumed_by_action', '信用特批消费动作', (
        ('order_confirm', '订单确认', 'Order Confirm'),
        ('invoice_post', '发票过账', 'Invoice Post'),
    )),
)

PERMISSION_SEEDS: Tuple[Tuple[str, str], ...] = (
    ('customer_credit_profile:create', '创建客户信用档案'),
    ('customer_credit_profile:read', '查看客户信用档案'),
    ('customer_credit_profile:update', '更新客户信用档案'),
    ('customer_credit_profile:delete', '删除客户信用档案'),
    ('customer_credit_check_log:read', '查看信用检查记录'),
    ('customer_credit_release_request:read', '查看客户信用特批'),
    ('customer_credit_release_request:create', '发起客户信用特批'),
    ('customer_credit_release_request:cancel', '撤销客户信用特批'),
    ('customer_credit_release_request:approve', '审批客户信用特批'),
    ('customer_credit_exposure:read', '查看客户信用敞口与试算'),
)

CONTROL_PARAM_SEEDS: Tuple[Tuple[str, str, str, str, str], ...] = (
    ('credit.enforcement_mode', '信用检查执行模式', 'enum', 'shadow',
     'off/shadow/enforce；缺省 shadow（只记日志不阻断）'),
    ('credit.no_profile_policy', '无信用档案处理策略', 'enum', 'allow',
     'allow/warn/block；缺省 allow'),
    ('credit.rate_type', '信用敞口折算汇率类型', 'string', 'spot',
     '读取 currency_rates 时使用的 rate_type；缺省 spot'),
    ('credit.business_timezone', '信用检查业务时区', 'string', 'Asia/Shanghai',
     '缺省业务日期与 valid_until 判定时区'),
)

_PG_TABLE_DDL: Dict[str, str] = {
    'customer_credit_profiles': """
CREATE TABLE IF NOT EXISTS customer_credit_profiles (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    customer_account_id INTEGER NOT NULL,
    sales_org_id INTEGER,
    scope_key VARCHAR(64) NOT NULL,
    credit_status VARCHAR(20) NOT NULL DEFAULT 'normal',
    credit_currency_id INTEGER NOT NULL,
    credit_limit DOUBLE PRECISION NOT NULL DEFAULT 0,
    tolerance_pct DOUBLE PRECISION NOT NULL DEFAULT 0,
    single_order_limit DOUBLE PRECISION,
    overdue_days_threshold DOUBLE PRECISION,
    control_strength VARCHAR(20) NOT NULL DEFAULT 'block',
    description TEXT,
    next_review_date TIMESTAMPTZ,
    created_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ,
    tenant_id INTEGER NOT NULL DEFAULT (current_setting('app.tenant_id')::int)
)""",
    'customer_credit_check_logs': """
CREATE TABLE IF NOT EXISTS customer_credit_check_logs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    check_no VARCHAR(64) NOT NULL,
    customer_account_id INTEGER NOT NULL,
    sales_org_id INTEGER,
    profile_id INTEGER,
    profile_scope VARCHAR(16) NOT NULL,
    source_doc_type VARCHAR(32) NOT NULL,
    source_doc_id INTEGER NOT NULL,
    source_fingerprint VARCHAR(128) NOT NULL,
    check_stage VARCHAR(32) NOT NULL,
    as_of_date TIMESTAMPTZ NOT NULL,
    decision VARCHAR(24) NOT NULL,
    reason_code VARCHAR(40),
    enforcement_mode VARCHAR(16) NOT NULL,
    is_action_allowed BOOLEAN NOT NULL,
    credit_currency_id INTEGER,
    credit_limit_snapshot DOUBLE PRECISION,
    tolerance_pct_snapshot DOUBLE PRECISION,
    effective_limit_base DOUBLE PRECISION,
    current_exposure_base DOUBLE PRECISION,
    projected_exposure_base DOUBLE PRECISION,
    projected_available_credit_base DOUBLE PRECISION,
    doc_amount_base DOUBLE PRECISION,
    overdue_days_max DOUBLE PRECISION,
    overdue_amount_base DOUBLE PRECISION,
    rule_results_json JSONB NOT NULL,
    exposure_detail_json JSONB NOT NULL,
    release_request_id INTEGER,
    operator_id INTEGER,
    created_at TIMESTAMPTZ NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT (current_setting('app.tenant_id')::int),
    UNIQUE (tenant_id, check_no)
)""",
    'customer_credit_release_requests': """
CREATE TABLE IF NOT EXISTS customer_credit_release_requests (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    request_no VARCHAR(64) NOT NULL,
    customer_account_id INTEGER NOT NULL,
    sales_org_id INTEGER,
    source_doc_type VARCHAR(32) NOT NULL,
    source_doc_id INTEGER NOT NULL,
    source_fingerprint VARCHAR(128) NOT NULL,
    check_log_id INTEGER NOT NULL,
    requested_amount_base DOUBLE PRECISION,
    projected_exposure_base DOUBLE PRECISION,
    reason TEXT NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    approval_task_id VARCHAR(64),
    approver_id INTEGER,
    approved_at TIMESTAMPTZ,
    reject_reason TEXT,
    valid_until TIMESTAMPTZ,
    consumed_at TIMESTAMPTZ,
    consumed_by_action VARCHAR(32),
    snapshot_json JSONB,
    created_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ,
    tenant_id INTEGER NOT NULL DEFAULT (current_setting('app.tenant_id')::int),
    uid VARCHAR(40),
    UNIQUE (tenant_id, request_no)
)""",
}

_PG_INDEX_SQLS: Tuple[str, ...] = (
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_profiles_customer_account_id '
    'ON customer_credit_profiles(tenant_id, customer_account_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_customer_credit_profile_scope '
    'ON customer_credit_profiles(tenant_id, customer_account_id, scope_key)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_profile_org_status '
    'ON customer_credit_profiles(tenant_id, sales_org_id, credit_status)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_profiles_id '
    'ON customer_credit_profiles(tenant_id, id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_profiles_tenant '
    'ON customer_credit_profiles(tenant_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_check_logs_customer_account_id '
    'ON customer_credit_check_logs(tenant_id, customer_account_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_credit_check_no '
    'ON customer_credit_check_logs(tenant_id, check_no)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_check_customer '
    'ON customer_credit_check_logs(tenant_id, customer_account_id, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_check_source '
    'ON customer_credit_check_logs(tenant_id, source_doc_type, source_doc_id, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_check_decision '
    'ON customer_credit_check_logs(tenant_id, decision, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_check_profile '
    'ON customer_credit_check_logs(tenant_id, profile_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_check_logs_tenant '
    'ON customer_credit_check_logs(tenant_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_release_requests_customer_account_id '
    'ON customer_credit_release_requests(tenant_id, customer_account_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_credit_release_no '
    'ON customer_credit_release_requests(tenant_id, request_no)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_release_source '
    'ON customer_credit_release_requests(tenant_id, source_doc_type, source_doc_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_release_customer '
    'ON customer_credit_release_requests(tenant_id, customer_account_id, created_at)',
    'CREATE INDEX IF NOT EXISTS idx_customer_credit_release_requests_tenant '
    'ON customer_credit_release_requests(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_customer_credit_release_requests_uid '
    'ON customer_credit_release_requests(uid)',
)


def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=30)


def _do_seeds(conn) -> None:
    from meta.migrations import _seed_helper as seed
    seed.ensure_enum_types(conn, NEW_ENUMS,
                           enum_type_table=ENUM_TYPE_TABLE,
                           enum_value_table=ENUM_VALUE_TABLE)
    seed.ensure_permissions(conn, PERMISSION_SEEDS, table=PERMISSION_TABLE)
    seed.ensure_control_params(conn, CONTROL_PARAM_SEEDS)


def requires_tables() -> list:
    return ['enum_types', 'enum_values', 'permissions',
            'control_parameter_defs', 'control_parameter_values']


def prerequisites() -> list:
    return []


def migrate_conn(conn) -> bool:
    for table in TABLES:
        conn.execute(_ms_ddl(TABLE_DDL[table]))
    for sql in INDEX_SQLS:
        conn.execute(sql)
    _do_seeds(conn)
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v617] DB 不存在: {0}'.format(db_path))
        return False
    conn = _connect(db_path)
    try:
        migrate_conn(conn)
        conn.commit()
        print('[v617] 客户信用 P0 迁移完成: {0}'.format(', '.join(TABLES)))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    """PG 幂等迁移：表/索引按 IF NOT EXISTS + 种子。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    for table in TABLES:
        conn.execute(_PG_TABLE_DDL[table])
    for sql in _PG_INDEX_SQLS:
        conn.execute(sql)
    _do_seeds(conn)
    return True


def verify_conn(conn) -> bool:
    problems: List[str] = []
    for table in TABLES:
        if not _ms_has_table(conn, table):
            problems.append('缺表: %s' % table)
            continue
        cols = set(_ms_table_columns(conn, table))
        missing = [c for c in EXPECTED_COLUMNS[table] if c not in cols]
        if missing:
            problems.append('%s 缺列: %s' % (table, ', '.join(missing)))
    all_idx_names = set()
    for table in TABLES:
        if _ms_has_table(conn, table):
            all_idx_names.update(_ms_index_names(conn, table))
    missing_idx = [idx for idx in EXPECTED_INDEXES if idx not in all_idx_names]
    if missing_idx:
        problems.append('缺索引: %s' % ', '.join(missing_idx))
    from meta.migrations import _seed_helper as seed
    problems.extend(seed.verify_enum_types(
        conn, NEW_ENUMS, enum_type_table=ENUM_TYPE_TABLE,
        enum_value_table=ENUM_VALUE_TABLE))
    problems.extend(seed.verify_permissions(
        conn, [c for c, _n in PERMISSION_SEEDS], table=PERMISSION_TABLE))
    problems.extend(seed.verify_control_params(
        conn, CONTROL_PARAM_SEEDS))
    if problems:
        print('[v617 verify] 失败:')
        for item in problems:
            print('  ! %s' % item)
        return False
    print('[v617 verify] 通过')
    return True


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v617 verify] FAIL: DB 不存在')
        return False
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    for table in TABLES:
        if not _ms_has_table(conn, table):
            continue
        row = conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()
        if row and int(row[0] or 0) > 0:
            print('[v617 rollback] SKIP: %s 非空' % table)
            return False
    for idx in EXPECTED_INDEXES:
        conn.execute('DROP INDEX IF EXISTS "%s"' % idx)
    for table in reversed(TABLES):
        conn.execute('DROP TABLE IF EXISTS %s' % table)
    from meta.migrations import _seed_helper as seed
    seed.delete_enum_types(conn, NEW_ENUMS,
                           enum_type_table=ENUM_TYPE_TABLE,
                           enum_value_table=ENUM_VALUE_TABLE)
    seed.delete_permissions(conn, [c for c, _n in PERMISSION_SEEDS],
                            table=PERMISSION_TABLE)
    seed.delete_control_params(conn, [c for c, *_rest in CONTROL_PARAM_SEEDS])
    print('[v617 rollback] 完成')
    return True


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = _connect(db_path)
    try:
        ok = rollback_conn(conn)
        if ok:
            conn.commit()
        return ok
    finally:
        conn.close()
