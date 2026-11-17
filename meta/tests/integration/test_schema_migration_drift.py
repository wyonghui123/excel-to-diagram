# -*- coding: utf-8 -*-
"""[P0-1] 迁移链 ↔ YAML 期望结构：0 漂移（v294 类问题防线）

spec-platform-metadata-completeness-2026-11-17 §3.2 测试 B（L2，慢）。

流程（全程只碰 tmp_path，不启停服务、不读真实库）：
  1. 临时空 SQLite
  2. sync_schema_from_meta()：按当前 YAML 建基线（= 新库启动路径）
  3. MigrationRunner 依次执行 meta/migrations/ 全部迁移
  4. load_db_schema() 读实际结构 → compare_schema(YAML 期望)
  5. 断言四类差异为空

为什么必须跑真迁移：v294 的 CHECK 是在迁移里手写的，YAML 加枚举值不会
自动改迁移；只有「基线 + 全量迁移后比对」才能发现「重建表时用了旧 CHECK」。
"""
import pytest

pytestmark = [pytest.mark.integration, pytest.mark.slow]

from meta.core.datasource import get_data_source
from meta.core.migration_runner import run_all_migrations
from meta.core.schema_generator import sync_schema_from_meta
from meta.tools.sync_schema import (
    build_expected_schema,
    compare_schema,
    get_all_meta_objects,
    load_db_schema,
)

_MAX_REPORT_LINES = 60

# 已知历史遗留漂移（本次不修，避免把元数据退役扩大成跨模块改动）：
# YAML 仍声明 group_data_permissions，但迁移链已把它当作旧表：
#   v072 RENAME → org_data_permissions；v089 DROP legacy
# 因此「新库按 YAML 建表 + 全量迁移」终态必然缺这张表。生产库同样没有该表，
# 属 YAML 侧残留，清理需同时处理 E2E 生成物，另立任务。
LEGACY_RETIRED_TABLES = {'group_data_permissions'}


def _drift_lines(report):
    lines = [
        '[{0}] {1}'.format(key, item)
        for key in ('missing_columns', 'type_mismatches', 'check_missing')
        for item in report.get(key, [])
    ]
    lines += [
        '[missing_tables] {0}'.format(item)
        for item in report.get('missing_tables', [])
        if item not in LEGACY_RETIRED_TABLES
    ]
    if len(lines) <= _MAX_REPORT_LINES:
        return lines
    return lines[:_MAX_REPORT_LINES] + [
        '... 其余 {0} 项省略'.format(len(lines) - _MAX_REPORT_LINES)]


@pytest.fixture(scope='module')
def migrated_schema(tmp_path_factory):
    """临时库：YAML 基线 + 全量迁移 → 实际结构。"""
    db_path = tmp_path_factory.mktemp('migration_drift') / 'drift.db'
    ds = get_data_source('sqlite', path=str(db_path))
    try:
        meta_objects = get_all_meta_objects()
        sync_schema_from_meta(ds, meta_objects)
        run_all_migrations(ds)
        actual = load_db_schema(ds)
    finally:
        ds.disconnect()
    return build_expected_schema(meta_objects), actual


def test_migrations_do_not_drift_from_yaml(migrated_schema):
    expected, actual = migrated_schema
    report = compare_schema(expected, actual)
    drift = _drift_lines(report)
    assert not drift, (
        '全量迁移后的库结构与 YAML 期望漂移（典型原因：迁移里手写的建表/重建 DDL '
        '没跟上 YAML 的枚举/类型变更）:\n  ' + '\n  '.join(drift))
