# -*- coding: utf-8 -*-
"""命名与依赖边界测试（T-00B）：共享内核中性命名、交易代码零 masterdata 依赖。"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
GOVERNANCE_DIR = ROOT / 'meta' / 'governance'
TRANSACTION_FILES = sorted(
    list((ROOT / 'meta' / 'tools').glob('transaction_*.py'))
    + list((ROOT / 'meta' / 'transaction').rglob('*.py'))
    + ([ROOT / 'scripts' / 'transaction_review_report.py']
       if (ROOT / 'scripts' / 'transaction_review_report.py').exists() else []))


def _imports(path: Path):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    result = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            result.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            result.append(node.module)
    return result


def test_governance_core_is_naming_neutral():
    files = sorted(GOVERNANCE_DIR.glob('*.py'))
    assert files, 'meta/governance 内核文件缺失'
    for path in files:
        text = path.read_text(encoding='utf-8').lower()
        assert 'masterdata' not in text, path
        assert 'master_data' not in text, path


def test_transaction_never_imports_masterdata_private_implementation():
    assert TRANSACTION_FILES, '未找到交易治理实现文件'
    for path in TRANSACTION_FILES:
        for module in _imports(path):
            assert not module.startswith('meta.tools.masterdata'), (path, module)
            assert not module.startswith('meta.masterdata'), (path, module)


def test_masterdata_common_is_thin_compat_facade():
    source = (ROOT / 'meta' / 'tools' / 'masterdata_common.py').read_text(encoding='utf-8')
    forbidden = ('sqlite3', 'subprocess', 'def _schema_index', 'def _adapter_issues',
                 'def _check_', 'from meta.masterdata', 'import meta.masterdata')
    for token in forbidden:
        assert token not in source, token


def test_masterdata_lint_registry_reexports_shared_rules():
    source = (ROOT / 'meta' / 'masterdata' / 'lint_rules' / 'registry.py').read_text(
        encoding='utf-8')
    assert 'meta.governance.rules' in source
