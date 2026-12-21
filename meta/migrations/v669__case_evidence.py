# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 通用举证表 DDL / 索引 / 触发器 + 业务字典与权限种子，按平台既有口径直写。
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库删除本迁移新建的表/触发器/索引与种子（生产不执行 down migration）。
"""v669 —— 通用举证 `case_evidence`（append-only，多态主体）。

依据:
  docs/specs/spec-commerce-after-sales-customer-service-2026-12-17.md §2.3 / §2.4 / §8 T3

内容:
  · 建表 case_evidence（与 generated_schema.sql 一致）；
  · 索引 idx_case_evidence_case / idx_case_evidence_subject_scene /
    idx_case_evidence_submitted_at / idx_case_evidence_tenant；
  · 触发器:
      trg_case_evidence_subject_check — INSERT 时 case_id 与 (subject_type, subject_id)
        至少一个非空（表级约束 yaml 无法表达）；
      trg_case_evidence_append_only — UPDATE 时除 result / result_by / result_at /
        remark / updated_by 外不可修改；DELETE 一律拒绝；
  · 业务字典 case_evidence_scene / case_evidence_type /
    case_evidence_subject_type / case_evidence_submitted_by_type /
    case_evidence_result（extensible）；
  · 权限 case_evidence:read / create / review。

幂等: 表/索引 IF NOT EXISTS；触发器 CREATE TRIGGER IF NOT EXISTS；
      枚举/权限按业务键判重。
回滚: 删触发器 / 索引 / 表，删枚举与权限。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    sqlite_ddl_with_autoincrement as _ms_ddl,
    trigger_exists as _ms_trigger_exists,
)

MIGRATION_NAME = 'v669__case_evidence'
SEED_AT = '2026-12-17 00:00:00'

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
PERMISSION_TABLE = 'permissions'

TABLE_DDL = """
CREATE TABLE IF NOT EXISTS case_evidence (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    case_id INTEGER,
    subject_type VARCHAR(32) CHECK (subject_type IN ('case', 'channel_after_sale', 'rma_order', 'work_order', 'sales_order', 'customer_invoice')),
    subject_id INTEGER,
    scene VARCHAR(32) NOT NULL,
    evidence_type VARCHAR(32) NOT NULL,
    content TEXT,
    submitted_by_type VARCHAR(16) NOT NULL DEFAULT 'AGENT' CHECK (submitted_by_type IN ('CUSTOMER', 'AGENT', 'PLATFORM', 'SUPPLIER')),
    submitted_by_id INTEGER,
    submitted_at DATETIME,
    result VARCHAR(16) NOT NULL DEFAULT 'PENDING' CHECK (result IN ('PENDING', 'ACCEPTED', 'REJECTED')),
    result_by INTEGER,
    result_at DATETIME,
    remark VARCHAR(500),
    tenant_id INTEGER NOT NULL DEFAULT 1
)"""

INDEX_SQLS = (
    'CREATE INDEX IF NOT EXISTS idx_case_evidence_case ON case_evidence(case_id)',
    'CREATE INDEX IF NOT EXISTS idx_case_evidence_subject_scene '
    'ON case_evidence(subject_type, subject_id, scene)',
    'CREATE INDEX IF NOT EXISTS idx_case_evidence_submitted_at '
    'ON case_evidence(submitted_at)',
    'CREATE INDEX IF NOT EXISTS idx_case_evidence_tenant '
    'ON case_evidence(tenant_id)',
)

TRIGGER_SQLS = (
    (
        'trg_case_evidence_subject_check',
        """
CREATE TRIGGER IF NOT EXISTS trg_case_evidence_subject_check
BEFORE INSERT ON case_evidence
FOR EACH ROW
WHEN NEW.case_id IS NULL
 AND (NEW.subject_type IS NULL OR NEW.subject_id IS NULL)
BEGIN
    SELECT RAISE(ABORT, 'case_evidence requires case_id or (subject_type, subject_id)');
END""",
    ),
    (
        'trg_case_evidence_append_only',
        """
CREATE TRIGGER IF NOT EXISTS trg_case_evidence_append_only
BEFORE UPDATE ON case_evidence
FOR EACH ROW
WHEN NEW.case_id IS NOT OLD.case_id
  OR NEW.subject_type IS NOT OLD.subject_type
  OR NEW.subject_id IS NOT OLD.subject_id
  OR NEW.scene IS NOT OLD.scene
  OR NEW.evidence_type IS NOT OLD.evidence_type
  OR NEW.content IS NOT OLD.content
  OR NEW.submitted_by_type IS NOT OLD.submitted_by_type
  OR NEW.submitted_by_id IS NOT OLD.submitted_by_id
  OR NEW.submitted_at IS NOT OLD.submitted_at
  OR NEW.tenant_id IS NOT OLD.tenant_id
BEGIN
    SELECT RAISE(ABORT, 'case_evidence is append-only except result fields');
END""",
    ),
    (
        'trg_case_evidence_no_delete',
        """
CREATE TRIGGER IF NOT EXISTS trg_case_evidence_no_delete
BEFORE DELETE ON case_evidence
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'case_evidence is append-only');
END""",
    ),
)

BUSINESS_ENUMS = (
    ('case_evidence_scene', '举证场景', (
        ('after_sale_negotiation', '售后协商', 'after_sale_negotiation'),
        ('platform_arbitration', '平台仲裁', 'platform_arbitration'),
        ('platform_appeal', '平台申诉', 'platform_appeal'),
        ('chargeback_appeal', '拒付申诉', 'chargeback_appeal'),
        ('rma_appeal', 'RMA 申诉', 'rma_appeal'),
        ('quality_claim', '质量索赔', 'quality_claim'),
        ('complaint', '客服投诉', 'complaint'),
        ('inspection', '验货', 'inspection'),
    )),
    ('case_evidence_type', '举证类型', (
        ('TEXT', '文本', 'TEXT'),
        ('IMAGE', '图片', 'IMAGE'),
        ('VIDEO', '视频', 'VIDEO'),
        ('FILE', '文件', 'FILE'),
        ('LOGISTICS_NO', '物流单号', 'LOGISTICS_NO'),
        ('RECEIPT', '凭证', 'RECEIPT'),
        ('INSPECTION_REPORT', '验货报告', 'INSPECTION_REPORT'),
        ('8D', '8D 报告', '8D'),
    )),
    ('case_evidence_subject_type', '举证主体类型', (
        ('case', '工单', 'case'),
        ('channel_after_sale', '平台售后', 'channel_after_sale'),
        ('rma_order', 'RMA 单', 'rma_order'),
        ('work_order', '维修工单', 'work_order'),
        ('sales_order', '销售订单', 'sales_order'),
        ('customer_invoice', '客户发票', 'customer_invoice'),
    )),
    ('case_evidence_submitted_by_type', '举证提交方类型', (
        ('CUSTOMER', '客户', 'CUSTOMER'),
        ('AGENT', '坐席', 'AGENT'),
        ('PLATFORM', '平台', 'PLATFORM'),
        ('SUPPLIER', '供应商', 'SUPPLIER'),
    )),
    ('case_evidence_result', '举证认定结果', (
        ('PENDING', '待认定', 'PENDING'),
        ('ACCEPTED', '采信', 'ACCEPTED'),
        ('REJECTED', '驳回', 'REJECTED'),
    )),
)

TABLE_DDL = _ms_ddl(TABLE_DDL)

ENUM_TYPE_IDS = tuple(item[0] for item in BUSINESS_ENUMS)

PERMISSIONS = (
    ('case_evidence:read', '通用举证-读取'),
    ('case_evidence:create', '通用举证-提交'),
    ('case_evidence:review', '通用举证-审核'),
)


def _has_table(conn, name):
    return _ms_has_table(conn, name)


def _do_table(conn):
    conn.execute(TABLE_DDL)
    for sql in INDEX_SQLS:
        conn.execute(sql)
    for name, sql in TRIGGER_SQLS:
        conn.execute(sql)
    print('  + CREATE TABLE case_evidence + 4 索引 + 3 触发器')


def _do_enums(conn):
    if not (_has_table(conn, ENUM_TYPE_TABLE)
            and _has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    for enum_type_id, enum_type_name, values in BUSINESS_ENUMS:
        if not conn.execute(
                'SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                (enum_type_id,)).fetchone():
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, dimension_schema, '
                "description, created_at) VALUES (?, ?, 'business', 'extensible', "
                'NULL, ?, ?)' % ENUM_TYPE_TABLE,
                (enum_type_id, enum_type_name, enum_type_name, SEED_AT))
            print('  + INSERT enum_type %s' % enum_type_id)
        row = conn.execute(
            'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
            % ENUM_VALUE_TABLE, (enum_type_id,)).fetchone()
        sort_order = int(row[0] or 0)
        for code, name, name_en in values:
            if conn.execute(
                    'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                    % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
                continue
            sort_order += 1
            conn.execute(
                'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
                'is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, ?)'
                % ENUM_VALUE_TABLE,
                (enum_type_id, code, name, name_en, sort_order, SEED_AT))


def _do_permissions(conn):
    if not _has_table(conn, PERMISSION_TABLE):
        print('  - [SKIP] permissions 不存在')
        return
    for code, name in PERMISSIONS:
        if conn.execute(
                'SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                (code,)).fetchone():
            continue
        conn.execute(
            'INSERT INTO %s (code, name) VALUES (?, ?)' % PERMISSION_TABLE,
            (code, name))


def migrate_conn(conn):
    _do_table(conn)
    _do_enums(conn)
    _do_permissions(conn)
    return {'table': True}


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v669] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v669] 开始: 通用举证 case_evidence')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v669] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    problems = []
    if not _has_table(conn, 'case_evidence'):
        problems.append('缺表 case_evidence')
    else:
        for name, _sql in TRIGGER_SQLS:
            if not _ms_trigger_exists(conn, name):
                problems.append('缺触发器: %s' % name)
    if _has_table(conn, ENUM_TYPE_TABLE):
        for enum_type_id in ENUM_TYPE_IDS:
            if not conn.execute(
                    'SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                    (enum_type_id,)).fetchone():
                problems.append('缺 enum_type: %s' % enum_type_id)
    if problems:
        print('[v669 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v669 verify] OK: case_evidence + 触发器 + 5 业务字典 + 3 权限')
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v669 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        for name, _sql in TRIGGER_SQLS:
            conn.execute('DROP TRIGGER IF EXISTS %s' % name)
        conn.execute('DROP TABLE IF EXISTS case_evidence')
        if _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id in ENUM_TYPE_IDS:
                conn.execute(
                    'DELETE FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                    (enum_type_id,))
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id in ENUM_TYPE_IDS:
                conn.execute(
                    'DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                    (enum_type_id,))
        if _has_table(conn, PERMISSION_TABLE):
            for code, _name in PERMISSIONS:
                conn.execute(
                    'DELETE FROM %s WHERE code=?' % PERMISSION_TABLE, (code,))
        conn.commit()
        print('[v669 rollback] 已回滚 case_evidence')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
