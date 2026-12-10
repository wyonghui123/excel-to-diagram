# -*- coding: utf-8 -*-
"""通用层边界守卫：L0 / P05 原语不得反向依赖 HCM 自助服务模块。

规格：spec-hcm-self-service-portal-p1-2026-12-10.md §7（T3 验收）。
"""
import ast
import os

_PROJECT_ROOT = os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

#: 通用原语文件（相对项目根）
_GENERIC_FILES = (
    'meta/core/document_verify_code.py',
    'meta/core/document_qr.py',
    'meta/core/payload_schema.py',
    'meta/services/document_seal.py',
    'meta/services/print_renderer.py',
)

#: 禁止出现的 HCM 模块前缀（import 路径片段）
_FORBIDDEN_FRAGMENTS = (
    'self_service',
    'employee_self_service',
    'hcm_',
)


def _imports(path):
    with open(path, 'r', encoding='utf-8') as stream:
        tree = ast.parse(stream.read(), filename=path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module


def test_generic_primitives_do_not_import_hcm():
    violations = []
    for relative in _GENERIC_FILES:
        path = os.path.join(_PROJECT_ROOT, relative)
        for module in _imports(path):
            lowered = module.lower()
            if any(fragment in lowered for fragment in _FORBIDDEN_FRAGMENTS):
                violations.append((relative, module))
    assert violations == [], violations