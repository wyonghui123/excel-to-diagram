# -*- coding: utf-8 -*-
"""费控 YAML `seeds.*` → 运行库幂等同步工具（EX-02/05/08）。

设计期唯一声明源 = `meta/schemas/expense_*.yaml` 的 `seeds` 段。
本工具只做投影（permissions / control_parameters / menus / approval），
不反向写 YAML；重复执行幂等。与 `seed_declaration.verify` 成对使用。

用法:
    python meta/tools/sync_expense_seeds.py --db <path/to/app.db>
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List

from meta.core.seed_declaration import load_declarations


def _decls_for_expense() -> List[Any]:
    declarations = load_declarations()
    return [decl for bo, decl in sorted(declarations.items())
            if bo.startswith('expense_') or decl.source.startswith('expense_')]


def _columns(conn, table: str) -> set:
    try:
        return {row[1] for row in conn.execute(
            'PRAGMA table_info(%s)' % table).fetchall()}
    except sqlite3.Error:
        return set()


def _table_exists(conn, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone() is not None


def _sync_permissions(conn, decls) -> None:
    if not _table_exists(conn, 'permissions'):
        return
    for decl in decls:
        for code in decl.permissions:
            if conn.execute('SELECT 1 FROM permissions WHERE code=?', (code,)).fetchone():
                continue
            conn.execute('INSERT INTO permissions (code, name) VALUES (?, ?)',
                         (code, code))


def _sync_control_parameters(conn, decls) -> None:
    if not _table_exists(conn, 'control_parameter_defs'):
        return
    cols = _columns(conn, 'control_parameter_defs')
    for decl in decls:
        for item in decl.control_parameters:
            code = item.get('code')
            if not code:
                continue
            row = conn.execute(
                'SELECT id FROM control_parameter_defs WHERE code=? ORDER BY id LIMIT 1',
                (code,)).fetchone()
            values: Dict[str, Any] = {
                'name': item.get('name') or code,
                'domain': item.get('domain') or 'finance',
                'target_bo': decl.bo,
                'value_type': item.get('value_type'),
                'default_value': item.get('default_value'),
                'description': item.get('description'),
                'status': 'active',
            }
            if item.get('default_value') is None:
                values.pop('default_value')
            if item.get('value_type') is None:
                values.pop('value_type')
            if item.get('description') is None:
                values.pop('description')
            update = {k: v for k, v in values.items()
                      if k in cols and v is not None}
            if row:
                if update:
                    conn.execute(
                        'UPDATE control_parameter_defs SET %s WHERE id=?'
                        % ', '.join('%s=?' % k for k in update),
                        list(update.values()) + [row[0]])
            else:
                payload = dict(update, code=code)
                if 'tenant_id' in cols and 'tenant_id' not in payload:
                    payload['tenant_id'] = 1
                keys = [k for k in payload if k in cols]
                conn.execute(
                    'INSERT INTO control_parameter_defs (%s) VALUES (%s)'
                    % (', '.join(keys), ', '.join('?' for _ in keys)),
                    [payload[k] for k in keys])


def _sync_menus(conn, decls) -> None:
    if not _table_exists(conn, 'menus'):
        return
    from meta.migrations._seed_helper import ensure_menu
    menus: List[Dict[str, Any]] = []
    for decl in decls:
        for item in decl.menus:
            row = dict(item)
            for key in ('required_permissions', 'object_types'):
                value = row.get(key)
                if isinstance(value, (list, tuple, dict)):
                    row[key] = json.dumps(value, ensure_ascii=False)
            if not row.get('required_permissions'):
                row['required_permissions'] = '[]'
            if not row.get('object_types'):
                row['object_types'] = '[]'
            menus.append(row)
    if menus:
        ensure_menu(conn, menus, group_code='finance-resource-master')


def _approval_values(cond: Dict[str, Any]):
    if cond.get('value_text') is not None:
        return cond['value_text'], None, None
    if cond.get('value_number') is not None:
        return None, cond['value_number'], None
    value_json = cond.get('value_json')
    if isinstance(value_json, (dict, list)):
        value_json = json.dumps(value_json, ensure_ascii=False)
    if value_json is not None:
        return None, None, value_json
    return None, None, None


def _sync_approvals(conn, decls) -> None:
    tables = ('approval_policies', 'approval_policy_conditions',
              'approval_policy_steps')
    if not all(_table_exists(conn, table) for table in tables):
        return
    step_cols = _columns(conn, 'approval_policy_steps')
    for decl in decls:
        for item in decl.approval:
            code = item.get('code')
            if not code:
                continue
            row = conn.execute('SELECT id FROM approval_policies WHERE code=?',
                               (code,)).fetchone()
            if row:
                policy_id = int(row[0])
            else:
                cur = conn.execute(
                    'INSERT INTO approval_policies (code, name, scope_bo, '
                    'trigger_action, priority, status, description, created_at) '
                    "VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))",
                    (code, item.get('name') or code, decl.bo,
                     item.get('trigger_action') or 'submit',
                     int(item.get('priority') or 100),
                     item.get('status') or 'active',
                     item.get('description') or ''))
                policy_id = int(cur.lastrowid)
            for index, cond in enumerate(item.get('conditions') or (), 1):
                group_no = int(cond.get('group_no') or 1)
                field_id = cond.get('field_id') or cond.get('field') or ''
                operator = cond.get('operator') or '='
                value_text, value_number, value_json = _approval_values(cond)
                exists = conn.execute(
                    'SELECT 1 FROM approval_policy_conditions WHERE policy_id=? '
                    'AND group_no=? AND field_id=? AND operator=? '
                    "AND COALESCE(value_text,'')=COALESCE(?,'') "
                    'AND COALESCE(value_number,-1)=COALESCE(?,-1) '
                    "AND COALESCE(value_json,'')=COALESCE(?,'')",
                    (policy_id, group_no, field_id, operator,
                     value_text, value_number, value_json)).fetchone()
                if exists:
                    continue
                conn.execute(
                    'INSERT INTO approval_policy_conditions (policy_id, group_no, '
                    'logic, field_id, operator, value_text, value_number, '
                    'value_json, created_at) '
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))",
                    (policy_id, group_no, cond.get('logic') or 'and', field_id,
                     operator, value_text, value_number, value_json))
            for index, step in enumerate(item.get('steps') or (), 1):
                step_no = int(step.get('step_no') or index)
                row = conn.execute(
                    'SELECT id FROM approval_policy_steps WHERE policy_id=? '
                    'AND step_no=?', (policy_id, step_no)).fetchone()
                payload = {
                    'policy_id': policy_id,
                    'step_no': step_no,
                    'stage_no': int(step.get('stage_no') or 1),
                    'approver_type': step.get('approver_type') or 'role',
                    'approver_ref': step.get('approver_ref') or '',
                    'approve_mode': step.get('approve_mode') or 'any',
                    'action_type': step.get('action_type') or 'approve',
                    'routing_json': (
                        json.dumps(step.get('routing_json'), ensure_ascii=False,
                                   sort_keys=True)
                        if isinstance(step.get('routing_json'), (dict, list))
                        else step.get('routing_json')),
                    'sla_hours': (int(step['sla_hours'])
                                  if step.get('sla_hours') is not None else None),
                }
                payload = {k: v for k, v in payload.items()
                           if k in step_cols and not (k == 'routing_json' and v is None)}
                if row:
                    update = {k: v for k, v in payload.items()
                              if k not in ('policy_id', 'step_no')}
                    if update:
                        conn.execute(
                            'UPDATE approval_policy_steps SET %s WHERE id=?'
                            % ', '.join('%s=?' % k for k in update),
                            list(update.values()) + [row[0]])
                else:
                    keys = list(payload)
                    conn.execute(
                        'INSERT INTO approval_policy_steps (%s, created_at) '
                        "VALUES (%s, datetime('now'))"
                        % (', '.join(keys), ', '.join('?' for _ in keys)),
                        [payload[k] for k in keys])


def sync_database_conn(conn) -> bool:
    try:
        decls = _decls_for_expense()
        _sync_permissions(conn, decls)
        _sync_control_parameters(conn, decls)
        _sync_menus(conn, decls)
        _sync_approvals(conn, decls)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def sync_database(db_path: str) -> bool:
    conn = sqlite3.connect(str(db_path))
    try:
        return sync_database_conn(conn)
    finally:
        conn.close()


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', required=True)
    args = parser.parse_args(argv)
    sync_database(args.db)
    print('[sync_expense_seeds] done: %s' % args.db)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
