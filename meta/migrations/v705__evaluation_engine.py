# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移新建的 9 张评估表；生产不执行 down migration。
"""[v705 2026-12-06] 通用绩效评估引擎结构（P2）。

依据: docs/superpowers/specs/2026-12-05-supplier-performance-evaluation-spec.md §4 / §19.2

内容:
  1. 新建 9 张表：classification_schemes、evaluation_templates、evaluation_indicators、
     evaluation_plans、evaluation_plan_subjects、evaluation_scores、evaluation_results、
     evaluation_adjustments、evaluation_actions。
  2. 建全部查询 / 唯一索引（与 meta/schemas/generated_schema.sql 保持一致）。

DDL 真源为 M0 生成的 generated_schema.sql（YAML → sync_schema --generate）；
本迁移只是存量库落地手段，列 / 索引 / CHECK 必须与生成 SQL 一致，不做额外加料。

不播种业务数据：模板 / 指标 / 计划 / 结果全部为空。

回滚:
  按先子后父顺序删除索引与表（action → adjustment → result → score → plan_subject
  → plan → indicator → template → scheme），无其它表依赖。
"""
import sqlite3
import sys
from pathlib import Path
from typing import List

from meta.migrations._migration_schema import (
    all_index_names, has_table, migrate_ddl)

MIGRATION_NAME = 'v705__evaluation_engine'

CLASSIFICATION_SCHEME_TABLE = 'classification_schemes'
TEMPLATE_TABLE = 'evaluation_templates'
INDICATOR_TABLE = 'evaluation_indicators'
PLAN_TABLE = 'evaluation_plans'
PLAN_SUBJECT_TABLE = 'evaluation_plan_subjects'
SCORE_TABLE = 'evaluation_scores'
RESULT_TABLE = 'evaluation_results'
ADJUSTMENT_TABLE = 'evaluation_adjustments'
ACTION_TABLE = 'evaluation_actions'

CREATE_CLASSIFICATION_SCHEMES = """
CREATE TABLE IF NOT EXISTS classification_schemes (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(120) NOT NULL,
    object_type VARCHAR(20) NOT NULL CHECK (object_type IN ('supplier', 'customer', 'item')),
    strategy VARCHAR(30) NOT NULL CHECK (strategy IN ('score_band', 'cumulative_share', 'matrix')),
    rules TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'retired')),
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)
""".strip()

CREATE_EVALUATION_TEMPLATES = """
CREATE TABLE IF NOT EXISTS evaluation_templates (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(120) NOT NULL,
    object_type VARCHAR(20) NOT NULL CHECK (object_type IN ('supplier', 'customer', 'item')),
    category_id INTEGER,
    version INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'retired')),
    effective_from DATETIME,
    effective_to DATETIME,
    scoring_policy TEXT,
    grade_scheme_id INTEGER,
    owner_employee_id INTEGER,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)
""".strip()

CREATE_EVALUATION_INDICATORS = """
CREATE TABLE IF NOT EXISTS evaluation_indicators (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    template_id INTEGER NOT NULL,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(120) NOT NULL,
    dimension VARCHAR(30) NOT NULL,
    weight REAL NOT NULL,
    direction VARCHAR(20) NOT NULL DEFAULT 'higher_better' CHECK (direction IN ('higher_better', 'lower_better')),
    metric_type VARCHAR(20) NOT NULL DEFAULT 'quantitative' CHECK (metric_type IN ('quantitative', 'qualitative', 'gate')),
    provider_code VARCHAR(100),
    source_params TEXT,
    score_min REAL,
    score_target REAL,
    score_max REAL,
    missing_policy VARCHAR(30) NOT NULL DEFAULT 'exclude_renormalize' CHECK (missing_policy IN ('exclude_renormalize', 'zero', 'fail', 'manual')),
    veto_scope VARCHAR(20) NOT NULL DEFAULT 'none' CHECK (veto_scope IN ('none', 'indicator', 'dimension', 'overall')),
    veto_threshold REAL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1
)
""".strip()

CREATE_EVALUATION_PLANS = """
CREATE TABLE IF NOT EXISTS evaluation_plans (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(120) NOT NULL,
    template_id INTEGER NOT NULL,
    template_version INTEGER NOT NULL,
    object_type VARCHAR(20) NOT NULL CHECK (object_type IN ('supplier', 'customer', 'item')),
    scope_type VARCHAR(20) NOT NULL DEFAULT 'all' CHECK (scope_type IN ('all', 'category', 'segment', 'selected')),
    scope_filter TEXT,
    period_type VARCHAR(20) NOT NULL DEFAULT 'quarter' CHECK (period_type IN ('month', 'quarter', 'year', 'custom')),
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'running', 'scoring', 'reviewing', 'approved', 'closed', 'cancelled')),
    owner_employee_id INTEGER,
    reviewer_employee_id INTEGER,
    run_at DATETIME,
    closed_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)
""".strip()

CREATE_EVALUATION_PLAN_SUBJECTS = """
CREATE TABLE IF NOT EXISTS evaluation_plan_subjects (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    plan_id INTEGER NOT NULL,
    object_type VARCHAR(20) NOT NULL CHECK (object_type IN ('supplier', 'customer', 'item')),
    supplier_relation_id INTEGER,
    customer_relation_id INTEGER,
    item_id INTEGER,
    subject_snapshot TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'scoring', 'reviewing', 'done', 'skipped')),
    skip_reason VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)
""".strip()

CREATE_EVALUATION_SCORES = """
CREATE TABLE IF NOT EXISTS evaluation_scores (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    plan_subject_id INTEGER NOT NULL,
    indicator_id INTEGER NOT NULL,
    raw_value REAL,
    normalized_score REAL,
    weight_snapshot REAL NOT NULL,
    weighted_score REAL,
    value_source VARCHAR(20) NOT NULL DEFAULT 'auto' CHECK (value_source IN ('auto', 'manual', 'adjusted')),
    as_of DATETIME NOT NULL,
    quality_flag VARCHAR(20) NOT NULL DEFAULT 'ok' CHECK (quality_flag IN ('ok', 'estimated', 'missing', 'out_of_range')),
    source_doc_type VARCHAR(50),
    source_doc_id INTEGER,
    source_doc_no VARCHAR(64),
    evaluator_id INTEGER,
    evaluated_at DATETIME,
    comment VARCHAR(500),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)
""".strip()

CREATE_EVALUATION_RESULTS = """
CREATE TABLE IF NOT EXISTS evaluation_results (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    plan_subject_id INTEGER NOT NULL,
    total_score REAL NOT NULL,
    grade VARCHAR(30),
    classification TEXT,
    grade_scheme_id INTEGER,
    as_of DATETIME NOT NULL,
    calc_version VARCHAR(50) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'confirmed', 'superseded')),
    confirmed_by INTEGER,
    confirmed_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)
""".strip()

CREATE_EVALUATION_ADJUSTMENTS = """
CREATE TABLE IF NOT EXISTS evaluation_adjustments (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    result_id INTEGER NOT NULL,
    target_field VARCHAR(30) NOT NULL CHECK (target_field IN ('total_score', 'grade', 'classification', 'indicator_score')),
    indicator_id INTEGER,
    original_value VARCHAR(200) NOT NULL,
    adjusted_value VARCHAR(200) NOT NULL,
    reason_code VARCHAR(50) NOT NULL,
    reason TEXT NOT NULL,
    expires_at DATETIME,
    approved_by INTEGER,
    approved_at DATETIME,
    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'expired')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)
""".strip()

CREATE_EVALUATION_ACTIONS = """
CREATE TABLE IF NOT EXISTS evaluation_actions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    result_id INTEGER NOT NULL,
    action_code VARCHAR(50) NOT NULL,
    target_type VARCHAR(20) NOT NULL CHECK (target_type IN ('supplier', 'customer', 'item')),
    supplier_relation_id INTEGER,
    vendor_category_id INTEGER,
    customer_relation_id INTEGER,
    item_id INTEGER,
    payload TEXT,
    mode VARCHAR(20) NOT NULL DEFAULT 'recommend' CHECK (mode IN ('recommend', 'blocking')),
    status VARCHAR(20) NOT NULL DEFAULT 'suggested' CHECK (status IN ('suggested', 'approved', 'executed', 'failed', 'rejected', 'expired')),
    idempotency_key VARCHAR(100) NOT NULL,
    executed_by INTEGER,
    executed_at DATETIME,
    before_snapshot TEXT,
    after_snapshot TEXT,
    rollback_ref VARCHAR(100),
    error_message TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, idempotency_key)
)
""".strip()

#: 建表顺序（无外键依赖；按父 → 子排列，便于阅读）
TABLES = (
    (CLASSIFICATION_SCHEME_TABLE, CREATE_CLASSIFICATION_SCHEMES),
    (TEMPLATE_TABLE, CREATE_EVALUATION_TEMPLATES),
    (INDICATOR_TABLE, CREATE_EVALUATION_INDICATORS),
    (PLAN_TABLE, CREATE_EVALUATION_PLANS),
    (PLAN_SUBJECT_TABLE, CREATE_EVALUATION_PLAN_SUBJECTS),
    (SCORE_TABLE, CREATE_EVALUATION_SCORES),
    (RESULT_TABLE, CREATE_EVALUATION_RESULTS),
    (ADJUSTMENT_TABLE, CREATE_EVALUATION_ADJUSTMENTS),
    (ACTION_TABLE, CREATE_EVALUATION_ACTIONS),
)

#: 索引：名称 -> SQL（全部幂等，与 generated_schema.sql 对齐）
INDEXES = (
    ('idx_class_scheme_object_status',
     'CREATE INDEX IF NOT EXISTS idx_class_scheme_object_status '
     'ON classification_schemes(object_type, status)'),
    ('uidx_classification_schemes_code',
     'CREATE UNIQUE INDEX IF NOT EXISTS uidx_classification_schemes_code '
     'ON classification_schemes(tenant_id, code)'),
    ('idx_classification_schemes_tenant',
     'CREATE INDEX IF NOT EXISTS idx_classification_schemes_tenant '
     'ON classification_schemes(tenant_id)'),

    ('idx_eval_tpl_object_status',
     'CREATE INDEX IF NOT EXISTS idx_eval_tpl_object_status '
     'ON evaluation_templates(object_type, status)'),
    ('idx_eval_tpl_category',
     'CREATE INDEX IF NOT EXISTS idx_eval_tpl_category '
     'ON evaluation_templates(category_id)'),
    ('idx_evaluation_templates_code',
     'CREATE INDEX IF NOT EXISTS idx_evaluation_templates_code '
     'ON evaluation_templates(code)'),
    ('uidx_evaluation_templates_code',
     'CREATE UNIQUE INDEX IF NOT EXISTS uidx_evaluation_templates_code '
     'ON evaluation_templates(tenant_id, code)'),
    ('idx_evaluation_templates_tenant',
     'CREATE INDEX IF NOT EXISTS idx_evaluation_templates_tenant '
     'ON evaluation_templates(tenant_id)'),

    ('idx_eval_ind_template',
     'CREATE INDEX IF NOT EXISTS idx_eval_ind_template '
     'ON evaluation_indicators(template_id, sort_order)'),
    ('idx_eval_ind_dimension',
     'CREATE INDEX IF NOT EXISTS idx_eval_ind_dimension '
     'ON evaluation_indicators(dimension)'),
    ('uidx_evaluation_indicators_template_id_code',
     'CREATE UNIQUE INDEX IF NOT EXISTS uidx_evaluation_indicators_template_id_code '
     'ON evaluation_indicators(tenant_id, template_id, code)'),
    ('idx_evaluation_indicators_tenant',
     'CREATE INDEX IF NOT EXISTS idx_evaluation_indicators_tenant '
     'ON evaluation_indicators(tenant_id)'),

    ('idx_eval_plan_template',
     'CREATE INDEX IF NOT EXISTS idx_eval_plan_template '
     'ON evaluation_plans(template_id)'),
    ('idx_eval_plan_period',
     'CREATE INDEX IF NOT EXISTS idx_eval_plan_period '
     'ON evaluation_plans(period_start, period_end)'),
    ('idx_eval_plan_status',
     'CREATE INDEX IF NOT EXISTS idx_eval_plan_status '
     'ON evaluation_plans(status)'),
    ('uidx_evaluation_plans_code',
     'CREATE UNIQUE INDEX IF NOT EXISTS uidx_evaluation_plans_code '
     'ON evaluation_plans(tenant_id, code)'),
    ('idx_evaluation_plans_tenant',
     'CREATE INDEX IF NOT EXISTS idx_evaluation_plans_tenant '
     'ON evaluation_plans(tenant_id)'),
    ('ux_evaluation_plans_uid',
     'CREATE UNIQUE INDEX IF NOT EXISTS ux_evaluation_plans_uid '
     'ON evaluation_plans(uid)'),

    ('idx_eval_subject_plan_status',
     'CREATE INDEX IF NOT EXISTS idx_eval_subject_plan_status '
     'ON evaluation_plan_subjects(plan_id, status)'),
    ('idx_eval_subject_supplier',
     'CREATE INDEX IF NOT EXISTS idx_eval_subject_supplier '
     'ON evaluation_plan_subjects(supplier_relation_id)'),
    ('idx_eval_subject_customer',
     'CREATE INDEX IF NOT EXISTS idx_eval_subject_customer '
     'ON evaluation_plan_subjects(customer_relation_id)'),
    ('idx_eval_subject_item',
     'CREATE INDEX IF NOT EXISTS idx_eval_subject_item '
     'ON evaluation_plan_subjects(item_id)'),
    ('idx_evaluation_plan_subjects_tenant',
     'CREATE INDEX IF NOT EXISTS idx_evaluation_plan_subjects_tenant '
     'ON evaluation_plan_subjects(tenant_id)'),
    ('ux_evaluation_plan_subjects_uid',
     'CREATE UNIQUE INDEX IF NOT EXISTS ux_evaluation_plan_subjects_uid '
     'ON evaluation_plan_subjects(uid)'),

    ('idx_eval_score_subject',
     'CREATE INDEX IF NOT EXISTS idx_eval_score_subject '
     'ON evaluation_scores(plan_subject_id, indicator_id)'),
    ('idx_eval_score_indicator',
     'CREATE INDEX IF NOT EXISTS idx_eval_score_indicator '
     'ON evaluation_scores(indicator_id)'),
    ('idx_evaluation_scores_tenant',
     'CREATE INDEX IF NOT EXISTS idx_evaluation_scores_tenant '
     'ON evaluation_scores(tenant_id)'),
    ('ux_evaluation_scores_uid',
     'CREATE UNIQUE INDEX IF NOT EXISTS ux_evaluation_scores_uid '
     'ON evaluation_scores(uid)'),

    ('idx_eval_result_status',
     'CREATE INDEX IF NOT EXISTS idx_eval_result_status '
     'ON evaluation_results(status)'),
    ('idx_eval_result_grade',
     'CREATE INDEX IF NOT EXISTS idx_eval_result_grade '
     'ON evaluation_results(grade)'),
    ('idx_evaluation_results_as_of',
     'CREATE INDEX IF NOT EXISTS idx_evaluation_results_as_of '
     'ON evaluation_results(as_of)'),
    ('uidx_evaluation_results_plan_subject_id',
     'CREATE UNIQUE INDEX IF NOT EXISTS uidx_evaluation_results_plan_subject_id '
     'ON evaluation_results(tenant_id, plan_subject_id)'),
    ('idx_evaluation_results_tenant',
     'CREATE INDEX IF NOT EXISTS idx_evaluation_results_tenant '
     'ON evaluation_results(tenant_id)'),
    ('ux_evaluation_results_uid',
     'CREATE UNIQUE INDEX IF NOT EXISTS ux_evaluation_results_uid '
     'ON evaluation_results(uid)'),

    ('idx_eval_adj_result_status',
     'CREATE INDEX IF NOT EXISTS idx_eval_adj_result_status '
     'ON evaluation_adjustments(result_id, status)'),
    ('idx_eval_adj_indicator',
     'CREATE INDEX IF NOT EXISTS idx_eval_adj_indicator '
     'ON evaluation_adjustments(indicator_id)'),
    ('idx_evaluation_adjustments_tenant',
     'CREATE INDEX IF NOT EXISTS idx_evaluation_adjustments_tenant '
     'ON evaluation_adjustments(tenant_id)'),
    ('ux_evaluation_adjustments_uid',
     'CREATE UNIQUE INDEX IF NOT EXISTS ux_evaluation_adjustments_uid '
     'ON evaluation_adjustments(uid)'),

    ('idx_eval_action_result_status',
     'CREATE INDEX IF NOT EXISTS idx_eval_action_result_status '
     'ON evaluation_actions(result_id, status)'),
    ('idx_eval_action_supplier',
     'CREATE INDEX IF NOT EXISTS idx_eval_action_supplier '
     'ON evaluation_actions(supplier_relation_id)'),
    ('idx_eval_action_customer',
     'CREATE INDEX IF NOT EXISTS idx_eval_action_customer '
     'ON evaluation_actions(customer_relation_id)'),
    ('idx_eval_action_item',
     'CREATE INDEX IF NOT EXISTS idx_eval_action_item '
     'ON evaluation_actions(item_id)'),
    ('uidx_evaluation_actions_idempotency_key',
     'CREATE UNIQUE INDEX IF NOT EXISTS uidx_evaluation_actions_idempotency_key '
     'ON evaluation_actions(tenant_id, idempotency_key)'),
    ('idx_evaluation_actions_tenant',
     'CREATE INDEX IF NOT EXISTS idx_evaluation_actions_tenant '
     'ON evaluation_actions(tenant_id)'),
    ('ux_evaluation_actions_uid',
     'CREATE UNIQUE INDEX IF NOT EXISTS ux_evaluation_actions_uid '
     'ON evaluation_actions(uid)'),
)

NEW_TABLES = tuple(name for name, _ddl in TABLES)


def requires_tables() -> List[str]:
    """前置表：本迁移仅新建表，无外部表依赖。"""
    return []


def prerequisites() -> List[str]:
    """前置迁移：无（M0 生成的 9 张评估表由本迁移落地）。"""
    return []


def _table_exists(conn, name) -> bool:
    return has_table(conn, name)


def _index_exists(conn, name) -> bool:
    return name in all_index_names(conn)


def migrate_conn(conn):
    """在已打开连接上执行（内存库 / PG shim / 测试用；事务由调用方控制）。"""
    for table, ddl in TABLES:
        if _table_exists(conn, table):
            print('    - [SKIP] 表已存在 %s' % table)
            continue
        conn.execute(migrate_ddl(conn, ddl))
        print('    - [NEW] 表 %s' % table)

    for name, sql in INDEXES:
        conn.execute(sql)
        print('    - [INDEX] %s' % name)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v705] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v705] 开始: 通用绩效评估引擎结构')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v705] 迁移提交完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v705] migrate 失败: %s' % exc)
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v705 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = True
        for table in NEW_TABLES:
            if not _table_exists(conn, table):
                print('[v705 verify] FAIL: 表缺失 %s' % table)
                ok = False
        for name, _sql in INDEXES:
            if not _index_exists(conn, name):
                print('[v705 verify] FAIL: 索引缺失 %s' % name)
                ok = False
        print('[v705 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v705 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        for name, _sql in INDEXES:
            conn.execute('DROP INDEX IF EXISTS %s' % name)
        # 先子后父
        for table in reversed(NEW_TABLES):
            conn.execute('DROP TABLE IF EXISTS %s' % table)
        conn.commit()
        print('[v705 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v705 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description='v705 通用绩效评估引擎结构')
    parser.add_argument('db_path', nargs='?', default='meta/meta.db')
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--rollback', action='store_true')
    args = parser.parse_args()
    path = Path(args.db_path)
    if args.verify:
        raise SystemExit(0 if verify(path) else 1)
    if args.rollback:
        raise SystemExit(0 if rollback(path) else 1)
    raise SystemExit(0 if migrate(path) else 1)