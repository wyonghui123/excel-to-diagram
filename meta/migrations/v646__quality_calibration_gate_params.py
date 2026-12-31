# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移以数据种子方式补齐设备校准门禁控制参数（零 DDL）。
"""v646 — 设备校准门禁控制参数种子（P2-4b / T-Q7b）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §11.2 P2-4b
范围（零 DDL，数据行对齐，可重复执行）:
  播种 5 个控制参数 defs/values（默认值唯一真源，服务只读注册表）：
    · quality.inspection.require_equipment_calibration  默认 false（开关关闭零回归）
    · quality.inspection.calibration_block_mode         默认 block（block|warn）
    · quality.inspection.calibration_gate_target        默认 instrument
      （instrument|equipment|both|none）
    · quality.inspection.calibration_require_spec       默认 true
    · quality.calibration.instrument_kinds              默认 INSPECTION
      （逗号分隔，值必须 ∈ equipment_kind UD 枚举值域）

回滚（rollback）：删除本迁移播种的 5 组参数 defs/values。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meta.core.tenancy import DEFAULT_TENANT_ID

#: (code, name, value_type, default_value, description)
PARAM_DEFS: Tuple[Tuple[str, str, str, str, str], ...] = (
    ('quality.inspection.require_equipment_calibration', '启用设备校准门禁',
     'bool', 'false',
     '开关：true 时检验计划保存/批准与建检需校验检验仪器/设备校准有效；默认 false 行为不变'),
    ('quality.inspection.calibration_block_mode', '校准门禁失败处理模式',
     'string', 'block',
     '建检阶段失败处理：block（409 阻断）| warn（仅告警并写审计日志）'),
    ('quality.inspection.calibration_gate_target', '校准门禁校验目标',
     'string', 'instrument',
     'instrument | equipment | both | none；默认 instrument（检验用仪器）'),
    ('quality.inspection.calibration_require_spec', '无校准规格时是否强制',
     'bool', 'true',
     'true=fail-closed（无生效规格且无有效记录报 SPEC_MISSING）；false=仅校验记录'),
    ('quality.calibration.instrument_kinds', '检验仪器设备类型白名单',
     'string', 'INSPECTION',
     '逗号分隔，值必须 ∈ equipment_kind UD 枚举值域；默认 INSPECTION（检测设备）'),
)

_REQUIRED_TABLES = ('control_parameter_defs', 'control_parameter_values')


def requires_tables() -> list:
    return list(_REQUIRED_TABLES)


def prerequisites() -> list:
    return ['v344__quality_inspection_seed.py',
            'v643__quality_calibration_tables.py']


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat(' ')


def _table_exists(conn, table: str) -> bool:
    checker = getattr(conn, 'schema_has_table', None)
    if callable(checker):
        return bool(checker(table))
    from meta.migrations._migration_schema import has_table
    return has_table(conn, table)


def _table_columns(conn, table: str) -> set:
    try:
        checker = getattr(conn, 'schema_table_columns', None)
        if callable(checker):
            return set(checker(table))
        from meta.migrations._migration_schema import table_columns
        return set(table_columns(conn, table))
    except Exception:  # noqa: BLE001
        return set()


def _rows(conn, sql: str, params: Sequence[Any] = ()) -> List[tuple]:
    cur = conn.execute(sql, tuple(params))
    return list(cur.fetchall() or [])


def _one(conn, sql: str, params: Sequence[Any] = ()) -> Optional[tuple]:
    rows = _rows(conn, sql, params)
    return rows[0] if rows else None


def _seed_params(conn) -> int:
    def_cols = _table_columns(conn, 'control_parameter_defs')
    val_cols = _table_columns(conn, 'control_parameter_values')
    has_tenant_def = 'tenant_id' in def_cols
    has_tenant_val = 'tenant_id' in val_cols
    inserted = 0
    for code, name, value_type, default_value, desc in PARAM_DEFS:
        if has_tenant_def:
            row = _one(conn,
                       'SELECT id FROM control_parameter_defs WHERE tenant_id=? AND code=?',
                       (DEFAULT_TENANT_ID, code))
        else:
            row = _one(conn, 'SELECT id FROM control_parameter_defs WHERE code=?', (code,))
        if row:
            param_id = int(row[0])
        else:
            payload = {
                'code': code, 'name': name, 'domain': 'inventory',
                'value_type': value_type, 'enum_type_id': None,
                'default_value': default_value, 'description': desc,
                'status': 'active', 'created_at': _now(),
            }
            if has_tenant_def:
                payload['tenant_id'] = DEFAULT_TENANT_ID
            keys = [k for k in payload if k in def_cols]
            conn.execute(
                'INSERT INTO control_parameter_defs (%s) VALUES (%s)'
                % (', '.join(keys), ', '.join('?' for _ in keys)),
                [payload[k] for k in keys])
            row = _one(conn, 'SELECT id FROM control_parameter_defs WHERE code=?',
                       (code,))
            param_id = int(row[0])
            inserted += 1

        value_row = _one(
            conn,
            'SELECT id FROM control_parameter_values WHERE control_parameter_id=? '
            'AND org_id IS NULL AND document_type_id IS NULL '
            'AND line_type_id IS NULL AND item_group_id IS NULL',
            (param_id,))
        if value_row:
            continue
        vp = {
            'control_parameter_id': param_id,
            'org_id': None, 'document_type_id': None,
            'line_type_id': None, 'item_group_id': None,
            'specificity_rank': 100, 'value': default_value,
            'status': 'active', 'created_at': _now(),
        }
        if has_tenant_val:
            vp['tenant_id'] = DEFAULT_TENANT_ID
        vkeys = [k for k in vp if k in val_cols]
        conn.execute(
            'INSERT INTO control_parameter_values (%s) VALUES (%s)'
            % (', '.join(vkeys), ', '.join('?' for _ in vkeys)),
            [vp[k] for k in vkeys])
    return inserted


def _apply(conn) -> Dict[str, Any]:
    missing = [t for t in _REQUIRED_TABLES if not _table_exists(conn, t)]
    if missing:
        raise RuntimeError('缺少前置表: %s' % ', '.join(missing))
    inserted = _seed_params(conn)
    return {'params': len(PARAM_DEFS), 'inserted_params': inserted}


def migrate_conn(conn) -> bool:
    """在已打开连接上播种（事务由调用方控制）。"""
    result = _apply(conn)
    print('[v646] 完成: 参数=%d（新增 %d）'
          % (result['params'], result['inserted_params']))
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v646] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        migrate_conn(conn)
        conn.commit()
        return True
    except Exception as error:
        conn.rollback()
        print('[v646] 失败: %s' % error)
        raise
    finally:
        conn.close()


def _verify_conn(conn) -> bool:
    problems: List[str] = []
    for table in _REQUIRED_TABLES:
        if not _table_exists(conn, table):
            problems.append('缺表 %s' % table)
    if problems:
        print('[v646 verify] FAIL: %s' % '; '.join(problems))
        return False
    for code, _name, _vtype, default_value, _desc in PARAM_DEFS:
        row = _one(conn, 'SELECT id, default_value, status FROM control_parameter_defs '
                         'WHERE code=?', (code,))
        if not row:
            problems.append('缺参数定义 %s' % code)
            continue
        if str(row[1]) != default_value or row[2] != 'active':
            problems.append('参数默认值/状态不符 %s -> %s/%s'
                            % (code, row[1], row[2]))
        value_row = _one(
            conn,
            'SELECT value, status FROM control_parameter_values '
            'WHERE control_parameter_id=? AND org_id IS NULL '
            'AND document_type_id IS NULL AND line_type_id IS NULL '
            'AND item_group_id IS NULL', (int(row[0]),))
        if not value_row:
            problems.append('缺参数全局取值 %s' % code)
        elif str(value_row[0]) != default_value or value_row[1] != 'active':
            problems.append('参数取值不符 %s -> %s/%s'
                            % (code, value_row[0], value_row[1]))
    if problems:
        print('[v646 verify] FAIL: %s' % '; '.join(problems))
        return False
    print('[v646 verify] PASS')
    return True


def verify_conn(conn) -> bool:
    return _verify_conn(conn)


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v646 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path))
    try:
        return _verify_conn(conn)
    finally:
        conn.close()


def _rollback_conn(conn) -> None:
    for code, *_rest in PARAM_DEFS:
        row = _one(conn, 'SELECT id FROM control_parameter_defs WHERE code=?', (code,))
        if not row:
            continue
        param_id = int(row[0])
        conn.execute('DELETE FROM control_parameter_values WHERE control_parameter_id=?',
                     (param_id,))
        conn.execute('DELETE FROM control_parameter_defs WHERE id=?', (param_id,))


def rollback_conn(conn) -> bool:
    """在已打开连接上回滚（事务由调用方控制）。"""
    _rollback_conn(conn)
    print('[v646 rollback] 完成（删除设备校准门禁参数）')
    return True


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        rollback_conn(conn)
        conn.commit()
        return True
    except Exception as error:
        conn.rollback()
        print('[v646 rollback] 失败: %s' % error)
        return False
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    try:
        _apply(conn)
        return True
    except Exception as error:
        print('[v646 pg] 失败: %s' % error)
        return False


downgrade = rollback
