# -*- coding: utf-8 -*-
"""P2 收尾项单测：订阅唯一性 / 对象类型校验 / 事件词表收敛 / 事件索引迁移。

覆盖:
  - P2-1：同用户 + 对象类型 + 通道唯一（API 查重 + v290 唯一索引 + 去重合并）
  - P2-2：change_events 组合索引迁移
  - P2-3：订阅 object_type 必须存在于元数据注册表
  - P2-4：订阅 event_types 收敛到 canonical，未知词拒收

# ALLOW_RAW_SQL: v290 迁移测试在 tmp_path 建临时 SQLite（不触碰业务库）
# ALLOW_SQLITE_SYNTAX: v290 迁移临时表 DDL / sqlite_master 经 new_compat_conn 翻译，双后端已验证。
"""
import json

from meta.api import notification_api
from meta.core.change_event_types import normalize_strict
from meta.migrations import v290__notification_p2_indexes as v290


class _FakeDS:
    def __init__(self, rows):
        self.rows = rows

    def find(self, table, filters=None, **kwargs):
        filters = filters or {}
        return [
            row for row in self.rows
            if all(row.get(key) == value for key, value in filters.items())
        ]


class TestNormalizeStrict:
    def test_alias_maps_to_canonical(self):
        assert normalize_strict('create') == 'created'
        assert normalize_strict('Created') == 'created'

    def test_unknown_returns_none(self):
        assert normalize_strict('exploded') is None
        assert normalize_strict('') is None


class TestSubscriptionGuards:
    def test_known_object_type(self):
        assert notification_api._object_type_error('user') is None

    def test_unknown_object_type(self):
        error = notification_api._object_type_error('no_such_object_xyz')
        assert error and 'no_such_object_xyz' in error

    def test_missing_object_type(self):
        assert notification_api._object_type_error('') == 'object_type is required'

    def test_event_types_default_and_alias(self):
        normalized, unknown = notification_api._normalize_event_types(None)
        assert normalized == list(notification_api.DEFAULT_SUBSCRIPTION_EVENT_TYPES)
        assert unknown == []

        normalized, unknown = notification_api._normalize_event_types(
            ['create', 'state_changed', 'create'])
        assert normalized == ['created', 'state_changed']
        assert unknown == []

    def test_event_types_string_and_unknown(self):
        normalized, unknown = notification_api._normalize_event_types('created, explode')
        assert normalized == ['created']
        assert unknown == ['explode']

    def test_duplicate_detection_matches_string_user_ids(self, monkeypatch):
        fake = _FakeDS([
            {'id': 3, 'user_id': '1', 'object_type': 'user', 'channel': 'in_app'},
            {'id': 4, 'user_id': '2', 'object_type': 'user', 'channel': 'in_app'},
        ])
        monkeypatch.setattr(notification_api, 'ds', fake)

        assert notification_api._find_duplicate_subscription(
            '1', 'user', 'in_app')['id'] == 3
        assert notification_api._find_duplicate_subscription(
            '3', 'user', 'in_app') is None
        assert notification_api._find_duplicate_subscription(
            '1', 'user', 'in_app', exclude_id=3) is None


class TestV290Migration:
    @staticmethod
    def _make_db(tmp_path):
        from meta.tests.test_db_support import new_compat_conn
        conn = new_compat_conn('p2.db', tmp_path=tmp_path)
        conn.executescript("""
            CREATE TABLE change_subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                object_type TEXT,
                channel TEXT,
                event_types TEXT,
                enabled INTEGER DEFAULT 1,
                action_required INTEGER DEFAULT 0
            );
            CREATE TABLE change_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                object_type TEXT,
                status TEXT,
                created_at TEXT
            );
        """)
        conn.executemany(
            'INSERT INTO change_subscriptions '
            '(user_id, object_type, channel, event_types, enabled, action_required) '
            'VALUES (?, ?, ?, ?, ?, ?)',
            [
                (1, 'user', 'in_app', '["created"]', 1, 0),
                (1, 'user', 'in_app', '["updated"]', 0, 0),
                (1, 'user', 'in_app', '["created"]', 1, 1),
                (2, 'user', 'in_app', '["created"]', 1, 0),
            ])
        conn.commit()
        return conn

    def test_dedupe_and_indexes(self, tmp_path):
        conn = self._make_db(tmp_path)
        try:
            assert v290.migrate_conn(conn) is True
            conn.commit()

            assert conn.execute(
                'SELECT COUNT(*) FROM change_subscriptions').fetchone()[0] == 2
            kept = conn.execute(
                'SELECT id, event_types, enabled, action_required '
                'FROM change_subscriptions WHERE user_id=1').fetchone()
            assert kept[0] == 3
            assert set(json.loads(kept[1])) == {'created', 'updated'}
            assert kept[2] == 1 and kept[3] == 1

            indexes = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'")}
            assert 'uq_change_subscriptions_user_object_channel' in indexes
            assert 'idx_change_events_type_created' in indexes
            assert 'idx_change_events_status_created' in indexes

            try:
                conn.execute(
                    'INSERT INTO change_subscriptions '
                    '(user_id, object_type, channel, event_types) '
                    "VALUES (1, 'user', 'in_app', '[]')")
                conn.commit()
            except Exception:
                conn.rollback()
            else:
                raise AssertionError('唯一索引未生效')
        finally:
            conn.close()

    def test_idempotent_and_verify(self, tmp_path):
        conn = self._make_db(tmp_path)
        try:
            assert v290.migrate_conn(conn) is True
            conn.commit()
            assert v290.migrate_conn(conn) is True
            conn.commit()
            assert v290.verify_conn(conn) is True
        finally:
            conn.close()

    def test_skip_when_tables_missing(self, tmp_path):
        from meta.tests.test_db_support import new_compat_conn
        conn = new_compat_conn('empty.db', tmp_path=tmp_path)
        try:
            assert v290.migrate_conn(conn) is None
        finally:
            conn.close()


# --- P2 PG 兼容（批 63）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
