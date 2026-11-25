# -*- coding: utf-8 -*-
"""[B4 2026-11-25] 作业异常升级案类型 WMS_TASK_EXCEPTION

依据:
  docs/specs/spec-wms-task-exception-case-seam-2026-11-25.md §3.1
  docs/specs/spec-wms-work-execution-impl-2026-11-23.md §2.3 / EX-19–22 / AC-13–15

范围:
  只种一行 case_types（domain=quality、source_object_types=['task_exception']），
  不新增表 / 列。动作码前 5 个复用 quality_case_executors（no-op 处置留痕），
  adjust_qty 由 meta/services/case_executors/task_exception.py 过账。

幂等: 逐行先查后用；重复执行打印 [SKIP]。
回滚: cases 引用该类型时拒绝；否则删类型（不动 CASE_NO 序列）。
"""

import json
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v374__wms_task_exception_case_type'

CASE_TYPE = {
    'code': 'WMS_TASK_EXCEPTION',
    'name': '作业异常',
    'domain': 'quality',
    'source_object_types': ['task_exception'],
    'default_severity': 'major',
    'stages': ['triage', 'disposition', 'verification'],
    'reason_enum_type_id': None,
    'defect_enum_type_id': None,
    'allowed_action_codes': ['use_as_is', 'rework', 'scrap', 'return',
                             'pending_mrb', 'adjust_qty'],
    'default_action_by_reason': {},
    'liability_mode': 'none',
    'liability_party_types': [],
    'approval_action_codes': [],
    'approval_rules': [],
    'due_days': 7,
    'action_due_days': 2,
    'verification_days': 3,
    'close_requires_verification': 1,
    'close_evidence_required': 1,
    'allow_close_with_open_order': 0,
    'sort_order': 60,
    'description': '仓储作业异常升级（短拣 / 破损 / 错料 / 空位等）：'
                   '来源 task_exception；处置动作留痕，adjust_qty 差异过账回链 case_action。',
}

CASE_TYPE_CODES = (CASE_TYPE['code'],)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _sequence_id(conn: sqlite3.Connection):
    row = conn.execute(
        'SELECT id FROM number_sequences WHERE code = ?', ('CASE_NO',)).fetchone()
    if not row:
        raise RuntimeError('缺少 CASE_NO 编号序列（需先执行 v316）')
    return int(row[0])


def seed_case_type(conn: sqlite3.Connection) -> bool:
    """幂等种入 WMS_TASK_EXCEPTION；返回是否新建。"""
    spec = CASE_TYPE
    hit = conn.execute(
        'SELECT 1 FROM case_types WHERE tenant_id = 1 AND code = ?',
        (spec['code'],)).fetchone()
    if hit:
        print('  - [SKIP] 案例类型 %s 已存在' % spec['code'])
        return False
    sequence_id = _sequence_id(conn)
    conn.execute(
        'INSERT INTO case_types (code, name, domain, source_object_types, '
        ' default_severity, stages, reason_enum_type_id, defect_enum_type_id, '
        ' allowed_action_codes, default_action_by_reason, liability_mode, '
        ' liability_party_types, approval_action_codes, approval_rules, '
        ' due_days, action_due_days, verification_days, '
        ' close_requires_verification, allow_close_with_open_order, '
        ' close_evidence_required, '
        ' workflow_key, workflow_version, number_sequence_id, config, '
        ' status, sort_order, description, tenant_id, created_at) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
        " NULL, NULL, ?, NULL, 'active', ?, ?, 1, datetime('now'))",
        (
            spec['code'], spec['name'], spec['domain'],
            json.dumps(spec['source_object_types'], ensure_ascii=False),
            spec['default_severity'],
            json.dumps(spec['stages'], ensure_ascii=False),
            spec['reason_enum_type_id'], spec['defect_enum_type_id'],
            json.dumps(spec['allowed_action_codes'], ensure_ascii=False),
            json.dumps(spec['default_action_by_reason'], ensure_ascii=False),
            spec['liability_mode'],
            json.dumps(spec['liability_party_types'], ensure_ascii=False),
            json.dumps(spec['approval_action_codes'], ensure_ascii=False),
            json.dumps(spec['approval_rules'], ensure_ascii=False),
            spec['due_days'], spec['action_due_days'],
            spec['verification_days'],
            spec['close_requires_verification'],
            spec['allow_close_with_open_order'],
            spec['close_evidence_required'],
            sequence_id, spec['sort_order'], spec['description'],
        ))
    print('  - [NEW] 案例类型 %s' % spec['code'])
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v374] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v374] 开始: 作业异常升级案类型')
        conn.execute('BEGIN IMMEDIATE')
        for table in ('case_types', 'number_sequences'):
            if not _table_exists(conn, table):
                raise RuntimeError('缺表 %s（需先执行 v316）' % table)
        seed_case_type(conn)
        conn.commit()
        print('[v374] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v374] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def _verify_rows(conn: sqlite3.Connection) -> bool:
    ok = True
    seq = conn.execute(
        'SELECT id FROM number_sequences WHERE code = ?', ('CASE_NO',)).fetchone()
    sequence_id = seq[0] if seq else None
    row = conn.execute(
        'SELECT domain, source_object_types, allowed_action_codes, '
        ' number_sequence_id, status, close_requires_verification, '
        ' close_evidence_required '
        'FROM case_types WHERE tenant_id = 1 AND code = ?',
        (CASE_TYPE['code'],)).fetchone()
    if not row:
        print('[v374 verify] FAIL: 缺案例类型 %s' % CASE_TYPE['code'])
        return False
    checks = (
        ('domain', row[0], CASE_TYPE['domain']),
        ('number_sequence_id', row[3], sequence_id),
        ('status', row[4], 'active'),
        ('close_requires_verification', row[5],
         CASE_TYPE['close_requires_verification']),
        ('close_evidence_required', row[6],
         CASE_TYPE['close_evidence_required']),
    )
    for column, actual, expected in checks:
        if expected is not None and actual != expected:
            print('[v374 verify] FAIL: %s %s=%r（期望 %r）'
                  % (CASE_TYPE['code'], column, actual, expected))
            ok = False
    try:
        sources = json.loads(row[1] or '[]')
        actions = json.loads(row[2] or '[]')
    except ValueError:
        sources, actions = [], []
    if sources != CASE_TYPE['source_object_types']:
        print('[v374 verify] FAIL: source_object_types=%r' % (sources,))
        ok = False
    if actions != CASE_TYPE['allowed_action_codes']:
        print('[v374 verify] FAIL: allowed_action_codes=%r' % (actions,))
        ok = False
    return ok


def _verify_lint(conn: sqlite3.Connection) -> bool:
    """L1–L13 lint；L12 用执行器注册表探针（需先注册本类型）。"""
    from meta.core.case_kernel.config import CaseTypeConfig, lint_config

    def enum_type_exists(enum_type_id):
        return bool(conn.execute('SELECT 1 FROM enum_types WHERE id=?',
                                 (enum_type_id,)).fetchone())

    def enum_value_exists(enum_type_id, code):
        return bool(conn.execute(
            'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=? '
            'AND is_active=1', (enum_type_id, code)).fetchone())

    def sequence_exists(sequence_id):
        return bool(conn.execute(
            "SELECT 1 FROM number_sequences WHERE id=? AND status='active'",
            (sequence_id,)).fetchone())

    def action_exists(action_code):
        from meta.core.case_kernel.executors import registered_action_codes
        from meta.services.case_executors.task_exception import (
            register_task_exception_executors)
        register_task_exception_executors()
        return action_code in registered_action_codes(CASE_TYPE['code'])

    columns = (
        'id, tenant_id, code, name, domain, source_object_types, default_severity, '
        'stages, reason_enum_type_id, defect_enum_type_id, allowed_action_codes, '
        'default_action_by_reason, liability_mode, liability_party_types, '
        'approval_action_codes, approval_rules, due_days, action_due_days, '
        'verification_days, close_requires_verification, close_evidence_required, '
        'workflow_key, workflow_version, number_sequence_id, config, status, '
        'sort_order, description')
    row = conn.execute(
        'SELECT %s FROM case_types WHERE tenant_id=1 AND code=?' % columns,
        (CASE_TYPE['code'],)).fetchone()
    if not row:
        return True
    keys = [part.strip() for part in columns.split(',')]
    try:
        cfg = CaseTypeConfig.from_row(dict(zip(keys, row)))
        lint_config(
            cfg,
            sequence_exists=sequence_exists,
            enum_type_exists=enum_type_exists,
            enum_value_exists=enum_value_exists,
            action_exists=action_exists,
        )
    except Exception as exc:  # noqa: BLE001
        print('[v374 verify] FAIL: lint 失败: %s' % exc)
        return False
    return True


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v374 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = _verify_rows(conn)
        if ok:
            ok = _verify_lint(conn)
        print('[v374 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v374 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if _table_exists(conn, 'cases'):
            count = conn.execute(
                'SELECT COUNT(*) FROM cases WHERE case_type_code = ?',
                (CASE_TYPE['code'],)).fetchone()[0]
            if count:
                print('[v374 rollback] REFUSED: cases 有 %d 行引用本迁移类型' % count)
                return False
        conn.execute('BEGIN IMMEDIATE')
        for code in CASE_TYPE_CODES:
            conn.execute('DELETE FROM case_types WHERE tenant_id=1 AND code=?',
                         (code,))
        conn.commit()
        print('[v374 rollback] 已删除 1 个案例类型')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v374 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)
    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    if '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    if not migrate(db):
        sys.exit(1)
    sys.exit(0 if verify(db) else 1)
