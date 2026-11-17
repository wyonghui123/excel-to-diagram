# -*- coding: utf-8 -*-
"""[P0-1] 枚举单一真源：YAML 期望 CHECK ↔ generated_schema.sql 快照

spec-platform-metadata-completeness-2026-11-17 §3.2 测试 A（L0，单文件 <2s）。

不另写 YAML 解析器：直接用 sync_schema 已有的装载与比对函数
  get_all_meta_objects()   → build_expected_schema()
  load_snapshot_schema()   → meta/schemas/generated_schema.sql
  compare_schema()

快照落后于 YAML（加了枚举值但没跑 `sync_schema --generate`）时本文件失败，
并在断言信息里列出表.列 与期望/实际值。

真库漂移（YAML 加了枚举、迁移没跟着重建 CHECK）由
meta/tests/integration/test_schema_migration_drift.py 覆盖。
"""
import pytest

pytestmark = pytest.mark.unit

from meta.tools.sync_schema import (
    build_expected_schema,
    compare_schema,
    get_all_meta_objects,
    load_snapshot_schema,
)

_MAX_REPORT_LINES = 40


def _drift_lines(report):
    """把 compare_schema 的报告摊平成可读行（超出上限时截断并注明总数）。"""
    lines = [
        '[{0}] {1}'.format(key, item)
        for key in ('missing_tables', 'missing_columns', 'type_mismatches', 'check_missing')
        for item in report.get(key, [])
    ]
    if len(lines) <= _MAX_REPORT_LINES:
        return lines
    return lines[:_MAX_REPORT_LINES] + [
        '... 其余 {0} 项省略'.format(len(lines) - _MAX_REPORT_LINES)]


def test_snapshot_is_readable():
    actual = load_snapshot_schema()
    assert actual, 'meta/schemas/generated_schema.sql 缺失或无法解析'
    assert len(actual) > 100, '快照表数量异常: {0}'.format(len(actual))


def test_yaml_schema_matches_generated_snapshot():
    expected = build_expected_schema(get_all_meta_objects())
    assert expected, 'YAML 元数据未加载'

    report = compare_schema(expected, load_snapshot_schema())
    drift = _drift_lines(report)
    assert not drift, (
        'YAML 期望结构与 generated_schema.sql 漂移'
        '（修复：python -m meta.tools.sync_schema --generate）:\n  '
        + '\n  '.join(drift))
