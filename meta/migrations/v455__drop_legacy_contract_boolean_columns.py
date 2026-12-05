# -*- coding: utf-8 -*-
"""[v455 2026-12-04] 清理 v444/v454 遗留的合同域旧布尔列（DB-COLUMN 死列）

背景:
  v444 在「新旧列并存」场景只 WARN 跳过；v454 把旧列值回填到 is_* 新列后
  旧列仍保留，成为无引用的死列。本迁移在确认新列存在后 DROP 旧列。

范围:
  contract_types.allow_release / requires_signature / auto_renew /
  obligation_enabled；contracts.signature_required；
  contract_clauses.mandatory；contract_template_clauses.required

前置（已人工核验）:
  7 个旧列均无索引 / 触发器 / 视图引用，也无列级 CHECK；新列已存在。

幂等:
  旧列不存在即 SKIP；新列不存在时只 WARN 不删（避免丢失唯一副本）。

回滚:
  ADD COLUMN 旧列并用新列值回填（数据可恢复，列位置与默认值可能与原表不同）。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v455__drop_legacy_contract_boolean_columns'

COLUMNS = (
    # (table, legacy_column, current_column)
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
        print('[v455] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        for table, legacy, current in COLUMNS:
            if table not in tables:
                print('[v455] SKIP: 表 {0} 不存在'.format(table))
                continue
            cols = _columns(conn, table)
            if legacy not in cols:
                print('[v455] SKIP: {0}.{1} 已不存在'.format(table, legacy))
                continue
            if current not in cols:
                print('[v455] WARN: {0} 缺新列 {1}，保留旧列不删'.format(
                    table, current))
                continue
            conn.execute('ALTER TABLE {0} DROP COLUMN {1}'.format(
                _quote(table), _quote(legacy)))
            print('[v455] DROP: {0}.{1}'.format(table, legacy))
        conn.commit()
        return True
    except Exception as exc:
        conn.rollback()
        print('[v455] 失败: {0}'.format(exc))
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not Path(db_path).exists():
        print('[v455 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    problems = []
    try:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        for table, legacy, current in COLUMNS:
            if table not in tables:
                problems.append('缺少表 {0}'.format(table))
                continue
            cols = _columns(conn, table)
            if legacy in cols:
                problems.append('旧列仍存在 {0}.{1}'.format(table, legacy))
            if current not in cols:
                problems.append('缺少新列 {0}.{1}'.format(table, current))
    finally:
        conn.close()
    if problems:
        for problem in problems:
            print('[v455 verify] FAIL: {0}'.format(problem))
        return False
    print('[v455 verify] PASS: 7 个旧布尔列已删除，新列齐备')
    return True


def downgrade(db_path: Path, skip_backup: bool = False) -> bool:
    if not Path(db_path).exists():
        print('[v455] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        for table, legacy, current in reversed(COLUMNS):
            if table not in tables:
                continue
            cols = _columns(conn, table)
            if legacy in cols or current not in cols:
                continue
            conn.execute(
                'ALTER TABLE {0} ADD COLUMN {1} INTEGER NOT NULL DEFAULT 0'
                .format(_quote(table), _quote(legacy)))
            conn.execute(
                'UPDATE {0} SET {1} = {2}'.format(
                    _quote(table), _quote(legacy), _quote(current)))
            print('[v455] RESTORE: {0}.{1}'.format(table, legacy))
        conn.commit()
        return True
    except Exception as exc:
        conn.rollback()
        print('[v455] 回滚失败: {0}'.format(exc))
        raise
    finally:
        conn.close()