# -*- coding: utf-8 -*-
"""[DP-01B 2026-11-22] 全量声明闸门测试。

新增 YAML 会被自动纳入参数化，无需补用例。
"""
from collections import defaultdict
from pathlib import Path

import pytest

from meta.core.yaml_loader import get_yaml_schema_dir
from meta.tools.declaration_gate import (
    collect_consumer_errors, collect_errors, main)

SCHEMA_DIR = Path(get_yaml_schema_dir())


@pytest.fixture(scope="module")
def errors_by_file():
    """全量扫描只做一次（约 460 个 YAML，重复扫描是该文件最大开销）。"""
    grouped = defaultdict(list)
    for name, path, message in collect_errors():
        grouped[name].append((path, message))
    return grouped


@pytest.mark.parametrize(
    'path', sorted(SCHEMA_DIR.glob('*.yaml')), ids=lambda p: p.name)
def test_schema_declaration_clean(path, errors_by_file):
    """每个 schema 文件的声明键都必须合法（0 ERROR）。

    复用 ``collect_errors()`` 的单次全量扫描结果，不再逐用例重新解析 YAML。
    """
    errors = errors_by_file.get(path.name, [])
    assert not errors, errors


def test_collect_errors_is_empty(errors_by_file):
    """当前仓库全量扫描应为零错误。"""
    assert not errors_by_file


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

# --- P2 PG 兼容（批 55 lite）: 仅默认租户上下文（无平台种子克隆）---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
