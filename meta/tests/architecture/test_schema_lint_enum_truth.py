# -*- coding: utf-8 -*-
"""T0-04：build_enum_truth 对同 enum_type 多迁移累积合并（回归 v367→v615 task_kind）。"""
from pathlib import Path

from meta.tools.schema_lint import build_enum_truth


def test_build_enum_truth_merges_same_type_across_migrations(tmp_path):
    migrations = tmp_path / 'meta' / 'migrations'
    migrations.mkdir(parents=True)
    (migrations / 'v1__enum_a.py').write_text(
        "ENUM_TYPES = (('demo_kind', 'd', 'd', (('a', 'A', 'A'),)),)\n",
        encoding='utf-8')
    (migrations / 'v2__enum_b.py').write_text(
        "ENUM_TYPES = (('demo_kind', 'd', 'd', (('b', 'B', 'B'),)),)\n",
        encoding='utf-8')
    truth = build_enum_truth(migrations)
    assert truth['types']['demo_kind'] == {'a', 'b'}


def test_build_enum_truth_real_repo_has_task_kind_accumulated():
    root = Path(__file__).resolve().parents[3]
    truth = build_enum_truth(root / 'meta' / 'migrations')
    codes = truth['types'].get('task_kind') or set()
    assert 'wms_pick' in codes
    assert 'quality_inspection' in codes
