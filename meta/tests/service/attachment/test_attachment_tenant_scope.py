# -*- coding: utf-8 -*-
"""[平台附件] 租户隔离（P0-B）。

覆盖：
  · 上传字节落 `tenants/<tid>/attachments/...`，元数据写 tenant_id；
  · 跨租户读取（下载 / 列表）表现为不存在（404 / 空）；
  · 存量 `attachments/...` 布局的 storage_key 仍可解析。
"""

import sqlite3
from io import BytesIO

import pytest
from werkzeug.datastructures import FileStorage

from meta.core.datasource import get_data_source
from meta.core.tenant_context import tenant_scope
from meta.core.tenant_sql_guard import reset_tenant_column_cache
from meta.migrations import v269__platform_attachment as v269
from meta.services import attachment_service, attachment_storage
from meta.services.attachment_service import (
    AttachmentError,
    init_attachment_service,
    list_by_target,
    open_content,
    upload_and_link,
)
from meta.services.attachment_storage import KEY_RE

pytestmark = pytest.mark.unit

TARGET_TYPE = 'sales_order'
TARGET_TABLE = 'sales_orders'
TARGET_DDL = 'CREATE TABLE IF NOT EXISTS %s (id INTEGER PRIMARY KEY)' % TARGET_TABLE

ENUM_DDL = (
    'CREATE TABLE IF NOT EXISTS enum_types ('
    'id VARCHAR(200) PRIMARY KEY, name VARCHAR(200) NOT NULL, '
    "category VARCHAR(200) NOT NULL CHECK (category IN ('system', 'business')), "
    'mutability VARCHAR(200) NOT NULL, description TEXT, created_at DATETIME);'
    'CREATE TABLE IF NOT EXISTS enum_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id VARCHAR(200) NOT NULL, '
    'code VARCHAR(200) NOT NULL, name VARCHAR(200) NOT NULL, '
    'sort_order INTEGER DEFAULT 0, is_system INTEGER DEFAULT 0, '
    'is_active INTEGER DEFAULT 1, created_at DATETIME);'
)

USER = {'user_id': 1, 'user_name': 'tester', 'is_admin': True}


def _pdf(name='contract.pdf', size=1024):
    body = b'%PDF-1.4\n' + b'0' * max(0, size - 9)
    return FileStorage(stream=BytesIO(body), filename=name,
                       content_type='application/pdf')


def _ensure_registry():
    from meta.core.models import registry
    if not registry._initialized:
        from meta.core.yaml_loader import (register_from_directory,
                                           get_yaml_schema_dir)
        register_from_directory(get_yaml_schema_dir())


@pytest.fixture
def storage_root(tmp_path, monkeypatch):
    root = tmp_path / 'storage'
    root.mkdir()
    monkeypatch.setenv('ATTACHMENT_STORAGE_ROOT', str(root))
    monkeypatch.setenv('ATTACHMENT_MAX_FILE_SIZE_MB', '5')
    monkeypatch.setenv('ATTACHMENT_MAX_PER_TARGET', '0')
    attachment_storage.reset()
    yield root
    attachment_storage.reset()


@pytest.fixture
def ds(tmp_path, storage_root):
    path = tmp_path / 'attachment_tenant.db'
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(ENUM_DDL)
        conn.commit()
    finally:
        conn.close()
    assert v269.migrate(path) is True

    conn = sqlite3.connect(str(path))
    try:
        conn.execute('ALTER TABLE attachments '
                     'ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1')
        conn.execute('ALTER TABLE attachment_links '
                     'ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1')
        conn.execute(TARGET_DDL)
        conn.commit()
    finally:
        conn.close()

    _ensure_registry()
    reset_tenant_column_cache()
    data_source = get_data_source('sqlite', database=str(path))
    from meta.tests.factories._raw_sql_bridge import insert
    insert(data_source, TARGET_TABLE, rows=[{'id': 1}])
    data_source.commit()
    attachment_service._table_cache.clear()
    init_attachment_service(data_source)
    try:
        yield data_source
    finally:
        init_attachment_service(None)
        attachment_service._table_cache.clear()


def test_upload_writes_tenant_storage_key_and_row(ds, storage_root):
    result = upload_and_link(_pdf(), TARGET_TYPE, 1, user=USER, tenant_id=2)

    attachment = result['attachment']
    assert attachment['storage_key'].startswith('tenants/2/attachments/')
    assert (storage_root / attachment['storage_key']).is_file()
    row = attachment_service._get_attachment(attachment['id'], 2)
    assert row['tenant_id'] == 2


def test_cross_tenant_read_is_invisible(ds, storage_root):
    result = upload_and_link(_pdf(), TARGET_TYPE, 1, user=USER, tenant_id=2)
    attachment_id = result['attachment']['id']

    with tenant_scope(1):
        with pytest.raises(AttachmentError) as excinfo:
            open_content(attachment_id, user=USER)
        assert excinfo.value.status == 404
        assert list_by_target(TARGET_TYPE, 1, user=USER)['total'] == 0

    with tenant_scope(2):
        _, path = open_content(attachment_id, user=USER)
        assert path.is_file()
        assert list_by_target(TARGET_TYPE, 1, user=USER)['total'] == 1


def test_legacy_storage_key_still_resolves(storage_root):
    legacy_key = 'attachments/2026/11/ab/' + 'a' * 64
    legacy_path = storage_root / legacy_key
    legacy_path.parent.mkdir(parents=True)
    legacy_path.write_bytes(b'legacy')

    assert KEY_RE.match(legacy_key)
    assert attachment_storage.get_storage().local_path(legacy_key) == legacy_path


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
