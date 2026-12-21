# -*- coding: utf-8 -*-
"""L18 18.1/18.2 守卫：drift 基线/系统列归一 + 单库裸表名唯一性（LINT-9）。"""
import pytest

pytestmark = pytest.mark.unit

from meta import get_meta_object, registry
from meta.core.datasource import get_data_source
from meta.core.schema_generator import SchemaComparator, SchemaGenerator
from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
from meta.tools import drift_check, schema_lint


def _load_registry():
    if not registry.list_objects():
        register_from_directory(get_yaml_schema_dir())


def test_comparator_ignores_generator_injected_system_columns(tmp_path):
    _load_registry()
    obj = get_meta_object('item')
    assert obj is not None
    ds = get_data_source('sqlite', database=str(tmp_path / 'drift.db'))
    sql = SchemaGenerator(dialect='sqlite').generate_create_table(obj)
    assert 'tenant_id' in sql
    ds.execute(sql)
    ds.commit()

    report = SchemaComparator(ds).compare(obj)
    assert report['exists'] is True
    assert report['missing_columns'] == []
    assert report['extra_columns'] == []
    assert report['type_mismatches'] == []

    ds.execute('ALTER TABLE {0} ADD COLUMN unexpected_col TEXT'.format(obj.table_name))
    ds.commit()
    report2 = SchemaComparator(ds).compare(obj)
    assert 'unexpected_col' in report2['extra_columns']


def test_drift_baseline_allows_known_legacy_only():
    baseline = drift_check._load_baseline()
    known = {
        'object_id': 'permission',
        'exists': True,
        'missing_columns': [],
        'extra_columns': ['created_by', 'updated_at'],
        'type_mismatches': [],
    }
    assert drift_check._is_baselined(known, baseline) is True
    new_drift = dict(known, extra_columns=['created_by', 'brand_new_col'])
    assert drift_check._is_baselined(new_drift, baseline) is False


def test_single_db_bare_table_name_guard():
    schemas = [
        {'id': 'a', 'table_name': 'shared_things'},
        {'id': 'b', 'table_name': 'shared_things'},
    ]
    issues = schema_lint._lint_single_db_bare_table_names(schemas)
    assert [item['rule'] for item in issues] == ['LINT-9']

    view_alias = [
        {'id': 'a', 'table_name': 'shared_things'},
        {'id': 'b', 'table_name': 'shared_things', 'is_view': True},
    ]
    assert schema_lint._lint_single_db_bare_table_names(view_alias) == []

    current = list(schema_lint._iter_schemas())
    assert schema_lint._lint_single_db_bare_table_names(current) == []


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
