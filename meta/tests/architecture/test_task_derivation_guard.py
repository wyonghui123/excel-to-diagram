# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 守卫测试只含 SQL 关键字用于 AST 检测，不执行任何 SQL
"""派生任务写入口守卫（CAP-35 后续）。

约定：``tasks`` 的派生（按业务键幂等建任务）唯一实现是
``meta/core/child_task.ensure_task``；服务层不得自建任务行或自行判重。

三条 AST 规则（只扫 ``meta/services``）：
1. 字面量 SQL 含 ``INSERT INTO tasks``；
2. ``ds.insert('tasks', ...)`` 形式调用；
3. 字面量 SQL 同时含 ``origin_key`` 与 ``FROM`` / ``INSERT``（自行按业务键判重）。

存量豁免按文件登记在 ``_LEGACY_TASK_DERIVATION``，允许类别只减不增；
未登记文件默认 0。迁移到 ``ensure_task`` 后可同步删除对应条目。
"""

import ast
import os
import re

import pytest

pytestmark = pytest.mark.unit

_SERVICES_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    'services')

#: 存量豁免：相对 meta/services 的路径 → 允许的违规类别（只减不增）
_LEGACY_TASK_DERIVATION = {
    'approval_task_service.py': {'insert'},
    # origin_key 为 time_entries 采集幂等键（非 tasks 派生），R-TE-7 语义
    'labor_service.py': {'key'},
    # origin_key 为 piece_rate_records 推送幂等键（非 tasks 派生），T7 语义
    'piece_rate_service.py': {'key'},
    'transport_execution_service.py': {'key'},
    'wave_allocation_service.py': {'insert', 'key'},
    'work_execution_service.py': {'insert', 'key'},
}

_INSERT_TASKS_RE = re.compile(r'INSERT\s+INTO\s+tasks\b', re.IGNORECASE)
_KEY_LOOKUP_RE = re.compile(r'\borigin_key\b', re.IGNORECASE)
_SQL_VERB_RE = re.compile(r'\b(?:FROM|INSERT\s+INTO)\b', re.IGNORECASE)


def _literal_sql(node):
    """取调用首参的字面量 SQL（Constant / JoinedStr / ``%`` 模板左值）。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return ''.join(
            value.value for value in node.values
            if isinstance(value, ast.Constant) and isinstance(value.value, str))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        return _literal_sql(node.left)
    return None


def _kinds(tree):
    """返回该模块命中的违规类别集合（insert / key）。"""
    kinds = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        attr = func.attr if isinstance(func, ast.Attribute) else None
        if attr == 'insert' and node.args:
            first = node.args[0]
            if isinstance(first, ast.Constant) and first.value == 'tasks':
                kinds.add('insert')
            continue
        if attr not in ('execute', 'query') or not node.args:
            continue
        sql = _literal_sql(node.args[0])
        if not sql:
            continue
        if _INSERT_TASKS_RE.search(sql):
            kinds.add('insert')
        if _KEY_LOOKUP_RE.search(sql) and _SQL_VERB_RE.search(sql):
            kinds.add('key')
    return kinds


def _scan():
    result = {}
    for name in sorted(os.listdir(_SERVICES_DIR)):
        if not name.endswith('.py'):
            continue
        path = os.path.join(_SERVICES_DIR, name)
        try:
            with open(path, 'r', encoding='utf-8') as handle:
                tree = ast.parse(handle.read())
        except (OSError, SyntaxError):
            continue
        kinds = _kinds(tree)
        if kinds:
            result[name] = kinds
    return result


def test_no_new_task_derivation_outside_child_task():
    """新增任务派生必须走 ``child_task.ensure_task``（白名单只减不增）。"""
    actual = _scan()
    offenders = {
        name: sorted(kinds - _LEGACY_TASK_DERIVATION.get(name, set()))
        for name, kinds in actual.items()
        if kinds - _LEGACY_TASK_DERIVATION.get(name, set())
    }
    assert not offenders, (
        '服务层不得自建 tasks 行或自行按 origin_key 判重，请改用 '
        'core.child_task.ensure_task；确属业务差异须在 '
        '_LEGACY_TASK_DERIVATION 登记并注明原因。违规文件(新增类别)：%s'
        % offenders
    )


def test_detector_self_test():
    """检测器自检：三种写法都必须命中，正常读写不得误报。"""
    assert 'insert' in _kinds(ast.parse(
        "ds.execute('INSERT INTO tasks (id) VALUES (?)')"))
    assert 'insert' in _kinds(ast.parse(
        "ds.insert('tasks', {'id': 1})"))
    assert 'key' in _kinds(ast.parse(
        "ds.query('SELECT id FROM tasks WHERE origin_key = ?', [k])"))
    assert not _kinds(ast.parse(
        "ds.query('SELECT * FROM tasks WHERE id = ?', [task_id])"))
    assert not _kinds(ast.parse(
        "ds.insert('warehouse_tasks', {'task_id': 1})"))


# ---------- FR-004：禁止新增任务类表 ----------

#: FR-004 白名单：已归位的任务表（新增任务类表名必须先改 Spec）
_TASK_TABLE_WHITELIST = {
    'tasks',
    'task_groups',
    'warehouse_tasks',
    'production_tasks',
    'asset_tasks',
    'task_exceptions',
    # Spec 白名单未列但属存量（只减不增）：计划 WBS / 异步作业队列
    'project_tasks',
    'background_tasks',
}

#: 写语句里的表名（INSERT/UPDATE/DELETE），不含 SELECT 读面
_TASK_WRITE_RE = re.compile(
    r'\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+([A-Za-z_][A-Za-z0-9_]*)',
    re.IGNORECASE)


def _is_task_class_table(name):
    """任务类表：`tasks` 或 `*_tasks`（task_groups/task_exceptions 属白名单，不在此判定）。"""
    lowered = name.lower()
    return lowered == 'tasks' or lowered.endswith('_tasks')


def _task_table_writes():
    """扫描 `meta/services` 写语句中的任务类表名 → {文件名: 表名集合}。"""
    result = {}
    for name in sorted(os.listdir(_SERVICES_DIR)):
        if not name.endswith('.py'):
            continue
        path = os.path.join(_SERVICES_DIR, name)
        try:
            with open(path, 'r', encoding='utf-8') as handle:
                tree = ast.parse(handle.read())
        except (OSError, SyntaxError):
            continue
        tables = set()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            attr = func.attr if isinstance(func, ast.Attribute) else None
            if attr == 'insert' and node.args:
                first = node.args[0]
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    tables.add(first.value)
                continue
            if attr not in ('execute', 'executemany') or not node.args:
                continue
            sql = _literal_sql(node.args[0])
            if not sql:
                continue
            tables.update(m.group(1) for m in _TASK_WRITE_RE.finditer(sql))
        hits = {t.lower() for t in tables if _is_task_class_table(t)}
        if hits:
            result[name] = hits
    return result


def test_no_new_task_class_table_outside_whitelist():
    """FR-004：服务层不得出现白名单外的任务类表名（禁止再造第三套任务表）。"""
    offenders = {
        name: sorted(tables - _TASK_TABLE_WHITELIST)
        for name, tables in _task_table_writes().items()
        if tables - _TASK_TABLE_WHITELIST
    }
    assert not offenders, (
        '服务层出现 Spec 白名单外的任务类表名（先走 FR-004 Spec 变更）：%s'
        % offenders)


def test_task_table_detector_self_test():
    assert _is_task_class_table('tasks')
    assert _is_task_class_table('warehouse_tasks')
    assert not _is_task_class_table('task_events')
    assert not _is_task_class_table('task_kind_profiles')