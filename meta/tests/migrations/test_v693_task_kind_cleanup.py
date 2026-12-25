# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写迁移前基线 DDL 与种子数据
"""v693：task_kind 大写存量值改名清理（幂等 / 回滚 / CHECK 对齐）。"""
import sqlite3

from meta.migrations import v693__task_kind_cleanup as v693

OLD_KINDS = ('SELF_EVAL', 'MANAGER_EVAL', 'PARTICIPANT_FEEDBACK',
             'EMPLOYEE_ACK', 'APPROVAL')


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            'CREATE TABLE enum_values (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'enum_type_id TEXT NOT NULL, code TEXT NOT NULL, name TEXT NOT NULL, '
            'name_en TEXT, sort_order INTEGER, is_active INTEGER, is_system INTEGER, '
            'created_at DATETIME, UNIQUE (enum_type_id, code))')
        conn.execute(
            'CREATE TABLE task_kind_profiles (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'kind VARCHAR(40) NOT NULL, label VARCHAR(50), tenant_id INTEGER NOT NULL '
            'DEFAULT 1, UNIQUE (tenant_id, kind))')
        checks = ', '.join("'%s'" % k for k in v693.OLD_TASK_KIND_VALUES)
        conn.execute(
            'CREATE TABLE tasks (id TEXT PRIMARY KEY, '
            'task_kind VARCHAR(40) CHECK (task_kind IN (%s)), '
            'doc_ref_type TEXT, origin_key TEXT)' % checks)
        for idx, old in enumerate(OLD_KINDS, start=1):
            conn.execute(
                "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
                "sort_order, is_active, is_system) VALUES "
                "('task_kind', ?, ?, ?, ?, 1, 0)", (old, old, old, idx))
            conn.execute(
                'INSERT INTO task_kind_profiles (kind, label, tenant_id) '
                'VALUES (?, ?, 1)', (old, old))
        conn.execute(
            "INSERT INTO tasks (id, task_kind, doc_ref_type, origin_key) VALUES "
            "('t1', 'SELF_EVAL', 'performance_review', 'perf:1:SELF_EVAL')")
        conn.execute(
            "INSERT INTO tasks (id, task_kind, doc_ref_type, origin_key) VALUES "
            "('t2', 'PARTICIPANT_FEEDBACK', 'performance_review', "
            "'perf:1:PARTICIPANT_FEEDBACK:9')")
        conn.execute(
            "INSERT INTO tasks (id, task_kind, doc_ref_type, origin_key) VALUES "
            "('t3', 'wms_pick', 'work_order', 'wo:1')")
        conn.execute(
            "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
            "sort_order, is_active, is_system) VALUES "
            "('task_kind', 'wms_pick', '拣货', 'Pick', 99, 1, 0)")
        conn.commit()
    finally:
        conn.close()
    return db_path


def _rows(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def test_migrate_renames_all_faces_and_verify(tmp_path):
    db_path = _make_db(tmp_path)
    assert v693.migrate(db_path) is True
    assert v693.verify(db_path) is True
    codes = {r[0] for r in _rows(
        db_path, "SELECT code FROM enum_values WHERE enum_type_id='task_kind'")}
    for code in ('performance_self_eval', 'performance_manager_eval',
                 'performance_participant_feedback', 'performance_ack',
                 'performance_approval', 'wms_pick'):
        assert code in codes
    assert not (set(OLD_KINDS) & codes)
    kinds = {r[0] for r in _rows(db_path, 'SELECT kind FROM task_kind_profiles')}
    assert kinds == {
        'performance_self_eval', 'performance_manager_eval',
        'performance_participant_feedback', 'performance_ack',
        'performance_approval'}
    tasks = dict(_rows(db_path, 'SELECT id, task_kind FROM tasks'))
    assert tasks['t1'] == 'performance_self_eval'
    assert tasks['t2'] == 'performance_participant_feedback'
    assert tasks['t3'] == 'wms_pick'
    origin = dict(_rows(db_path, 'SELECT id, origin_key FROM tasks'))
    assert origin['t1'] == 'perf:1:performance_self_eval'
    assert origin['t2'] == 'perf:1:performance_participant_feedback:9'
    assert origin['t3'] == 'wo:1'


def test_migrate_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)
    assert v693.migrate(db_path) is True
    before = _rows(db_path, 'SELECT id, task_kind, origin_key FROM tasks ORDER BY id')
    assert v693.migrate(db_path) is True
    after = _rows(db_path, 'SELECT id, task_kind, origin_key FROM tasks ORDER BY id')
    assert before == after
    assert v693.verify(db_path) is True


def test_rollback_restores_old_values_and_check(tmp_path):
    db_path = _make_db(tmp_path)
    assert v693.migrate(db_path) is True
    assert v693.rollback(db_path) is True
    tasks = dict(_rows(db_path, 'SELECT id, task_kind FROM tasks'))
    assert tasks['t1'] == 'SELF_EVAL'
    assert tasks['t2'] == 'PARTICIPANT_FEEDBACK'
    origin = dict(_rows(db_path, 'SELECT id, origin_key FROM tasks'))
    assert origin['t1'] == 'perf:1:SELF_EVAL'
    codes = {r[0] for r in _rows(
        db_path, "SELECT code FROM enum_values WHERE enum_type_id='task_kind'")}
    assert set(OLD_KINDS) <= codes
    assert not ({'performance_self_eval', 'performance_manager_eval',
                 'performance_participant_feedback', 'performance_ack',
                 'performance_approval'} & codes)
