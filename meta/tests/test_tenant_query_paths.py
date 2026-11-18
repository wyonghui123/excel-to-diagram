# ALLOW_RAW_SQL: 用例在 tmp_path 临时库自建 tenant_query_demo 表与种子（不触碰共享库）
# -*- coding: utf-8 -*-
"""租户隔离 P2 读写路径补齐（T7.1 / T7.2 / T7.3）

覆盖三处绕过拦截器的路径：
- SQLDataSource.batch_insert 批量写是否落当前租户
- ActionExecutor._do_export 导出是否强制租户过滤
- QueryService（search / full_text_search / suggest / aggregate）是否显式加租户条件
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.unit

from meta.core.action_executor import ActionExecutor
from meta.core.models import FieldType, MetaField, MetaObject, registry
from meta.core.rule_executor import RuleEngine
from meta.core.sql_adapters import SQLiteAdapter
from meta.core.table_name_validator import register_table_name
from meta.core.tenant_context import tenant_scope
from meta.services.query_models import AggregateMeasure, AggregateRequest, SearchRequest
from meta.services.query_service import (
    QueryService,
    clear_thread_user_id,
    set_thread_user,
)

TABLE = 'annotations'
OBJECT_ID = 'tenant_query_demo'


@pytest.fixture(autouse=True)
def admin_user():
    """QueryService._apply_data_permission 无用户上下文时 fail-closed（id = -1），
    这里注入 admin 线程用户，让用例只验证租户条件。"""
    set_thread_user({'user_id': 1, 'username': 'tenant-test', 'permissions': ['*']})
    yield
    clear_thread_user_id()


@pytest.fixture()
def ds(tmp_path):
    register_table_name(TABLE)
    data_source = SQLiteAdapter()
    data_source.connect(path=str(tmp_path / 'tenant_query.db'))
    data_source.execute(
        'CREATE TABLE {0} ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'name TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)'.format(TABLE)
    )
    data_source.commit()
    return data_source


@pytest.fixture()
def meta_obj():
    obj = MetaObject(
        id=OBJECT_ID,
        name='租户查询演示',
        table_name=TABLE,
        fields=[
            MetaField(id='id', name='ID', field_type=FieldType.INTEGER,
                      db_column='id', required=True, unique=True),
            MetaField(id='name', name='名称', field_type=FieldType.STRING,
                      db_column='name'),
        ],
    )
    registry.register(obj)
    yield obj
    registry.unregister(OBJECT_ID)


def _seed(ds):
    ds.execute(
        "INSERT INTO {0} (name, tenant_id) VALUES ('t1-row', 1), ('t2-row', 2)".format(TABLE)
    )
    ds.commit()


def _names(rows):
    return [row.get('name') for row in rows]


def test_batch_insert_attributes_current_tenant(ds):
    with tenant_scope(2):
        count = ds.batch_insert(TABLE, [{'name': 'a'}, {'name': 'b'}])

    assert count == 2
    rows = ds.execute(
        "SELECT name, tenant_id FROM {0} ORDER BY id".format(TABLE)
    ).fetchall()
    assert rows == [('a', 2), ('b', 2)]


def test_export_filters_current_tenant(ds, meta_obj):
    _seed(ds)
    executor = ActionExecutor(ds, RuleEngine(ds), audit_enabled=False)

    with tenant_scope(2):
        result = executor._do_export(meta_obj, {})

    assert result.success
    assert _names(result.data) == ['t2-row']


def test_query_service_search_scoped_to_tenant(ds, meta_obj):
    _seed(ds)
    service = QueryService(ds)

    with tenant_scope(2):
        result = service.search(SearchRequest(object_type=OBJECT_ID))

    assert _names(result.data) == ['t2-row']
    assert result.total == 1


def test_query_service_full_text_search_scoped_to_tenant(ds, meta_obj):
    _seed(ds)
    service = QueryService(ds)

    with tenant_scope(2):
        result = service.full_text_search('row', object_types=[OBJECT_ID])

    assert _names(result[OBJECT_ID]) == ['t2-row']


def test_query_service_suggest_scoped_to_tenant(ds, meta_obj):
    _seed(ds)
    service = QueryService(ds)

    with tenant_scope(2):
        values = service.suggest(OBJECT_ID, 'name', 't')

    assert values == ['t2-row']


def test_query_service_aggregate_scoped_to_tenant(ds, meta_obj):
    _seed(ds)
    service = QueryService(ds)

    with tenant_scope(2):
        result = service.aggregate(AggregateRequest(
            object_type=OBJECT_ID,
            measures=[AggregateMeasure(field='id', aggregation='count')],
        ))

    assert result.success
    assert list(result.data[0].values()) == [1]


def test_tenant_column_cache_keyed_by_db_path_and_reset(tmp_path):
    """列探针缓存按库路径共享，且 reset 后能感知新增列（T7.7）。"""
    from meta.core.tenant_sql_guard import has_tenant_column, reset_tenant_column_cache

    db_file = str(tmp_path / 'plain.db')
    first = SQLiteAdapter()
    first.connect(path=db_file)
    first.execute('CREATE TABLE {0} (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT)'.format(TABLE))
    first.commit()

    assert has_tenant_column(first, TABLE) is False

    # 同库路径的新实例直接命中缓存（不再 PRAGMA）
    second = SQLiteAdapter()
    second.connect(path=db_file)
    assert has_tenant_column(second, TABLE) is False

    # 加列后未 reset：仍是旧的 False（这正是迁移后必须 reset 的原因）
    second.execute('ALTER TABLE {0} ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1'.format(TABLE))
    second.commit()
    assert has_tenant_column(second, TABLE) is False

    reset_tenant_column_cache(TABLE)
    assert has_tenant_column(second, TABLE) is True
