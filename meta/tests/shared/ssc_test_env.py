# ALLOW_RAW_SQL: SSC 测试夹具：建旧结构最小库并应用 v614 迁移（可叠加费控 v603/v604）
# -*- coding: utf-8 -*-
"""通用共享服务中心测试环境构建器（Phase 0 / Phase 1 共用）。

做法:
  1. 复用费控测试夹具的最小外部表 DDL（orgs/employees/audit_logs/enum_*/permissions 等）；
  2. 建迁移前旧版 service_catalog_items / service_requests / tasks / sla_milestones /
     service_events 并写入 1 条旧工单里程碑/事件，验证回填；
  3. with_expense=True 时先跑 v603 / v604 建费控表与策略种子；
  4. 执行 v614 迁移（建 assignment_groups、扩列、重建 tasks/SLA/事件、回填、种子）；
  5. 返回 SQLiteAdapter（与生产同款 DataSource API）。
"""
from __future__ import annotations

import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core.sql_adapters import SQLiteAdapter
from meta.migrations import v603__finance_expense_control_metadata as v603
from meta.migrations import v604__finance_expense_p1_metadata as v604
from meta.migrations import v614__shared_service_center_phase0 as v614
from meta.migrations import v615__shared_service_quality_phase2b as v615
from meta.migrations import v616__shared_service_payment_adapter as v616
from meta.tests.shared.expense_test_env import OLD_AND_SUPPORT_DDL

_TASKS_OLD_DDL = v614.TASK_DDL.replace(
    '    queue_id INTEGER,\n', ''
).replace("    'service_review',\n", '')

SSC_OLD_DDL = """
CREATE TABLE work_orders (
    id INTEGER PRIMARY KEY, work_order_no TEXT, status TEXT,
    tenant_id INTEGER DEFAULT 1);
CREATE TABLE service_catalog_items (
    created_by TEXT, updated_by TEXT,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL, name TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft',
    default_priority TEXT NOT NULL DEFAULT 'medium',
    default_provider_org_id INTEGER, requires_approval INTEGER NOT NULL DEFAULT 0,
    approval_policy TEXT, payload_schema TEXT, description TEXT,
    created_at TEXT, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT,
    UNIQUE (tenant_id, code));
CREATE INDEX idx_service_catalog_item_provider
    ON service_catalog_items(default_provider_org_id);
CREATE TABLE service_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_no TEXT, requester_org_id INTEGER, provider_org_id INTEGER,
    status TEXT NOT NULL DEFAULT 'draft', description TEXT,
    created_at TEXT, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT);
CREATE INDEX idx_service_request_requester
    ON service_requests(requester_org_id);
""" + _TASKS_OLD_DDL + """;

CREATE TABLE sla_milestones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER NOT NULL,
    project_id INTEGER,
    milestone_type TEXT NOT NULL CHECK (milestone_type IN ('first_response', 'resolution')),
    state TEXT NOT NULL DEFAULT 'Pending',
    due_at TEXT, warn_at TEXT, started_at TEXT,
    paused_total_minutes INTEGER NOT NULL DEFAULT 0,
    completed_at TEXT, warned_at TEXT, breached_at TEXT,
    created_at TEXT, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT,
    FOREIGN KEY (work_order_id) REFERENCES work_orders(id));
CREATE UNIQUE INDEX uq_sla_milestone
    ON sla_milestones(tenant_id, work_order_id, milestone_type);
CREATE INDEX idx_sla_milestone_due
    ON sla_milestones(state, due_at);

CREATE TABLE service_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN (
        'create', 'accept', 'start', 'hold', 'resume', 'resolve', 'close',
        'cancel', 'sla_trace', 'wo.material_shortage', 'permit_bypassed',
        'wo.budget_warn')),
    occurred_at TEXT NOT NULL, actor TEXT, payload TEXT, note TEXT,
    dedupe_key TEXT, created_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (work_order_id) REFERENCES work_orders(id));
CREATE UNIQUE INDEX uq_service_event_dedupe
    ON service_events(tenant_id, dedupe_key);
"""


def _connect(db_path):
    conn = sqlite3.connect(db_path, timeout=60)
    return conn


def _is_pg_backend():
    from meta.core import db_backends as _db
    return _db.resolve_test_backend() == _db.BACKEND_PG


def _pg_init_schema(adapter, *, with_expense, migrate, migrate_quality,
                    migrate_payment):
    """在已连接 schema 的适配器上建旧表/数据并重放 v603/v604/v614+ 迁移。"""
    from meta.tests.test_db_support import _AdapterCompatConnection
    conn = _AdapterCompatConnection(adapter)
    conn.executescript(OLD_AND_SUPPORT_DDL)
    import re as _re
    pg_old_ddl = _re.sub(r'(\b\w+_at)\s+TEXT\b', r'\1 TIMESTAMP',
                         SSC_OLD_DDL, flags=_re.I)
    conn.executescript(pg_old_ddl)
    conn.execute("INSERT INTO orgs (id, code, name) VALUES (9, 'HQ', '总部')")
    conn.execute("INSERT INTO orgs (id, code, name) VALUES (8, 'BR', '分公司')")
    conn.executemany(
        'INSERT INTO currencies (id, code, name, decimal_places) VALUES (?, ?, ?, ?)',
        [(1, 'CNY', '人民币', 2), (2, 'USD', '美元', 2)])
    for row in (
            "VALUES (21, 'E0001', '张三', 11, 1, 9, 1, '工程师', 'P5', 'full_time', "
            "NULL, '2020-01-01', 'active')",
            "VALUES (22, 'E0002', '经理', 12, 2, 9, 1, '经理', 'P6', 'full_time', "
            "NULL, '2020-01-01', 'active')",
            "VALUES (23, 'E0003', '审计员', 13, 3, 9, 1, '审计', 'P6', 'full_time', "
            "NULL, '2020-01-01', 'active')"):
        conn.execute(
            "INSERT INTO employees (id, employee_no, name, person_profile_id, user_id, "
            "org_id, location_id, position, job_grade, employment_type, "
            "manager_employee_id, hire_date, status) " + row)
    conn.execute("INSERT INTO users (id, username, party_id) VALUES (1, 'zhangsan', 101)")
    conn.execute("INSERT INTO users (id, username, party_id) VALUES (2, 'manager', 102)")
    conn.execute("INSERT INTO users (id, username, party_id) VALUES (3, 'auditor', 103)")
    conn.execute('INSERT INTO person_profiles (id, party_id) VALUES (11, 101)')
    conn.execute('INSERT INTO person_profiles (id, party_id) VALUES (12, 102)')
    conn.execute('INSERT INTO person_profiles (id, party_id) VALUES (13, 103)')
    conn.execute(
        "INSERT INTO assignment (id, employment_id, org_unit_id, location_id, "
        "assignment_type, is_primary, status, effective_start_date) "
        "VALUES (31, 21, 9, 1, 'primary', 1, 'active', '2020-01-01')")
    conn.execute(
        "INSERT INTO projects (id, code, name, status) VALUES (10, 'P10', '项目A', 'active')")
    conn.execute(
        "INSERT INTO project_tasks (id, project_id, name) VALUES (101, 10, '任务A')")
    conn.execute("INSERT INTO attachments (id, file_name) VALUES (1, 'receipt.pdf')")
    conn.execute(
        "INSERT INTO service_catalog_items (code, name, status, default_priority, "
        "requires_approval, created_at, updated_at) "
        "VALUES ('LEGACY_CAT', '旧目录项', 'active', 'medium', 0, "
        "'2026-01-01 00:00:00', '2026-01-01 00:00:00')")
    conn.execute(
        "INSERT INTO service_requests (request_no, requester_org_id, provider_org_id, "
        "status, created_at, updated_at) VALUES ('SR-001', 9, 9, 'submitted', "
        "'2026-01-01 00:00:00', '2026-01-01 00:00:00')")
    conn.execute(
        "INSERT INTO work_orders (id, work_order_no, status) VALUES (1, 'WO-0001', 'resolved')")
    conn.execute(
        "INSERT INTO tasks (id, title, type, status, executor_type, task_kind, "
        "created_at, updated_at) VALUES ('legacy-task-1', '旧任务', 'review', 'ready', "
        "'human', 'APPROVAL', '2026-01-01 00:00:00', '2026-01-01 00:00:00')")
    conn.execute(
        "INSERT INTO sla_milestones (work_order_id, milestone_type, state, due_at, "
        "started_at, created_at, updated_at) VALUES (1, 'resolution', 'Running', "
        "'2026-01-02 00:00:00', '2026-01-01 00:00:00', '2026-01-01 00:00:00', "
        "'2026-01-01 00:00:00')")
    conn.execute(
        "INSERT INTO service_events (work_order_id, event_type, occurred_at, "
        "dedupe_key, created_at) VALUES (1, 'create', '2026-01-01 00:00:00', "
        "'legacy-evt-1', '2026-01-01 00:00:00')")
    conn.commit()
    if with_expense:
        assert v603.migrate_conn(conn) is True
        assert v604.migrate_conn(conn) is True
    if migrate:
        assert v614.migrate_conn(conn) is True
    if migrate_quality:
        assert v615.migrate_conn(conn) is True
    if migrate_payment:
        assert v616.migrate_conn(conn) is True
    conn.commit()


def _pg_template_schema(with_expense, migrate, migrate_quality, migrate_payment):
    import uuid
    from meta.tests import pg_test_provider as _pg
    prefix = _pg._schema_prefix()
    key = '%d%d%d%d' % (int(with_expense), int(migrate),
                        int(migrate_quality), int(migrate_payment))
    target = prefix + 'ssc_tpl_' + key
    if _pg._schema_exists(target) and _pg._template_has_tables(target):
        return target
    staging = prefix + 'ssc_tplb_' + uuid.uuid4().hex[:8]
    _pg._create_schema(staging)
    adapter = None
    try:
        adapter, _app = _pg._connect_adapter(staging)
        _pg_init_schema(
            adapter, with_expense=with_expense, migrate=migrate,
            migrate_quality=migrate_quality, migrate_payment=migrate_payment)
    except Exception:
        if adapter is not None:
            try:
                adapter.disconnect()
            except Exception:  # noqa: BLE001
                pass
        _pg._safe_drop_schema(staging)
        raise
    else:
        adapter.disconnect()
    cur = _pg._admin().cursor()
    try:
        cur.execute('ALTER SCHEMA %s RENAME TO %s' % (
            _pg._quote_ident(staging), _pg._quote_ident(target)))
    except Exception:
        _pg._safe_drop_schema(staging)
        if not _pg._schema_exists(target):
            raise
    finally:
        cur.close()
    return target


def _build_env_pg(*, with_expense, migrate, migrate_quality, migrate_payment):
    from meta.tests import test_db_support as _tds
    from meta.tests import pg_test_provider as _pg
    template = _pg_template_schema(
        with_expense, migrate, migrate_quality, migrate_payment)
    adapter, schema, _app = _pg._create_case_schema()
    try:
        _pg._clone_template_into(adapter, template, schema)
    except Exception:
        try:
            adapter.disconnect()
        except Exception:  # noqa: BLE001
            pass
        _pg._safe_drop_schema(schema)
        raise
    return _tds._AdapterCompatConnection(adapter), None


def build_env(tmp_path, *, with_expense: bool = False, migrate: bool = True,
              migrate_quality: bool = False, migrate_payment: bool = False):
    """创建隔离临时库并应用迁移，返回 (adapter, db_path)。"""
    if _is_pg_backend():
        return _build_env_pg(
            with_expense=with_expense, migrate=migrate,
            migrate_quality=migrate_quality, migrate_payment=migrate_payment)
    db_path = str(tmp_path / ('ssc_expense_env.db' if with_expense else 'ssc_env.db'))
    conn = _connect(db_path)
    conn.executescript(OLD_AND_SUPPORT_DDL)
    conn.executescript(SSC_OLD_DDL)
    conn.execute("INSERT INTO orgs (id, code, name) VALUES (9, 'HQ', '总部')")
    conn.execute("INSERT INTO orgs (id, code, name) VALUES (8, 'BR', '分公司')")
    conn.executemany(
        'INSERT INTO currencies (id, code, name, decimal_places) VALUES (?, ?, ?, ?)',
        [(1, 'CNY', '人民币', 2), (2, 'USD', '美元', 2)])
    conn.execute(
        "INSERT INTO employees (id, employee_no, name, person_profile_id, user_id, "
        "org_id, location_id, position, job_grade, employment_type, "
        "manager_employee_id, hire_date, status) "
        "VALUES (21, 'E0001', '张三', 11, 1, 9, 1, '工程师', 'P5', 'full_time', "
        "NULL, '2020-01-01', 'active')")
    conn.execute(
        "INSERT INTO employees (id, employee_no, name, person_profile_id, user_id, "
        "org_id, location_id, position, job_grade, employment_type, "
        "manager_employee_id, hire_date, status) "
        "VALUES (22, 'E0002', '经理', 12, 2, 9, 1, '经理', 'P6', 'full_time', "
        "NULL, '2020-01-01', 'active')")
    conn.execute(
        "INSERT INTO employees (id, employee_no, name, person_profile_id, user_id, "
        "org_id, location_id, position, job_grade, employment_type, "
        "manager_employee_id, hire_date, status) "
        "VALUES (23, 'E0003', '审计员', 13, 3, 9, 1, '审计', 'P6', 'full_time', "
        "NULL, '2020-01-01', 'active')")
    conn.execute("INSERT INTO users (id, username, party_id) VALUES (1, 'zhangsan', 101)")
    conn.execute("INSERT INTO users (id, username, party_id) VALUES (2, 'manager', 102)")
    conn.execute("INSERT INTO users (id, username, party_id) VALUES (3, 'auditor', 103)")
    conn.execute('INSERT INTO person_profiles (id, party_id) VALUES (11, 101)')
    conn.execute('INSERT INTO person_profiles (id, party_id) VALUES (12, 102)')
    conn.execute('INSERT INTO person_profiles (id, party_id) VALUES (13, 103)')
    conn.execute(
        "INSERT INTO assignment (id, employment_id, org_unit_id, location_id, "
        "assignment_type, is_primary, status, effective_start_date) "
        "VALUES (31, 21, 9, 1, 'primary', 1, 'active', '2020-01-01')")
    conn.execute(
        "INSERT INTO projects (id, code, name, status) VALUES (10, 'P10', '项目A', 'active')")
    conn.execute(
        "INSERT INTO project_tasks (id, project_id, name) VALUES (101, 10, '任务A')")
    conn.execute("INSERT INTO attachments (id, file_name) VALUES (1, 'receipt.pdf')")
    # 旧目录项 / 旧请求 / 旧工单 / 旧里程碑与事件（验证迁移默认值回填与主体回填）
    conn.execute(
        "INSERT INTO service_catalog_items (code, name, status, default_priority, "
        "requires_approval, created_at, updated_at) "
        "VALUES ('LEGACY_CAT', '旧目录项', 'active', 'medium', 0, "
        "'2026-01-01 00:00:00', '2026-01-01 00:00:00')")
    conn.execute(
        "INSERT INTO service_requests (request_no, requester_org_id, provider_org_id, "
        "status, created_at, updated_at) VALUES ('SR-001', 9, 9, 'submitted', "
        "'2026-01-01 00:00:00', '2026-01-01 00:00:00')")
    conn.execute(
        "INSERT INTO work_orders (id, work_order_no, status) VALUES (1, 'WO-0001', 'resolved')")
    conn.execute(
        "INSERT INTO tasks (id, title, type, status, executor_type, task_kind, "
        "created_at, updated_at) VALUES ('legacy-task-1', '旧任务', 'review', 'ready', "
        "'human', 'APPROVAL', '2026-01-01 00:00:00', '2026-01-01 00:00:00')")
    conn.execute(
        "INSERT INTO sla_milestones (work_order_id, milestone_type, state, due_at, "
        "started_at, created_at, updated_at) VALUES (1, 'resolution', 'Running', "
        "'2026-01-02 00:00:00', '2026-01-01 00:00:00', '2026-01-01 00:00:00', "
        "'2026-01-01 00:00:00')")
    conn.execute(
        "INSERT INTO service_events (work_order_id, event_type, occurred_at, "
        "dedupe_key, created_at) VALUES (1, 'create', '2026-01-01 00:00:00', "
        "'legacy-evt-1', '2026-01-01 00:00:00')")
    conn.commit()
    conn.close()
    if with_expense:
        assert v603.migrate(db_path) is True
        assert v603.verify(db_path) is True
        assert v604.migrate(db_path) is True
        assert v604.verify(db_path) is True
    if migrate:
        assert v614.migrate(db_path) is True
        assert v614.verify(db_path) is True
    if migrate_quality:
        assert v615.migrate(db_path) is True
        assert v615.verify(db_path) is True
    if migrate_payment:
        assert v616.migrate(db_path) is True
        assert v616.verify(db_path) is True
    adapter = SQLiteAdapter()
    adapter.connect(path=db_path)
    adapter.execute('PRAGMA foreign_keys=OFF')
    return adapter, db_path


def create_default_queue(ds, *, code='SSC_DEFAULT_QUEUE', provider_org_id=9,
                         assign_policy='claim', capacity=None,
                         max_open_per_assignee=None, required_skills=None,
                         claim_timeout_seconds=300):
    """测试常用：建默认队列。"""
    from meta.services import shared_service_catalog_service as catalog_svc
    queue = catalog_svc.create_queue(ds, {
        'code': code, 'name': code, 'provider_org_id': provider_org_id,
        'assign_policy': assign_policy, 'capacity': capacity,
        'max_open_per_assignee': max_open_per_assignee,
        'required_skills': required_skills or [],
        'claim_timeout_seconds': claim_timeout_seconds,
    })
    ds.commit()
    return queue


def bind_expense_audit_catalog(ds, queue_id):
    """把费控目录项 EXPENSE_AUDIT 绑定默认队列与 SLA 策略（Phase 1 测试前置）。"""
    from meta.services import shared_service_catalog_service as catalog_svc
    item = catalog_svc.get_catalog_item_by_code(ds, 'EXPENSE_AUDIT')
    assert item, '缺少种子目录项 EXPENSE_AUDIT'
    updated = catalog_svc.update_catalog_item(ds, item['id'], {
        'default_queue_id': queue_id,
        'sla_policy': {
            'SLA': {
                'first_response_minutes': 60,
                'first_response_warn_minutes': 10,
                'resolution_minutes': 480,
                'resolution_warn_minutes': 60,
            },
            'OLA': {'resolution_minutes': 240},
        },
    })
    ds.commit()
    return updated
