# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 数据回填迁移按平台既有口径直写 SQL（逐行映射 + 幂等对账）。
"""[方案 A] 人员类资源能力回填到 person_skills。

依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §10.3
职责:
  1. 扫描 `resource_capabilities` JOIN `resources` 中 resource_kind ∈ {person, external} 的行；
  2. 解析 holder_party_id（person_ref → person_profiles.party_id；external → resources.party_id）；
  3. 映射为 `person_skills`（source='migration'；有 certification_ref 时生成 accepted 证书证据）；
  4. 冲突按高等级合并；不删除源行；返回并记录对账统计。
幂等: person_skills 唯一键 (holder_party_id, skill_id, acquired_date)；
      证据按 (person_skill_id, source_ref) 查重。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    table_columns as _ms_table_columns,
)

TENANT_ID = 1
PERSON_SKILL_TABLE = 'person_skills'
EVIDENCE_TABLE = 'person_skill_evidences'
SOURCE_REF_PREFIX = 'resource_capability:'


class _Err(Exception):
    pass


def _has_table(conn, table: str) -> bool:
    return _ms_has_table(conn, table)


def _columns(conn, table: str) -> set:
    return set(_ms_table_columns(conn, table))


def _is_integrity_error(exc: Exception) -> bool:
    """唯一键冲突判定（SQLite IntegrityError / PG UniqueViolation）。"""
    if isinstance(exc, sqlite3.IntegrityError):
        return True
    name = type(exc).__name__
    text = str(exc).lower()
    return name in ('IntegrityError', 'UniqueViolation') or 'unique' in text or 'duplicate' in text


def _today() -> str:
    return date.today().isoformat()


def _now() -> str:
    return datetime.now().isoformat(timespec='microseconds')


def _resolve_holder(conn: sqlite3.Connection, resource: Dict[str, Any]) -> Optional[int]:
    kind = str(resource.get('resource_kind') or 'person').strip().lower()
    party_id: Optional[int] = None
    if kind == 'person':
        person_ref = resource.get('person_ref')
        if person_ref not in (None, ''):
            if _has_table(conn, 'person_profiles'):
                row = conn.execute(
                    'SELECT party_id FROM person_profiles WHERE id = ?',
                    (int(person_ref),)).fetchone()
                if row and row[0] is not None:
                    party_id = int(row[0])
        if party_id is None and resource.get('party_id') not in (None, ''):
            party_id = int(resource['party_id'])
    elif kind == 'external':
        if resource.get('party_id') not in (None, ''):
            party_id = int(resource['party_id'])
    else:
        return None
    if party_id is None:
        return None
    if _has_table(conn, 'parties'):
        row = conn.execute(
            'SELECT party_type FROM parties WHERE id = ?', (party_id,)).fetchone()
        if row is None or str(row[0] or '').lower() != 'person':
            return None
    return party_id


def _resolve_employee_ref(conn: sqlite3.Connection, resource: Dict[str, Any]) -> Optional[int]:
    person_ref = resource.get('person_ref')
    if not _has_table(conn, 'employees') or person_ref in (None, ''):
        return None
    row = conn.execute(
        "SELECT id FROM employees WHERE person_profile_id = ? "
        "AND status = 'active' ORDER BY id LIMIT 1", (int(person_ref),)).fetchone()
    return int(row[0]) if row else None


def migrate_conn(conn: sqlite3.Connection) -> Dict[str, Any]:
    report: Dict[str, Any] = {
        'scanned': 0, 'inserted': 0, 'merged_higher': 0,
        'skipped_duplicate': 0, 'unresolved': 0, 'evidence_created': 0,
    }
    if not (_has_table(conn, 'resource_capabilities')
            and _has_table(conn, 'resources')
            and _has_table(conn, PERSON_SKILL_TABLE)):
        print('[v600] 缺基础表，跳过回填')
        return report
    person_cols = _columns(conn, PERSON_SKILL_TABLE)
    evidence_cols = _columns(conn, EVIDENCE_TABLE) if _has_table(conn, EVIDENCE_TABLE) else set()
    rows = conn.execute(
        'SELECT cap.*, r.resource_kind AS resource_kind, '
        'r.person_ref AS resource_person_ref, r.party_id AS resource_party_id '
        'FROM resource_capabilities cap '
        'JOIN resources r ON r.id = cap.resource_id '
        "WHERE r.resource_kind IN ('person', 'external') "
        'ORDER BY cap.id').fetchall()
    columns = [desc[0] for desc in conn.execute(
        'SELECT cap.*, r.resource_kind AS resource_kind, '
        'r.person_ref AS resource_person_ref, r.party_id AS resource_party_id '
        'FROM resource_capabilities cap JOIN resources r ON r.id = cap.resource_id '
        "WHERE r.resource_kind IN ('person', 'external') ORDER BY cap.id"
    ).description]
    now = _now()
    for raw in rows:
        cap = dict(zip(columns, raw))
        report['scanned'] += 1
        resource = {
            'resource_kind': cap.get('resource_kind'),
            'person_ref': cap.get('resource_person_ref'),
            'party_id': cap.get('resource_party_id'),
        }
        holder_party_id = _resolve_holder(conn, resource)
        level = cap.get('level')
        valid_from = str(cap.get('valid_from') or '')[:10]
        if holder_party_id is None or not valid_from or level in (None, '') \
                or not (1 <= int(level) <= 5) or cap.get('skill_id') is None:
            report['unresolved'] += 1
            continue
        level = int(level)
        valid_to = str(cap.get('valid_to') or '')[:10] or None
        expiry = valid_to
        status = 'expired' if expiry and expiry < _today() else 'valid'
        certified = str(cap.get('certification_ref') or '').strip()
        level_source = 'evidence_computed' if certified else 'migrated'
        verification_status = 'verified' if cap.get('verified_at') else 'not_verified'
        existing = conn.execute(
            'SELECT * FROM person_skills WHERE holder_party_id = ? AND skill_id = ? '
            'AND acquired_date = ?',
            (holder_party_id, int(cap['skill_id']), valid_from)).fetchone()
        if existing:
            existing = dict(zip([d[0] for d in conn.execute(
                'SELECT * FROM person_skills LIMIT 0').description], existing))
            existing_level = int(existing.get('level') or 0)
            existing_source = str(existing.get('level_source') or 'self_declared')
            if level > existing_level and existing_source in ('self_declared', 'migrated'):
                sets = ['level = ?']
                params: List[Any] = [level]
                if 'declared_level' in person_cols:
                    sets.append('declared_level = ?')
                    params.append(level)
                if 'level_source' in person_cols:
                    sets.append('level_source = ?')
                    params.append(level_source)
                sets.append('updated_at = ?')
                params.extend([now, int(existing['id'])])
                conn.execute(
                    'UPDATE person_skills SET %s WHERE id = ?' % ', '.join(sets), params)
                report['merged_higher'] += 1
                person_skill_id = int(existing['id'])
            else:
                report['skipped_duplicate'] += 1
                continue
        else:
            data: Dict[str, Any] = {
                'holder_party_id': holder_party_id,
                'holder_ref_id': _resolve_employee_ref(conn, resource),
                'skill_id': int(cap['skill_id']),
                'level': level,
                'acquired_date': valid_from,
                'expiry_date': expiry,
                'status': status,
                'verification_status': verification_status,
                'verification_source': 'hr' if verification_status == 'verified' else None,
                'verified_at': cap.get('verified_at'),
                'verified_by': cap.get('verified_by'),
                'source': 'migration',
                'evidence_ref': certified or None,
                'created_at': now,
                'updated_at': now,
                'tenant_id': cap.get('tenant_id', TENANT_ID),
            }
            if 'declared_level' in person_cols:
                data['declared_level'] = level
            if 'level_source' in person_cols:
                data['level_source'] = level_source
            if 'next_review_date' in person_cols:
                data['next_review_date'] = expiry
            cols = [c for c in data if c in person_cols]
            placeholders = ', '.join('?' for _ in cols)
            try:
                conn.execute(
                    'INSERT INTO person_skills (%s) VALUES (%s)'
                    % (', '.join(cols), placeholders),
                    [data[c] for c in cols])
                # PG/psycopg2 的 lastrowid 不是自增主键，统一按唯一键回查
                id_row = conn.execute(
                    'SELECT id FROM person_skills WHERE holder_party_id = ? '
                    'AND skill_id = ? AND acquired_date = ?',
                    (holder_party_id, int(cap['skill_id']), valid_from)).fetchone()
                if not id_row:
                    report['skipped_duplicate'] += 1
                    continue
                person_skill_id = int(id_row[0])
                report['inserted'] += 1
            except Exception as exc:  # noqa: BLE001
                if not _is_integrity_error(exc):
                    raise
                report['skipped_duplicate'] += 1
                continue

        if certified and _has_table(conn, EVIDENCE_TABLE) and evidence_cols:
            source_ref = '%s%s' % (SOURCE_REF_PREFIX, int(cap['id']))
            exists = conn.execute(
                'SELECT id FROM person_skill_evidences WHERE person_skill_id = ? '
                'AND source_ref = ?', (person_skill_id, source_ref)).fetchone()
            if not exists:
                evidence = {
                    'person_skill_id': person_skill_id,
                    'holder_party_id': holder_party_id,
                    'evidence_type': 'certificate',
                    'title': certified[:200],
                    'issuer': None,
                    'evidence_date': valid_from,
                    'evidence_level': level,
                    'weight': 1.0,
                    'status': 'accepted',
                    'source_system': 'migration',
                    'source_ref': source_ref,
                    'verified_by': cap.get('verified_by'),
                    'verified_at': cap.get('verified_at') or now,
                    'created_at': now,
                    'updated_at': now,
                    'tenant_id': cap.get('tenant_id', TENANT_ID),
                }
                ecols = [c for c in evidence if c in evidence_cols]
                try:
                    conn.execute(
                        'INSERT INTO person_skill_evidences (%s) VALUES (%s)'
                        % (', '.join(ecols), ', '.join('?' for _ in ecols)),
                        [evidence[c] for c in ecols])
                    report['evidence_created'] += 1
                except Exception as exc:  # noqa: BLE001
                    if not _is_integrity_error(exc):
                        raise
    _record_report(conn, report, now)
    return report


def _record_report(conn: sqlite3.Connection, report: Dict[str, Any], now: str) -> None:
    if not _has_table(conn, 'audit_logs'):
        return
    try:
        cols = _columns(conn, 'audit_logs')
        payload = {
            'log_category': 'business', 'log_level': 'INFO',
            'object_type': 'skill_backfill', 'object_id': '0',
            'action': 'skill.backfill',
            'new_value': json.dumps(report, ensure_ascii=False),
            'created_at': now, 'tenant_id': TENANT_ID,
        }
        use = [c for c in payload if c in cols]
        conn.execute(
            'INSERT INTO audit_logs (%s) VALUES (%s)'
            % (', '.join(use), ', '.join('?' for _ in use)),
            [payload[c] for c in use])
    except Exception:  # noqa: BLE001
        pass


def migrate(db_path, skip_backup=False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v600] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v600] 开始: 人员类 resource_capabilities 回填 person_skills')
        conn.execute('BEGIN IMMEDIATE')
        report = migrate_conn(conn)
        conn.commit()
        print('[v600] 迁移提交完成: %s' % json.dumps(report, ensure_ascii=False))
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        problems: List[str] = []
        if not (_has_table(conn, 'resource_capabilities')
                and _has_table(conn, 'resources')
                and _has_table(conn, PERSON_SKILL_TABLE)):
            print('[v600 verify] 跳过（缺基础表）')
            return True
        rows = conn.execute(
            'SELECT cap.id, cap.tenant_id, cap.resource_id, cap.skill_id, '
            'cap.level, cap.valid_from, r.resource_kind, r.person_ref, r.party_id '
            'FROM resource_capabilities cap JOIN resources r ON r.id = cap.resource_id '
            "WHERE r.resource_kind IN ('person', 'external')").fetchall()
        for row in rows:
            cap = dict(zip(['id', 'tenant_id', 'resource_id', 'skill_id', 'level',
                            'valid_from', 'resource_kind', 'person_ref',
                            'party_id'], row))
            holder = _resolve_holder(conn, cap)
            if holder is None:
                continue  # unresolved 行在回填报告列出，verify 不阻断
            valid_from = str(cap.get('valid_from') or '')[:10]
            found = conn.execute(
                'SELECT 1 FROM person_skills WHERE holder_party_id = ? '
                'AND skill_id = ? AND acquired_date = ?',
                (holder, int(cap['skill_id']), valid_from)).fetchone()
            if not found:
                problems.append('cap#%s 未映射到 person_skills（holder=%s skill=%s）'
                                % (cap['id'], holder, cap['skill_id']))
        if problems:
            print('[v600 verify] 失败:')
            for item in problems:
                print('  ! %s' % item)
            return False
        print('[v600 verify] 通过')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """仅删除本次回填写入的迁移持有与迁移证据；源 resource_capabilities 行不动。"""
    path = Path(db_path)
    if not path.exists():
        print('[v600 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _has_table(conn, EVIDENCE_TABLE):
            conn.execute(
                "DELETE FROM person_skill_evidences WHERE source_system = 'migration'")
        if _has_table(conn, PERSON_SKILL_TABLE):
            conn.execute("DELETE FROM person_skills WHERE source = 'migration'")
        conn.commit()
        print('[v600 rollback] 已回滚迁移写入（源 resource_capabilities 保留）')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
