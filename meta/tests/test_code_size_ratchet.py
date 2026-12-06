# -*- coding: utf-8 -*-
"""代码行数棘轮：存量文件只减不增，新增文件设上限。

依据 docs/specs/spec-platform-layering-code-slimming-2026-12-04.md T9：
  1. 基线内文件当前行数 <= 基线值（存量冻结，只降不升）；
  2. 基线外新文件行数 <= new_file（默认 800）。

基线由离线脚本一次性生成，只记录当前 >800 行的文件。
更新基线只允许下调数值；冲突时取较小值。
"""
import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = Path(__file__).resolve().parent / 'code_size_baseline.json'

SCOPES = (
    ('meta/services', ('.py',)),
    ('meta/api', ('.py',)),
    ('meta/core', ('.py',)),
    ('src', ('.js', '.vue')),
)

EXCLUDED_PARTS = {'__tests__', 'node_modules', 'dist', '__pycache__', '.git'}
EXCLUDED_PREFIXES = ('meta/tests/',)


def _load_baseline():
    return json.loads(BASELINE_PATH.read_text(encoding='utf-8'))


def _scan():
    """返回 {相对路径: 行数}，口径与基线生成脚本一致。"""
    counts = {}
    for scope, suffixes in SCOPES:
        base = ROOT / scope
        if not base.is_dir():
            continue
        for path in base.rglob('*'):
            if path.suffix not in suffixes or not path.is_file():
                continue
            rel_parts = path.relative_to(ROOT).parts
            if EXCLUDED_PARTS & set(rel_parts):
                continue
            rel = path.relative_to(ROOT).as_posix()
            if rel.startswith(EXCLUDED_PREFIXES):
                continue
            try:
                text = path.read_text(encoding='utf-8', errors='replace')
            except OSError:
                continue
            counts[rel] = len(text.splitlines())
    return counts


_COUNTS_CACHE = None


def _counts():
    global _COUNTS_CACHE
    if _COUNTS_CACHE is None:
        _COUNTS_CACHE = _scan()
    return _COUNTS_CACHE


def test_existing_files_do_not_grow():
    baseline = _load_baseline()
    counts = _counts()
    failures = []
    for rel, limit in baseline['files'].items():
        actual = counts.get(rel)
        if actual is None:
            continue
        if actual > limit:
            failures.append(
                '{0}: actual={1} limit={2} 建议：拆出职责模块或复用现有实现，'
                '禁止继续堆行数'.format(rel, actual, limit))
    assert not failures, (
        '以下文件行数超过基线（只减不增）：\n' + '\n'.join(failures))


def test_new_files_under_limit():
    baseline = _load_baseline()
    counts = _counts()
    limit = baseline['limits']['new_file']
    known = set(baseline['files'])
    failures = []
    for rel, actual in sorted(counts.items()):
        if rel in known:
            continue
        if actual > limit:
            failures.append(
                '{0}: actual={1} limit={2} 建议：拆分为多个模块，'
                '或将文件登记进基线（需评审）'.format(rel, actual, limit))
    assert not failures, (
        '以下新增文件超过单文件行数上限（{0}）：\n'.format(limit)
        + '\n'.join(failures));