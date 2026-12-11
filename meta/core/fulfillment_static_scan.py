# -*- coding: utf-8 -*-
"""履约静态扫描（spec-oms-generic-fulfillment-execution §13.14 M6-①②③ + §17 M6-④⑤）。

五条规则（只读源码与 YAML，不连库、不 import 服务层）:

  · M6-① 来源差异不得硬编码：`meta/services/**` 中禁止出现
    `source_object_type == '<来源类型>'` / `source_type == '<来源类型>'`
    一类字符串分支，来源差异只能经 `fulfillment_source_profile` 注册表解析。
  · M6-② 派生字段不得直接写：`meta/` 生产代码的 `INSERT / UPDATE`
    语句（含 `ds.insert / ds.update` 字典字面量）出现派生字段名即失败，
    唯一写入口由白名单声明（数量物化器 / 开票回写 owner / P1 影子期 legacy）。
  · M6-③ YAML 枚举与代码常量一致：schema 的 `enum_values` 必须与代码内
    硬编码集合完全相同（如 `SOURCE_OBJECT_TYPES`、`SERVICE_PROGRESS_BASES`）。
  · M6-④ 履约域禁止薪资类字段：工时 / 工单 / 结算相关 YAML 的字段
    `id` / `db_column` 命中薪资词表即失败（验收 46，薪资口径只在 HCM）。
  · M6-⑤ 履约维度禁止 SN 数量字段：履约单 / 履约行 / 执行行 YAML 的字段
    `id` / `db_column` 命中序列号数量词表即失败（§17.6.3，数量只认
    `document_serial_links` + 库存事务，单据行不冗余 SN 汇总）。

误报收敛口径:
  · M6-① 只有「比较值命中履约来源枚举」才算违规，其它域的
    `source_type == 'padding'` 不受影响；
  · 已确认属于存量非履约域（收货 / 开票 / 需求追溯）的分支登记在
    `M6_1_ALLOWLIST`，每条注明原因，后续迁移时删除；
  · M6-② 用「列 → 允许写入的表」+「列 → 允许写入的文件」双重收敛，
    动态表名（`%s`）按列匹配，仍要求文件在 owner 白名单内。

退出码由 CLI（`meta/tools/fulfillment_static_scan.py`）负责：
0 通过 / 1 有 findings（--strict）/ 2 环境错误。
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import yaml

from meta.core.document_object_refs import SALES_ORDER, SALES_ORDERS
from meta.core.fulfillment_source_profile import (
    SOURCE_LINE_OBJECT_TYPES,
    SOURCE_OBJECT_TYPES,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

#: M6-① 扫描目录（相对 repo 根）——来源差异只约束服务层
M6_1_SCAN_DIR = 'meta/services'

#: M6-② 扫描目录（相对 repo 根）——生产代码写入口
M6_2_SCAN_DIRS = ('meta/services', 'meta/core', 'meta/api')

#: 履约来源判据字段：只有比较这两个字段才触发 M6-①
SOURCE_FIELDS = ('source_object_type', 'source_type')

#: 履约来源类型枚举（命中才判定为「来源差异硬编码」）
SOURCE_VALUES = frozenset(
    tuple(SOURCE_OBJECT_TYPES) + tuple(SOURCE_LINE_OBJECT_TYPES))

#: M6-① 存量白名单：(相对路径, 字段, 比较值) → 原因
M6_1_ALLOWLIST: Dict[Tuple[str, str, str], str] = {
    ('meta/services/receipt/prepare_mixin.py', 'source_type', 'transfer_order'):
        '收货域存量来源分支（收货单来源，非履约来源配置域；P6 基线）',
    ('meta/services/receipt/cancel_reverse_mixin.py', 'source_type', 'transfer_order'):
        '收货域存量来源分支（收货冲销来源，非履约来源配置域；P6 基线）',
    ('meta/services/customer_invoice/common.py', 'source_type', 'transfer_order_line'):
        '开票行来源推导（发票行来源，非履约来源配置域；P6 基线）',
    ('meta/services/customer_invoice/common.py', 'source_type', SALES_ORDER):
        '开票行来源推导（发票行来源，非履约来源配置域；P6 基线）',
    ('meta/services/demand_trace_service.py', 'source_type', SALES_ORDER):
        '需求追溯的本地变量别名（非履约来源配置域；P6 基线）',
}

#: M6-② 派生字段 → 允许出现写入的表（不在此表内的表即便同名列也不判定）
DERIVED_COLUMNS: Dict[str, frozenset] = {
    'qty_fulfilled': frozenset({'fulfillment_order_lines'}),
    'qty_shipped': frozenset({'fulfillment_order_lines'}),
    'billed_qty': frozenset({'sales_order_lines', 'shipment_lines'}),
    'billed_amount': frozenset({
        'sales_order_lines', 'sales_order_schedules',
        'sales_order_billing_plans', 'shipment_lines',
    }),
    'open_qty_at_build': frozenset({'fulfillment_order_lines'}),
    # [§17 G-14c] 装箱缓存：真源 = handling_units，履约行只允许物化缓存写入
    'packing_unit_id': frozenset({'fulfillment_order_lines'}),
    'fulfillment_derived_at': frozenset({
        'fulfillment_orders', 'fulfillment_order_lines',
        SALES_ORDERS, 'sales_order_lines',
    }),
}

#: M6-② 派生字段 → 允许写入的服务文件（相对路径）→ 原因
M6_2_OWNERS: Dict[str, Dict[str, str]] = {
    'qty_fulfilled': {
        'meta/core/fulfillment_qty_materializer.py': '数量物化器（唯一写入口）',
        'meta/services/pickup_service.py': 'P1 影子期 legacy 提货核销',
        'meta/services/fulfillment_order_line_service.py':
            'P1 影子期 legacy 签收 / 自提动作',
        'meta/services/inventory_reservation_service.py':
            'P1 影子期 legacy 预留消耗回写',
    },
    'qty_shipped': {
        'meta/core/fulfillment_qty_materializer.py': '数量物化器（唯一写入口）',
        'meta/services/fulfillment_order_line_service.py':
            'P1 影子期 legacy 发货动作',
    },
    'billed_qty': {
        'meta/services/customer_invoice/billing_mixin.py':
            '开票回写（SSOT-05 单写者）',
    },
    'billed_amount': {
        'meta/services/customer_invoice/billing_mixin.py':
            '开票回写（SSOT-05 单写者）',
        'meta/services/customer_invoice/schedule_mixin.py':
            '期次开票金额回写（累计额度守卫内）',
        'meta/services/billing_plan_service.py': '计费计划初始化 0 值',
    },
    'open_qty_at_build': {
        'meta/services/fulfillment_order_line_service.py': '建行快照（P0 建单）',
    },
    # 装箱缓存当前无写者：真源 = handling_units，履约行只读（§17.6.2）
    'packing_unit_id': {},
    'fulfillment_derived_at': {
        'meta/core/derived_rollup.py': '派生水位（唯一写入口）',
    },
    'ot_minutes': {
        'meta/services/labor_service.py': 'HCM 认定回填（唯一写入口，P7）',
    },
    'approval_status': {
        'meta/services/labor_service.py': 'HCM 审批投影（唯一写入口，P7）',
    },
    'approval_ref': {
        'meta/services/labor_service.py': 'HCM 审批投影（唯一写入口，P7）',
    },
}

#: M6-③ YAML `enum_values` ↔ 代码常量 比对表
ENUM_CHECKS: Tuple[Dict[str, str], ...] = (
    {
        'yaml': 'meta/schemas/fulfillment_source_profile.yaml',
        'field': 'source_object_type',
        'module': 'meta/core/fulfillment_source_profile.py',
        'constant': 'SOURCE_OBJECT_TYPES',
    },
    {
        'yaml': 'meta/schemas/fulfillment_source_profile.yaml',
        'field': 'source_line_object_type',
        'module': 'meta/core/fulfillment_source_profile.py',
        'constant': 'SOURCE_LINE_OBJECT_TYPES',
    },
    {
        'yaml': 'meta/schemas/fulfillment_source_profile.yaml',
        'field': 'default_direction',
        'module': 'meta/core/fulfillment_source_profile.py',
        'constant': 'DIRECTIONS',
    },
    {
        'yaml': 'meta/schemas/fulfillment_source_profile.yaml',
        'field': 'completion_basis',
        'module': 'meta/core/fulfillment_source_profile.py',
        'constant': 'COMPLETION_BASES',
    },
    {
        'yaml': 'meta/schemas/fulfillment_source_profile.yaml',
        'field': 'acceptance_source',
        'module': 'meta/core/fulfillment_source_profile.py',
        'constant': 'ACCEPTANCE_SOURCES',
    },
    {
        'yaml': 'meta/schemas/fulfillment_source_profile.yaml',
        'field': 'service_settlement_mode',
        'module': 'meta/core/fulfillment_source_profile.py',
        'constant': 'SETTLEMENT_MODES',
    },
    {
        'yaml': 'meta/schemas/purchase_order_line.yaml',
        'field': 'service_progress_basis',
        'module': 'meta/services/purchase_order_guard_service.py',
        'constant': 'SERVICE_PROGRESS_BASES',
    },
    {
        'yaml': 'meta/schemas/time_entry.yaml',
        'field': 'source_system',
        'module': 'meta/services/labor_service.py',
        'constant': 'SOURCE_SYSTEMS',
    },
    {
        'yaml': 'meta/schemas/time_entry.yaml',
        'field': 'approval_status',
        'module': 'meta/services/labor_service.py',
        'constant': 'APPROVAL_STATUSES',
    },
    {
        'yaml': 'meta/schemas/time_entry.yaml',
        'field': 'labor_type',
        'module': 'meta/services/outsourcing_guard_service.py',
        'constant': 'LABOR_TYPES',
    },
    {
        'yaml': 'meta/schemas/timesheet_line.yaml',
        'field': 'labor_type',
        'module': 'meta/services/outsourcing_guard_service.py',
        'constant': 'LABOR_TYPES',
    },
    {
        'yaml': 'meta/schemas/work_order.yaml',
        'field': 'execution_mode',
        'module': 'meta/core/execution_modes.py',
        'constant': 'EXECUTION_MODES',
    },
    # [v495] 多态来源 / 通道 / 方向枚举（验收 61）
    {
        'yaml': 'meta/schemas/fulfillment_order.yaml',
        'field': 'source_object_type',
        'module': 'meta/core/fulfillment_source_profile.py',
        'constant': 'SOURCE_OBJECT_TYPES',
    },
    {
        'yaml': 'meta/schemas/fulfillment_order.yaml',
        'field': 'execution_channel',
        'module': 'meta/core/fulfillment_source_profile.py',
        'constant': 'CHANNELS',
    },
    {
        'yaml': 'meta/schemas/fulfillment_order.yaml',
        'field': 'direction',
        'module': 'meta/core/fulfillment_source_profile.py',
        'constant': 'DIRECTIONS',
    },
    {
        'yaml': 'meta/schemas/fulfillment_order_line.yaml',
        'field': 'source_line_object_type',
        'module': 'meta/core/fulfillment_source_profile.py',
        'constant': 'SOURCE_LINE_OBJECT_TYPES',
    },
)

#: M6-④ 履约域 YAML（工时 / 工单 / 外协 / 结算）——薪资类字段禁止出现
PAYROLL_SCAN_YAMLS = (
    'meta/schemas/time_entry.yaml',
    'meta/schemas/timesheet.yaml',
    'meta/schemas/timesheet_line.yaml',
    'meta/schemas/work_order.yaml',
    'meta/schemas/work_order_operation.yaml',
    'meta/schemas/external_worker.yaml',
    'meta/schemas/external_worker_invoice.yaml',
    'meta/schemas/external_worker_asset.yaml',
)

#: 薪资 / 费率类字段词表（命中字段 id 或 db_column 即违规）
PAYROLL_FIELD_RE = re.compile(
    r'(salary|wage|pay[_]?rate|hourly[_]?rate|payroll|compensation|薪资|工资|时薪)',
    re.IGNORECASE)

#: M6-⑤ 履约维度 YAML（履约单 / 履约行 / 执行行）——序列号数量字段禁止出现
SERIAL_QTY_SCAN_YAMLS = (
    'meta/schemas/fulfillment_order.yaml',
    'meta/schemas/fulfillment_order_line.yaml',
    'meta/schemas/delivery_line.yaml',
    'meta/schemas/shipment_line.yaml',
    'meta/schemas/receipt_line.yaml',
)

#: SN 数量汇总字段词表（命中字段 id 或 db_column 即违规）
SERIAL_QTY_FIELD_RE = re.compile(
    r'^((serial|sn)[_]?(count|qty|quantity)|(count|qty|quantity)[_]?(serial|sn))$',
    re.IGNORECASE)


@dataclass
class Finding(object):
    rule: str
    file: str
    line: int
    message: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            'rule': self.rule,
            'file': self.file,
            'line': self.line,
            'message': self.message,
        }


@dataclass
class ScanReport(object):
    findings: List[Finding] = field(default_factory=list)
    scanned: Dict[str, int] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.findings

    def add(self, finding: Finding) -> None:
        self.findings.append(finding)

    def to_dict(self) -> Dict[str, Any]:
        return {
            'ok': self.ok,
            'finding_count': len(self.findings),
            'findings': [item.to_dict() for item in self.findings],
            'scanned': dict(self.scanned),
        }


# --------------------------------------------------------------------------
# 通用：源码遍历 / 常量抽取
# --------------------------------------------------------------------------

def _iter_py_files(directory: Path) -> Iterable[Path]:
    if not directory.is_dir():
        return
    for path in sorted(directory.rglob('*.py')):
        if '__pycache__' in path.parts:
            continue
        yield path


def _read(path: Path) -> str:
    return path.read_text(encoding='utf-8')


def _parse(text: str) -> Optional[ast.AST]:
    try:
        return ast.parse(text)
    except SyntaxError:  # 语法错误交给编译期/ruff，静态扫描不重复报
        return None


def _const_strings(node: ast.AST) -> Set[str]:
    """字符串字面量 / 字符串元组的扁平集合。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        values: Set[str] = set()
        for element in node.elts:
            values.update(_const_strings(element))
        return values
    return set()


def _module_consts(tree: ast.AST) -> Dict[str, Set[str]]:
    consts: Dict[str, Set[str]] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        values = _const_strings(value)
        if not values:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                consts.setdefault(target.id, set()).update(values)
    return consts


# --------------------------------------------------------------------------
# M6-① 来源差异硬编码
# --------------------------------------------------------------------------

def _field_ref(node: ast.AST) -> Optional[str]:
    """识别「来源类型字段引用」：name / attr / row['x'] / row.get('x')。"""
    if isinstance(node, ast.Name) and node.id in SOURCE_FIELDS:
        return node.id
    if isinstance(node, ast.Attribute) and node.attr in SOURCE_FIELDS:
        return node.attr
    if isinstance(node, ast.Subscript):
        key = node.slice
        if isinstance(key, ast.Constant) and key.value in SOURCE_FIELDS:
            return key.value
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == 'get' and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and arg.value in SOURCE_FIELDS:
                return arg.value
    return None


def _literal_values(node: ast.AST, local: Dict[str, Set[str]],
                    pool: Dict[str, Set[str]]) -> Set[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.Name):
        return set(local.get(node.id) or pool.get(node.id) or ())
    if isinstance(node, ast.Attribute):
        return set(pool.get(node.attr) or ())
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        values: Set[str] = set()
        for element in node.elts:
            values.update(_literal_values(element, local, pool))
        return values
    return set()


def _scan_m6_1_file(rel: str, tree: ast.AST, local: Dict[str, Set[str]],
                    pool: Dict[str, Set[str]]) -> List[Finding]:
    findings: List[Finding] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        left = node.left
        for op, comparator in zip(node.ops, node.comparators):
            if isinstance(op, (ast.Eq, ast.NotEq)):
                operator = '==' if isinstance(op, ast.Eq) else '!='
                for field_node, value_node in ((left, comparator),
                                               (comparator, left)):
                    field = _field_ref(field_node)
                    if not field:
                        continue
                    for value in _literal_values(value_node, local, pool):
                        if value not in SOURCE_VALUES:
                            continue
                        if (rel, field, value) in M6_1_ALLOWLIST:
                            continue
                        findings.append(Finding(
                            'M6-1', rel, node.lineno,
                            '来源差异硬编码分支：%s %s %r（应经 fulfillment_source_profile 注册表解析）'
                            % (field, operator, value)))
            left = comparator
    return findings


def _cached_parse(path: Path, cache: Dict[str, Optional[ast.AST]]) -> Optional[ast.AST]:
    """同一 ``run()`` 内按路径复用 ast.parse 结果（M6-①/M6-② 扫描目录重叠）。"""
    key = str(path)
    if key not in cache:
        cache[key] = _parse(_read(path))
    return cache[key]


def scan_m6_1(root: Path,
              trees: Optional[Dict[str, Optional[ast.AST]]] = None
              ) -> Tuple[List[Finding], int]:
    # [TEST-EFF 2026-12-11] 常量池与逐文件扫描共用一次 ast.parse 结果:
    # 旧实现对每个文件 ast.parse 三次（常量池、调用点、_scan_m6_1_file 内部各一次），
    # 真实仓库 609 个文件时白多解析一遍全量源码。
    cache: Dict[str, Optional[ast.AST]] = {} if trees is None else trees
    paths: Dict[str, Path] = {}
    local: Dict[str, Dict[str, Set[str]]] = {}
    for path in _iter_py_files(root / M6_1_SCAN_DIR):
        rel = path.relative_to(root).as_posix()
        paths[rel] = path
        tree = _cached_parse(path, cache)
        if tree is not None:
            local[rel] = _module_consts(tree)

    pool: Dict[str, Set[str]] = {}
    for consts in local.values():
        for name, values in consts.items():
            pool.setdefault(name, set()).update(values)

    findings: List[Finding] = []
    for rel, path in paths.items():
        if rel not in local:
            continue
        findings.extend(
            _scan_m6_1_file(rel, _cached_parse(path, cache), local[rel], pool))
    return findings, len(paths)


# --------------------------------------------------------------------------
# M6-② 派生字段直接写入
# --------------------------------------------------------------------------

_UPDATE_RE = re.compile(
    r'\bUPDATE\s+(?P<table>%s|[A-Za-z_]\w*)\s+SET\s+(?P<set>[^;]+)', re.IGNORECASE)
_INSERT_RE = re.compile(
    r'\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+(?P<table>%s|[A-Za-z_]\w*)\s*\((?P<cols>[^)]*)\)',
    re.IGNORECASE)
_SET_COLUMN_RE = re.compile(r'(?:^|,)\s*([A-Za-z_]\w*)\s*(?:=|\+=|-=|\*=|/=)', re.IGNORECASE)
_WHERE_RE = re.compile(r'\bWHERE\b', re.IGNORECASE)


def _normalize_table(name: Optional[str]) -> Optional[str]:
    if not name or name == '%s':
        return None
    return name.strip('"`[]').lower()


def _sql_write_targets(sql: str) -> Iterable[Tuple[Optional[str], List[str]]]:
    for match in _UPDATE_RE.finditer(sql):
        set_clause = _WHERE_RE.split(match.group('set'), 1)[0]
        columns = [item.group(1).lower()
                   for item in _SET_COLUMN_RE.finditer(set_clause)]
        yield _normalize_table(match.group('table')), columns

    for match in _INSERT_RE.finditer(sql):
        columns = [part.strip().strip('"`[]').lower()
                   for part in match.group('cols').split(',') if part.strip()]
        yield _normalize_table(match.group('table')), columns


def _dict_literal_keys(node: ast.AST) -> Set[str]:
    if not isinstance(node, ast.Dict):
        return set()
    keys: Set[str] = set()
    for key in node.keys:
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            keys.add(key.value.lower())
    return keys


def _check_write(rel: str, table: Optional[str], column: str, line: int,
                 report: ScanReport) -> None:
    tables = DERIVED_COLUMNS.get(column)
    if not tables:
        return
    if table is not None and table not in tables:
        return
    if rel in M6_2_OWNERS.get(column, {}):
        return
    owners = ', '.join(sorted(M6_2_OWNERS.get(column, {}))) or '未登记'
    report.add(Finding(
        'M6-2', rel, line,
        '派生字段被直接写入：%s.%s（唯一写入口：%s）'
        % (table or '<动态表>', column, owners)))


def _scan_m6_2_file(rel: str, tree: ast.AST) -> List[Finding]:
    local_report = ScanReport()
    # [TEST-EFF 2026-12-11] 原来 _string_nodes + _ds_write_targets 各走一次全树
    # ast.walk（1213 个文件 ≈ 550 万节点 × 2），合并成单次遍历：
    # 同一节点既可能是 SQL 字符串常量，也可能是 ds.xxx.insert()/update() 调用。
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            sql = node.value
        elif isinstance(node, ast.JoinedStr):
            sql = ''.join(
                part.value for part in node.values
                if isinstance(part, ast.Constant) and isinstance(part.value, str))
        else:
            sql = None
        if sql:
            for table, columns in _sql_write_targets(sql):
                for column in columns:
                    _check_write(rel, table, column, node.lineno, local_report)

        if not (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ('insert', 'update')
                and node.args):
            continue
        first = node.args[0]
        table = None
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            table = _normalize_table(first.value)
        keys: Set[str] = set()
        for arg in node.args[1:]:
            keys.update(_dict_literal_keys(arg))
        for keyword in node.keywords:
            if keyword.arg:
                keys.add(keyword.arg.lower())
            else:
                keys.update(_dict_literal_keys(keyword.value))
        for column in keys:
            _check_write(rel, table, column, node.lineno, local_report)
    return local_report.findings


def scan_m6_2(root: Path,
              trees: Optional[Dict[str, Optional[ast.AST]]] = None
              ) -> Tuple[List[Finding], int]:
    cache: Dict[str, Optional[ast.AST]] = {} if trees is None else trees
    findings: List[Finding] = []
    scanned = 0
    for directory in M6_2_SCAN_DIRS:
        for path in _iter_py_files(root / directory):
            rel = path.relative_to(root).as_posix()
            tree = _cached_parse(path, cache)
            if tree is not None:
                findings.extend(_scan_m6_2_file(rel, tree))
            scanned += 1
    return findings, scanned


# --------------------------------------------------------------------------
# M6-③ YAML 枚举 ↔ 代码常量
# --------------------------------------------------------------------------

def _yaml_enum_values(path: Path, field_id: str) -> Optional[List[str]]:
    data = yaml.safe_load(_read(path)) or {}
    for item in data.get('fields') or []:
        if item.get('id') != field_id:
            continue
        values: List[str] = []
        for raw in item.get('enum_values') or []:
            value = raw.get('value') if isinstance(raw, dict) else raw
            if value is not None:
                values.append(str(value))
        return values
    return None


def _module_consts_deep(path: Path, root: Optional[Path],
                        seen: Optional[Set[str]] = None,
                        depth: int = 0) -> Dict[str, Set[str]]:
    """模块级字符串常量（追 `from meta.x import NAME`，最多 4 层、防环）。

    枚举常量常写成 `(SALES_ORDER, 'transfer_order')`，名字来自同项目模块；
    不追导入链会把合法枚举误判为缺失（M6-③ 假失败）。
    """
    consts: Dict[str, Set[str]] = {}
    if depth > 4 or root is None or not path.exists():
        return consts
    seen = set() if seen is None else seen
    key = str(path)
    if key in seen:
        return consts
    seen.add(key)
    tree = _parse(_read(path))
    if tree is None:
        return consts
    for node in tree.body:
        if (not isinstance(node, ast.ImportFrom) or not node.module
                or not node.module.startswith('meta.')):
            continue
        dep = root / (node.module.replace('.', '/') + '.py')
        dep_consts = _module_consts_deep(dep, root, seen, depth + 1)
        for alias in node.names:
            if alias.name in dep_consts:
                consts.setdefault(alias.asname or alias.name,
                                  set()).update(dep_consts[alias.name])
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        values = _literal_values(value, consts, consts)
        if not values:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                consts.setdefault(target.id, set()).update(values)
    return consts


def _ast_constant(path: Path, name: str,
                  root: Optional[Path] = None) -> Optional[Set[str]]:
    return _module_consts_deep(path, root).get(name)


def scan_m6_3(root: Path) -> Tuple[List[Finding], int]:
    findings: List[Finding] = []
    for spec in ENUM_CHECKS:
        yaml_rel = spec['yaml']
        module_rel = spec['module']
        yaml_values = _yaml_enum_values(root / yaml_rel, spec['field'])
        if yaml_values is None:
            findings.append(Finding(
                'M6-3', yaml_rel, 0,
                '字段 %s 缺少 enum_values（YAML 应显式声明枚举）' % spec['field']))
            continue
        code_values = _ast_constant(root / module_rel, spec['constant'], root)
        if code_values is None:
            findings.append(Finding(
                'M6-3', module_rel, 0,
                '未找到模块级常量 %s（YAML 枚举无法比对）' % spec['constant']))
            continue
        if set(yaml_values) != set(code_values):
            missing = sorted(set(yaml_values) - set(code_values))
            extra = sorted(set(code_values) - set(yaml_values))
            findings.append(Finding(
                'M6-3', yaml_rel, 0,
                '字段 %s 枚举与 %s.%s 不一致：YAML 独有 %s，代码独有 %s'
                % (spec['field'], module_rel, spec['constant'], missing, extra)))
    return findings, len(ENUM_CHECKS)


def scan_m6_4(root: Path) -> Tuple[List[Finding], int]:
    """M6-④：履约域 YAML 不得出现薪资 / 费率类字段（验收 46）。"""
    findings: List[Finding] = []
    for rel in PAYROLL_SCAN_YAMLS:
        path = root / rel
        if not path.exists():
            continue
        try:
            data = yaml.safe_load(_read(path)) or {}
        except Exception:  # noqa: BLE001 —— 坏 YAML 由 schema 校验负责
            continue
        for field_def in data.get('fields') or []:
            if not isinstance(field_def, dict):
                continue
            markers = (str(field_def.get('id') or ''),
                       str(field_def.get('db_column') or ''))
            if any(PAYROLL_FIELD_RE.search(marker) for marker in markers):
                findings.append(Finding(
                    'M6-4', rel, 0,
                    '履约域禁止薪资类字段：%s（db_column=%s）'
                    % (field_def.get('id') or '?',
                       field_def.get('db_column') or '-')))
    return findings, len(PAYROLL_SCAN_YAMLS)


def scan_m6_5(root: Path) -> Tuple[List[Finding], int]:
    """M6-⑤：履约维度 YAML 不得出现序列号数量字段（§17.6.3 / 验收 69）。"""
    findings: List[Finding] = []
    for rel in SERIAL_QTY_SCAN_YAMLS:
        path = root / rel
        if not path.exists():
            continue
        try:
            data = yaml.safe_load(_read(path)) or {}
        except Exception:  # noqa: BLE001 —— 坏 YAML 由 schema 校验负责
            continue
        for field_def in data.get('fields') or []:
            if not isinstance(field_def, dict):
                continue
            markers = (str(field_def.get('id') or ''),
                       str(field_def.get('db_column') or ''))
            if any(SERIAL_QTY_FIELD_RE.match(marker) for marker in markers if marker):
                findings.append(Finding(
                    'M6-5', rel, 0,
                    '履约维度禁止 SN 数量字段：%s（db_column=%s）'
                    % (field_def.get('id') or '?',
                       field_def.get('db_column') or '-')))
    return findings, len(SERIAL_QTY_SCAN_YAMLS)


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------

def run(root: Optional[Path] = None,
        rules: Optional[Sequence[str]] = None) -> ScanReport:
    """执行静态扫描；`rules` 为空表示五条规则全跑。"""
    base = Path(root) if root is not None else REPO_ROOT
    selected = set(rules or ('M6-1', 'M6-2', 'M6-3', 'M6-4', 'M6-5'))
    unknown = selected - {'M6-1', 'M6-2', 'M6-3', 'M6-4', 'M6-5'}
    if unknown:
        raise ValueError('未知规则：%s' % ', '.join(sorted(unknown)))

    report = ScanReport()
    # [TEST-EFF 2026-12-11] M6-①/M6-② 目录重叠（meta/services），共享一次解析
    trees: Dict[str, Optional[ast.AST]] = {}
    if 'M6-1' in selected:
        findings, scanned = scan_m6_1(base, trees)
        report.findings.extend(findings)
        report.scanned['M6-1_files'] = scanned
    if 'M6-2' in selected:
        findings, scanned = scan_m6_2(base, trees)
        report.findings.extend(findings)
        report.scanned['M6-2_files'] = scanned
    if 'M6-3' in selected:
        findings, scanned = scan_m6_3(base)
        report.findings.extend(findings)
        report.scanned['M6-3_pairs'] = scanned
    if 'M6-4' in selected:
        findings, scanned = scan_m6_4(base)
        report.findings.extend(findings)
        report.scanned['M6-4_files'] = scanned
    if 'M6-5' in selected:
        findings, scanned = scan_m6_5(base)
        report.findings.extend(findings)
        report.scanned['M6-5_files'] = scanned

    report.findings.sort(key=lambda item: (item.rule, item.file, item.line))
    return report


__all__ = [
    'Finding',
    'ScanReport',
    'run',
    'scan_m6_1',
    'scan_m6_2',
    'scan_m6_3',
    'scan_m6_4',
    'scan_m6_5',
]