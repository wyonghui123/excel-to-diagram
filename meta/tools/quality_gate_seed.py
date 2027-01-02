# -*- coding: utf-8 -*-
"""质量门禁初始化种子校验/幂等应用 CLI（L23 23.8/23.9）。

业务主数据确认后，用本工具校验清单并生成/应用幂等 SQL；默认只做
dry-run 校验与计划输出，``--apply`` 要求清单 ``status: confirmed`` 且目标表
已存在（category/site 表缺失属于跨域前置缺口，会明确阻断）。

用法::

    python -m meta.tools.quality_gate_seed --input meta/config/quality_gate_seed.template.yaml --json
    python -m meta.tools.quality_gate_seed --input seed.yaml --db /tmp/meta.db --apply --json

口径：
  · 供应商资质真源归供应商域，``supplier_qualification`` 仅供初始化/夹具投影；
  · 校准规格/记录规则复用 ``equipment_calibration_service`` 常量，不复制第二套值域；
  · 不做自动放行/审批，不修改默认关闭的门禁开关。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from meta.services import equipment_calibration_service as eq
from meta.tools import masterdata_common as common

TOOL = 'quality_gate_seed'

_TABLE_SECTIONS: Tuple[Tuple[str, str], ...] = (
    ('categories', 'category'),
    ('sites', 'site'),
    ('supplier_qualifications', 'supplier_qualification'),
    ('party_relations', 'party_relations'),
    ('equipment', 'equipment'),
    ('equipment_calibration_specs', 'equipment_calibration_specs'),
    ('equipment_calibrations', 'equipment_calibrations'),
)


def _issue(rule_id: str, message: str, *, field: str = '',
           fix_hint: str = '') -> Dict[str, Any]:
    return common.make_issue(
        rule_id, message, field=field,
        fix_hint=fix_hint or '修正初始化清单后重新校验',
        spec_ref='spec-quality-master-data-2026-12-20 §12 / L23 23.8-23.9')


def _parse_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value is None or value == '':
        return None
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def _validate_rows(manifest: Mapping[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, List[Dict[str, Any]]]]:
    issues: List[Dict[str, Any]] = []
    sections: Dict[str, List[Dict[str, Any]]] = {}
    for section, _table in _TABLE_SECTIONS:
        rows = manifest.get(section)
        if rows is None:
            rows = []
        if not isinstance(rows, list) or any(not isinstance(r, Mapping) for r in rows):
            issues.append(_issue('SEED-STRUCT', '%s 必须是对象列表' % section,
                                 field=section))
            rows = []
        sections[section] = [dict(r) for r in rows]

    if not any(sections.values()):
        issues.append(_issue('SEED-EMPTY', '初始化清单没有任何数据行',
                             fix_hint='至少提供需要初始化的主数据行或删除该清单'))

    for index, row in enumerate(sections['categories']):
        if not str(row.get('code') or '').strip() or not str(row.get('name') or '').strip():
            issues.append(_issue('SEED-CATEGORY', 'category 行缺 code/name',
                                 field='categories[%d]' % index))
    for index, row in enumerate(sections['sites']):
        if not str(row.get('code') or '').strip() or not str(row.get('name') or '').strip():
            issues.append(_issue('SEED-SITE', 'site 行缺 code/name',
                                 field='sites[%d]' % index))

    for index, row in enumerate(sections['supplier_qualifications']):
        field = 'supplier_qualifications[%d]' % index
        for key in ('relation_id', 'category_id', 'org_id', 'site_id',
                    'decision', 'status', 'valid_from', 'valid_to'):
            if row.get(key) in (None, ''):
                issues.append(_issue('SEED-QUALIFICATION', '供应商资质行缺 %s' % key,
                                     field=field))
        start = _parse_date(row.get('valid_from'))
        end = _parse_date(row.get('valid_to'))
        if row.get('valid_from') not in (None, '') and start is None:
            issues.append(_issue('SEED-QUALIFICATION', 'valid_from 不是合法日期',
                                 field=field))
        if row.get('valid_to') not in (None, '') and end is None:
            issues.append(_issue('SEED-QUALIFICATION', 'valid_to 不是合法日期',
                                 field=field))
        if start and end and end < start:
            issues.append(_issue('SEED-QUALIFICATION',
                                 'valid_to 不能早于 valid_from', field=field))

    for index, row in enumerate(sections['party_relations']):
        field = 'party_relations[%d]' % index
        if str(row.get('role') or '') != 'vendor':
            issues.append(_issue('SEED-VENDOR', '供应商往来关系 role 必须为 vendor',
                                 field=field))
        if row.get('party1_id') in (None, '') and row.get('party2_id') in (None, ''):
            issues.append(_issue('SEED-VENDOR', 'vendor 往来关系缺 party 标识',
                                 field=field))

    seen_equipment = set()
    for index, row in enumerate(sections['equipment']):
        field = 'equipment[%d]' % index
        code = str(row.get('equipment_no') or '').strip()
        if not code:
            issues.append(_issue('SEED-EQUIPMENT', '设备行缺 equipment_no', field=field))
        elif code in seen_equipment:
            issues.append(_issue('SEED-EQUIPMENT', '设备编号重复: %s' % code,
                                 field=field))
        seen_equipment.add(code)
        if not str(row.get('equipment_kind') or '').strip():
            issues.append(_issue('SEED-EQUIPMENT', '设备行缺 equipment_kind', field=field))

    required_keys = set()
    for index, row in enumerate(sections['equipment_calibration_specs']):
        field = 'equipment_calibration_specs[%d]' % index
        has_eq = row.get('equipment_id') not in (None, '')
        has_kind = bool(str(row.get('equipment_kind') or '').strip())
        if has_eq == has_kind:
            issues.append(_issue(
                'SEED-SPEC-SCOPE', '校准规格 equipment_id 与 equipment_kind 必须二选一',
                field=field))
        try:
            cycle = int(row.get('cycle_value'))
            if cycle <= 0:
                raise ValueError
        except (TypeError, ValueError):
            issues.append(_issue('SEED-SPEC', 'cycle_value 必须为正整数', field=field))
        if str(row.get('cycle_unit') or '') not in eq.CYCLE_UNITS:
            issues.append(_issue('SEED-SPEC', 'cycle_unit 必须属于 %s'
                                 % (eq.CYCLE_UNITS,), field=field))
        status = str(row.get('status') or 'active')
        if status not in eq.SPEC_STATUSES:
            issues.append(_issue('SEED-SPEC', '未知规格状态: %s' % status, field=field))
        required = 1 if str(row.get('is_required', 1)).lower() in (
            '1', 'true', 'yes', 'on') else 0
        if status == 'active' and required:
            scope_key = (('eq', str(row.get('equipment_id')))
                         if has_eq else ('kind', str(row.get('equipment_kind')).strip()))
            if scope_key in required_keys:
                issues.append(_issue(
                    'SEED-SPEC-CONFLICT',
                    '同一设备/设备类型存在多条 active 强制校准规格: %s' % (scope_key,),
                    field=field))
            required_keys.add(scope_key)

    calibration_keys = set()
    for index, row in enumerate(sections['equipment_calibrations']):
        field = 'equipment_calibrations[%d]' % index
        if row.get('equipment_id') in (None, ''):
            issues.append(_issue('SEED-CALIBRATION', '校准记录缺 equipment_id',
                                 field=field))
        calibrated = _parse_date(row.get('calibrated_at'))
        due = _parse_date(row.get('next_due_at'))
        if calibrated is None or due is None:
            issues.append(_issue('SEED-CALIBRATION',
                                 '校准日期/下次到期日必须是合法日期', field=field))
        elif due <= calibrated:
            issues.append(_issue('SEED-CALIBRATION',
                                 'next_due_at 必须晚于 calibrated_at', field=field))
        if str(row.get('result') or '') not in eq.CALIBRATION_RESULTS:
            issues.append(_issue('SEED-CALIBRATION', 'result 必须属于 %s'
                                 % (eq.CALIBRATION_RESULTS,), field=field))
        if str(row.get('status') or 'active') not in eq.CALIBRATION_STATUSES:
            issues.append(_issue('SEED-CALIBRATION', '未知校准记录状态', field=field))
        if calibrated is not None and row.get('equipment_id') not in (None, ''):
            key = (str(row.get('equipment_id')), calibrated.isoformat())
            if key in calibration_keys:
                issues.append(_issue('SEED-CALIBRATION',
                                     '同一设备同日存在重复校准记录', field=field))
            calibration_keys.add(key)
    return issues, sections


def _tables_of(conn: sqlite3.Connection) -> set:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {str(r[0]) for r in rows}


def _insert_plan(conn: sqlite3.Connection, table: str,
                 rows: Sequence[Mapping[str, Any]]) -> Tuple[List[str], List[Any]]:
    """全列 NULL-safe 幂等插入：同值行已存在则不重复插入。"""
    columns = [c[1] for c in conn.execute(
        'PRAGMA table_info(%s)' % table).fetchall()]
    sqls: List[str] = []
    params: List[Any] = []
    for row in rows:
        keys = [k for k in row.keys() if k in columns]
        if not keys:
            raise ValueError('表 %s 没有可用列可写入: %s' % (table, list(row)))
        cols_sql = ', '.join('"%s"' % k for k in keys)
        values_sql = ', '.join('?' for _ in keys)
        conds = []
        where_params: List[Any] = []
        for k in keys:
            if row[k] is None:
                conds.append('"%s" IS NULL' % k)
            else:
                conds.append('"%s" = ?' % k)
                where_params.append(row[k])
        where_sql = ' AND '.join(conds)
        sql = (
            'INSERT INTO "%s" (%s) SELECT %s WHERE NOT EXISTS '
            '(SELECT 1 FROM "%s" WHERE %s)' % (
                table, cols_sql, values_sql, table, where_sql))
        sqls.append(sql)
        params.append([row[k] for k in keys] + where_params)
    return sqls, params


def run_seed(input_path: str, *, db_path: Optional[str] = None,
             apply: bool = False, conn=None) -> Dict[str, Any]:
    path = Path(input_path)
    if not path.exists():
        raise ValueError('初始化清单不存在: %s' % input_path)
    manifest = common.load_yaml_file(path)
    if not isinstance(manifest, Mapping):
        raise ValueError('初始化清单根节点必须是 mapping')
    issues, sections = _validate_rows(manifest)
    counts = {name: len(rows) for name, rows in sections.items()}
    result: Dict[str, Any] = {
        'tool': TOOL,
        'ok': not issues,
        'mode': 'apply' if apply else 'dry-run',
        'status': str(manifest.get('status') or 'draft'),
        'input': str(path),
        'counts': counts,
        'issues': issues,
        'missing_tables': [],
        'plan': [],
        'applied': {},
    }
    if apply and str(manifest.get('status') or '') != 'confirmed':
        result['ok'] = False
        result['issues'] = issues + [_issue(
            'SEED-NOT-CONFIRMED', '清单 status 必须为 confirmed 才允许应用',
            fix_hint='等待业务主数据 owner 确认后把 status 改为 confirmed')]
    if conn is None:
        if not db_path:
            if apply:
                result['ok'] = False
                result['issues'] = result['issues'] + [_issue(
                    'SEED-NO-DB', '--apply 必须提供 --db')]
            return result
        if not Path(db_path).exists():
            raise ValueError('数据库不存在: %s' % db_path)
        conn = sqlite3.connect(str(db_path))
        own_conn = True
    else:
        own_conn = False
    try:
        existing = _tables_of(conn)
        missing = [table for _section, table in _TABLE_SECTIONS
                   if sections[_section] and table not in existing]
        result['missing_tables'] = missing
        if apply and missing:
            result['ok'] = False
            result['issues'] = result['issues'] + [_issue(
                'SEED-TABLE-MISSING', '目标表不存在: %s' % ','.join(missing),
                fix_hint='先由对应域创建主数据表/投影表后再应用初始化种子')]
        for section, table in _TABLE_SECTIONS:
            rows = sections[section]
            if not rows or table not in existing:
                continue
            try:
                sqls, params = _insert_plan(conn, table, rows)
            except ValueError as exc:
                result['ok'] = False
                result['issues'] = result['issues'] + [_issue(
                    'SEED-COLUMN', str(exc), field=section)]
                continue
            result['plan'].append({
                'section': section, 'table': table,
                'rows': len(rows), 'statements': sqls,
            })
            if apply and result['ok']:
                inserted = 0
                with conn:
                    for sql, p in zip(sqls, params):
                        cur = conn.execute(sql, p)
                        inserted += max(int(cur.rowcount or 0), 0)
                result['applied'][table] = inserted
    finally:
        if own_conn:
            conn.close()
    return result


def main(argv: Optional[List[str]] = None, *, conn=None) -> int:
    parser = argparse.ArgumentParser(description='质量门禁初始化种子校验/幂等应用')
    parser.add_argument('--input', required=True, help='初始化清单 YAML 路径')
    parser.add_argument('--db', default=None, help='SQLite 数据库路径')
    parser.add_argument('--apply', action='store_true', help='确认后幂等写入')
    parser.add_argument('--json', action='store_true', help='JSON 输出')
    args = parser.parse_args(argv)
    try:
        result = run_seed(args.input, db_path=args.db, apply=args.apply, conn=conn)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({'ok': False, 'error': str(exc)},
                         ensure_ascii=False) if args.json else
              '[quality_gate_seed] error: %s' % exc)
        return 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print('[quality_gate_seed] ok=%s mode=%s counts=%s applied=%s' % (
            result.get('ok'), result.get('mode'),
            result.get('counts'), result.get('applied')))
        for issue in result.get('issues') or ():
            print('  - [%s] %s' % (issue.get('rule_id'), issue.get('message')))
    return 0 if result.get('ok') else 1


if __name__ == '__main__':
    sys.exit(main())
