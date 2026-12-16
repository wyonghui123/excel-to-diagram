# -*- coding: utf-8 -*-
"""PG 运维分派离线单测（§3.13 P0 / G1.5）。

不依赖真实 PG 服务：覆盖 DSN 脱敏、角色 DSN 解析顺序、二进制定位、后端分派与
备份失败清理路径（PG_BIN_DIR 指向空目录触发 pg_dump 缺失）。
"""

from __future__ import annotations

import pytest

from meta.core import db_backends as db
from meta.core import pg_ops
from meta.core.db_backends import BackendConfigError

pytestmark = pytest.mark.unit

PG_DSN = 'postgresql://meta_migrator:s3cret@127.0.0.1:5432/meta_test'
PG_DSN_NO_PW = 'postgresql://meta_migrator@127.0.0.1:5432/meta_test'


def test_mask_dsn_hides_password_and_keeps_shape():
    masked = pg_ops.mask_dsn(PG_DSN)
    assert masked == 'postgresql://meta_migrator:***@127.0.0.1:5432/meta_test'
    assert 's3cret' not in masked
    assert pg_ops.mask_dsn(PG_DSN_NO_PW) == PG_DSN_NO_PW
    assert pg_ops.mask_dsn(None) == ''
    assert pg_ops.mask_dsn('not-a-dsn') == '***'


def test_resolve_ops_pg_dsn_role_env_precedence():
    env = {
        'PG_DSN': 'postgresql://runtime@127.0.0.1:5432/meta_test',
        'META_OPS_DSN': 'postgresql://ops_role@127.0.0.1:5432/meta_test',
    }
    info = pg_ops.resolve_ops_pg_dsn(role='meta_ops', env=env)
    assert info['user'] == 'ops_role'
    assert info['database'] == 'meta_test'

    info = pg_ops.resolve_ops_pg_dsn(role='meta_migrator', env=env)
    assert info['user'] == 'runtime'


def test_resolve_ops_pg_dsn_missing_raises():
    with pytest.raises(BackendConfigError, match='PG_DSN'):
        pg_ops.resolve_ops_pg_dsn(role='meta_migrator', env={})


def test_resolve_ops_pg_dsn_rejects_malformed_dsn():
    env = {'PG_DSN': 'mysql://meta_migrator@127.0.0.1:3306/meta_test'}
    with pytest.raises(BackendConfigError, match='postgresql://'):
        pg_ops.resolve_ops_pg_dsn(role='meta_migrator', env=env)


@pytest.mark.parametrize('backend, expected', [
    ({}, db.BACKEND_SQLITE),
    ({'DB_BACKEND': 'pg'}, db.BACKEND_PG),
    ({'DB_BACKEND': 'sqlite', 'TEST_DB_BACKEND': 'pg'}, db.BACKEND_SQLITE),
])
def test_dispatch_backend_uses_runtime_env_only(backend, expected):
    assert pg_ops.dispatch_backend(env=backend) == expected


def test_find_pg_binary_from_pg_bin_dir(tmp_path):
    exe = tmp_path / ('pg_dump.exe' if pg_ops.os.name == 'nt' else 'pg_dump')
    exe.write_text('', encoding='utf-8')
    found = pg_ops.find_pg_binary('pg_dump', env={'PG_BIN_DIR': str(tmp_path)})
    assert found == str(exe)


def test_find_pg_binary_missing_in_pg_bin_dir(tmp_path):
    with pytest.raises(FileNotFoundError, match='pg_dump'):
        pg_ops.find_pg_binary('pg_dump', env={'PG_BIN_DIR': str(tmp_path)})


def test_pg_dump_backup_missing_binary_fails_without_partial(tmp_path):
    out = tmp_path / 'backup.pgdump'
    err_dir = tmp_path / 'empty_bin'
    err_dir.mkdir()
    with pytest.raises(FileNotFoundError):
        pg_ops.pg_dump_backup(PG_DSN_NO_PW, str(out), env={'PG_BIN_DIR': str(err_dir)})
    assert not out.exists()
    assert not out.with_name(out.name + '.partial').exists()
