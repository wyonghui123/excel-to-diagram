# -*- coding: utf-8 -*-
"""[WP2 2026-12-23] 静态护栏共享工具：调用点粒度判定 SQL 是否被登记守卫覆盖。

只信任 meta.core.tenant_guard_registry 登记的 guard/wrapper/table-helper；
不再「函数内出现 guard 名就豁免整函数」，也不按名称相似度自动信任。
"""

from __future__ import annotations

import ast

from meta.core import tenant_guard_registry, tenancy

_MUTATING_METHODS = {"append", "extend", "insert", "add", "update"}
_BODY_FIELDS = {"body", "orelse", "finalbody", "handlers", "cases"}
_COMPOUND_TYPES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With,
                   ast.AsyncWith, ast.Try) + tuple(
    getattr(ast, name) for name in ("TryStar", "Match") if hasattr(ast, name))


def _walk_owned(node: ast.AST):
    """遍历属于当前作用域的节点，不进入嵌套函数/类。"""
    stack = [node]
    while stack:
        cur = stack.pop()
        yield cur
        for child in ast.iter_child_nodes(cur):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            stack.append(child)


def _stmt_nodes(stmt: ast.AST):
    """语句自身表达式节点：复合语句只取头部（test/iter/context_expr 等）。"""
    if isinstance(stmt, _COMPOUND_TYPES):
        nodes = []
        for field, value in ast.iter_fields(stmt):
            if field in _BODY_FIELDS:
                continue
            values = value if isinstance(value, list) else [value]
            for item in values:
                if isinstance(item, ast.AST):
                    nodes.extend(_walk_owned(item))
        return nodes
    return list(_walk_owned(stmt))


def _stmt_targets(stmt: ast.AST):
    targets = []
    if isinstance(stmt, ast.Assign):
        targets = stmt.targets
    elif isinstance(stmt, (ast.AnnAssign, ast.AugAssign)):
        targets = [stmt.target]
    names = set()
    for target in targets:
        for node in ast.walk(target):
            if isinstance(node, ast.Name):
                names.add(node.id)
    return names


def _mutated_receivers(stmt: ast.AST):
    names = set()
    for node in _stmt_nodes(stmt):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in _MUTATING_METHODS
                and isinstance(node.func.value, ast.Name)):
            names.add(node.func.value.id)
    return names


def _callee_name(node: ast.Call):
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    if isinstance(node.func, ast.Name):
        return node.func.id
    return None


def _is_table_arg(arg: ast.AST) -> bool:
    if isinstance(arg, ast.Call):
        callee = getattr(arg.func, "id", "") or getattr(arg.func, "attr", "")
        return tenant_guard_registry.is_registered_table_helper(callee)
    if isinstance(arg, ast.Name):
        low = arg.id.lower()
        return low == "table" or tenant_guard_registry.is_registered_table_helper(low)
    if isinstance(arg, ast.Subscript):
        key = arg.slice
        return isinstance(key, ast.Constant) and key.value == "table"
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return tenancy.is_tenant_scoped(arg.value.lower())
    return False


def _is_guard_call(node: ast.Call) -> bool:
    name = _callee_name(node)
    if name and tenant_guard_registry.is_registered_guard(name):
        return True
    if name == "_scope":
        return True
    if tenant_guard_registry.is_registered_wrapper(name):
        return any(_is_table_arg(arg) for arg in node.args)
    return False


def guarded_string_ids(tree: ast.AST):
    """返回被租户守卫覆盖的 SQL 字符串 / f-string 节点 id 集合（调用点粒度）。"""
    guarded = set()
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        stmts = [n for n in _walk_owned(fn)
                 if isinstance(n, ast.stmt) and n is not fn]
        if not stmts:
            continue
        stmts.sort(key=lambda s: (s.lineno, s.col_offset))
        guard_calls = [n for n in _walk_owned(fn)
                       if isinstance(n, ast.Call) and _is_guard_call(n)]
        if not guard_calls:
            continue
        guard_ids = {id(c) for c in guard_calls}
        assigns: dict = {}
        mutators: dict = {}
        loaded: dict = {}
        for idx, stmt in enumerate(stmts):
            for name in _stmt_targets(stmt):
                assigns.setdefault(name, []).append(idx)
            for name in _mutated_receivers(stmt):
                mutators.setdefault(name, []).append(idx)
            loaded[idx] = {
                n.id for n in _stmt_nodes(stmt)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
            }
            if isinstance(stmt, ast.AugAssign):
                loaded[idx] |= {
                    n.id for n in ast.walk(stmt.target)
                    if isinstance(n, ast.Name)
                }
        marked = set()
        derived = set()

        def mark(idx):
            if idx in marked:
                return
            marked.add(idx)
            for name in loaded[idx]:
                for p in assigns.get(name, []):
                    if p < idx:
                        mark(p)
                for p in mutators.get(name, []):
                    mark(p)

        guard_stmt_idx = {}
        for idx, stmt in enumerate(stmts):
            for n in _stmt_nodes(stmt):
                if isinstance(n, ast.Call) and id(n) in guard_ids:
                    guard_stmt_idx[id(n)] = idx
        for idx, stmt in enumerate(stmts):
            has_guard = any(
                id(n) in guard_ids for n in _stmt_nodes(stmt)
                if isinstance(n, ast.Call))
            if has_guard or (loaded[idx] & derived):
                mark(idx)
                derived |= _stmt_targets(stmt)
                derived |= _mutated_receivers(stmt)
        for call in guard_calls:
            args = list(call.args) + [kw.value for kw in call.keywords]
            call_idx = guard_stmt_idx.get(id(call), len(stmts))
            for arg in args:
                for n in _walk_owned(arg):
                    if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                        for p in assigns.get(n.id, []):
                            if p < call_idx:
                                mark(p)
        for idx in marked:
            for n in _stmt_nodes(stmts[idx]):
                if isinstance(n, ast.JoinedStr) or (
                        isinstance(n, ast.Constant) and isinstance(n.value, str)):
                    guarded.add(id(n))
    return guarded
