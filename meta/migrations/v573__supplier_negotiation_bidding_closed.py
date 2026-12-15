# -*- coding: utf-8 -*-
"""v573 —— supplier_negotiations 状态 closed 重命名为 bidding_closed。

背景：``closed`` 是状态语义规范（D-SU-03 / §3.2）保留的终态词，不可有出边；
供应商议价中的 ``closed`` 实际语义是「报价已截止、待评估」，仍要流转到
evaluating / awarded / cancelled，故改名为 ``bidding_closed``。

本迁移：
  1. 重建 supplier_negotiations（SQLite 无法修改 CHECK），CHECK 值改为 bidding_closed；
  2. 存量 status='closed' 行更新为 'bidding_closed'；
  3. 恢复原表索引。

幂等：DDL 已含 bidding_closed 时直接跳过；verify 校验 CHECK 与数据。
"""
import sqlite3

MIGRATION_NAME = 'v573__supplier_negotiation_bidding_closed'

TABLE = 'supplier_negotiations'
OLD_CHECK = ("CHECK (status IN ('draft', 'published', 'closed', "
             "'evaluating', 'awarded', 'cancelled'))")
NEW_CHECK = ("CHECK (status IN ('draft', 'published', 'bidding_closed', "
             "'evaluating', 'awarded', 'cancelled'))")


def _table_sql(conn):
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (TABLE,)).fetchone()
    return row[0] if row else ''


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        sql = _table_sql(conn)
        if not sql:
            print('[v573] [SKIP] %s 表不存在' % TABLE)
            return True
        if OLD_CHECK not in sql:
            print('[v573] [SKIP] 已是新 CHECK，无需重建')
            return True

        cols = [row[1] for row in conn.execute('PRAGMA table_info(%s)' % TABLE)]
        indexes = [row[0] for row in conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' "
            "AND tbl_name=? AND sql IS NOT NULL", (TABLE,))]
        select_exprs = [
            ("CASE WHEN status='closed' THEN 'bidding_closed' ELSE status END"
             if c == 'status' else '"%s"' % c)
            for c in cols
        ]
        col_list = ', '.join('"%s"' % c for c in cols)

        print('[v573] 开始: 重建 %s 状态 CHECK closed → bidding_closed' % TABLE)
        conn.execute('PRAGMA foreign_keys=OFF')
        conn.execute('BEGIN')
        conn.execute('ALTER TABLE %s RENAME TO %s_v325_old' % (TABLE, TABLE))
        conn.execute(sql.replace(OLD_CHECK, NEW_CHECK))
        conn.execute(
            'INSERT INTO %s (%s) SELECT %s FROM %s_v325_old'
            % (TABLE, col_list, ', '.join(select_exprs), TABLE))
        conn.execute('DROP TABLE %s_v325_old' % TABLE)
        for index_sql in indexes:
            conn.execute(index_sql)
        conn.commit()
        print('[v573] 完成: 表已重建，存量 closed 行已迁移')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute('PRAGMA foreign_keys=ON')
        conn.close()


def verify(db_path):
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        sql = _table_sql(conn)
        if not sql:
            print('[v573 verify] [SKIP] 表不存在')
            return True
        bad = []
        if OLD_CHECK in sql:
            bad.append('CHECK 仍含旧值 closed')
        if 'bidding_closed' not in sql:
            bad.append('CHECK 缺少 bidding_closed')
        if bad:
            print('[v573 verify] [FAIL] ' + '; '.join(bad))
            return False
        row = conn.execute(
            "SELECT COUNT(*) FROM %s WHERE status='closed'" % TABLE).fetchone()
        if row and row[0]:
            print('[v573 verify] [FAIL] 仍有 %d 行 status=closed' % row[0])
            return False
        print('[v573 verify] [OK]')
        return True
    finally:
        conn.close()
