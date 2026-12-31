# -*- coding: utf-8 -*-
"""v445 —— 停用返利兑现形态中未实现的 ap_offset / cash（FR-013）。

依据:
  docs/superpowers/specs/2026-12-02-rebate-domain-spec.md FR-013
  meta/services/rebate_fulfillment.py（首期仅注册 credit_note 适配器）

背景:
  v436 为 rebate_settlement_method 追加了 ap_offset / cash 枚举值，但 P2 只
  落地了 credit_note 适配器；选中未实现形态时过账会返回
  FULFILLMENT_ADAPTER_MISSING（CREDIT_ISSUE_FAILED），属于可重试但不成立
  的配置。规格要求「未实现形态不得出现在可选项」。

口径:
  · 前端枚举下拉按 is_active=true 过滤（src/services/enumService.js），
    因此 is_active=0 即可隐藏选项；
  · 保留枚举编码不删除 —— 历史单据若已写入 ap_offset / cash 仍可解析名称。

幂等: UPDATE 按 (enum_type_id, code) 命中，重复执行无副作用。
回滚: 恢复 ap_offset / cash 的 is_active=1。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v445__rebate_disable_unimplemented_fulfillment_options'

ENUM_TABLE = 'enum_values'
ENUM_TYPE_ID = 'rebate_settlement_method'
DISABLED_CODES = ('ap_offset', 'cash')
KEPT_CODE = 'credit_note'


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, table):
    from meta.migrations._migration_schema import has_table
    return has_table(conn, table)


def _set_active(conn, active):
    rows = conn.execute(
        'SELECT code, is_active FROM ' + ENUM_TABLE +
        ' WHERE enum_type_id = ? AND code IN (?, ?)',
        (ENUM_TYPE_ID,) + DISABLED_CODES,
    ).fetchall()
    if not rows:
        print('[v445] SKIP: 枚举 %s 下无 %s 值'
              % (ENUM_TYPE_ID, '/'.join(DISABLED_CODES)))
        return 0
    conn.execute(
        'UPDATE ' + ENUM_TABLE + ' SET is_active = ?'
        ' WHERE enum_type_id = ? AND code IN (?, ?)',
        (active, ENUM_TYPE_ID) + DISABLED_CODES,
    )
    print('[v445] 已设置 is_active=%s: %s'
          % (active, ', '.join('%s(%s->%s)' % (code, old, active)
                               for code, old in rows)))
    return len(rows)


def upgrade(db_path, skip_backup=True):
    path = Path(db_path)
    if not path.exists():
        print('[v445] SKIP: database not found: %s' % path)
        return False

    conn = _connect(path)
    try:
        if not _table_exists(conn, ENUM_TABLE):
            print('[v445] SKIP: %s 表不存在' % ENUM_TABLE)
            return False
        _set_active(conn, 0)
        conn.commit()
        return True
    finally:
        conn.close()


def upgrade_conn(conn):
    if not _table_exists(conn, ENUM_TABLE):
        print('[v445] SKIP: %s 表不存在' % ENUM_TABLE)
        return False
    _set_active(conn, 0)
    return True


def verify_conn(conn):
    if not _table_exists(conn, ENUM_TABLE):
        print('[v445] verify: 缺表 %s' % ENUM_TABLE)
        return False
    placeholders = ', '.join('?' for _ in DISABLED_CODES)
    active = conn.execute(
        'SELECT code FROM ' + ENUM_TABLE +
        ' WHERE enum_type_id = ? AND is_active = 1 AND code IN (%s)'
        % placeholders,
        (ENUM_TYPE_ID,) + DISABLED_CODES,
    ).fetchall()
    if active:
        print('[v445] verify: 未实现形态仍启用: %s'
              % ', '.join(row[0] for row in active))
        return False
    kept = conn.execute(
        'SELECT is_active FROM ' + ENUM_TABLE +
        ' WHERE enum_type_id = ? AND code = ?',
        (ENUM_TYPE_ID, KEPT_CODE),
    ).fetchone()
    if kept and kept[0] != 1:
        print('[v445] verify: %s 被误停用（is_active=%s）'
              % (KEPT_CODE, kept[0]))
        return False
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False

    conn = _connect(path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn):
    if not _table_exists(conn, ENUM_TABLE):
        return False
    _set_active(conn, 1)
    return True


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        return False

    conn = _connect(path)
    try:
        if not rollback_conn(conn):
            return False
        conn.commit()
        print('[v445] rollback: 已恢复 %s 的启用状态'
              % '/'.join(DISABLED_CODES))
        return True
    finally:
        conn.close()


migrate = upgrade


if __name__ == '__main__':
    import sys

    db = sys.argv[1] if len(sys.argv) > 1 else 'meta/architecture.db'
    upgrade(db)