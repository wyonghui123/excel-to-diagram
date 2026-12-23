# -*- coding: utf-8 -*-
"""方案 A 回填迁移 v600 单元测试：人员类资源能力 → person_skills。

依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §10.3 / AC15
口径: 临时 SQLite 真表真 SQL，覆盖映射、冲突合并、证书证据、unresolved、
      幂等、源行保留、对账 verify 与回滚。
"""
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v600__hcm_skills_resource_capability_backfill as v600

_SCHEMA = """
CREATE TABLE parties (
    id INTEGER PRIMARY KEY, party_type TEXT, tenant_id INTEGER DEFAULT 1);
CREATE TABLE person_profiles (
    id INTEGER PRIMARY KEY, party_id INTEGER, tenant_id INTEGER DEFAULT 1);
CREATE TABLE employees (
    id INTEGER PRIMARY KEY, person_profile_id INTEGER,
    status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1);
CREATE TABLE resources (
    id INTEGER PRIMARY KEY, code TEXT, resource_kind TEXT DEFAULT 'person',
    person_ref INTEGER, party_id INTEGER, tenant_id INTEGER DEFAULT 1);
CREATE TABLE resource_capabilities (
    id INTEGER PRIMARY KEY,
    resource_id INTEGER, skill_id INTEGER, level INTEGER,
    valid_from TEXT, valid_to TEXT, certification_ref TEXT,
    verified_at TEXT, verified_by INTEGER, tenant_id INTEGER DEFAULT 1);
CREATE TABLE person_skills (
    created_by TEXT, updated_by TEXT,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holder_party_id INTEGER NOT NULL,
    holder_ref_id INTEGER,
    skill_id INTEGER NOT NULL,
    level INTEGER NOT NULL DEFAULT 1,
    declared_level INTEGER,
    level_source TEXT NOT NULL DEFAULT 'self_declared',
    acquired_date TEXT NOT NULL,
    expiry_date TEXT,
    status TEXT NOT NULL DEFAULT 'unverified',
    verification_status TEXT NOT NULL DEFAULT 'not_verified',
    verification_source TEXT,
    verified_at TEXT,
    verified_by INTEGER,
    next_review_date TEXT,
    source TEXT NOT NULL DEFAULT 'self_report',
    evidence_ref TEXT,
    created_at TEXT, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT,
    UNIQUE (holder_party_id, skill_id, acquired_date)
);
CREATE TABLE person_skill_evidences (
    created_by TEXT, updated_by TEXT,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_skill_id INTEGER NOT NULL,
    holder_party_id INTEGER NOT NULL,
    evidence_type TEXT NOT NULL,
    title TEXT NOT NULL,
    issuer TEXT,
    evidence_date TEXT NOT NULL,
    evidence_level INTEGER NOT NULL,
    weight REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    source_system TEXT,
    source_ref TEXT,
    file_ref TEXT,
    verified_by INTEGER,
    verified_at TEXT,
    reject_reason TEXT,
    created_at TEXT, updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT
);
CREATE TABLE audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    log_category TEXT, log_level TEXT,
    object_type TEXT, object_id INTEGER, action TEXT,
    old_value TEXT, new_value TEXT, user_id INTEGER,
    created_at TEXT, tenant_id INTEGER DEFAULT 1);
"""


def _db(tmp_path):
    path = tmp_path / 'skills_backfill.db'
    conn = sqlite3.connect(str(path))
    conn.executescript(_SCHEMA)
    conn.executescript("""
        INSERT INTO parties (id, party_type) VALUES (100, 'person');
        INSERT INTO parties (id, party_type) VALUES (101, 'person');
        INSERT INTO parties (id, party_type) VALUES (201, 'organization');
        INSERT INTO person_profiles (id, party_id) VALUES (10, 100);
        INSERT INTO person_profiles (id, party_id) VALUES (11, 101);
        INSERT INTO employees (id, person_profile_id) VALUES (7, 10);
        INSERT INTO resources (id, code, resource_kind, person_ref)
            VALUES (1, 'P1', 'person', 10);
        INSERT INTO resources (id, code, resource_kind, person_ref)
            VALUES (2, 'P2', 'person', 11);
        INSERT INTO resources (id, code, resource_kind, person_ref, party_id)
            VALUES (3, 'E1', 'external', NULL, 201);
        INSERT INTO resources (id, code, resource_kind)
            VALUES (4, 'P4', 'person');
        INSERT INTO resources (id, code, resource_kind)
            VALUES (5, 'M1', 'machine');
        INSERT INTO resources (id, code, resource_kind, person_ref)
            VALUES (6, 'P6', 'person', 999);

        -- 1) 带证书的人员能力
        INSERT INTO resource_capabilities
            (id, resource_id, skill_id, level, valid_from, valid_to,
             certification_ref, verified_at, verified_by)
        VALUES (101, 1, 1, 4, '2026-01-01', '2027-01-01',
                'CERT-001', '2026-01-02T10:00:00', 9);
        -- 2) 与已有 person_skills 冲突（迁移等级更高 → 合并）
        INSERT INTO resource_capabilities
            (id, resource_id, skill_id, level, valid_from)
        VALUES (102, 2, 2, 5, '2026-01-01');
        INSERT INTO person_skills
            (holder_party_id, holder_ref_id, skill_id, level, declared_level,
             level_source, acquired_date, status, verification_status, source)
        VALUES (101, NULL, 2, 3, 3, 'self_declared', '2026-01-01',
                'valid', 'verified', 'self_report');
        -- 3) external 的 party 非 person → unresolved
        INSERT INTO resource_capabilities
            (id, resource_id, skill_id, level, valid_from)
        VALUES (103, 3, 3, 3, '2026-01-01');
        -- 4) person 无法解析 party → unresolved
        INSERT INTO resource_capabilities
            (id, resource_id, skill_id, level, valid_from)
        VALUES (104, 4, 4, 3, '2026-01-01');
        -- 5) machine 不在扫描范围
        INSERT INTO resource_capabilities
            (id, resource_id, skill_id, level, valid_from)
        VALUES (105, 5, 5, 4, '2026-01-01');
        -- 6) person_ref 指向不存在的 profile → unresolved
        INSERT INTO resource_capabilities
            (id, resource_id, skill_id, level, valid_from)
        VALUES (106, 6, 6, 2, '2026-01-01');
    """)
    conn.commit()
    cn = sqlite3.connect(str(path))
    cn.close()
    conn.close()
    return str(path)


def test_backfill_mapping_idempotency_and_verify(tmp_path):
    path = _db(tmp_path)
    assert v600.migrate(path) is True
    conn = sqlite3.connect(path)
    try:
        report = conn.execute(
            "SELECT new_value FROM audit_logs WHERE action='skill.backfill' "
            'ORDER BY id DESC LIMIT 1').fetchone()
        assert report is not None
        import json
        stats = json.loads(report[0])
        assert stats == {
            'scanned': 5, 'inserted': 1, 'merged_higher': 1,
            'skipped_duplicate': 0, 'unresolved': 3, 'evidence_created': 1,
        }
        # 迁移持有映射
        migrated = conn.execute(
            "SELECT holder_party_id, holder_ref_id, skill_id, level, "
            "declared_level, level_source, acquired_date, expiry_date, status, "
            "verification_status, verification_source, source, evidence_ref "
            "FROM person_skills WHERE source='migration'").fetchall()
        assert migrated == [(
            100, 7, 1, 4, 4, 'evidence_computed', '2026-01-01', '2027-01-01',
            'valid', 'verified', 'hr', 'migration', 'CERT-001')]
        # 证书证据
        evidence = conn.execute(
            'SELECT person_skill_id, holder_party_id, evidence_type, title, '
            'evidence_level, weight, status, source_system, source_ref '
            'FROM person_skill_evidences').fetchall()
        assert len(evidence) == 1
        assert evidence[0][2:] == (
            'certificate', 'CERT-001', 4, 1.0, 'accepted', 'migration',
            'resource_capability:101')
        # 冲突合并保留高等级
        merged = conn.execute(
            'SELECT level, level_source FROM person_skills '
            "WHERE holder_party_id=101 AND skill_id=2").fetchone()
        assert merged == (5, 'migrated')
        # 源行保留未删除
        assert conn.execute(
            'SELECT COUNT(*) FROM resource_capabilities').fetchone()[0] == 6
    finally:
        conn.close()
    assert v600.verify(path) is True

    # 重复执行幂等
    assert v600.migrate(path) is True
    conn = sqlite3.connect(path)
    try:
        import json
        stats = json.loads(conn.execute(
            "SELECT new_value FROM audit_logs WHERE action='skill.backfill' "
            'ORDER BY id DESC LIMIT 1').fetchone()[0])
        assert stats['inserted'] == 0
        assert stats['evidence_created'] == 0
        # cap101 已存在同键持有，cap102 已合并到同级 → 均跳过
        assert stats['skipped_duplicate'] == 2
        assert conn.execute(
            'SELECT COUNT(*) FROM person_skill_evidences').fetchone()[0] == 1
    finally:
        conn.close()


def test_backfill_rollback_keeps_source(tmp_path):
    path = _db(tmp_path)
    assert v600.migrate(path) is True
    assert v600.rollback(path) is True
    conn = sqlite3.connect(path)
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM person_skills WHERE source='migration'"
        ).fetchone()[0] == 0
        assert conn.execute(
            'SELECT COUNT(*) FROM person_skill_evidences').fetchone()[0] == 0
        # 既有非迁移持有保留
        assert conn.execute(
            "SELECT COUNT(*) FROM person_skills WHERE source='self_report'"
        ).fetchone()[0] == 1
        # 源 resource_capabilities 不动
        assert conn.execute(
            'SELECT COUNT(*) FROM resource_capabilities').fetchone()[0] == 6
        # 合并升级过的既有行：回滚不回退（记录在案）
        assert conn.execute(
            "SELECT level FROM person_skills WHERE holder_party_id=101 "
            'AND skill_id=2').fetchone()[0] == 5
    finally:
        conn.close()

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
