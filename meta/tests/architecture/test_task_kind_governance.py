# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 守卫测试只含 SQL 关键字用于 AST 检测，不执行任何 SQL
"""M2 FR-005：project_task 只产需求、不产执行任务。

两道守卫：
1. 配置层：种子 profile 的 ``allowed_doc_ref_types`` 不得包含 ``project_task``；
2. 链路层：``project_task`` 保存/审核相关模块不得写 ``tasks`` 行。
"""
import ast
import importlib
import os
import re

import pytest

pytestmark = pytest.mark.unit

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

#: 种子模块的 profile 元组位置：kind, label, category, is_wt, transaction_profile,
#: stock_mode, allowed_doc_ref_types, ...
_DOC_REF_INDEX = 6
_SEED_MODULES = (
    ('v371__work_execution_seeds.PROFILES',
     'meta.migrations.v371__work_execution_seeds', 'PROFILES'),
    ('v378__production_profile_enable.PROFILES',
     'meta.migrations.v378__production_profile_enable', 'PROFILES'),
    ('v425__execution_scene_kind_seeds.NEW_PROFILES',
     'meta.migrations.v425__execution_scene_kind_seeds', 'NEW_PROFILES'),
)

#: project_task 保存/审核链路（相对 meta/）
_PROJECT_TASK_CHAIN = (
    os.path.join('services', 'project_task_guard.py'),
    os.path.join('core', 'interceptors', 'project_task_guard_interceptor.py'),
)

_INSERT_TASKS_RE = re.compile(r'INSERT\s+INTO\s+tasks\b', re.IGNORECASE)


def _doc_refs(row):
    raw = row[_DOC_REF_INDEX]
    if isinstance(raw, (list, tuple, set)):
        return {str(item).strip() for item in raw if str(item).strip()}
    return {part.strip() for part in str(raw or '').split(',') if part.strip()}


def test_execution_profiles_never_allow_project_task():
    offenders = {}
    for label, module_name, attr in _SEED_MODULES:
        rows = getattr(importlib.import_module(module_name), attr)
        hits = sorted(row[0] for row in rows
                      if 'project_task' in _doc_refs(row))
        if hits:
            offenders[label] = hits
    assert not offenders, (
        '执行类 task_kind 的 allowed_doc_ref_types 不得包含 project_task '
        '（project_task 只产需求）：%s' % offenders)


def test_config_detector_self_test():
    assert 'project_task' in _doc_refs(
        ('x', 'x', 'move', 1, 'none', 'any', 'project_task', None, 'none', 'P1'))
    assert 'project_task' not in _doc_refs(
        ('x', 'x', 'move', 1, 'none', 'any', 'receipt_line', None, 'none', 'P1'))


def _tasks_writes(source):
    """返回源码中写 ``tasks`` 的行号（insert / ensure_task / INSERT SQL）。"""
    hits = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id == 'ensure_task':
            hits.append(node.lineno)
            continue
        attr = func.attr if isinstance(func, ast.Attribute) else None
        if attr == 'insert' and node.args:
            first = node.args[0]
            if isinstance(first, ast.Constant) and first.value == 'tasks':
                hits.append(node.lineno)
            continue
        if attr not in ('execute', 'executemany') or not node.args:
            continue
        sql = node.args[0]
        if isinstance(sql, ast.Constant) and isinstance(sql.value, str) \
                and _INSERT_TASKS_RE.search(sql.value):
            hits.append(node.lineno)
    return hits


def test_project_task_chain_never_writes_tasks():
    offenders = {}
    for rel in _PROJECT_TASK_CHAIN:
        path = os.path.join(_ROOT, rel)
        with open(path, 'r', encoding='utf-8') as handle:
            hits = _tasks_writes(handle.read())
        if hits:
            offenders[rel] = hits
    assert not offenders, (
        'project_task 保存/审核链路不得产生 tasks 行（FR-005）：%s' % offenders)


def test_chain_detector_self_test():
    assert _tasks_writes("ds.insert('tasks', {'id': 1})")
    assert _tasks_writes('ensure_task(ds, key={})')
    assert _tasks_writes("ds.execute('INSERT INTO tasks (id) VALUES (?)')")
    assert not _tasks_writes("ds.query('SELECT * FROM tasks WHERE id = ?')")
    assert not _tasks_writes("ds.insert('project_tasks', {'id': 1})")
