# ALLOW_SQLITE_SYNTAX: 仅在 tmp_path 建一次性 sqlite3 源库文件，供 test_entry._src_schema_fingerprint 读 sqlite_master 验证指纹，不触达任何测试后端
# -*- coding: utf-8 -*-
"""[AIE-01 2026-12-27] schema DDL 投影指纹测试（快照复用去 mtime 敏感）。

依据: docs/specs/spec-agent-iteration-efficiency-2026-12-27.md §3 AIE-01 / §5 测试矩阵。
"""
from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

import pytest

from meta.core.schema_projection import schema_projection_hash

pytestmark = pytest.mark.unit

YAML_TEMPLATE = """\
id: crm_demo
name: 演示对象
description: 演示描述
table_name: crm_demos
tenancy: tenant
fields:
  - id: id
    name: 主键
    type: integer
    required: true
    unique: true
    semantics: {meaning: 自增主键}
  - id: status
    name: 状态
    type: string
    max_length: 20
    default: new
    description: 状态描述
  - id: amount
    name: 金额
    type: decimal
    precision: 18
    scale: 2
indexes:
  - name: idx_crm_demos_status
    fields: [status]
ui_view_config:
  list: [id, status]
"""


def _make_schema_dir(tmp_path: Path) -> Path:
    d = tmp_path / 'schemas'
    d.mkdir()
    (d / 'generated_schema.sql').write_text('CREATE TABLE crm_demos (id integer);', encoding='utf-8')
    (d / 'generated_schema_pg.sql').write_text('CREATE TABLE crm_demos (id bigint);', encoding='utf-8')
    (d / 'crm_demo.yaml').write_text(YAML_TEMPLATE, encoding='utf-8')
    return d


def test_label_and_ui_text_changes_keep_projection_hash(tmp_path):
    """label / description / name / semantics / ui 等文案改动不改变投影 hash。"""
    d = _make_schema_dir(tmp_path)
    before = schema_projection_hash(d)
    assert before
    text = (d / 'crm_demo.yaml').read_text(encoding='utf-8')
    text = text.replace('演示对象', '演示对象改名').replace('演示描述', '换一段描述')
    text = text.replace('状态\n', '状态标签\n').replace('{meaning: 自增主键}', '{meaning: 主键说明}')
    text = text.replace('list: [id, status]', 'list: [status]')
    (d / 'crm_demo.yaml').write_text(text, encoding='utf-8')
    assert schema_projection_hash(d) == before


def test_structural_field_changes_change_projection_hash(tmp_path):
    """字段类型 / max_length / default / unique 等结构改动必须改变投影 hash。"""
    d = _make_schema_dir(tmp_path)
    before = schema_projection_hash(d)
    text = (d / 'crm_demo.yaml').read_text(encoding='utf-8')
    for old, new in (
        ('max_length: 20', 'max_length: 32'),
        ('default: new', "default: 'fresh'"),
        ('type: decimal', 'type: number'),
        ('fields: [status]', 'fields: [status, amount]'),
    ):
        (d / 'crm_demo.yaml').write_text(text.replace(old, new), encoding='utf-8')
        assert schema_projection_hash(d) != before, old


def test_generated_ddl_change_changes_projection_hash(tmp_path):
    """生成物 DDL 变化（如索引/约束细节）即使 YAML 未改也要变化。"""
    d = _make_schema_dir(tmp_path)
    before = schema_projection_hash(d)
    (d / 'generated_schema.sql').write_text(
        'CREATE TABLE crm_demos (id integer); CREATE INDEX idx_x ON crm_demos(id);',
        encoding='utf-8')
    assert schema_projection_hash(d) != before


def test_invalid_yaml_returns_empty(tmp_path):
    """YAML 解析失败返回空串（调用方按不可复用保守处理）。"""
    d = _make_schema_dir(tmp_path)
    (d / 'broken.yaml').write_text('id: [unclosed', encoding='utf-8')
    assert schema_projection_hash(d) == ''


def _load_test_entry(tmp_project: Path):
    root = Path(__file__).resolve().parents[3]
    spec = importlib.util.spec_from_file_location(
        'test_entry_aie01_probe', root / 'scripts' / 'test_entry.py')
    mod = importlib.util.module_from_spec(spec)
    old = None
    import os
    old = os.environ.get('TEST_PROJECT_ROOT')
    os.environ['TEST_PROJECT_ROOT'] = str(tmp_project)
    try:
        spec.loader.exec_module(mod)
    finally:
        if old is None:
            os.environ.pop('TEST_PROJECT_ROOT', None)
        else:
            os.environ['TEST_PROJECT_ROOT'] = old
    return mod


def _build_tmp_project(tmp_path: Path):
    proj = tmp_path / 'proj'
    (proj / 'meta' / 'tests').mkdir(parents=True)
    schema_dir = proj / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True)
    (schema_dir / 'generated_schema.sql').write_text('CREATE TABLE crm_demos (id integer);', encoding='utf-8')
    (schema_dir / 'generated_schema_pg.sql').write_text('CREATE TABLE crm_demos (id bigint);', encoding='utf-8')
    (schema_dir / 'crm_demo.yaml').write_text(YAML_TEMPLATE, encoding='utf-8')
    src = tmp_path / 'src.db'
    conn = sqlite3.connect(str(src))
    try:
        conn.execute('CREATE TABLE crm_demos (id integer PRIMARY KEY, status text)')
        conn.commit()
    finally:
        conn.close()
    return proj, schema_dir, src


def test_src_schema_fingerprint_ignores_label_text(tmp_path):
    """集成：test_entry._src_schema_fingerprint 对 label 文案改动保持稳定。"""
    proj, schema_dir, src = _build_tmp_project(tmp_path)
    mod = _load_test_entry(proj)
    before = mod._src_schema_fingerprint(src)
    assert before
    text = (schema_dir / 'crm_demo.yaml').read_text(encoding='utf-8')
    (schema_dir / 'crm_demo.yaml').write_text(
        text.replace('演示对象', '改名对象'), encoding='utf-8')
    assert mod._src_schema_fingerprint(src) == before
    (schema_dir / 'crm_demo.yaml').write_text(
        text.replace('max_length: 20', 'max_length: 64'), encoding='utf-8')
    assert mod._src_schema_fingerprint(src) != before


def test_warm_schema_guard_timeout_configurable(monkeypatch, tmp_path):
    """[AIE-02] 预热超时可通过 TEST_WARM_GUARD_TIMEOUT 配置，超时只降级不抛错。"""
    proj, _, _ = _build_tmp_project(tmp_path)
    mod = _load_test_entry(proj)

    captured = {}

    class _R:
        returncode = 0

    def _fake_run(cmd, **kwargs):
        captured['timeout'] = kwargs.get('timeout')
        return _R()

    monkeypatch.setenv('TEST_WARM_GUARD_TIMEOUT', '17')
    monkeypatch.setattr(mod.subprocess, 'run', _fake_run)
    mod._warm_schema_guard(str(tmp_path / 'x.db'))
    assert captured['timeout'] == 17

    monkeypatch.setenv('TEST_WARM_GUARD_TIMEOUT', '999')
    mod._warm_schema_guard(str(tmp_path / 'x.db'))
    assert captured['timeout'] == 120

    def _timeout_run(cmd, **kwargs):
        raise mod.subprocess.TimeoutExpired(cmd, kwargs.get('timeout'))

    monkeypatch.setattr(mod.subprocess, 'run', _timeout_run)
    monkeypatch.setenv('TEST_WARM_GUARD_TIMEOUT', '5')
    mod._warm_schema_guard(str(tmp_path / 'x.db'))  # 不抛异常
