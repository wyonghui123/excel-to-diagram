# ALLOW_RAW_SQL: 静态扫描守卫，SQL 关键字仅用于字符串/AST 检测，不执行任何 SQL
# -*- coding: utf-8 -*-
"""T30：SSOT-01 投影字段「表→服务」白名单 + SSOT-03 单写者守卫。

依据 docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md
§2.9.7 SSOT-01/03、§2.9.2 D5 与 §9.2.2 T30：

  · 投影字段只能由白名单服务写入，其它服务写即失败（本测试变红）；
  · `delivery_line.hu_no` 为只读投影（SoR = `handling_unit_items.delivery_line_id`），
    任何服务都不得写；
  · SSOT-03 的逐字段行为断言见
    `meta/tests/service/test_fulfillment_order_line_service.py`（数量单写者）。

扫描口径：`meta/services/**/*.py` 的 SQL 字符串与 `ds.insert/ds.update` 字典字面量。
动态表名（`% (LINES_TABLE, assignments)` 的列名、函数返回表名）无法静态解析，
属于守卫盲区，由服务层测试兜底。
"""

import ast
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

SERVICES_DIR = Path(__file__).resolve().parents[2] / 'services'

#: (表, 投影列；None=整表) → 允许写入的服务文件（相对 meta/services）
PROJECTION_WRITERS = {
    ('fulfillment_pickup_lines', None): {'pickup_service.py'},
    ('fulfillment_order_lines', 'qty_fulfilled'): {
        'pickup_service.py',                 # 提货核销
        'fulfillment_order_line_service.py',  # 签收 / 自提动作
    },
    ('deliveries', 'tracking_no'): {
        'shipment_service.py',        # 单箱未拆箱时投影
        'delivery_change_service.py',  # 作废旧面单时置空
    },
    ('handling_units', 'tracking_no'): {'handling_unit_service.py'},
    # 只读投影：SoR 是 handling_unit_items.delivery_line_id，禁止任何服务写
    ('delivery_lines', 'hu_no'): set(),
    # [§17] 批次 / 序列号执行快照：SoR 是批次台账与 serial_transactions，
    # 仅允许售后补发单（case_service_grc：按案例行生成补发交付行，
    # 发运确认时仍由 shipment_service 重新校验 batch / SN）
    ('delivery_lines', 'lot_no'): {'case_executors/case_service_grc.py'},
    ('delivery_lines', 'shipped_qty'): {
        # [A0 2026-12-11] 实发量唯一写入口：发运确认（支持短装），视图不映射该列。
        'shipment_service.py',
    },
    ('delivery_lines', 'serial_no'): {'case_executors/case_service_grc.py'},
    # [B1 2026-12-11] 工单组件已领量唯一写入口 = 聚合投影
    # （work_order_component_issue_qty，注册在 work_order_service；委外发料并入
    #  同一事实流刷新，不再由 subcontract_service 增量直写）
    ('work_order_components', 'qty_issued'): {'work_order_service.py'},
}

_UPDATE_RE = re.compile(
    r'\bUPDATE\s+(?:%s|[A-Za-z_]\w*)\s+SET\s+([^;]+)', re.IGNORECASE)
_INSERT_RE = re.compile(
    r'\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+(?:%s|[A-Za-z_]\w*)\s*\(([^)]*)\)',
    re.IGNORECASE)
_SET_COLUMN_RE = re.compile(r'(?:^|,)\s*([A-Za-z_]\w*)\s*=', re.IGNORECASE)
_DS_WRITE_ATTRS = frozenset({'insert', 'update'})


def _literal_table(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if (isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == 'table_name'
            and len(node.args) >= 2):
        return _literal_table(node.args[1])
    return None


def _module_constants(tree):
    """模块级字符串常量（含 MetadataResolver.table_name 的 fallback）。"""
    consts = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign):
            targets, value = [node.target], node.value
        else:
            continue
        table = _literal_table(value)
        if table is None:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                consts[target.id] = table
    return consts


def _resolve_table(node, consts):
    table = _literal_table(node)
    if table:
        return table
    if isinstance(node, ast.Name):
        return consts.get(node.id)
    return None


def _format_tables(right, consts):
    """`'UPDATE %s SET ...' % ORDER_LINES_TABLE` 右侧占位符取值。"""
    if isinstance(right, ast.Tuple):
        return [_resolve_table(item, consts) for item in right.elts]
    return [_resolve_table(right, consts)]


def _columns_from_set(clause):
    return [match.group(1) for match in _SET_COLUMN_RE.finditer(clause)]


def _columns_from_insert(clause):
    return [part.strip() for part in clause.split(',') if part.strip()]


def _dict_columns(node):
    if not isinstance(node, ast.Dict):
        return None
    columns = []
    for key in node.keys:
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            columns.append(key.value)
    return columns


def _sql_writes(sql, table):
    """从单条 SQL 抽 (表, 列集合)。表名未知时返回空。"""
    updates = _UPDATE_RE.search(sql)
    if updates:
        return [(table, set(_columns_from_set(updates.group(1))))]
    inserts = _INSERT_RE.search(sql)
    if inserts:
        return [(table, set(_columns_from_insert(inserts.group(1))))]
    return []


def _source_writes(source):
    """扫描单个服务源码，返回 [(表, 列集合)]。"""
    tree = ast.parse(source)
    consts = _module_constants(tree)
    writes = []

    for node in ast.walk(tree):
        # 字面量 SQL（含隐式拼接后的单常量）；表名占位的交给下方 % 分支
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            sql = node.value
            if '%s' in sql:
                continue
            raw = re.search(
                r'\bUPDATE\s+([A-Za-z_]\w*)\s+SET|'
                r'\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+([A-Za-z_]\w*)',
                sql, re.IGNORECASE)
            if raw:
                table = raw.group(1) or raw.group(2)
                writes.extend(_sql_writes(sql, table))
        # `'SQL %s' % TABLE` / `% (TABLE, ...)`
        if (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod)
                and isinstance(node.left, ast.Constant)
                and isinstance(node.left.value, str)):
            sql = node.left.value
            values = _format_tables(node.right, consts)
            table = values[0] if values else None
            if table:
                writes.extend(_sql_writes(sql, table))
        # ds.insert/ds.update 字典字面量
        if (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in _DS_WRITE_ATTRS
                and len(node.args) >= 2):
            table = _resolve_table(node.args[0], consts)
            data_index = 1 if node.func.attr == 'insert' else 2
            if not table or len(node.args) <= data_index:
                continue
            columns = _dict_columns(node.args[data_index])
            if columns is not None:
                writes.append((table, set(columns)))
    return writes


def _violations(sources):
    """sources: {相对服务文件名: 源码} → [(文件, 表, 投影列)]。"""
    found = []
    for rel, source in sources.items():
        try:
            writes = _source_writes(source)
        except SyntaxError:
            continue
        for table, columns in writes:
            for (target_table, column), allowed in PROJECTION_WRITERS.items():
                if table != target_table or rel in allowed:
                    continue
                if column is None or column in columns:
                    found.append((rel, table, column))
    return sorted(set(found))


def _services_sources():
    sources = {}
    for path in sorted(SERVICES_DIR.rglob('*.py')):
        if '__pycache__' in path.parts:
            continue
        rel = path.relative_to(SERVICES_DIR).as_posix()
        sources[rel] = path.read_text(encoding='utf-8')
    return sources


def test_no_illegal_projection_writes():
    """SSOT-01：投影字段只允许白名单服务写。"""
    assert _violations(_services_sources()) == []


def test_illegal_service_writing_projection_turns_red():
    """自测：非白名单服务写 `deliveries.tracking_no` 必须被检出。"""
    bad = (
        'def f(ds):\n'
        "    ds.execute('UPDATE deliveries SET tracking_no = ? WHERE id = ?', [])\n"
    )
    assert _violations({'bad_service.py': bad}) == [
        ('bad_service.py', 'deliveries', 'tracking_no')]


def test_delivery_line_hu_no_is_read_only():
    """自测：`delivery_line.hu_no` 无白名单，任何服务写都变红。"""
    bad = (
        'def f(ds):\n'
        "    ds.insert('delivery_lines', {'hu_no': 'HU-1'})\n"
    )
    assert _violations({'pickup_service.py': bad}) == [
        ('pickup_service.py', 'delivery_lines', 'hu_no')]


def test_whitelisted_writer_with_module_constant_is_allowed():
    """自测：`%s` 表名经模块常量解析后命中白名单即放行。"""
    good = (
        "ORDER_LINES_TABLE = 'fulfillment_order_lines'\n"
        'def f(ds):\n'
        "    ds.execute('UPDATE %s SET qty_fulfilled = ? WHERE id = ?'\n"
        '                % ORDER_LINES_TABLE, [])\n'
    )
    assert _violations({'pickup_service.py': good}) == []