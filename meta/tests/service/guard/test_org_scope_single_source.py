# -*- coding: utf-8 -*-
"""组织职能判定 / 法人上溯的单一事实源约束 [P5 2026-12-12]

背景：`org_functions.function_type` 合法值域（12 个）曾散落 5 份副本；
「组织是否具备某职能」曾散落 4 份 raw SQL；法人上溯曾由采购 / 收货域
反向实例化 `TransferOrderGuardService` 借私有方法。

本文件守四件事：
  1. `core.org_scope.has_org_function / legal_entity_of` 的行为契约（含 fail-open / 成环）；
  2. 职能码只有 `core.org_function` 一份真源（服务层引用同一对象，不写字面量）；
  3. `_org_has_function` 在服务层只能是委托，不得再自建 SQL；
  4. 域间不得反向 import 他域 GuardService 借私有方法。
"""
import ast
from pathlib import Path

import pytest

from meta.core import org_function
from meta.core.org_scope import has_org_function, legal_entity_of

pytestmark = pytest.mark.unit

SERVICES_DIR = Path(__file__).resolve().parents[3] / 'services'

#: 12 个合法职能码（冻结；改动需同步元模型与前端候选集）
EXPECTED_CODES = frozenset({
    'administrative', 'legal_entity', 'management_unit', 'procurement',
    'accounting', 'profit_center', 'cost_center', 'sales', 'warehouse',
    'manufacturing', 'inventory', 'storage',
})


class _Cursor:
    def __init__(self, rows, columns=('id',)):
        self._rows = rows
        self.description = [(column,) for column in columns]

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _FakeDS:
    """组织表 + 职能表最小替身；`no_function_table=True` 模拟未建职能表。"""

    def __init__(self, orgs, functions, *, no_function_table=False):
        self._orgs = orgs
        self._functions = functions
        self._no_function_table = no_function_table

    def execute(self, sql, params=None):
        params = params or []
        if 'FROM orgs' in sql:
            row = self._orgs.get(params[0])
            rows = [(row['id'], row['parent_id'], row['status'])] if row else []
            return _Cursor(rows, ('id', 'parent_id', 'status'))
        if 'org_function' in sql:
            if self._no_function_table:
                raise RuntimeError('no such table: org_functions')
            hit = (params[0], params[1]) in self._functions
            return _Cursor([(1,)] if hit else [], ('1',))
        raise AssertionError('未预期的查询: %s' % sql)


def _org(org_id, parent_id=None):
    return {'id': org_id, 'parent_id': parent_id, 'status': 'active'}


class TestHasOrgFunction:

    def test_self_function_hit(self):
        ds = _FakeDS({7: _org(7)}, {(7, 'inventory')})
        assert has_org_function(ds, 7, org_function.INVENTORY, fail_open=False)

    def test_function_miss(self):
        ds = _FakeDS({7: _org(7)}, set())
        assert not has_org_function(ds, 7, org_function.INVENTORY, fail_open=False)

    def test_missing_table_fail_open(self):
        ds = _FakeDS({}, set(), no_function_table=True)
        assert has_org_function(ds, 7, org_function.INVENTORY, fail_open=True)

    def test_missing_table_fail_closed_raises(self):
        ds = _FakeDS({}, set(), no_function_table=True)
        with pytest.raises(RuntimeError):
            has_org_function(ds, 7, org_function.INVENTORY, fail_open=False)

    def test_fail_open_is_keyword_only(self):
        with pytest.raises(TypeError):
            has_org_function(_FakeDS({}, set()), 7, org_function.INVENTORY)


class TestLegalEntityOf:

    def test_self_is_legal_entity(self):
        ds = _FakeDS({2: _org(2)}, {(2, org_function.LEGAL_ENTITY)})
        assert legal_entity_of(ds, 2) == 2

    def test_ancestor_three_levels_up(self):
        ds = _FakeDS({1: _org(1), 2: _org(2, 1), 3: _org(3, 2)},
                     {(2, org_function.LEGAL_ENTITY)})
        assert legal_entity_of(ds, 3) == 2

    def test_unresolved_returns_none(self):
        ds = _FakeDS({1: _org(1), 2: _org(2, 1)}, set())
        assert legal_entity_of(ds, 2) is None

    def test_parent_cycle_returns_none(self):
        ds = _FakeDS({1: _org(1, 2), 2: _org(2, 1)}, set())
        assert legal_entity_of(ds, 1) is None

    def test_blank_org_returns_none(self):
        ds = _FakeDS({}, set())
        assert legal_entity_of(ds, None) is None
        assert legal_entity_of(ds, '') is None


class TestFunctionCodeSingleSource:

    def test_code_set_is_frozen(self):
        assert org_function.ALL == EXPECTED_CODES
        assert len(org_function.ALL) == 12

    def test_org_function_service_uses_shared_set(self):
        source = (SERVICES_DIR / 'org_function_service.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        assignments = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == 'valid_types'
                    for t in node.targets)
        ]
        assert assignments, 'org_function_service 未找到 valid_types 赋值'
        for node in assignments:
            assert isinstance(node.value, ast.Attribute), (
                'org_function_service 的合法集合必须引用 core.org_function.ALL，'
                '不得自留字面量集合')

    def test_guard_calls_use_named_constants(self):
        """守卫调用不得再写职能字面量（'legal_entity' / 'inventory' / ...）。"""
        offenders = []
        for path in sorted(SERVICES_DIR.rglob('*.py')):
            tree = ast.parse(path.read_text(encoding='utf-8', errors='ignore'))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                name = node.func.attr if isinstance(node.func, ast.Attribute) else \
                    node.func.id if isinstance(node.func, ast.Name) else ''
                if name not in ('_org_has_function', 'has_org_function'):
                    continue
                for arg in node.args:
                    if isinstance(arg, ast.Constant) and arg.value in EXPECTED_CODES:
                        offenders.append('%s:%s' % (path.name, node.lineno))
        assert not offenders, (
            '职能码字面量应改为 core.org_function 常量: %s' % offenders)


class TestGuardImplementationDelegates:

    #: `sourcing_service._org_has_function` 是「按生效期窗口 + 私有缓存」的另一能力
    #: （评估日期参数），不是同一判定，故保留；收敛到 core 属 P6（需先给 core 加 as_of）。
    _SQL_ALLOWED = {'sourcing_service.py'}

    def test_org_has_function_bodies_have_no_sql(self):
        offenders = []
        for path in sorted(SERVICES_DIR.rglob('*.py')):
            if path.name in self._SQL_ALLOWED:
                continue
            tree = ast.parse(path.read_text(encoding='utf-8', errors='ignore'))
            for node in ast.walk(tree):
                if not (isinstance(node, ast.FunctionDef)
                        and node.name == '_org_has_function'):
                    continue
                body = ast.get_source_segment(
                    path.read_text(encoding='utf-8', errors='ignore'), node) or ''
                if 'org_functions' in body:
                    offenders.append('%s:%s' % (path.name, node.lineno))
        assert not offenders, (
            '`_org_has_function` 只能是 core.org_scope 的委托，不得自建 SQL: %s'
            % offenders)

    @pytest.mark.parametrize('module', [
        'purchase_order_guard_service.py',
        'receipt/header_meta_mixin.py',
        'receipt/receipt_service.py',
    ])
    def test_no_cross_domain_transfer_guard_import(self, module):
        path = SERVICES_DIR / module
        if not path.exists():
            pytest.skip(reason='缺前提：%s 不存在（模块清单过期或已重命名）' % module)
        tree = ast.parse(path.read_text(encoding='utf-8', errors='ignore'))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                names = ' '.join(alias.name for alias in node.names)
                assert 'TransferOrderGuardService' not in names, (
                    '%s 不得反向 import 调拨域 GuardService 借私有方法' % module)