# -*- coding: utf-8 -*-
"""供应商品类闸门灰度脚本（T4-3）。

动作::

    # 1. warn 阶段未命中清单导出（CSV）
    python meta/scripts/supplier_category_gate_rollout.py report \
        --from 2026-12-01 --to 2026-12-05 --out gaps.csv

    # 2. 查看当前闸门模式
    python meta/scripts/supplier_category_gate_rollout.py status

    # 3. 切换闸门模式（写 control_parameter_values + audit_logs 留痕）
    python meta/scripts/supplier_category_gate_rollout.py switch-mode \
        --mode enforce --actor alice

灰度口径：
- ``report`` 只导出 ``gate_mode='warn' AND decision='deny'`` 的事件，
  即 warn 模式下「若切 enforce 会被拦截」的提交；
- ``switch-mode`` 幂等：目标模式与当前一致时不写库、不写审计；
- 每次实际切换都写入 ``audit_logs``（object_type=control_parameter，
  action=switch_gate_mode），保留 old_value / new_value / 操作人。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sqlite3
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from meta.core.db_path import get_meta_db_path  # noqa: E402
from meta.core.parameter_reader import read_parameter  # noqa: E402
from meta.scripts.import_supplier_category_launch import SqliteDS  # noqa: E402

GATE_MODE_PARAM = 'supplier.category.gate_mode'
EVENT_TABLE = 'vendor_category_authorization_events'
MODE_VALUES = ('off', 'warn', 'enforce')

GAP_COLUMNS = (
    'created_at', 'document_type', 'document_no', 'document_id',
    'document_line_id', 'item_id', 'vendor_relation_id',
    'supplier_category_id', 'reason_code', 'gate_mode', 'as_of', 'org_id',
)


class RolloutError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


# ----------------------------------------------------------------------
# 未命中清单
# ----------------------------------------------------------------------
def collect_gaps(ds: SqliteDS, date_from: Optional[str] = None,
                 date_to: Optional[str] = None) -> List[Dict[str, Any]]:
    """导出 warn 模式下被放行的拒绝结论（切 enforce 的预演清单）。"""
    sql = (
        'SELECT %s FROM %s '
        "WHERE gate_mode = 'warn' AND decision = 'deny' "
        '  AND (? IS NULL OR date(created_at) >= ?) '
        '  AND (? IS NULL OR date(created_at) <= ?) '
        'ORDER BY created_at, id' % (', '.join(GAP_COLUMNS), EVENT_TABLE))
    rows = ds.query(sql, [date_from, date_from, date_to, date_to])
    return [dict(row) for row in rows]


def summarize_gaps(rows: List[Dict[str, Any]]) -> Dict[str, int]:
    summary: Dict[str, int] = {}
    for row in rows:
        key = str(row.get('reason_code') or 'UNKNOWN')
        summary[key] = summary.get(key, 0) + 1
    return summary


def write_gaps_csv(rows: List[Dict[str, Any]], path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, 'w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(GAP_COLUMNS))
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key) for key in GAP_COLUMNS})
    return os.path.abspath(path)


# ----------------------------------------------------------------------
# 模式读取 / 切换
# ----------------------------------------------------------------------
def current_mode(ds: SqliteDS) -> str:
    value = read_parameter(ds, GATE_MODE_PARAM, 'warn')
    text = str(value or '').strip()
    return text if text in MODE_VALUES else 'warn'


def _param_def(ds: SqliteDS) -> Dict[str, Any]:
    rows = ds.query(
        'SELECT id, code, default_value FROM control_parameter_defs '
        'WHERE code = ?', [GATE_MODE_PARAM])
    if not rows:
        raise RolloutError(
            'SUPPLIER_CATEGORY_PARAM_MISSING',
            '控制参数 %s 未定义，请先执行 v471 迁移' % GATE_MODE_PARAM)
    return dict(rows[0])


def _global_value(ds: SqliteDS, param_id: int) -> Optional[Dict[str, Any]]:
    rows = ds.query(
        'SELECT id, value FROM control_parameter_values '
        'WHERE control_parameter_id = ? AND status = ? '
        '  AND org_id IS NULL AND document_type_id IS NULL '
        '  AND line_type_id IS NULL AND item_group_id IS NULL '
        'ORDER BY id DESC LIMIT 1', [param_id, 'active'])
    return dict(rows[0]) if rows else None


def switch_mode(ds: SqliteDS, mode: str, *, actor: str = 'system',
                dry_run: bool = False) -> Dict[str, Any]:
    """把全局闸门模式切到目标值；实际变更写审计。"""
    mode = (mode or '').strip()
    if mode not in MODE_VALUES:
        raise RolloutError(
            'SUPPLIER_CATEGORY_GATE_MODE_INVALID',
            'mode 仅支持 off / warn / enforce: %r' % mode)
    param = _param_def(ds)
    existing = _global_value(ds, int(param['id']))
    old = (existing or {}).get('value')
    if old is None:
        old = str(param.get('default_value') or 'warn')
    if old == mode:
        return {'changed': False, 'old': old, 'new': mode,
                'param_id': int(param['id']), 'value_id': None,
                'audit_id': None, 'dry_run': dry_run}

    value_id = None
    audit_id = None
    if not dry_run:
        if existing:
            value_id = int(existing['id'])
            ds.execute(
                'UPDATE control_parameter_values SET value = ?, description = ? '
                'WHERE id = ?',
                [mode, 'supplier category rollout by %s @ %s' % (actor, _now()),
                 value_id])
        else:
            cursor = ds.execute(
                'INSERT INTO control_parameter_values '
                '(control_parameter_id, specificity_rank, value, status, '
                ' description, created_at, tenant_id) '
                'VALUES (?, 100, ?, ?, ?, ?, 1)',
                [int(param['id']), mode, 'active',
                 'supplier category rollout by %s @ %s' % (actor, _now()),
                 _now()])
            value_id = getattr(cursor, 'lastrowid', None)
        cursor = ds.execute(
            'INSERT INTO audit_logs '
            '(log_category, log_level, object_type, object_id, action, '
            ' field_name, old_value, new_value, user_name, reason_code, '
            ' created_at, status) '
            "VALUES ('config', 'INFO', 'control_parameter', ?, "
            "        'switch_gate_mode', 'value', ?, ?, ?, "
            "        'supplier_category_rollout', ?, 'written')",
            [int(param['id']), str(old), mode, str(actor), _now()])
        audit_id = getattr(cursor, 'lastrowid', None)

    return {'changed': True, 'old': old, 'new': mode,
            'param_id': int(param['id']), 'value_id': value_id,
            'audit_id': audit_id, 'dry_run': dry_run}


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------
def _open_ds(db_path: str):
    conn = sqlite3.connect(db_path)
    return conn, SqliteDS(conn)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='供应商品类闸门灰度工具')
    parser.add_argument('--db', default=get_meta_db_path(),
                        help='SQLite 库路径（默认 meta/architecture.db）')
    sub = parser.add_subparsers(dest='command', required=True)

    report = sub.add_parser('report', help='导出 warn 模式未命中清单')
    report.add_argument('--from', dest='date_from', default=None)
    report.add_argument('--to', dest='date_to', default=None)
    report.add_argument('--out', default='supplier_category_gate_gaps.csv')

    sub.add_parser('status', help='查看当前闸门模式')

    switch = sub.add_parser('switch-mode', help='切换闸门模式并留痕')
    switch.add_argument('--mode', required=True)
    switch.add_argument('--actor', default='system')
    switch.add_argument('--dry-run', action='store_true')

    args = parser.parse_args(argv)
    conn, ds = _open_ds(args.db)
    try:
        if args.command == 'status':
            print(json.dumps({'mode': current_mode(ds)}, ensure_ascii=False))
            return 0
        if args.command == 'report':
            rows = collect_gaps(ds, args.date_from, args.date_to)
            path = write_gaps_csv(rows, args.out)
            print('gaps=%d out=%s' % (len(rows), path))
            print(json.dumps(summarize_gaps(rows), ensure_ascii=False))
            return 0
        result = switch_mode(ds, args.mode, actor=args.actor,
                             dry_run=args.dry_run)
        if args.dry_run:
            conn.rollback()
        else:
            conn.commit()
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except RolloutError as error:
        conn.rollback()
        print('[FAILED] %s: %s' % (error.code, error))
        return 2
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    sys.exit(main())