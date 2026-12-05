# -*- coding: utf-8 -*-
"""v454 —— 战略合同域布尔列回填（新旧列并存场景）

背景:
  v444 只处理「旧列存在且新列不存在」的重命名。但主库升级路径是先跑
  sync_schema（按当前 YAML 给既有 contract* 表补出 is_* 新列），再跑迁移，
  于是 v444 执行时新旧列同时存在 → 只 WARN 跳过（见 v444 _do_rename）。
  后果: v440 种子写入旧列，应用按 YAML 读新列，读到的是默认值。

做什么:
  对 7 组 (旧列, 新列) 同时存在的表，把旧列值回填到新列（COALESCE，保留
  新列已有非空值）。旧列保留为死列 —— 不做 DROP COLUMN，避免受索引/触发器
  依赖影响；全新建库只有新列，本迁移自动 SKIP。

幂等: 回填只写「旧列有值」的行，重复执行无副作用。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

COLUMNS = (
    ('contract_types', 'allow_release', 'is_allow_release'),
    ('contract_types', 'requires_signature', 'is_signature_required'),
    ('contract_types', 'auto_renew', 'is_auto_renew'),
    ('contract_types', 'obligation_enabled', 'is_obligation_enabled'),
    ('contracts', 'signature_required', 'is_signature_required'),
    ('contract_clauses', 'mandatory', 'is_mandatory'),
    ('contract_template_clauses', 'required', 'is_required'),
)


def _quote(name: str) -> str:
    return '"{0}"'.format(name.replace('"', '""'))


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute(
        'PRAGMA table_info({0})'.format(_quote(table)))}


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not Path(db_path).exists():
        print('[v454] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        total = 0
        for table, old, new in COLUMNS:
            if table not in tables:
                continue
            cols = _columns(conn, table)
            if old not in cols or new not in cols:
                continue
            cursor = conn.execute(
                'UPDATE {t} SET {n} = COALESCE({o}, {n}) '
                'WHERE {o} IS NOT NULL AND ({n} IS NULL OR {n} <> {o})'
                .format(t=_quote(table), o=_quote(old), n=_quote(new)))
            total += cursor.rowcount or 0
            print('[v454] [BACKFILL] {0}.{1} → {2}: {3} 行'.format(
                table, old, new, cursor.rowcount))
        conn.commit()
        print('[v454] 完成：回填 {0} 行'.format(total))
        return True
    except Exception as e:
        conn.rollback()
        print('[v454] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not Path(db_path).exists():
        print('[v454 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        problems = []
        for table, old, new in COLUMNS:
            if table not in tables:
                continue
            cols = _columns(conn, table)
            if old not in cols or new not in cols:
                continue
            diff = conn.execute(
                'SELECT COUNT(*) FROM {t} WHERE {o} IS NOT NULL AND '
                '({n} IS NULL OR {n} <> {o})'
                .format(t=_quote(table), o=_quote(old), n=_quote(new))
            ).fetchone()[0]
            if diff:
                problems.append('{0}.{1} 未回填 {2} 行'.format(table, new, diff))
        if problems:
            print('[v454 verify] FAIL: ' + '; '.join(problems))
            return False
        print('[v454 verify] PASS')
        return True
    finally:
        conn.close()