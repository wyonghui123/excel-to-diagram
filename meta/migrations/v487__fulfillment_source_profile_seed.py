# -*- coding: utf-8 -*-
"""v487 — 履约来源配置种子（fulfillment_source_profiles）

依据:
  docs/specs/spec-oms-generic-fulfillment-execution-2026-12-10.md
  §3.3（来源注册表）/ §13.14 M1-M3（建表 + 种子 + 自检）

范围:
  仅写入 4 条主链路种子；表结构由 YAML（meta/schemas/fulfillment_source_profile.yaml）
  在 init_services 的 schema 同步中创建，本迁移不建表。

种子:
  sales_order.ship        sales_order  / ship,pickup      outbound  fulfilled_qty
  transfer_order.receipt  transfer_order / receipt        inbound   fulfilled_qty
  sales_return.receipt    sales_return / receipt,acceptance inbound fulfilled_qty
  service_order.acceptance service_order / acceptance,onsite,remote inbound accepted_qty

幂等 / 回滚:
  · 按 profile_key 判重，已存在即跳过
  · 回滚只删除本迁移写入的 4 个 profile_key，不动表
"""
import json
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v487__fulfillment_source_profile_seed'

TABLE = 'fulfillment_source_profiles'

SEEDS = (
    {
        'profile_key': 'sales_order.ship',
        'source_object_type': 'sales_order',
        'source_line_object_type': 'sales_order_line',
        'allowed_channels': ['ship', 'pickup'],
        'default_direction': 'outbound',
        'completion_basis': 'fulfilled_qty',
        'description': '销售订单出库（发运 / 提货）',
    },
    {
        'profile_key': 'transfer_order.receipt',
        'source_object_type': 'transfer_order',
        'source_line_object_type': 'transfer_order_line',
        'allowed_channels': ['receipt'],
        'default_direction': 'inbound',
        'completion_basis': 'fulfilled_qty',
        'description': '调拨单入库',
    },
    {
        'profile_key': 'sales_return.receipt',
        'source_object_type': 'sales_return',
        'source_line_object_type': 'sales_return_line',
        'allowed_channels': ['receipt', 'acceptance'],
        'default_direction': 'inbound',
        'completion_basis': 'fulfilled_qty',
        'description': '销售退货收货 / 验收',
    },
    {
        'profile_key': 'service_order.acceptance',
        'source_object_type': 'service_order',
        'source_line_object_type': 'service_order_line',
        'allowed_channels': ['acceptance', 'onsite', 'remote'],
        'default_direction': 'inbound',
        'completion_basis': 'accepted_qty',
        'description': '服务履约验收（现场 / 远程 / 客户确认）',
    },
)


def _table_exists(conn, name):
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def migrate_conn(conn) -> bool:
    if not _table_exists(conn, TABLE):
        print('[v487] SKIP: %s 不存在（先执行 schema 同步）' % TABLE)
        return False
    print('[v487] 开始: 履约来源配置种子')
    conn.execute('BEGIN IMMEDIATE')
    try:
        inserted = 0
        for seed in SEEDS:
            exists = conn.execute(
                'SELECT id FROM %s WHERE profile_key = ?' % TABLE,
                (seed['profile_key'],)).fetchone()
            if exists:
                print('  - [SKIP] %s 已存在' % seed['profile_key'])
                continue
            conn.execute(
                'INSERT INTO %s (tenant_id, profile_key, source_object_type, '
                'source_line_object_type, allowed_channels, default_direction, '
                'completion_basis, enabled, description, created_at, updated_at) '
                "VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, datetime('now'), datetime('now'))"
                % TABLE,
                (1, seed['profile_key'], seed['source_object_type'],
                 seed['source_line_object_type'],
                 json.dumps(seed['allowed_channels'], ensure_ascii=False),
                 seed['default_direction'], seed['completion_basis'],
                 seed['description']))
            inserted += 1
            print('  - [NEW] %s' % seed['profile_key'])
        conn.commit()
        print('[v487] 完成，新增 %d 条' % inserted)
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v487] 失败: %s' % exc)
        return False


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v487] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    if not _table_exists(conn, TABLE):
        print('[v487 verify] FAIL: 缺表 %s' % TABLE)
        return False
    missing = []
    for seed in SEEDS:
        row = conn.execute(
            'SELECT enabled FROM %s WHERE profile_key = ?' % TABLE,
            (seed['profile_key'],)).fetchone()
        if not row or not row[0]:
            missing.append(seed['profile_key'])
    if missing:
        print('[v487 verify] FAIL: 缺少或未启用 %s' % ','.join(missing))
        return False
    print('[v487 verify] OK: %d 条来源配置' % len(SEEDS))
    return True


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v487 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    if not _table_exists(conn, TABLE):
        print('[v487 rollback] SKIP: 表不存在')
        return True
    try:
        keys = tuple(seed['profile_key'] for seed in SEEDS)
        placeholders = ','.join('?' for _ in keys)
        deleted = conn.execute(
            'DELETE FROM %s WHERE profile_key IN (%s)' % (TABLE, placeholders),
            keys).rowcount
        conn.commit()
        print('[v487 rollback] 已删除 %d 条种子' % deleted)
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v487 rollback] FAIL: %s' % exc)
        return False


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v487 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()