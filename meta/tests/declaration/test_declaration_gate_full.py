# -*- coding: utf-8 -*-
"""[DP-01B 2026-11-22] 全量声明闸门测试。

新增 YAML 会被自动纳入参数化，无需补用例。
"""
from pathlib import Path

import pytest
import yaml

from meta.core.declaration_schema import ERROR, validate_declaration
from meta.core.yaml_loader import get_yaml_schema_dir
from meta.tools.declaration_gate import (
    collect_consumer_errors, collect_errors, main)

SCHEMA_DIR = Path(get_yaml_schema_dir())


@pytest.mark.parametrize(
    'path', sorted(SCHEMA_DIR.glob('*.yaml')), ids=lambda p: p.name)
def test_schema_declaration_clean(path):
    """每个 schema 文件的声明键都必须合法（0 ERROR）。"""
    data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    errors = [i for i in validate_declaration(data, source=path.name)
              if i.level == ERROR]
    assert not errors, [(e.path, e.message) for e in errors]


def test_collect_errors_is_empty():
    """当前仓库全量扫描应为零错误。"""
    assert collect_errors() == []


def test_collect_consumer_errors_is_empty():
    """白名单键都已登记消费者（或在 PLANNED 中显式挂账）。"""
    assert collect_consumer_errors() == []


def test_consumer_gate_flags_missing_consumer(monkeypatch):
    """去掉 seeds 兜底消费者后，seeds.approval 必须被门禁点名。"""
    from meta.core import declaration_consumers as dc

    monkeypatch.delitem(dc.CONSUMERS, 'seeds', raising=False)
    flagged = collect_consumer_errors()
    assert any('seeds.approval' in item for item in flagged)


def test_cli_exit_code_zero():
    """CLI 入口退出码为 0，供 pre-commit 与启动自检使用。"""
    assert main([]) == 0
