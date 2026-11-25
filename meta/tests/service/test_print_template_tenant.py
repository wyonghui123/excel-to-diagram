# -*- coding: utf-8 -*-
"""打印模板租户隔离（P0-E）。

覆盖：
  · 模板 / 绑定读写按租户过滤，跨租户不可见；
  · `create_draft(scope_type='tenant')` 未显式给 scope_id 时落到当前租户。
"""

import os
import sqlite3

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core.datasource import get_data_source
from meta.core.models import registry
from meta.core.tenant_context import tenant_scope
from meta.core.tenant_sql_guard import reset_tenant_column_cache
from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
from meta.migrations import v274__print_platform as v274
from meta.migrations import v321__print_template_field_set as v321
from meta.services import print_repository as repo
from meta.services import print_template_service as svc

pytestmark = pytest.mark.unit

BO = 'customer_invoice'


@pytest.fixture
def ds(tmp_path):
    if not registry.list_objects():
        register_from_directory(get_yaml_schema_dir())
    path = tmp_path / 'print_tenant.db'
    assert v274.migrate(path) is True
    assert v321.migrate(path) is True
    conn = sqlite3.connect(str(path))
    try:
        for table in ('print_templates', 'print_bindings'):
            conn.execute('ALTER TABLE %s '
                         'ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1' % table)
        # 与 v286 一致：唯一索引改为含 tenant_id 的复合键
        conn.execute('DROP INDEX IF EXISTS uq_print_template_version')
        conn.execute('CREATE UNIQUE INDEX uq_print_template_version '
                     'ON print_templates (tenant_id, bo_code, type_code, code, '
                     'version)')
        conn.commit()
    finally:
        conn.close()
    reset_tenant_column_cache()

    data_source = get_data_source('sqlite', database=str(path))
    repo.init_print_repository(data_source)
    try:
        yield data_source
    finally:
        repo.init_print_repository(None)


def _insert_template(tenant_id, name):
    with tenant_scope(tenant_id):
        return repo.insert_template({
            'bo_code': BO, 'type_code': 'standard', 'code': 'INV',
            'name': name, 'version': 1, 'status': 'published',
            'html': '<p>x</p>', 'css': '', 'variables_json': '{}',
            'scope_type': 'tenant', 'scope_id': str(tenant_id),
            'created_by': 'tester',
        })


def test_template_reads_are_tenant_scoped(ds):
    tenant1 = _insert_template(1, '租户1模板')
    tenant2 = _insert_template(2, '租户2模板')

    with tenant_scope(1):
        assert repo.get_template(tenant1)['id'] == tenant1
        assert repo.get_template(tenant2) is None
        assert {row['id'] for row in repo.list_templates()} == {tenant1}

    with tenant_scope(2):
        assert repo.get_template(tenant2)['id'] == tenant2
        assert {row['id'] for row in repo.list_templates()} == {tenant2}


def test_bindings_are_tenant_scoped(ds):
    tenant2 = _insert_template(2, '租户2模板')

    with tenant_scope(2):
        repo.insert_binding({
            'bo_code': BO, 'type_code': 'standard', 'scope_type': 'tenant',
            'scope_id': '2', 'template_id': tenant2,
        })

    with tenant_scope(1):
        assert repo.candidate_bindings(BO, 'standard') == []

    with tenant_scope(2):
        candidates = repo.candidate_bindings(BO, 'standard')
        assert [item['template_id'] for item in candidates] == [tenant2]


def test_create_draft_defaults_scope_id_to_current_tenant(ds):
    with tenant_scope(2):
        created = svc.create_draft(
            BO, 'standard', 'DPT', '草稿',
            '<p>{{ doc.bill_to_account_id }}</p>', scope_type='tenant')

    row = created['template']
    assert row['scope_id'] == '2'
    assert row['tenant_id'] == 2
