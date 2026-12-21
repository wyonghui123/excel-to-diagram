# -*- coding: utf-8 -*-
"""知识入口健康检查测试：活跃入口/历史标记/工具登记/spec 索引必须全绿。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]


def _load_checker():
    path = REPO_ROOT / 'scripts' / 'check_agent_knowledge.py'
    spec = importlib.util.spec_from_file_location(
        'check_agent_knowledge', str(path))
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


pytestmark = pytest.mark.unit


def test_agent_knowledge_check_passes_on_repo():
    checker = _load_checker()
    result = checker.run_check(REPO_ROOT)
    assert result['ok'] is True, result['errors']
    assert result['errors'] == []
    assert result['warnings'] == []


def test_agent_knowledge_checker_detects_missing_active_doc_and_legacy_marker(tmp_path):
    checker = _load_checker()
    # 最小空目录：必须报活跃入口缺失/旧入口未标记，而不是误判通过
    result = checker.run_check(tmp_path)
    assert result['ok'] is False
    assert any('活跃入口缺失' in e for e in result['errors'])
