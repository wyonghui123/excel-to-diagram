# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移对 case_types(QUALITY).allowed_action_codes 做幂等校验/差异回填。
"""v642 — 质量议题动作码单源同步（P2-3 / SS-Q09）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §11.4
范围（零 DDL，数据行对齐，幂等）:
  · 以 quality_decision.FAIL_DISPOSITIONS 为唯一动作码常量源；
  · 校验存量 case_types(code='QUALITY').allowed_action_codes 是否与常量逐项一致，
    有差异时打印差量并回填为常量值（不静默改语义：差量显式打印）；
  · 不改历史 v344 种子定义。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Dict, List, Optional

from meta.services.quality_decision import FAIL_DISPOSITIONS

CASE_TYPE_CODE = 'QUALITY'
EXPECTED_ACTION_CODES: List[str] = list(FAIL_DISPOSITIONS)

_REQUIRED_TABLES = ('case_types',)


def requires_tables() -> list:
    return list(_REQUIRED_TABLES)


def prerequisites() -> list:
    return ['v344__quality_inspection_seed.py']


def _parse_codes(raw) -> List[str]:
    if raw in (None, ''):
        return []
    if isinstance(raw, (list, tuple)):
        return [str(code) for code in raw]
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return []
    return [str(code) for code in data] if isinstance(data, list) else []


def _current_codes(conn) -> Optional[List[str]]:
    row = conn.execute(
        'SELECT allowed_action_codes FROM case_types WHERE code=?',
        (CASE_TYPE_CODE,)).fetchone()
    if row is None:
        return None
    return _parse_codes(row[0])


def _apply(conn) -> Dict[str, object]:
    current = _current_codes(conn)
    if current is None:
        raise RuntimeError('缺少 case_types(code=%s) 行，请先执行 v344' % CASE_TYPE_CODE)
    if current == EXPECTED_ACTION_CODES:
        print('[v642] case_types(%s) 动作码已对齐: %s'
              % (CASE_TYPE_CODE, EXPECTED_ACTION_CODES))
        return {'changed': False, 'before': current, 'after': current}
    print('[v642] 差量告警: case_types(%s).allowed_action_codes %s -> %s'
          % (CASE_TYPE_CODE, current, EXPECTED_ACTION_CODES))
    conn.execute(
        'UPDATE case_types SET allowed_action_codes=? WHERE code=?',
        (json.dumps(EXPECTED_ACTION_CODES, ensure_ascii=False), CASE_TYPE_CODE))
    return {'changed': True, 'before': current, 'after': EXPECTED_ACTION_CODES}


def migrate_conn(conn) -> bool:
    result = _apply(conn)
    print('[v642] 完成（changed=%s）' % result['changed'])
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v642] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        migrate_conn(conn)
        conn.commit()
        return True
    except Exception as error:
        conn.rollback()
        print('[v642] 失败: %s' % error)
        raise
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    current = _current_codes(conn)
    if current is None:
        print('[v642 verify] FAIL: 缺少 case_types(%s)' % CASE_TYPE_CODE)
        return False
    if current != EXPECTED_ACTION_CODES:
        print('[v642 verify] FAIL: 动作码不一致 %s != %s'
              % (current, EXPECTED_ACTION_CODES))
        return False
    print('[v642 verify] PASS')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v642 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path))
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    """数据对齐迁移无可逆旧值（常量即规范值）；回滚保持规范值并返回成功。"""
    print('[v642 rollback] 动作码对齐为规范值，无需回退（no-op）')
    return True


def rollback(db_path) -> bool:
    """数据对齐迁移无可逆旧值（常量即规范值）；回滚保持规范值并返回成功。"""
    print('[v642 rollback] 动作码对齐为规范值，无需回退（no-op）')
    return Path(db_path).exists()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    try:
        _apply(conn)
        return True
    except Exception as error:
        print('[v642 pg] 失败: %s' % error)
        return False


downgrade = rollback
