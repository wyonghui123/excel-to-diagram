# -*- coding: utf-8 -*-
"""边缘节点离线队列（FR-012 待建项）。

依据: docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md §FR-012

口径:
  · 断网期间的作业确认先写本地 SQLite 队列（独立文件，不写平台库）；
  · 幂等键 = ``task_id + client_token``：同一组合重复入队只保留一条；
  · 恢复后按入队顺序重放（``ORDER BY id``），成功标记 replayed；
  · 重放抛错按业务冲突处理：标记 conflict 并记录错误，可由调用方通过
    ``on_conflict`` 转入 ``task_exceptions`` 异常单（本模块不建业务规则）；
  · 默认遇冲突即停，避免后续确认越过失败的顺序点；调用方可显式关闭。
  · 本模块只做暂存/排序/重放编排，不 import 作业服务。
"""
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

STATUS_PENDING = 'pending'
STATUS_REPLAYED = 'replayed'
STATUS_CONFLICT = 'conflict'

_TASK_ID_INT_RE = re.compile(r'^-?\d+$')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS edge_offline_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    client_token TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (task_id, client_token)
);
CREATE INDEX IF NOT EXISTS idx_edge_offline_queue_status
    ON edge_offline_queue (status, id);
"""


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _task_key(task_id: Any) -> str:
    """把 task_id 归一为队列键（字符串），空值直接拒绝。"""
    if task_id is None:
        raise ValueError('task_id 不能为空')
    text = str(task_id).strip()
    if not text:
        raise ValueError('task_id 不能为空')
    return text


def _restore_task_id(value: str) -> Any:
    """还原入队时的 task_id 类型；非标准整数形式（如 '007'）保持字符串。"""
    text = str(value)
    if _TASK_ID_INT_RE.match(text) and str(int(text)) == text:
        return int(text)
    return text


class OfflineQueue:
    """单文件 SQLite 离线队列。

    Args:
        db_path: 队列库文件路径；目录不存在时自动创建。
    """

    def __init__(self, db_path: Any):
        if not db_path:
            raise ValueError('db_path 不能为空')
        self.db_path = os.fspath(db_path)
        self._ensure_schema()

    # ── 存储 ──────────────────────────────────────────────
    @contextmanager
    def _session(self):
        parent = os.path.dirname(os.path.abspath(self.db_path))
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _ensure_schema(self) -> None:
        with self._session() as conn:
            conn.executescript(_SCHEMA)

    @staticmethod
    def _to_item(row: sqlite3.Row) -> Dict[str, Any]:
        payload = row['payload']
        try:
            payload = json.loads(payload) if payload else {}
        except ValueError:
            payload = {}
        return {
            'id': row['id'],
            'task_id': _restore_task_id(row['task_id']),
            'client_token': row['client_token'],
            'payload': payload,
            'status': row['status'],
            'attempts': row['attempts'],
            'last_error': row['last_error'],
            'created_at': row['created_at'],
            'updated_at': row['updated_at'],
        }

    # ── 写入 ──────────────────────────────────────────────
    def enqueue(self, task_id: Any, client_token: str,
                payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """入队一条待重放确认；同 ``task_id + client_token`` 重复入队不新增。

        Returns:
            dict: ``id`` / ``task_id`` / ``client_token`` / ``status`` / ``duplicate``。
        """
        key = _task_key(task_id)
        token = str(client_token or '').strip()
        if not token:
            raise ValueError('client_token 不能为空')
        now = _utcnow()
        body = json.dumps(payload or {}, ensure_ascii=False, sort_keys=True)
        with self._session() as conn:
            cur = conn.execute(
                'INSERT OR IGNORE INTO edge_offline_queue '
                '(task_id, client_token, payload, status, attempts, '
                ' created_at, updated_at) '
                'VALUES (?, ?, ?, ?, 0, ?, ?)',
                (key, token, body, STATUS_PENDING, now, now))
            inserted = cur.rowcount > 0
            row = conn.execute(
                'SELECT * FROM edge_offline_queue '
                'WHERE task_id = ? AND client_token = ?',
                (key, token)).fetchone()
        item = self._to_item(row)
        item['duplicate'] = not inserted
        return item

    def pending(self, limit: int = 100) -> List[Dict[str, Any]]:
        """按入队顺序返回待重放条目。"""
        size = max(1, int(limit))
        with self._session() as conn:
            rows = conn.execute(
                'SELECT * FROM edge_offline_queue '
                'WHERE status = ? ORDER BY id LIMIT ?',
                (STATUS_PENDING, size)).fetchall()
        return [self._to_item(row) for row in rows]

    def mark_replayed(self, queue_id: int) -> None:
        with self._session() as conn:
            conn.execute(
                'UPDATE edge_offline_queue SET status = ?, last_error = NULL, '
                'updated_at = ? WHERE id = ?',
                (STATUS_REPLAYED, _utcnow(), int(queue_id)))

    def mark_conflict(self, queue_id: int, error: Any) -> None:
        with self._session() as conn:
            conn.execute(
                'UPDATE edge_offline_queue SET status = ?, last_error = ?, '
                'updated_at = ? WHERE id = ?',
                (STATUS_CONFLICT, str(error)[:2000], _utcnow(), int(queue_id)))

    def stats(self) -> Dict[str, int]:
        with self._session() as conn:
            rows = conn.execute(
                'SELECT status, COUNT(*) AS n FROM edge_offline_queue '
                'GROUP BY status').fetchall()
        counts = {STATUS_PENDING: 0, STATUS_REPLAYED: 0, STATUS_CONFLICT: 0}
        for row in rows:
            counts[row['status']] = row['n']
        counts['total'] = sum(
            counts[key] for key in (STATUS_PENDING, STATUS_REPLAYED, STATUS_CONFLICT))
        return counts

    # ── 重放 ──────────────────────────────────────────────
    def replay(self, submit: Callable[[Any, Dict[str, Any], str], Any],
               limit: int = 100, stop_on_conflict: bool = True,
               on_conflict: Optional[Callable[[Dict[str, Any], Exception], Any]] = None
               ) -> Dict[str, Any]:
        """按序重放待重放条目。

        Args:
            submit: ``submit(task_id, payload, client_token)``；由调用方注入作业
                确认服务（服务自身按 ``client_token`` 幂等，见 ``work_execution_service``）。
            limit: 单轮最多重放条数。
            stop_on_conflict: 遇冲突是否停止本轮（默认 True，保持严格顺序）。
            on_conflict: 冲突回调 ``on_conflict(item, exc)``，用于转异常单。

        Returns:
            dict: 重放统计与冲突明细。
        """
        if not callable(submit):
            raise TypeError('submit 必须是可调用对象')

        items = self.pending(limit=limit)
        replayed = 0
        conflict_items: List[Dict[str, Any]] = []
        stopped = False

        for item in items:
            with self._session() as conn:
                conn.execute(
                    'UPDATE edge_offline_queue '
                    'SET attempts = attempts + 1, updated_at = ? WHERE id = ?',
                    (_utcnow(), item['id']))
            try:
                submit(item['task_id'], item['payload'], item['client_token'])
            except Exception as exc:  # noqa: BLE001 - 冲突转异常单由调用方处理
                error = '%s: %s' % (type(exc).__name__, exc)
                self.mark_conflict(item['id'], error)
                conflict_items.append({
                    'task_id': item['task_id'],
                    'client_token': item['client_token'],
                    'error': error,
                })
                if on_conflict is not None:
                    on_conflict(item, exc)
                if stop_on_conflict:
                    stopped = True
                    break
                continue
            self.mark_replayed(item['id'])
            replayed += 1

        return {
            'attempted': len(items),
            'replayed': replayed,
            'conflicts': len(conflict_items),
            'conflict_items': conflict_items,
            'stopped_on_conflict': stopped,
            'pending': self.stats()[STATUS_PENDING],
        }