# -*- coding: utf-8 -*-
"""HU 异常队列（Phase 1，NFR-007）。

定位：可重试的「投影/冲销未落地」事实集中入队，禁止静默吞掉。
  · 写入方：v421 清障（DUPLICATE_EVENT / DUAL_PARENT / DUPLICATE_REVERSAL）、
    冲销失败（HU_REVERSE_FAILED）；
  · 读取方：doctor / 运维巡检（list(status='pending')）。

表结构见 v421__hu_ssot_hardening.py；缺表时 enqueue 返回 None（旧测试库兼容）。
"""

import json
import sqlite3
from typing import Any, Dict, List, Optional

from meta.core.coercion import now_str

# 表名恒为物理表：未建模为 BO（异常队列流水），平台检查按例外登记基线。
EXC_TABLE = 'hu_exceptions'

PENDING_STATUSES = ('pending', 'retrying')


class _ConnectionAdapter:
    """把历史 sqlite3.Connection 适配为 DataSource 最小读写接口。

    只覆盖异常队列 / 审计写入所需方法，不替代完整 DataSource。
    """

    in_transaction = False

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def query(self, sql: str, params=()) -> List[Dict[str, Any]]:
        cur = self._conn.execute(sql, params or ())
        cols = [item[0] for item in (cur.description or ())]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def execute(self, sql: str, params=()):
        return self._conn.execute(sql, params or ())

    def _execute(self, sql: str, params, table: str):
        """统一执行入口：显式传表名，供租户护栏识别封装模式。"""
        return self._conn.execute(sql, params)

    def insert(self, table: str, data: Dict[str, Any]):
        keys = list(data.keys())
        sql = 'INSERT INTO {0} ({1}) VALUES ({2})'.format(
            table, ', '.join(keys), ', '.join('?' for _ in keys))
        cursor = self._execute(sql, [data[key] for key in keys], table)
        return getattr(cursor, 'lastrowid', None)

    def update(self, table: str, record_id: Any, data: Dict[str, Any]):
        keys = list(data.keys())
        sql = 'UPDATE {0} SET {1} WHERE id = ?'.format(
            table, ', '.join('{0} = ?'.format(key) for key in keys))
        return self._execute(
            sql, [data[key] for key in keys] + [record_id], table)

    def commit(self) -> None:
        self._conn.commit()


def ensure_data_source(obj):
    """把历史 sqlite3.Connection 适配为 DataSource 最小接口（幂等）。"""
    if obj is None:
        return None
    if hasattr(obj, 'query') and hasattr(obj, 'insert'):
        return obj
    return _ConnectionAdapter(obj)


class HuExceptionService:
    def __init__(self, ds):
        self.ds = ds
        self._exists: Optional[bool] = None
        self._doc_cols: Optional[bool] = None

    @classmethod
    def from_any(cls, obj) -> 'HuExceptionService':
        """兼容 `sqlite3.Connection` 调用方（生产路径一律传 DataSource）。"""
        return cls(ensure_data_source(obj))

    def _table_exists(self) -> bool:
        if self._exists is None:
            try:
                rows = self.ds.query(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' "
                    "AND name = ?", [EXC_TABLE])
                self._exists = bool(rows)
            except Exception:  # noqa: BLE001 - 探测失败按缺表处理
                self._exists = False
        return self._exists

    def _has_doc_columns(self) -> bool:
        """v505 是否已给 hu_exceptions 增列 doc_type/doc_id（旧库降级为旧维度）。"""
        if self._doc_cols is None:
            try:
                rows = self.ds.query('PRAGMA table_info(hu_exceptions)')
                names = {str(row.get('name') or '') for row in rows}
                self._doc_cols = {'doc_type', 'doc_id'} <= names
            except Exception:  # noqa: BLE001 - 探测失败按旧库处理
                self._doc_cols = False
        return self._doc_cols

    # ------------------------------------------------------------------
    # 写入
    # ------------------------------------------------------------------
    def enqueue(self, stage: str, error_code: str,
                error_message: Optional[str] = None,
                org_id: Optional[int] = None,
                doc_type: Optional[str] = None, doc_id: Optional[int] = None,
                line_id: Optional[int] = None,
                hu_id: Optional[int] = None,
                hu_txn_id: Optional[int] = None,
                payload: Optional[Dict[str, Any]] = None,
                severity: str = 'high') -> Optional[int]:
        """入队一条异常；同 (error_code, stage, hu_id, hu_txn_id, doc) 的未决项去重。"""
        if not self._table_exists():
            return None
        has_doc_cols = self._has_doc_columns()
        sql = ('SELECT id FROM hu_exceptions WHERE error_code = ? AND stage = ? '
               'AND COALESCE(hu_id, -1) = COALESCE(?, -1) '
               'AND COALESCE(hu_txn_id, -1) = COALESCE(?, -1) ')
        params: List[Any] = [error_code, stage, hu_id, hu_txn_id]
        if has_doc_cols:
            sql += ("AND COALESCE(doc_type, '') = COALESCE(?, '') "
                    'AND COALESCE(doc_id, -1) = COALESCE(?, -1) ')
            params += [doc_type, doc_id]
        sql += 'AND status IN (?, ?)'
        params += [PENDING_STATUSES[0], PENDING_STATUSES[1]]
        existing = self.ds.query(sql, params)
        if existing:
            return int(existing[0]['id'])
        body = dict(payload or {})
        if doc_type is not None:
            body.setdefault('doc_type', doc_type)
        if doc_id is not None:
            body.setdefault('doc_id', doc_id)
        if line_id is not None:
            body.setdefault('line_id', line_id)
        record = {
            'org_id': org_id,
            'hu_id': hu_id,
            'hu_txn_id': hu_txn_id,
            'error_code': error_code,
            'severity': severity,
            'stage': stage,
            'payload': json.dumps(body, ensure_ascii=False),
            'status': 'pending',
            'last_error': error_message,
            'created_at': now_str(),
        }
        if has_doc_cols:
            record['doc_type'] = doc_type
            record['doc_id'] = doc_id
        exception_id = self.ds.insert(EXC_TABLE, record)
        return int(exception_id or 0)

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def count(self, error_code: Optional[str] = None,
              status: str = 'pending') -> int:
        """只读计数（FR-009）：巡检与告警只用一条 SQL，不加载明细。"""
        if not self._table_exists():
            return 0
        sql = 'SELECT COUNT(*) AS total FROM hu_exceptions WHERE 1 = 1'
        params: List[Any] = []
        if status:
            sql += ' AND status = ?'
            params.append(status)
        if error_code:
            sql += ' AND error_code = ?'
            params.append(error_code)
        rows = self.ds.query(sql, params)
        return int(rows[0]['total']) if rows else 0

    def list(self, status: Optional[str] = None,
             error_code: Optional[str] = None,
             limit: int = 100) -> List[Dict[str, Any]]:
        if not self._table_exists():
            return []
        sql = 'SELECT * FROM hu_exceptions WHERE 1 = 1'
        params: List[Any] = []
        if status:
            sql += ' AND status = ?'
            params.append(status)
        if error_code:
            sql += ' AND error_code = ?'
            params.append(error_code)
        sql += ' ORDER BY id DESC LIMIT ?'
        params.append(int(limit))
        return self.ds.query(sql, params)

    # ------------------------------------------------------------------
    # 处置
    # ------------------------------------------------------------------
    def retry(self, exception_id: int, handler=None) -> Dict[str, Any]:
        """重试一条异常；handler(row) 成功即视为已解决，失败仅记录 last_error。"""
        if not self._table_exists():
            return {'ok': False, 'reason': 'table_missing'}
        rows = self.ds.query('SELECT * FROM hu_exceptions WHERE id = ?',
                             [exception_id])
        if not rows:
            return {'ok': False, 'reason': 'not_found'}
        row = rows[0]
        self.ds.execute(
            "UPDATE hu_exceptions SET status = 'retrying', "
            'retry_count = retry_count + 1, updated_at = ? WHERE id = ?',
            [now_str(), exception_id])
        if handler is None:
            return {'ok': True, 'status': 'retrying', 'handled': False}
        try:
            handler(row)
        except Exception as exc:  # noqa: BLE001 - 重试失败留在队列，不抛出
            self.ds.update('hu_exceptions', exception_id, {
                'last_error': str(exc),
                'updated_at': now_str(),
            })
            return {'ok': False, 'status': 'retrying', 'error': str(exc)}
        self.resolve(exception_id, resolved_by='auto-retry')
        return {'ok': True, 'status': 'resolved', 'handled': True}

    def give_up(self, exception_id: int,
                last_error: Optional[str] = None) -> bool:
        """重试耗尽：置死信终态 gave_up（TEXT 新值，无 DDL）。"""
        if not self._table_exists():
            return False
        data = {
            'status': 'gave_up',
            'resolved_at': now_str(),
            'resolved_by': 'retry-exhausted',
            'updated_at': now_str(),
        }
        if last_error is not None:
            data['last_error'] = last_error
        cursor = self.ds.update(EXC_TABLE, exception_id, data)
        return bool(getattr(cursor, 'rowcount', 0))

    def resolve(self, exception_id: int,
                resolved_by: Optional[str] = None) -> bool:
        if not self._table_exists():
            return False
        cursor = self.ds.execute(
            "UPDATE hu_exceptions SET status = 'resolved', resolved_at = ?, "
            'resolved_by = ?, updated_at = ? WHERE id = ?',
            [now_str(), resolved_by, now_str(), exception_id])
        return bool(getattr(cursor, 'rowcount', 0))