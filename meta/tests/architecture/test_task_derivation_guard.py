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
_INSERT_TASKS_RE = re.compile(r'INSERT\s+INTO\s+tasks\b', re.IGNORECASE)
_KEY_LOOKUP_RE = re.compile(r'\borigin_key\b', re.IGNORECASE)
_SQL_VERB_RE = re.compile(r'\b(?:FROM|INSERT\s+INTO)\b', re.IGNORECASE)


_SQL_CALL_ATTRS = frozenset({'execute', 'executemany', 'query'})
#: tenant wrapper 的 SQL 参数位：`_tenant_scoped_execute(ds, sql, params, table)`
#: 与 `self._tenant_scoped_execute(sql, params, ...)`（SQL 可能在 args[0] 或 args[1]）
_SQL_WRAPPER_NAMES = frozenset({'_tenant_scoped_execute', '_tenant_scoped_query'})


def _module_constants(tree):
    """模块级字符串常量：Name -> 字面量（解析 f-string / % 模板里的表名）。"""
    consts = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name) \
                and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            consts[node.targets[0].id] = node.value.value
    return consts


def _render_sql(node, consts):
    """还原 SQL 文本：拼接 f-string / % 模板中引用模块常量的表名。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            elif isinstance(value, ast.FormattedValue) \
                    and isinstance(value.value, ast.Name) \
                    and value.value.id in consts:
                parts.append(consts[value.value.id])
            else:
                parts.append('?')
        return ''.join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        template = _render_sql(node.left, consts)
        right = node.right
        items = right.elts if isinstance(right, ast.Tuple) else [right]
        for item in items:
            if isinstance(item, ast.Name) and item.id in consts:
                template = template.replace('%s', consts[item.id], 1)
            elif isinstance(item, ast.Constant) and isinstance(item.value, str):
                template = template.replace('%s', str(item.value), 1)
            else:
                template = template.replace('%s', '?', 1)
        return template
    return ''


def _sql_calls(tree):
    """产出 (name, sql)：execute/executemany/query 首参 + tenant wrapper 的 SQL 参数位。"""
    consts = _module_constants(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else (
            func.id if isinstance(func, ast.Name) else None)
        if name in _SQL_CALL_ATTRS:
            if node.args:
                sql = _render_sql(node.args[0], consts)
                if sql:
                    yield name, sql
        elif name in _SQL_WRAPPER_NAMES:
            candidates = list(node.args[:2])
            candidates.extend(kw.value for kw in node.keywords
                              if kw.arg in ('sql', 'statement'))
            for arg in candidates:
                sql = _render_sql(arg, consts)
                if sql:
                    yield name, sql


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
    for _name, sql in _sql_calls(tree):
        if _INSERT_TASKS_RE.search(sql):
            kinds.add('insert')
        if _KEY_LOOKUP_RE.search(sql) and _SQL_VERB_RE.search(sql):
            kinds.add('key')
    return kinds


def test_no_new_task_derivation_outside_child_task():
    """新增任务派生必须走 ``child_task.ensure_task``（基线统一由 ptom_gate 持有）。

    2026-12-25 PTOM M0（T0-07）：白名单/基线迁移到 meta/config/ptom_baselines.yaml，
    测试只调用 ptom_gate（单一事实，避免测试内第二份豁免表）。
    """
    from meta.tools import ptom_gate

    root = ptom_gate.runtime.default_root()
    report = ptom_gate.run_gate(root, checks=['PTOM-02'], strict=True)
    errors = [issue for issue in report.get('issues') or []
              if issue.get('severity') == 'ERROR' and not issue.get('baseline_hit')]
    assert report.get('ok'), (
        '服务层不得自建 tasks 行或自行按 origin_key 判重，请改用 '
        'core.child_task.ensure_task；存量豁免登记在 '
        'meta/config/ptom_baselines.yaml 的 PTOM-02 段（只减不增）。'
        '违规(新增)：%s' % [(i.get('file'), i.get('field'), i.get('message'))
                            for i in errors]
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
    # wrapper SQL 参数位（SQL 在 args[1]）与模块常量表名（f-string / % 模板）
    assert 'insert' in _kinds(ast.parse(
        "_tenant_scoped_execute(ds, 'INSERT INTO tasks (id) VALUES (?)', [], 'tasks')"))
    assert 'key' in _kinds(ast.parse(
        "_tenant_scoped_query(ds, 'SELECT id FROM tasks WHERE origin_key = ?', [k], 'tasks')"))
    assert 'insert' in _kinds(ast.parse(
        "TABLE = 'tasks'\nds.execute(f'INSERT INTO {TABLE} (id) VALUES (?)')"))
    assert 'insert' in _kinds(ast.parse(
        "TABLE = 'tasks'\nds.execute('INSERT INTO %s (id) VALUES (?)' % TABLE)"))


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
    # 流程子表，非执行实例（PTOM J2：journey 流程清单项，不挂执行器/工序）
    'journey_tasks',
    # 存量（只减不增）：资质复审任务子表（HCM P0-2，wrapper 扫描补强后暴露）
    'recertification_tasks',
}

#: 写语句里的表名（INSERT/UPDATE/DELETE），不含 SELECT 读面
_TASK_WRITE_RE = re.compile(
    r'\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+([A-Za-z_][A-Za-z0-9_]*)',
    re.IGNORECASE)


def _is_task_class_table(name):
    """任务类表：`tasks` 或 `*_tasks`（task_groups/task_exceptions 属白名单，不在此判定）。"""
    lowered = name.lower()
    return lowered == 'tasks' or lowered.endswith('_tasks')


def _task_table_writes(services_dir=_SERVICES_DIR):
    """扫描 `meta/services` 写语句中的任务类表名 → {文件名: 表名集合}。"""
    result = {}
    for name in sorted(os.listdir(services_dir)):
        if not name.endswith('.py'):
            continue
        path = os.path.join(services_dir, name)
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
        for _name, sql in _sql_calls(tree):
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


def test_wrapper_and_constant_table_scan_self_test(tmp_path):
    """wrapper SQL 参数位 + 模块常量表名：写入必须命中，只读查询不误报。"""
    svc = tmp_path / 'services'
    svc.mkdir()
    (svc / 'wrapper.py').write_text(
        "TASK_TABLE = 'journey_tasks'\n"
        "def f(ds, sql):\n"
        "    return _tenant_scoped_execute(ds, sql, [], TASK_TABLE)\n"
        "def g(ds):\n"
        "    return _tenant_scoped_execute(\n"
        "        ds, 'INSERT INTO journey_tasks (journey_id) VALUES (?)',\n"
        "        [1], TASK_TABLE)\n",
        encoding='utf-8')
    (svc / 'const_fmt.py').write_text(
        "TASK_TABLE = 'journey_tasks'\n"
        "def f(ds):\n"
        "    return ds.execute(\n"
        "        f'UPDATE {TASK_TABLE} SET status = ? WHERE id = ?', ['x', 1])\n",
        encoding='utf-8')
    (svc / 'reader.py').write_text(
        "def f(ds):\n"
        "    return ds.query('SELECT * FROM journey_tasks WHERE id = ?', [1])\n",
        encoding='utf-8')
    hits = _task_table_writes(str(svc))
    assert hits == {
        'wrapper.py': {'journey_tasks'},
        'const_fmt.py': {'journey_tasks'},
    }