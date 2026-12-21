# -*- coding: utf-8 -*-
"""共享只读健康数据源与 collector 注册（T-00）。"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional


class DataSourceUnavailable(RuntimeError):
    """数据源不存在/不可读：必须显式失败，不得伪装 skipped PASS。"""


class SqliteReadOnlyDataSource:
    """最小只读 SQLite 数据源（URI mode=ro，不写库）。"""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self._conn: Optional[sqlite3.Connection] = None
        self._tables: Optional[set] = None
        self._columns: Dict[str, List[str]] = {}

    def __enter__(self) -> 'SqliteReadOnlyDataSource':
        self.ensure_available()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass
            self._conn = None

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            self.ensure_available()
            try:
                conn = sqlite3.connect(
                    'file:%s?mode=ro' % self.db_path.as_posix(), uri=True)
            except sqlite3.Error as exc:
                raise DataSourceUnavailable(
                    '无法打开只读数据源 %s: %s' % (self.db_path, exc)) from exc
            conn.row_factory = sqlite3.Row
            self._conn = conn
        return self._conn

    def ensure_available(self) -> None:
        if not self.db_path.exists():
            raise DataSourceUnavailable('数据源不存在: %s' % self.db_path)
        if not self.db_path.is_file():
            raise DataSourceUnavailable('数据源不是文件: %s' % self.db_path)

    def query(self, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
        conn = self._connect()
        try:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]
        except sqlite3.Error as exc:
            raise DataSourceUnavailable('查询失败（%s）: %s' % (self.db_path, exc)) from exc

    def _table_set(self) -> set:
        if self._tables is None:
            rows = self.query("SELECT name FROM sqlite_master WHERE type='table'")
            self._tables = {str(r.get('name')) for r in rows}
        return self._tables

    def table_exists(self, table: str) -> bool:
        return str(table) in self._table_set()

    def table_columns(self, table: str) -> List[str]:
        key = str(table)
        if key not in self._columns:
            rows = self.query('PRAGMA table_info("%s")' % key.replace('"', '""'))
            self._columns[key] = [str(r.get('name')) for r in rows]
        return list(self._columns[key])

    def scalar(self, sql: str, params: tuple = ()) -> int:
        rows = self.query(sql, params)
        if not rows:
            return 0
        first = rows[0]
        return int(list(first.values())[0] or 0)


class CollectorRegistry:
    """领域 collector 注册表；未知 domain 显式报错而非回退其他领域。"""

    def __init__(self) -> None:
        self._collectors: Dict[str, Callable[..., Optional[Dict[str, Any]]]] = {}

    def register(self, name: str, fn: Callable[..., Optional[Dict[str, Any]]]) -> None:
        self._collectors[str(name)] = fn

    def get(self, name: str) -> Optional[Callable[..., Optional[Dict[str, Any]]]]:
        return self._collectors.get(str(name))

    def names(self) -> List[str]:
        return sorted(self._collectors)

    def __contains__(self, name: str) -> bool:
        return str(name) in self._collectors
