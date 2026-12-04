# -*- coding: utf-8 -*-
"""[v456 2026-12-04] 作业类型 profile 增加终端准入与离线许可。

依据:
  - docs/specs/spec-unified-task-mobile-execution-2026-12-04.md §5.1 / §5.2 / §7.1

内容:
  1. task_kind_profiles 增加三列（幂等）：
     is_mobile_enabled / mobile_profile / is_offline_allowed。
  2. seed 五个 WMS 库内移动 kind：允许手持执行，模板 wms_default，允许离线。
  3. wms_count 只预置模板与离线许可，准入保持关闭（等 T16 盘点闭环）。
  4. 校验：is_mobile_enabled=1 的行必须指定模板（不得为 none）。

回滚:
  rollback() 把 seed 恢复为默认值（不动列，兼容旧 SQLite 不支持 DROP COLUMN）。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v456__task_kind_profile_mobile_fields'

PROFILE_TABLE = 'task_kind_profiles'

#: 新列：(列名, 列定义)。布尔列遵循 LINT-6 的 is_ 前缀约定。
NEW_COLUMNS = (
    ('is_mobile_enabled', 'INTEGER NOT NULL DEFAULT 0'),
    ('mobile_profile', "VARCHAR(40) NOT NULL DEFAULT 'none'"),
    ('is_offline_allowed', 'INTEGER NOT NULL DEFAULT 0'),
)

#: 允许手持执行的 WMS 库内移动 kind
MOBILE_SEEDS = (
    'wms_pick', 'wms_putaway', 'wms_replenish', 'wms_move', 'wms_stage',
)

#: 预置模板但暂不放开准入的 kind：(kind, profile, offline_allowed)
PREPARED_SEEDS = (
    ('wms_count', 'count_default', 1),
)

DEFAULT_SEED = (0, 'none', 0)


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn, name) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _column_exists(conn, table, column) -> bool:
    return any(row[1] == column for row in conn.execute(
        'PRAGMA table_info(%s)' % table))


def _seed_defaults(conn, columns_added) -> None:
    """新加列时把存量行显式写成默认值（ADD COLUMN 已有 DEFAULT，此处保证语义）。"""
    if 'is_mobile_enabled' in columns_added:
        conn.execute(
            'UPDATE %s SET is_mobile_enabled = 0 WHERE is_mobile_enabled IS NULL'
            % PROFILE_TABLE)
    if 'mobile_profile' in columns_added:
        conn.execute(
            "UPDATE %s SET mobile_profile = 'none' WHERE mobile_profile IS NULL"
            % PROFILE_TABLE)
    if 'is_offline_allowed' in columns_added:
        conn.execute(
            'UPDATE %s SET is_offline_allowed = 0 WHERE is_offline_allowed IS NULL'
            % PROFILE_TABLE)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v456] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not _table_exists(conn, PROFILE_TABLE):
            print('[v456] %s 不存在，请先执行 schema 同步' % PROFILE_TABLE)
            return False
        conn.execute('BEGIN IMMEDIATE')

        # 1. 加列（幂等）
        added = []
        for column, ddl in NEW_COLUMNS:
            if _column_exists(conn, PROFILE_TABLE, column):
                print('    - [SKIP] 列已存在 %s' % column)
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s'
                         % (PROFILE_TABLE, column, ddl))
            added.append(column)
            print('    - [NEW] %s.%s' % (PROFILE_TABLE, column))

        _seed_defaults(conn, added)

        # 2. WMS 移动类：准入 + 模板 + 离线
        placeholders = ','.join('?' * len(MOBILE_SEEDS))
        conn.execute(
            'UPDATE %s SET is_mobile_enabled = 1, mobile_profile = ?, '
            'is_offline_allowed = 1 WHERE tenant_id = 1 AND kind IN (%s)'
            % (PROFILE_TABLE, placeholders),
            ('wms_default',) + MOBILE_SEEDS)
        print('    - [SEED] 手持准入：%s' % ', '.join(MOBILE_SEEDS))

        # 3. 盘点：预置模板，准入保持关闭
        for kind, profile, offline in PREPARED_SEEDS:
            conn.execute(
                'UPDATE %s SET is_mobile_enabled = 0, mobile_profile = ?, '
                'is_offline_allowed = ? WHERE tenant_id = 1 AND kind = ?'
                % PROFILE_TABLE,
                (profile, offline, kind))
            print('    - [SEED] 预置模板（未放开准入）：%s' % kind)

        # 4. 校验：放开准入必须指定模板
        bad = conn.execute(
            "SELECT kind FROM %s WHERE tenant_id = 1 AND is_mobile_enabled = 1 "
            "AND (mobile_profile IS NULL OR mobile_profile = 'none')"
            % PROFILE_TABLE).fetchall()
        if bad:
            raise ValueError('is_mobile_enabled=1 但模板为 none: %s'
                             % [r[0] for r in bad])

        conn.commit()
        print('[v456] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v456] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v456 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        for column, _ddl in NEW_COLUMNS:
            if not _column_exists(conn, PROFILE_TABLE, column):
                print('[v456 verify] FAIL: 列缺失 %s' % column)
                ok = False
        if not ok:
            print('[v456 verify] FAIL')
            return False
        rows = {r[0]: (r[1], r[2], r[3]) for r in conn.execute(
            'SELECT kind, is_mobile_enabled, mobile_profile, '
            'is_offline_allowed FROM %s WHERE tenant_id = 1' % PROFILE_TABLE)}
        for kind in MOBILE_SEEDS:
            if kind in rows and rows[kind] != (1, 'wms_default', 1):
                print('[v456 verify] FAIL: %s seed 不符 %s'
                      % (kind, rows[kind]))
                ok = False
        for kind, profile, offline in PREPARED_SEEDS:
            if kind in rows and rows[kind] != (0, profile, offline):
                print('[v456 verify] FAIL: %s seed 不符 %s'
                      % (kind, rows[kind]))
                ok = False
        bad = [k for k, (enabled, profile, _o) in rows.items()
               if enabled == 1 and profile in (None, 'none')]
        if bad:
            print('[v456 verify] FAIL: 准入未配模板 %s' % bad)
            ok = False
        print('[v456 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_values = (
            ('is_mobile_enabled', DEFAULT_SEED[0]),
            ('mobile_profile', DEFAULT_SEED[1]),
            ('is_offline_allowed', DEFAULT_SEED[2]),
        )
        for column, value in rollback_values:
            if not _column_exists(conn, PROFILE_TABLE, column):
                continue
            conn.execute('UPDATE %s SET %s = ?' % (PROFILE_TABLE, column),
                         (value,))
        conn.commit()
        print('[v456 rollback] 完成（列不回收，SQLite 旧版本不支持 DROP COLUMN）')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v456 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v456 profile 移动端字段')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[args.command]
    sys.exit(0 if fn(target) else 1)