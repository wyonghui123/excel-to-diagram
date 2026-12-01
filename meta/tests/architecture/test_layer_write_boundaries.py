# ALLOW_RAW_SQL: 守卫测试只含 SQL 关键字用于 AST 检测，不执行任何 SQL
# -*- coding: utf-8 -*-
"""跨层写入边界守卫（spec-platform-layering-execution-kernel-2026-12-01 FR-002/FR-011）。

规则：
  1. L2/L3 服务不得 INSERT/UPDATE/DELETE L4 表（inventory_balances、
     sales_order*、purchase_order*、*_invoice*、shipment*）；
  2. L3 对 inventory_balances 只允许 SELECT，写入必须经 L4 的
     inventory_posting_service（唯一过账端口）。

存量违例冻结在 meta/tests/layering_baseline.json 的
write_boundary_violations（'文件名::表名' -> 次数），只降不升。
"""
import ast
import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

SERVICES_DIR = Path(__file__).resolve().parents[2] / 'services'
BASELINE_PATH = Path(__file__).resolve().parents[1] / 'layering_baseline.json'

SQL_WRITE_RE = re.compile(
    r'\b(?:INSERT\s+(?:OR\s+\w+\s+)?INTO|UPDATE|DELETE\s+FROM)\s+'
    r'([A-Za-z_][A-Za-z0-9_]*)',
    re.IGNORECASE,
)

FORBIDDEN_EXACT = {'inventory_balance', 'inventory_balances'}
FORBIDDEN_PREFIX = (
    'sales_order', 'purchase_order', 'shipment',
    'customer_invoice', 'vendor_invoice',
)


def _load_baseline():
    return json.loads(BASELINE_PATH.read_text(encoding='utf-8'))


def _shrink(key, actual):
    baseline = _load_baseline()
    baseline[key] = actual
    baseline['updated_at'] = 'auto'
    try:
        BASELINE_PATH.write_text(
            json.dumps(baseline, ensure_ascii=False, indent=2) + '\n',
            encoding='utf-8')
    except OSError:
        pass


def _match_layer(rel, layers):
    for code in layers['order']:
        for pattern in layers['definitions'][code]['module_patterns']:
            if re.search(pattern, rel):
                return code
    return None


def _module_rel(path):
    rel = path.relative_to(SERVICES_DIR.parent).with_suffix('')
    parts = list(rel.parts)
    if parts[-1] == '__init__':
        parts = parts[:-1]
    module = '.'.join(parts)
    if module.startswith('meta.services.'):
        return module[len('meta.services.'):]
    return module


def _forbidden_table(name):
    low = name.lower()
    return (low in FORBIDDEN_EXACT
            or low.startswith(FORBIDDEN_PREFIX)
            or low.endswith(('_invoice', '_invoices')))


def _scan_writes():
    """统计 L2/L3 服务对 L4 表的直接写 SQL，返回 {'文件名::表名': 次数}。"""
    layers = _load_baseline()['layers']
    counts = {}
    for path in SERVICES_DIR.rglob('*.py'):
        if '__pycache__' in path.parts:
            continue
        src_layer = _match_layer(_module_rel(path), layers)
        if src_layer not in ('L2', 'L3'):
            continue
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant)
                    and isinstance(node.value, str)):
                continue
            for match in SQL_WRITE_RE.finditer(node.value):
                table = match.group(1).lower()
                if not _forbidden_table(table):
                    continue
                key = '{0}::{1}'.format(path.name, table)
                counts[key] = counts.get(key, 0) + 1
    return counts


def test_no_new_cross_layer_writes():
    baseline = _load_baseline()
    actual = _scan_writes()
    limit = baseline.get('write_boundary_violations', {})
    grown = {key: (count, limit.get(key, 0))
             for key, count in actual.items()
             if count > limit.get(key, 0)}
    assert not grown, (
        'L2/L3 服务新增了对 L4 表的直接写入（文件::表: 实测 > 基线）：{0}。'
        '库存余额只能由 L4 维护；作业层请经 inventory_posting_service 过账。'
        .format(grown))
    if actual != limit:
        _shrink('write_boundary_violations', actual)


def test_write_boundary_negative_cases():
    """负向用例：典型写语句必须被识别，SELECT 不算写。"""
    assert _forbidden_table('inventory_balance')
    assert _forbidden_table('inventory_balances')
    assert _forbidden_table('sales_orders')
    assert _forbidden_table('purchase_order_lines')
    assert _forbidden_table('shipment_lines')
    assert _forbidden_table('vendor_invoices')
    assert not _forbidden_table('inventory_transactions')
    assert not _forbidden_table('tasks')

    assert SQL_WRITE_RE.search('UPDATE inventory_balance SET qty = ?')
    assert SQL_WRITE_RE.search(
        'DELETE FROM inventory_balance WHERE location_id = ?')
    assert SQL_WRITE_RE.search(
        'DELETE FROM inventory_balances WHERE id IN (?)')
    assert not SQL_WRITE_RE.search('SELECT qty FROM inventory_balance')