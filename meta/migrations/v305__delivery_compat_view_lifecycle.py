# -*- coding: utf-8 -*-
"""[v305 2026-11-19] 兼容视图暴露里程碑时间戳 + 内部单据 posted 映射（T4）

依据:
  docs/specs/spec-unified-delivery-2026-11-18.md §12 / §14 T4
  docs/specs/spec-delivery-t4-lifecycle-wiring-2026-11-19/spec.md §4

背景:
  T4 起三个服务（shipment / receipt / transfer_shipment）改为写 deliverables
  里程碑时间戳（released_at / staged_at / shipped_at / arrived_at / posted_* /
  cancelled_at），状态由 derive_status 派生。旧状态字符串只能存在于兼容视图映射：
    · shipments：released + staged_at → staged；arrived → delivered（v302 已有）；
    · receipts：internal_transfer arrival 的 arrived → posted；
    · transfer_shipments：internal_transfer departure 的 shipped → posted。

范围:
  1. 重建 shipments / receipts / transfer_shipments 兼容视图：
     原列序不变，末尾追加 direction 与全部里程碑时间戳列；
     receipts / transfer_shipments 增加 internal 单据的 posted 映射；
  2. 原样重建 shipments 视图上的 6 个 INSTEAD OF 触发器（v302 模板）。

幂等:
  DROP VIEW IF EXISTS → CREATE；触发器先 DROP 后建；重复执行为空操作。

回滚:
  还原 v302 / v299 视图定义与触发器（不含新增时间戳列）。
"""

import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v305__delivery_compat_view_lifecycle'

DELIVERY_TABLE = 'deliveries'
SHIPMENT_HEADER = 'shipments'
RECEIPT_HEADER = 'receipts'
TRANSFER_HEADER = 'transfer_shipments'

#: 视图末尾追加的里程碑列（按 deliveries 实际列裁剪）
LIFECYCLE_COLUMNS = (
    'direction', 'released_at', 'staged_at', 'shipped_at', 'arrived_at',
    'posted_at', 'posted_out_at', 'posted_in_at', 'closed_at',
    'cancelled_at', 'pod_received_at', 'asn_no', 'doc_type',
)

RECEIPT_STATUS_CASE = (
    "CASE WHEN d.doc_type = 'internal_transfer' AND d.status = 'arrived'\n"
    "            THEN 'posted' ELSE d.status END AS status,")

TRANSFER_STATUS_CASE = (
    "CASE WHEN status = 'shipped' THEN 'posted' ELSE status END AS status,")


def _object_type(conn, name):
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return row[0] if row else None


def _columns(conn, table):
    return {r[1] for r in conn.execute('PRAGMA table_info(%s)' % table)}


def _lifecycle_select(conn):
    cols = _columns(conn, DELIVERY_TABLE)
    picked = ['d.%s' % name for name in LIFECYCLE_COLUMNS if name in cols]
    return ',\n       '.join(picked)


def _append_columns(sql, extra):
    """把 extra 列插入到 `FROM deliveries` 之前（保持原列序不变）。"""
    if not extra:
        return sql
    marker = 'FROM deliveries'
    index = sql.index(marker)
    return sql[:index].rstrip() + ',\n       ' + extra + '\n' + sql[index:]


def _shipment_view(conn):
    from meta.migrations import v302__shipment_return_classification as v302
    sql = v302.HEADER_VIEW_TEMPLATE % {
        'category': v302._view_category_expr(conn),
        'filter': v302.SHIPMENT_FILTER,
    }
    return _append_columns(sql, _lifecycle_select(conn))


def _receipt_view(conn):
    from meta.migrations import v302__shipment_return_classification as v302
    sql = v302.RECEIPT_HEADER_VIEW_TEMPLATE % {'filter': v302.RECEIPT_FILTER}
    if 'd.status,' not in sql:
        raise RuntimeError('receipts 视图模板缺少 d.status 列')
    sql = sql.replace('d.status,', RECEIPT_STATUS_CASE, 1)
    return _append_columns(sql, _lifecycle_select(conn))


def _transfer_ship_view(conn):
    from meta.migrations import v299__compat_view_tenant_scope as v299
    sql = v299.SHIP_HEADER_SQL
    if '\n       status,' not in sql:
        raise RuntimeError('transfer_shipments 视图模板缺少 status 列')
    sql = sql.replace('\n       status,', '\n       ' + TRANSFER_STATUS_CASE, 1)
    extra = ',\n       '.join(
        name for name in LIFECYCLE_COLUMNS
        if name in _columns(conn, DELIVERY_TABLE))
    return _append_columns(sql, extra)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v305] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v305] 开始: 兼容视图暴露里程碑列 + internal posted 映射')
        conn.execute('BEGIN IMMEDIATE')

        if _object_type(conn, DELIVERY_TABLE) != 'table':
            raise RuntimeError('缺表 %s，v296 未执行' % DELIVERY_TABLE)
        if _object_type(conn, SHIPMENT_HEADER) != 'view':
            raise RuntimeError('%s 不是视图，拒绝覆盖' % SHIPMENT_HEADER)

        from meta.migrations import v302__shipment_return_classification as v302

        # 1. 发货面：视图 + 6 个 INSTEAD OF 触发器（DROP VIEW 会连带删触发器）
        conn.execute('DROP VIEW IF EXISTS %s' % SHIPMENT_HEADER)
        conn.execute(_shipment_view(conn))
        for name, sql in v302._build_triggers(conn):
            conn.execute('DROP TRIGGER IF EXISTS %s' % name)
            conn.execute(sql)
        print('  - [CREATE] shipments 视图 + 写穿透触发器 6 个')

        # 2. 收货面：internal arrival 的 arrived → posted
        if _object_type(conn, RECEIPT_HEADER) == 'view':
            conn.execute('DROP VIEW IF EXISTS %s' % RECEIPT_HEADER)
            conn.execute(_receipt_view(conn))
            print('  - [CREATE] receipts 视图（internal arrived → posted）')
        else:
            print('  - [SKIP] receipts 视图不存在')

        # 3. 调拨发货面：internal departure 的 shipped → posted
        if _object_type(conn, TRANSFER_HEADER) == 'view':
            conn.execute('DROP VIEW IF EXISTS %s' % TRANSFER_HEADER)
            conn.execute(_transfer_ship_view(conn))
            print('  - [CREATE] transfer_shipments 视图（shipped → posted）')
        else:
            print('  - [SKIP] transfer_shipments 视图不存在')

        conn.commit()
        print('[v305] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v305] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v305 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        delivery_cols = _columns(conn, DELIVERY_TABLE)
        for view in (SHIPMENT_HEADER, RECEIPT_HEADER, TRANSFER_HEADER):
            if _object_type(conn, view) != 'view':
                print('[v305 verify] FAIL: %s 不是视图' % view)
                ok = False
                continue
            view_cols = _columns(conn, view)
            for name in ('direction', 'released_at', 'staged_at', 'shipped_at',
                         'arrived_at', 'cancelled_at'):
                if name in delivery_cols and name not in view_cols:
                    print('[v305 verify] FAIL: %s 缺列 %s' % (view, name))
                    ok = False

        for name in ('shipments_ins', 'shipments_upd', 'shipments_del',
                     'shipment_lines_ins', 'shipment_lines_upd',
                     'shipment_lines_del'):
            if _object_type(conn, name) != 'trigger':
                print('[v305 verify] FAIL: 触发器 %s 缺失' % name)
                ok = False

        for view, marker in (
                (RECEIPT_HEADER, "THEN 'posted'"),
                (TRANSFER_HEADER, "THEN 'posted'")):
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='view' AND name=?",
                (view,)).fetchone()
            if not row or marker not in (row[0] or ''):
                print('[v305 verify] FAIL: %s 缺 internal posted 映射' % view)
                ok = False

        print('[v305 verify] %s' % ('PASS' if ok else 'FAIL'))
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """回滚：视图恢复 v302 / v299 定义（新增列不删，SQLite 无副作用）。"""
    from meta.migrations import v299__compat_view_tenant_scope as v299
    from meta.migrations import v302__shipment_return_classification as v302

    db_path = Path(db_path)
    if not db_path.exists():
        print('[v305 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v305 rollback] 开始')
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('DROP VIEW IF EXISTS %s' % SHIPMENT_HEADER)
        conn.execute(v302.HEADER_VIEW_TEMPLATE % {
            'category': v302._view_category_expr(conn),
            'filter': v302.SHIPMENT_FILTER,
        })
        for name, sql in v302._build_triggers(conn):
            conn.execute('DROP TRIGGER IF EXISTS %s' % name)
            conn.execute(sql)
        if _object_type(conn, RECEIPT_HEADER) == 'view':
            conn.execute('DROP VIEW IF EXISTS %s' % RECEIPT_HEADER)
            conn.execute(v299.RECEIPT_HEADER_SQL)
        if _object_type(conn, TRANSFER_HEADER) == 'view':
            conn.execute('DROP VIEW IF EXISTS %s' % TRANSFER_HEADER)
            conn.execute(v299.SHIP_HEADER_SQL)
        conn.commit()
        print('[v305 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v305 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)

    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    elif '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    else:
        if not migrate(db):
            sys.exit(1)
        sys.exit(0 if verify(db) else 1)
