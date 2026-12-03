# -*- coding: utf-8 -*-
"""[跨层收敛 P5 2026-12-03] 域守卫 `should_execute` 纯净性契约。

拦截器链每次写动作会对全部拦截器调用 `should_execute`（before + after 各一轮）。
该方法必须只做 O(1) 的内存判定；一旦查库，成本会被放大到「写动作数 × 拦截器数」。
本测试对 meta/core/interceptors 与 meta/services 下的守卫做 AST 静态扫描。
"""
import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

META_DIR = Path(__file__).resolve().parents[2]
GUARD_DIRS = (
    META_DIR / 'core' / 'interceptors',
    META_DIR / 'services',
)

IO_ATTRIBUTES = frozenset({'data_source', 'query', 'execute', 'fetchall', 'fetchone'})


def _guard_files():
    for directory in GUARD_DIRS:
        for path in sorted(directory.glob('*guard_interceptor.py')):
            yield path


def _should_execute_nodes(tree):
    for node in ast.walk(tree):
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == 'should_execute'):
            yield node


def test_should_execute_has_no_io():
    violations = []
    for path in _guard_files():
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for function in _should_execute_nodes(tree):
            for node in ast.walk(function):
                if (isinstance(node, ast.Attribute)
                        and node.attr in IO_ATTRIBUTES):
                    violations.append(
                        '{0}:{1} should_execute 访问了 {2}'.format(
                            path.name, node.lineno, node.attr))
                elif (isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and node.func.attr in IO_ATTRIBUTES):
                    violations.append(
                        '{0}:{1} should_execute 调用了 {2}()'.format(
                            path.name, node.lineno, node.func.attr))
                elif (isinstance(node, ast.Constant)
                        and isinstance(node.value, str)
                        and 'SELECT' in node.value.upper()):
                    violations.append(
                        '{0}:{1} should_execute 内出现 SQL'.format(
                            path.name, node.lineno))
    assert not violations, (
        'should_execute 必须是无 IO 的 O(1) 判定，命中：{0}'.format(violations))
