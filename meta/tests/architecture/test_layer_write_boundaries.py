# ALLOW_RAW_SQL: 守卫测试只含 SQL 关键字用于 AST 检测，不执行任何 SQL
# -*- coding: utf-8 -*-
"""跨层写入边界守卫（spec-platform-layering-execution-kernel-2026-12-01 FR-002/FR-011；
spec-platform-l1-governance-2026-12-03 FR-001）。

规则：
  1. L1/L2/L3 服务不得 INSERT/UPDATE/DELETE L4 表（inventory_balances、
     sales_order*、purchase_order*、*_invoice*、shipment*；D10 自有
     external_worker_invoices 除外，见 SAME_DOMAIN_EXEMPT）；
  2. L3 对 inventory_balances 只允许 SELECT，写入必须经 L4 的
     inventory_posting_service（唯一过账端口）；
  3. L1 的 `ds.insert/update/delete` 表名 MUST 静态可解析（字符串字面量、
     模块/类常量或同包常量导入）；无法解析的变量表名视为违规，
     防止动态 SQL 绕过。

存量违例冻结在 meta/tests/layering_baseline.json 的
write_boundary_violations / dynamic_table_violations（只降不升）。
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
#: 同域自有表：D10 外部用工结算单（external_worker_invoices）由 L1 本域服务
#: 直接维护，命名命中 ``*_invoices`` 后缀但并非 L4 财务发票表，不计跨层写。
SAME_DOMAIN_EXEMPT = frozenset({'external_worker_invoices'})

#: 受写边界约束的来源层。
WRITE_SCAN_LAYERS = ('L1', 'L2', 'L3')
#: 表名必须静态可解析的层（FR-001 从 L1 起步）。
STATIC_TABLE_LAYERS = ('L1',)
DS_METHODS = frozenset({'insert', 'update', 'delete'})
#: 认作数据源接收者的末级名称（避免把 dict.update 误判为写表）。
DS_RECEIVERS = frozenset({
    'ds', '_ds', 'db', 'datasource', 'data_source', 'thread_ds',
})

_SCAN_CACHE = None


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
    """返回相对 meta/services 的模块名（不含 meta.services 前缀）。"""
    rel = path.relative_to(SERVICES_DIR).with_suffix('')
    parts = list(rel.parts)
    if parts[-1] == '__init__':
        parts = parts[:-1]
    return '.'.join(parts)


def _forbidden_table(name):
    low = name.lower()
    if low in SAME_DOMAIN_EXEMPT:
        return False
    return (low in FORBIDDEN_EXACT
            or low.startswith(FORBIDDEN_PREFIX)
            or low.endswith(('_invoice', '_invoices')))


def _static_table_name(node):
    """解析静态表名：字符串字面量，或 MetadataResolver.table_name(entity, fallback)。

    `table_name` 的第二个参数是字面量 fallback，结果只可能是元数据声明的
    表名或该字面量，仍属静态可解析；其余函数调用返回 None，维持动态判定。
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if (isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == 'table_name'
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == 'MetadataResolver'
            and len(node.args) >= 2):
        return _static_table_name(node.args[1])
    return None


def _module_constants(tree):
    consts = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        value = getattr(node, 'value', None)
        name = _static_table_name(value)
        if name is None:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                consts[target.id] = name
    return consts


def _class_constants(tree):
    consts = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        for sub in node.body:
            if isinstance(sub, ast.Assign):
                targets = sub.targets
            elif isinstance(sub, ast.AnnAssign):
                targets = [sub.target]
            else:
                continue
            value = getattr(sub, 'value', None)
            name = _static_table_name(value)
            if name is None:
                continue
            for target in targets:
                if isinstance(target, ast.Name):
                    consts[target.id] = name
    return consts


def _iter_target_modules():
    """只解析受约束层（L1–L3），避免为 L0/L4/L5 大文件付出 AST 成本。"""
    layers = _load_baseline()['layers']
    for path in sorted(SERVICES_DIR.rglob('*.py')):
        if '__pycache__' in path.parts:
            continue
        rel = _module_rel(path)
        layer = _match_layer(rel, layers)
        if layer not in WRITE_SCAN_LAYERS:
            continue
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'))
        except SyntaxError:
            continue
        yield path, rel, layer, tree


def _module_paths():
    return {_module_rel(path): path
            for path in SERVICES_DIR.rglob('*.py')
            if '__pycache__' not in path.parts}


def _imported_constants(tree, rel, resolve_module_constants):
    """解析 `from meta.services.x import CONST` 形式的常量导入。"""
    pkg = rel.rsplit('.', 1)[0] if '.' in rel else ''
    resolved = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        base = node.module or ''
        if node.level:
            parts = pkg.split('.') if pkg else []
            drop = node.level - 1
            if drop:
                parts = parts[:-drop] if drop <= len(parts) else []
            base = '.'.join(parts + ([base] if base else []))
        if base.startswith('meta.services.'):
            base = base[len('meta.services.'):]
        source = resolve_module_constants(base)
        if not source:
            continue
        for alias in node.names:
            if alias.name in source:
                resolved[alias.asname or alias.name] = source[alias.name]
    return resolved


def _resolve_table(arg, module_consts, class_consts):
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return arg.value
    if isinstance(arg, ast.Name):
        return module_consts.get(arg.id)
    if isinstance(arg, ast.Attribute) and isinstance(arg.value, ast.Name) \
            and arg.value.id in ('self', 'cls'):
        return class_consts.get(arg.attr)
    return None


def _receiver_tail(func):
    value = func.value
    if isinstance(value, ast.Name):
        return value.id
    if isinstance(value, ast.Attribute):
        return value.attr
    return ''


def _dynamic_table_arg(node, module_consts, class_consts):
    """若是数据源写调用且表名无法静态解析，返回该参数节点；否则 None。"""
    func = node.func
    if not isinstance(func, ast.Attribute) or func.attr not in DS_METHODS:
        return None
    if _receiver_tail(func) not in DS_RECEIVERS or not node.args:
        return None
    if _resolve_table(node.args[0], module_consts, class_consts) is not None:
        return None
    return node.args[0]


def _scan():
    """返回 (跨层写计数, L1 动态表名计数)，键均为稳定字符串。"""
    modules = list(_iter_target_modules())
    paths = _module_paths()
    const_cache = {}

    def resolve_module_constants(module_key):
        if module_key not in const_cache:
            path = paths.get(module_key)
            consts = {}
            if path is not None:
                try:
                    consts = _module_constants(
                        ast.parse(path.read_text(encoding='utf-8')))
                except SyntaxError:
                    consts = {}
            const_cache[module_key] = consts
        return const_cache[module_key]

    sql_counts = {}
    dynamic_counts = {}
    for path, rel, layer, tree in modules:
        module_consts = dict(_module_constants(tree))
        module_consts.update(
            _imported_constants(tree, rel, resolve_module_constants))
        class_consts = (_class_constants(tree)
                        if layer in STATIC_TABLE_LAYERS else {})
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant)
                    and isinstance(node.value, str)):
                for match in SQL_WRITE_RE.finditer(node.value):
                    table = match.group(1).lower()
                    if not _forbidden_table(table):
                        continue
                    key = '{0}::{1}'.format(path.name, table)
                    sql_counts[key] = sql_counts.get(key, 0) + 1
            elif isinstance(node, ast.Call) and layer in STATIC_TABLE_LAYERS:
                arg = _dynamic_table_arg(node, module_consts, class_consts)
                if arg is None:
                    continue
                expr = ast.unparse(arg)
                key = '{0}::{1}'.format(path.name, expr)
                dynamic_counts[key] = dynamic_counts.get(key, 0) + 1
    return sql_counts, dynamic_counts


def _scan_cached():
    global _SCAN_CACHE
    if _SCAN_CACHE is None:
        _SCAN_CACHE = _scan()
    return _SCAN_CACHE


def test_no_new_cross_layer_writes():
    actual, _ = _scan_cached()
    baseline = _load_baseline()
    limit = baseline.get('write_boundary_violations', {})
    grown = {key: (count, limit.get(key, 0))
             for key, count in actual.items()
             if count > limit.get(key, 0)}
    assert not grown, (
        'L1–L3 服务新增了对 L4 表的直接写入（文件::表: 实测 > 基线）：{0}。'
        '库存余额只能由 L4 维护；作业层请经 inventory_posting_service 过账。'
        .format(grown))
    if actual != limit:
        _shrink('write_boundary_violations', actual)


def test_l1_table_names_must_be_static():
    _, actual = _scan_cached()
    baseline = _load_baseline()
    limit = baseline.get('dynamic_table_violations', {})
    grown = {key: (count, limit.get(key, 0))
             for key, count in actual.items()
             if count > limit.get(key, 0)}
    assert not grown, (
        'L1 的 ds.insert/update/delete 表名必须静态可解析'
        '（字面量/常量），禁止变量表名：{0}'.format(grown))
    if actual != limit:
        _shrink('dynamic_table_violations', actual)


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


def test_dynamic_table_name_negative_cases():
    """负向用例：变量表名违规；字面量/常量/元数据表名不误报。"""
    tree = ast.parse(
        "TABLE = 'tasks'\n"
        "RESOLVED = MetadataResolver.table_name('tasks', 'tasks')\n"
        "DYNAMIC_FB = MetadataResolver.table_name('tasks', TABLE)\n"
        "class S:\n"
        "    CHANGE_EVENTS_TABLE = 'change_events'\n"
        "    def run(self, table):\n"
        "        self.ds.update(table, 1, {})\n"
        "        self.ds.update(TABLE, 1, {})\n"
        "        self.ds.update(self.CHANGE_EVENTS_TABLE, 1, {})\n"
        "        self.ds.update('tasks', 1, {})\n"
        "        self.ds.update(RESOLVED, 1, {})\n"
        "        self.ds.update(DYNAMIC_FB, 1, {})\n"
        "        payload.update({'a': 1})\n")
    module_consts = _module_constants(tree)
    class_consts = _class_constants(tree)
    assert module_consts['RESOLVED'] == 'tasks'
    assert 'DYNAMIC_FB' not in module_consts
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            arg = _dynamic_table_arg(node, module_consts, class_consts)
            if arg is not None:
                hits.append(ast.unparse(arg))
    assert hits == ['table', 'DYNAMIC_FB'], hits
