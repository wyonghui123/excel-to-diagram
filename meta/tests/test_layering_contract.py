# -*- coding: utf-8 -*-
"""[PLAT-01 2026-11-22] 分层依赖守卫（计数棘轮）。

依据 docs/specs/spec-platform-layering-2026-11-22.md：
  1. meta/core 对 meta/services 的 import 行数只减不增；
  2. meta/core 不得新增对业务域服务的依赖（现有 6 个冻结）；
  3. meta/core 内业务对象字面量只减不增（防通用层被业务污染）。

棘轮语义与 ArchUnit FreezingArchRule 一致：实测值小于基线时自动收缩，
绝不自动放宽。基线文件：meta/tests/layering_baseline.json。
"""
import ast
import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

CORE_DIR = Path(__file__).resolve().parents[1] / 'core'
BASELINE_PATH = Path(__file__).resolve().parent / 'layering_baseline.json'

IMPORT_RE = re.compile(r'^\s*(?:from|import)\s+meta\.services')

#: 业务域服务黑名单：core 只允许保留基线里已有的引用，新增即失败。
BLACKLISTED_MODULES = (
    'receipt_service',
    'shipment_service',
    'transfer_order_service',
    'inventory_posting_service',
    'customer_invoice_service',
    'vendor_invoice_match_service',
)

#: 业务对象字面量（含表名复数形式）。
OBJECT_LITERALS = (
    'sales_order', 'sales_orders',
    'purchase_order', 'purchase_orders',
    'receipt', 'receipts',
    'shipment', 'shipments',
    'vendor_invoice', 'vendor_invoices',
    'customer_invoice', 'customer_invoices',
)


def _load_baseline():
    return json.loads(BASELINE_PATH.read_text(encoding='utf-8'))


def _docstring_nodes(tree):
    docs = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.FunctionDef,
                                 ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        body = node.body
        if body and isinstance(body[0], ast.Expr):
            value = getattr(body[0], 'value', None)
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                docs.add(id(value))
    return docs


def _scan():
    """返回 (import 行数, 命中的黑名单模块, 对象字面量计数)。"""
    lines = 0
    present = set()
    counters = {obj: 0 for obj in OBJECT_LITERALS}

    for path in CORE_DIR.rglob('*.py'):
        text = path.read_text(encoding='utf-8')
        for line in text.splitlines():
            if IMPORT_RE.match(line):
                lines += 1
                for module in BLACKLISTED_MODULES:
                    if module in line:
                        present.add(module)
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        docs = _docstring_nodes(tree)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and id(node) not in docs):
                for obj in OBJECT_LITERALS:
                    if node.value in (obj, obj + 's'):
                        counters[obj] += 1
    return lines, present, {k: v for k, v in counters.items() if v}


def _shrink(key, actual):
    """实测值更小时写回基线（只降不升）；只读环境忽略。"""
    baseline = _load_baseline()
    baseline[key] = actual
    baseline['updated_at'] = 'auto'
    try:
        BASELINE_PATH.write_text(
            json.dumps(baseline, ensure_ascii=False, indent=2) + '\n',
            encoding='utf-8')
    except OSError:
        pass


def test_core_services_imports_ratchet():
    baseline = _load_baseline()
    actual, _, _ = _scan()
    limit = baseline['core_services_import_lines']
    assert actual <= limit, (
        'meta/core 新增了对 meta/services 的依赖：{0} > {1}。'
        '分层规则要求 core 不得依赖领域服务；请改用注册表/接口注入。'
        .format(actual, limit))
    if actual < limit:
        _shrink('core_services_import_lines', actual)


def test_no_new_blacklisted_domain_service():
    baseline = _load_baseline()
    _, present, _ = _scan()
    frozen = set(baseline['present_blacklisted_modules'])
    added = present - frozen
    assert not added, (
        'meta/core 新增了业务域服务依赖：{0}。'
        'core 只能依赖平台契约，不能依赖具体域实现。'.format(sorted(added)))


def test_object_literals_ratchet():
    baseline = _load_baseline()
    _, _, counters = _scan()
    limit = baseline['object_literals']
    grown = {obj: (count, limit.get(obj, 0))
             for obj, count in counters.items()
             if count > limit.get(obj, 0)}
    assert not grown, (
        'meta/core 新增了业务对象字面量（对象: 实测 > 基线）：{0}。'
        '通用层不应出现具体业务对象名。'.format(grown))
    if counters != limit:
        _shrink('object_literals', counters)
