# ALLOW_RAW_SQL: 本文件直接构造 staging 行并回填 created_at，验证 TTL 清理入口（守卫豁免）
# -*- coding: utf-8 -*-
"""迁移维护入口测试：`python -m meta.tools.migration maintenance`。

覆盖 M2-06 / M4-02 的运维闭环：
  · 过期普通批次被清理；
  · 含 invalid / error_code 的批次永久保留；
  · 空工件目录不报错。
"""

import contextlib
import io
import json

import pytest

from meta.tools import migration as cli

pytestmark = pytest.mark.unit

_CREATE = (
    "CREATE TABLE IF NOT EXISTS import_staging_rows ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, batch_no TEXT, row_no INTEGER, "
    "object_type TEXT, status TEXT, error_code TEXT, created_at TEXT)")
_OLD = '2020-01-01T00:00:00'


@pytest.fixture()
def staged_db(tmp_path):
    ds = cli._build_data_source(str(tmp_path / 'maintenance.db'))
    ds.execute(_CREATE)
    ds.execute(
        'INSERT INTO import_staging_rows '
        '(batch_no, row_no, object_type, status, error_code, created_at) '
        "VALUES ('OK-1', 2, 'thing', 'imported', NULL, ?)", (_OLD,))
    ds.execute(
        'INSERT INTO import_staging_rows '
        '(batch_no, row_no, object_type, status, error_code, created_at) '
        "VALUES ('BAD-1', 2, 'thing', 'invalid', 'REQUIRED_MISSING', ?)",
        (_OLD,))
    ds.commit()
    return ds


def test_maintenance_purges_expired_and_keeps_error_batches(staged_db, tmp_path):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(
            ['maintenance', '--staging-ttl', '7', '--artifact-days', '30',
             '--artifacts-root', str(tmp_path / 'artifacts')],
            data_source=staged_db)

    assert code == 0, err.getvalue()
    payload = json.loads(out.getvalue())
    assert payload['staging_rows_purged'] == 1
    assert payload['artifact_runs_cleaned'] == 0
    remaining = staged_db.execute(
        'SELECT batch_no FROM import_staging_rows').fetchall()
    assert [row[0] for row in remaining] == ['BAD-1']
