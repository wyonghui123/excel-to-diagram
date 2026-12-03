# -*- coding: utf-8 -*-
"""Case 执行器注册表判重守卫（FR-003 后续规则固化）。

背景：2026-12-03 L1 越层归位后，L3 维保执行器在启动装配期先注册 `scrap`；
`delivery_discrepancy` 若按**全局** `is_action_registered(code)` 判重，会误跳过
本类型的 `scrap`（实测 3 个用例回归）。规则因此固化为：

  1. 服务层禁止使用全局 `is_action_registered(code)` 做注册判重；
  2. 注册判重 MUST 按 `(case_type_code, action_code)`，即使用
     `registered_action_codes(case_type_code)` / `get_case_action_def(...)`。

本文件用 AST 静态守卫 + 一个行为反例双重覆盖。
"""
import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

SERVICES_DIR = Path(__file__).resolve().parents[2] / 'services'
FORBIDDEN_CALL = 'is_action_registered'


def _iter_py_files():
    for path in SERVICES_DIR.rglob('*.py'):
        if '__pycache__' in path.parts:
            continue
        yield path


def test_no_global_action_dedup_in_services():
    """服务层不得按全局动作码判重（必须带 case_type_code）。"""
    offenders = []
    for path in _iter_py_files():
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(
                func, 'attr', None)
            if name == FORBIDDEN_CALL:
                offenders.append('{0}:{1}'.format(
                    path.relative_to(SERVICES_DIR).as_posix(), node.lineno))
    assert not offenders, (
        '禁止使用全局 is_action_registered 判重，请改用 '
        'registered_action_codes(case_type_code)：\n' + '\n'.join(offenders))


class _DummyExecutor:
    action_code = 'scrap'

    def validate(self, ctx) -> None:  # pragma: no cover - 不会被调用
        pass

    def execute(self, ctx):  # pragma: no cover - 不会被调用
        raise NotImplementedError


def test_delivery_scrap_not_skipped_when_other_type_uses_same_code():
    """其他类型已注册 `scrap` 时，DELIVERY_DISCREPANCY 仍必须获得自己的 `scrap`。"""
    from meta.core.case_kernel.executors import (
        CaseActionDef,
        clear_registry,
        register_builtin_executors,
        register_case_executor,
        registered_action_codes,
    )
    from meta.services.case_executors import delivery_discrepancy

    clear_registry()
    try:
        register_case_executor(
            _DummyExecutor(),
            CaseActionDef('scrap', '报废', 'disposition', 'none', 'synthetic:scrap'),
            case_type_code='SYNTHETIC_TYPE')
        assert 'scrap' in registered_action_codes('SYNTHETIC_TYPE')
        assert 'scrap' not in registered_action_codes(
            delivery_discrepancy.CASE_TYPE_CODE)

        delivery_discrepancy.register_delivery_discrepancy_executors()
        assert 'scrap' in registered_action_codes(
            delivery_discrepancy.CASE_TYPE_CODE), (
            'DELIVERY 的 scrap 被其他类型的同名动作挤掉（判重必须按类型）')
    finally:
        # 复原内置动作，避免影响同进程后续用例
        clear_registry()
        register_builtin_executors()
        delivery_discrepancy.register_delivery_discrepancy_executors()
