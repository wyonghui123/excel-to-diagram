# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件需要构造人员证件表 DDL 并直查密文列与回填状态
"""PII 存量加密回填测试（AC11 / §10.2）。

覆盖:
  1. v468 回填状态表迁移；
  2. 明文 → 密文 + 检索哈希 + 末四位；
  3. 重复执行幂等；批量分页；dry-run 不写回；已加密行跳过；
  4. 回填状态 running 时读取侧守卫返回 True，完成后恢复；
  5. 目标表缺失时安全跳过。
"""
import sqlite3

import pytest

from meta.core import pii_crypto
from meta.core.sql_adapters import SQLiteAdapter
from meta.services import pii_backfill_service as svc

TABLE = 'person_identifications'
PLAIN = '110101199001011234'

ID_DDL = (
    'CREATE TABLE IF NOT EXISTS person_identifications ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT,'
    'tenant_id INTEGER NOT NULL DEFAULT 1,'
    'id_type TEXT,'
    'id_number_encrypted TEXT,'
    'id_number_hash TEXT,'
    'id_number_last4 TEXT)'
)


@pytest.fixture()
def db_path(tmp_path):
    from meta.core.models import registry
    from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
    from meta.migrations.v468__pii_backfill_state import migrate as migrate_v468

    if registry.get('person_identification') is None:
        register_from_directory(get_yaml_schema_dir())

    path = tmp_path / 'pii_backfill.db'
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(ID_DDL)
        conn.commit()
    finally:
        conn.close()
    assert migrate_v468(str(path)) is True
    return str(path)


@pytest.fixture()
def ds(db_path):
    adapter = SQLiteAdapter()
    adapter.connect(path=db_path)
    yield adapter
    adapter.disconnect()


def _insert_plain(ds, value=PLAIN, tenant_id=1):
    return ds.insert(TABLE, {
        'tenant_id': tenant_id,
        'id_type': 'national_id',
        'id_number_encrypted': value,
    })


def _row(ds, row_id):
    return ds.query(
        'SELECT id_number_encrypted, id_number_hash, id_number_last4 '
        'FROM person_identifications WHERE id = ?', (row_id,))[0]


class TestMigration:
    def test_v468_creates_state_table(self, db_path):
        from meta.migrations.v468__pii_backfill_state import verify

        result = verify(db_path)
        assert result['ok'] is True
        assert result['checks']['table.pii_backfill_state'] is True


class TestTargets:
    def test_collect_targets_includes_identification(self):
        targets = {item['column']: item for item in svc.collect_targets()}
        target = targets['id_number_encrypted']
        assert target['table'] == TABLE
        assert target['hash_column'] == 'id_number_hash'
        assert target['hash_normalizer'] == 'national_id'
        assert target['last4_column'] == 'id_number_last4'


class TestBackfill:
    def test_encrypts_and_derives_hash_and_last4(self, ds):
        row_id = _insert_plain(ds)
        summary = svc.backfill_all(ds, table=TABLE)
        assert summary['encrypted'] == 1

        stored = _row(ds, row_id)
        assert stored['id_number_encrypted'].startswith('enc:')
        assert stored['id_number_hash'] == pii_crypto.hash_field(
            PLAIN, field_type='national_id')
        assert stored['id_number_last4'] == PLAIN[-4:]

        plaintext = pii_crypto.decrypt_field(
            stored['id_number_encrypted'], tenant_id=1, table=TABLE,
            column='id_number_encrypted', level='L3')
        assert plaintext == PLAIN

    def test_idempotent_second_run(self, ds):
        row_id = _insert_plain(ds)
        first = svc.backfill_all(ds, table=TABLE)
        cipher_after_first = _row(ds, row_id)['id_number_encrypted']
        second = svc.backfill_all(ds, table=TABLE)

        assert first['encrypted'] == 1
        assert second['encrypted'] == 0
        assert _row(ds, row_id)['id_number_encrypted'] == cipher_after_first

    def test_batch_pagination_processes_all_rows(self, ds):
        for index in range(3):
            _insert_plain(ds, value='1101011990010112%02d' % index)
        summary = svc.backfill_all(ds, table=TABLE, batch_size=2)

        assert summary['encrypted'] == 3
        rows = ds.query(
            'SELECT id_number_encrypted FROM person_identifications')
        assert all(row['id_number_encrypted'].startswith('enc:') for row in rows)

    def test_dry_run_does_not_write(self, ds):
        row_id = _insert_plain(ds)
        summary = svc.backfill_all(ds, table=TABLE, dry_run=True)

        assert summary['encrypted'] == 1
        assert _row(ds, row_id)['id_number_encrypted'] == PLAIN
        assert svc.is_backfill_running(ds, TABLE) is False

    def test_already_encrypted_rows_are_skipped(self, ds):
        row_id = _insert_plain(ds, value='enc:already-token')
        summary = svc.backfill_all(ds, table=TABLE)

        assert summary['encrypted'] == 0
        assert _row(ds, row_id)['id_number_encrypted'] == 'enc:already-token'

    def test_missing_table_is_skipped(self, ds):
        summary = svc.backfill_table(
            ds, {'table': 'ghost_table', 'column': 'secret',
                 'level': 'L3'})
        assert summary['skipped'] is True
        assert summary['encrypted'] == 0


class TestReadGuard:
    def test_state_transitions(self, ds):
        _insert_plain(ds)
        svc.backfill_all(ds, table=TABLE)
        assert svc.is_backfill_running(ds, TABLE) is False

        svc._mark(ds, TABLE, 'running')
        assert svc.is_backfill_running(ds, TABLE) is True

        svc._mark(ds, TABLE, 'done', scanned=1, encrypted=1)
        assert svc.is_backfill_running(ds, TABLE) is False

    def test_missing_state_table_is_not_running(self, db_path):
        from meta.core.datasource import get_data_source
        from meta.migrations.v468__pii_backfill_state import rollback

        rollback(db_path)
        raw = get_data_source('sqlite', database=db_path)
        assert svc.is_backfill_running(raw, TABLE) is False

# --- P2 PG 兼容（批 71）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
