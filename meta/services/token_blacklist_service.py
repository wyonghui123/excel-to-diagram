# -*- coding: utf-8 -*-
"""
JWT Token黑名单服务

登出后Token失效 - 通过在数据库中存储Token哈希实现
"""

import hashlib
import threading
import os
import logging
from datetime import datetime
from typing import Optional

from meta.core.safe_connect import safe_connect_for_read, safe_connect_for_write

logger = logging.getLogger(__name__)

class TokenBlacklistService:
    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._init()
        return cls._instance

    def _init(self):
        self._db_path = os.environ.get('TOKEN_BLACKLIST_DB')
        if not self._db_path:
            schema_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            self._db_path = os.path.join(schema_dir, 'token_blacklist.db')
        self._pg_ready_ds_ids = set()
        if self._platform_pg_data_source() is None:
            self._ensure_table()

    def _platform_pg_data_source(self):
        """[P2 批 51] 平台库为 PostgreSQL 时返回平台数据源（单库语义：跟随当前
        应用/测试 PG 数据源）；SQLite 环境返回 None，沿用本地 sqlite 文件（存量行为）。"""
        try:
            from meta.core.datasource import get_platform_data_source
            ds = get_platform_data_source()
        except Exception:  # noqa: BLE001 - 解析失败回落本地文件
            return None
        dialect = str(getattr(ds, 'dialect', '') or '').lower()
        if dialect in ('postgresql', 'postgres', 'pg'):
            return ds
        return None

    def _ensure_pg_table(self, ds):
        key = id(ds)
        if key in self._pg_ready_ds_ids:
            return
        ds.execute(
            'CREATE TABLE IF NOT EXISTS token_blacklist ('
            'token_hash TEXT PRIMARY KEY,'
            'blacklisted_at TEXT NOT NULL,'
            'expires_at TEXT NOT NULL)'
        )
        ds.execute('CREATE INDEX IF NOT EXISTS idx_expires_at ON token_blacklist(expires_at)')
        if hasattr(ds, 'commit'):
            ds.commit()
        self._pg_ready_ds_ids.add(key)

    def _ensure_table(self):
        # [V007.41 BUG-FIX] 用 safe_connect_for_write 统一 L0 入口
        with safe_connect_for_write(self._db_path, force_no_tx=True) as conn:
            conn.execute('''
                CREATE TABLE IF NOT EXISTS token_blacklist (
                    token_hash TEXT PRIMARY KEY,
                    blacklisted_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                )
            ''')
            conn.execute('CREATE INDEX IF NOT EXISTS idx_expires_at ON token_blacklist(expires_at)')
            conn.commit()

    def _hash_token(self, token: str) -> str:
        return hashlib.sha256(token.encode('utf-8')).hexdigest()

    def _cleanup_expired(self):
        # [V007.41 BUG-FIX] 用 safe_connect_for_write 统一 L0 入口
        # 注意: cleanup 每次请求都触发, 用 force_no_tx=True 保持独立轻量事务
        now = datetime.utcnow().isoformat()
        pg_ds = self._platform_pg_data_source()
        if pg_ds is not None:
            self._ensure_pg_table(pg_ds)
            pg_ds.execute('DELETE FROM token_blacklist WHERE expires_at < ?', (now,))
            if hasattr(pg_ds, 'commit'):
                pg_ds.commit()
            return
        with safe_connect_for_write(self._db_path, force_no_tx=True) as conn:
            conn.execute('DELETE FROM token_blacklist WHERE expires_at < ?', (now,))
            conn.commit()

    def add_to_blacklist(self, token: str, expires_at: datetime):
        self._cleanup_expired()
        token_hash = self._hash_token(token)
        pg_ds = self._platform_pg_data_source()
        if pg_ds is not None:
            self._ensure_pg_table(pg_ds)
            pg_ds.execute(
                'INSERT INTO token_blacklist (token_hash, blacklisted_at, expires_at) '
                'VALUES (?, ?, ?) ON CONFLICT (token_hash) DO UPDATE SET '
                'blacklisted_at = EXCLUDED.blacklisted_at, '
                'expires_at = EXCLUDED.expires_at',
                (token_hash, datetime.utcnow().isoformat(), expires_at.isoformat()),
            )
            if hasattr(pg_ds, 'commit'):
                pg_ds.commit()
            return
        # [V007.41 BUG-FIX] 用 safe_connect_for_write 统一 L0 入口
        with safe_connect_for_write(self._db_path, force_no_tx=True) as conn:
            conn.execute(
                'INSERT OR REPLACE INTO token_blacklist (token_hash, blacklisted_at, expires_at) VALUES (?, ?, ?)',
                (token_hash, datetime.utcnow().isoformat(), expires_at.isoformat())
            )
            conn.commit()

    def is_blacklisted(self, token: str) -> bool:
        pg_ds = self._platform_pg_data_source()
        if pg_ds is not None:
            try:
                self._cleanup_expired()
                cursor = pg_ds.execute(
                    'SELECT 1 FROM token_blacklist WHERE token_hash = ?',
                    (self._hash_token(token),),
                )
                return cursor.fetchone() is not None
            except Exception as e:  # noqa: BLE001 - 降级为"未黑名单"(不要 500)
                logger.warning(
                    "[P2] is_blacklisted(pg) error: %s | fallback to False", e
                )
                return False
        # [V007.41 BUG-FIX] 包裹 retry 处理 disk I/O error
        # 背景: 这是最高频热路径, 每条 API 请求都调.
        # 修法: 5 次 retry + 指数 backoff, 跟 V007.40 一致.
        import time as _time
        import random as _random
        last_err = None
        for attempt in range(5):
            try:
                self._cleanup_expired()
                token_hash = self._hash_token(token)
                # [V007.41] 用 safe_connect_for_read 统一 L0 入口
                with safe_connect_for_read(self._db_path) as conn:
                    cursor = conn.execute(
                        'SELECT 1 FROM token_blacklist WHERE token_hash = ?',
                        (token_hash,)
                    )
                    return cursor.fetchone() is not None
            except Exception as e:
                last_err = e
                err_str = str(e).lower()
                is_retryable = (
                    'disk i/o' in err_str or
                    'database is locked' in err_str or
                    'database is busy' in err_str
                )
                if not is_retryable:
                    # [V007.41] 不可重试错误: 降级为"未黑名单"(不要 500)
                    logger.warning(
                        "[V007.41] is_blacklisted non-retryable error: %s | "
                        "fallback to False (not blacklisted)", e
                    )
                    return False
                if attempt < 4:
                    delay = 0.05 * (2 ** attempt) + _random.uniform(0, 0.02)
                    logger.warning(
                        "[V007.41] is_blacklisted retry %d/5 sleep %.3fs: %s",
                        attempt + 1, 5, delay, e
                    )
                    _time.sleep(delay)
                    continue
        # 重试耗尽: 降级为"未黑名单", 避免 500
        logger.error(
            "[V007.41] is_blacklisted retry exhausted: %s | fallback to False", last_err
        )
        return False

    @classmethod
    def reset(cls):
        with cls._lock:
            cls._instance = None


token_blacklist_service = TokenBlacklistService()