# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移探针用例在用例级隔离库手写迁移前基线 DDL 与种子数据
# ALLOW_SQLITE_SYNTAX: 基线 DDL 用 AUTOINCREMENT（按 is_pg_shim 换 BIGSERIAL）
"""v693：task_kind 大写存量值改名清理（幂等 / 回滚）。"""
from meta.migrations import v693__task_kind_cleanup as v693
from meta.tests.test_db_support import new_compat_conn

OLD_KINDS = ('SELF_EVAL', 'MANAGER_EVAL', 'PARTICIPANT_FEEDBACK',
             'EMPLOYEE_ACK', 'APPROVAL')


def _make_conn(tmp_path):
    conn = new_compat_conn('v693.db', tmp_path=tmp_path)
    autoinc = 'INTEGER PRIMARY KEY AUTOINCREMENT'
    if getattr(conn, 'is_pg_shim', False):
        autoinc = 'BIGSERIAL PRIMARY KEY'
    conn.execute(
        'CREATE TABLE enum_values (id %s, '
        'enum_type_id TEXT NOT NULL, code TEXT NOT NULL, name TEXT NOT NULL, '
        'name_en TEXT, sort_order INTEGER, is_active INTEGER, is_system INTEGER, '
        'created_at DATETIME, UNIQUE (enum_type_id, code))' % autoinc)
    conn.execute(
        'CREATE TABLE task_kind_profiles (id %s, '
        'kind VARCHAR(40) NOT NULL, label VARCHAR(50), tenant_id INTEGER NOT NULL '
        'DEFAULT 1, UNIQUE (tenant_id, kind))' % autoinc)
    conn.execute(
        'CREATE TABLE tasks (id VARCHAR(200) PRIMARY KEY, '
        'task_kind VARCHAR(40), doc_ref_type TEXT, origin_key TEXT)')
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
    return conn


def test_migrate_renames_all_faces_and_verify(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        v693.migrate_data_conn(conn)
        conn.commit()
        assert v693.verify_conn(conn) is True
        codes = {r[0] for r in conn.execute(
            "SELECT code FROM enum_values WHERE enum_type_id='task_kind'")}
        for code in ('performance_self_eval', 'performance_manager_eval',
                     'performance_participant_feedback', 'performance_ack',
                     'performance_approval', 'wms_pick'):
            assert code in codes
        assert not (set(OLD_KINDS) & codes)
        kinds = {r[0] for r in conn.execute(
            'SELECT kind FROM task_kind_profiles')}
        assert kinds == {
            'performance_self_eval', 'performance_manager_eval',
            'performance_participant_feedback', 'performance_ack',
            'performance_approval'}
        tasks = dict(conn.execute('SELECT id, task_kind FROM tasks').fetchall())
        assert tasks['t1'] == 'performance_self_eval'
        assert tasks['t2'] == 'performance_participant_feedback'
        assert tasks['t3'] == 'wms_pick'
        origin = dict(conn.execute(
            'SELECT id, origin_key FROM tasks').fetchall())
        assert origin['t1'] == 'perf:1:performance_self_eval'
        assert origin['t2'] == 'perf:1:performance_participant_feedback:9'
        assert origin['t3'] == 'wo:1'
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        v693.migrate_data_conn(conn)
        conn.commit()
        before = conn.execute(
            'SELECT id, task_kind, origin_key FROM tasks ORDER BY id').fetchall()
        v693.migrate_data_conn(conn)
        conn.commit()
        after = conn.execute(
            'SELECT id, task_kind, origin_key FROM tasks ORDER BY id').fetchall()
        assert before == after
        assert v693.verify_conn(conn) is True
    finally:
        conn.close()


def test_rollback_restores_old_values(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        v693.migrate_data_conn(conn)
        v693.rollback_data_conn(conn)
        conn.commit()
        tasks = dict(conn.execute('SELECT id, task_kind FROM tasks').fetchall())
        assert tasks['t1'] == 'SELF_EVAL'
        assert tasks['t2'] == 'PARTICIPANT_FEEDBACK'
        origin = dict(conn.execute(
            'SELECT id, origin_key FROM tasks').fetchall())
        assert origin['t1'] == 'perf:1:SELF_EVAL'
        codes = {r[0] for r in conn.execute(
            "SELECT code FROM enum_values WHERE enum_type_id='task_kind'")}
        assert set(OLD_KINDS) <= codes
        assert not ({'performance_self_eval', 'performance_manager_eval',
                     'performance_participant_feedback', 'performance_ack',
                     'performance_approval'} & codes)
    finally:
        conn.close()
