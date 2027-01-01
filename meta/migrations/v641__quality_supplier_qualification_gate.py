# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移以数据种子方式补齐供应商资质门禁参数与例外放行权限（零 DDL）。
"""v641 — 质量供应商资质校验门禁（P2-2 / T-Q7a）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §11.1 / §11.5 P2-2
范围（零 DDL，数据行对齐，可重复执行）:
  1. 新增权限码 quality_plan:override_supplier_qualification（显式权限 11→12），
     仅授予当前已持有 quality_plan:approve 的权限集（系统管理员 `*` 通配天然覆盖）；
  2. 播种 4 个控制参数 defs/values（默认值唯一真源，服务只读注册表）：
     · quality.inspection.require_supplier_qualification  默认 false（开关关闭零回归）
     · quality.qualification.scope_map                    默认 {}（启用后 fail-closed）
     · quality.inspection.qualification_check_at          默认 approve（approve|receipt|both）
     · quality.inspection.qualification_block_mode        默认 block（block|warn）

回滚（rollback）：删除本迁移播种的参数 defs/values、权限授权与新权限行。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meta.core.tenancy import DEFAULT_TENANT_ID

OVERRIDE_PERMISSION = 'quality_plan:override_supplier_qualification'
APPROVE_PERMISSION = 'quality_plan:approve'

PERMISSIONS: Tuple[Tuple[str, str], ...] = (
    (OVERRIDE_PERMISSION, '检验计划-供应商资质例外放行'),
)

#: (code, name, value_type, default_value, description)
PARAM_DEFS: Tuple[Tuple[str, str, str, str, str], ...] = (
    ('quality.inspection.require_supplier_qualification', '启用供应商资质校验',
     'bool', 'false',
     '开关：true 时检验计划批准/收货建检需校验供应商资质；默认 false 行为不变'),
    ('quality.qualification.scope_map', '供应商资质作用域映射',
     'string', '{}',
     'JSON：{version, orgs, groups, sites, accept_conditional, allow_open_valid_to}；'
     '只在 resolve_qualification_scope 单点消费'),
    ('quality.inspection.qualification_check_at', '资质校验时点',
     'string', 'approve',
     'approve | receipt | both；默认 approve'),
    ('quality.inspection.qualification_block_mode', '收货资质失败处理模式',
     'string', 'block',
     'receipt 阶段失败处理：block（抛出阻断）| warn（仅记录 matched_reason/日志）'),
)

_REQUIRED_TABLES = (
    'permissions', 'permission_set_permissions',
    'control_parameter_defs', 'control_parameter_values',
)


def requires_tables() -> list:
    return list(_REQUIRED_TABLES)


def prerequisites() -> list:
    return ['v344__quality_inspection_seed.py',
            'v632__quality_master_data_alignment.py',
            'v635__quality_metadata_alignment.py']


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


def _approve_set_ids(conn) -> List[int]:
    rows = _rows(
        conn,
        'SELECT DISTINCT psp.permission_set_id '
        'FROM permission_set_permissions psp '
        'JOIN permissions p ON p.id=psp.permission_id '
        'WHERE p.code=? AND psp.granted=1', (APPROVE_PERMISSION,))
    return sorted(int(r[0]) for r in rows)


def _seed_permission(conn) -> Dict[str, Any]:
    for code, name in PERMISSIONS:
        if not _one(conn, 'SELECT 1 FROM permissions WHERE code=?', (code,)):
            conn.execute('INSERT INTO permissions (code, name) VALUES (?, ?)',
                         (code, name))
    row = _one(conn, 'SELECT id FROM permissions WHERE code=?', (OVERRIDE_PERMISSION,))
    permission_id = int(row[0])
    set_ids = _approve_set_ids(conn)
    if not set_ids:
        print('[v641] 跳过缺失 quality_plan:approve 授权的权限集')
    granted = 0
    for set_id in set_ids:
        existing = _one(
            conn,
            'SELECT id, granted FROM permission_set_permissions '
            'WHERE permission_set_id=? AND permission_id=?',
            (set_id, permission_id))
        if existing is None:
            conn.execute(
                'INSERT INTO permission_set_permissions '
                '(permission_set_id, permission_id, granted, created_at) '
                'VALUES (?, ?, 1, ?)', (set_id, permission_id, _now()))
            granted += 1
        elif int(existing[1] or 0) != 1:
            conn.execute(
                'UPDATE permission_set_permissions SET granted=1 WHERE id=?',
                (int(existing[0]),))
            granted += 1
    return {'permission_id': permission_id, 'sets': set_ids, 'granted': granted}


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
    perm = _seed_permission(conn)
    inserted = _seed_params(conn)
    return {'permission': perm, 'params': len(PARAM_DEFS), 'inserted_params': inserted}


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v641] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        result = _apply(conn)
        conn.commit()
        print('[v641] 完成: 权限=%s 授权集=%s 参数=%d（新增 %d）'
              % (OVERRIDE_PERMISSION, result['permission']['sets'],
                 result['params'], result['inserted_params']))
        return True
    except Exception as error:
        conn.rollback()
        print('[v641] 失败: %s' % error)
        raise
    finally:
        conn.close()


def _verify_conn(conn) -> bool:
    problems: List[str] = []
    for table in _REQUIRED_TABLES:
        if not _table_exists(conn, table):
            problems.append('缺表 %s' % table)
    if problems:
        print('[v641 verify] FAIL: %s' % '; '.join(problems))
        return False
    row = _one(conn, 'SELECT id FROM permissions WHERE code=?', (OVERRIDE_PERMISSION,))
    if not row:
        problems.append('缺权限行 %s' % OVERRIDE_PERMISSION)
    else:
        permission_id = int(row[0])
        approve_sets = set(_approve_set_ids(conn))
        if not approve_sets:
            problems.append('缺少 quality_plan:approve 授权集')
        granted_sets = {int(r[0]) for r in _rows(
            conn,
            'SELECT permission_set_id FROM permission_set_permissions '
            'WHERE permission_id=? AND granted=1', (permission_id,))}
        if not approve_sets <= granted_sets:
            problems.append('未授予 approve 权限集: %s'
                            % sorted(approve_sets - granted_sets))
        # 未持有 approve 的权限集不得持有例外放行
        all_sets = {int(r[0]) for r in _rows(
            conn, 'SELECT id FROM permission_sets')} if _table_exists(
                conn, 'permission_sets') else granted_sets
        stray = (all_sets - approve_sets) & granted_sets
        if stray:
            problems.append('例外放行权限授予了无 approve 的权限集: %s' % sorted(stray))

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
        print('[v641 verify] FAIL: %s' % '; '.join(problems))
        return False
    print('[v641 verify] PASS')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v641 verify] FAIL: DB 不存在')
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
    for code, _name in PERMISSIONS:
        row = _one(conn, 'SELECT id FROM permissions WHERE code=?', (code,))
        if not row:
            continue
        permission_id = int(row[0])
        conn.execute(
            'DELETE FROM permission_set_permissions WHERE permission_id=?',
            (permission_id,))
        conn.execute('DELETE FROM permissions WHERE id=?', (permission_id,))


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        _rollback_conn(conn)
        conn.commit()
        print('[v641 rollback] 完成（删除资质门禁参数与例外放行权限）')
        return True
    except Exception as error:
        conn.rollback()
        print('[v641 rollback] 失败: %s' % error)
        return False
    finally:
        conn.close()


def migrate_conn(conn) -> bool:
    """在已打开连接上执行资质门禁种子（双后端 / 测试复用，本函数负责提交）。"""
    _apply(conn)
    conn.commit()
    return True


def rollback_conn(conn) -> bool:
    _rollback_conn(conn)
    conn.commit()
    return True


def verify_conn(conn) -> bool:
    return _verify_conn(conn)


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    try:
        _apply(conn)
        return True
    except Exception as error:
        print('[v641 pg] 失败: %s' % error)
        return False


downgrade = rollback
