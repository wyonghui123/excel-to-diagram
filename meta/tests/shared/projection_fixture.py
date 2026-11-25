# -*- coding: utf-8 -*-
"""工序状态投影测试夹具（D-6）。

测试正文禁止出现 INSERT/UPDATE/DELETE 原始 SQL（conftest raw-SQL 守卫会
整文件 skip），种子 DML 集中在本模块，测试文件只调用这里的方法。
"""
from __future__ import annotations

import json


def build_projection_db(tmp_path, name='projection.db'):
    """最小库：tasks + work_order_operations（对齐真实 schema 关键列）。"""
    from meta.core.datasource import get_data_source

    source = get_data_source('sqlite', database=str(tmp_path / name))
    with source.transaction():
        source.execute(
            'CREATE TABLE tasks (id TEXT PRIMARY KEY, status TEXT, line_refs TEXT)')
        source.execute(
            'CREATE TABLE work_order_operations ('
            'id INTEGER PRIMARY KEY, status TEXT, updated_at TEXT)')
    return source


def drop_operation_table(source):
    source.execute('DROP TABLE work_order_operations')


def seed_operation(source, op_id, status='pending'):
    source.execute(
        'INSERT INTO work_order_operations (id, status) VALUES (?, ?)',
        [op_id, status])


def seed_task(source, task_id, status, op_id):
    source.execute(
        'INSERT INTO tasks (id, status, line_refs) VALUES (?, ?, ?)',
        [task_id, status, json.dumps([str(op_id)])])


def operation_status(source, op_id):
    return source.query(
        'SELECT status FROM work_order_operations WHERE id = ?', [op_id])[0]['status']
