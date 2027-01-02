# -*- coding: utf-8 -*-
"""DocFlow 平台默认规则声明目录 seed / check 工具（L25 S1）。

用法::

    python -m meta.tools.doc_flow_rule_seed --check --json
    python -m meta.tools.doc_flow_rule_seed --apply --json
    python -m meta.tools.doc_flow_rule_seed --apply --sync --json

口径:
  · 真源 = meta/config/doc_flow_rules/*.yaml（规范化/校验归 ``doc_conversion_contract``）；
  · 默认 ``--apply`` 只补缺失规则，不覆盖已有平台规则；``--sync`` 才显式同步声明字段
    （仍不覆盖运行态 status，不触碰 tenant_id>0 租户覆盖）；
  · 复用既有种子契约语义：check/dry-run 先算差异、apply 幂等、覆盖需显式 --sync；
  · 规则级 revision/审计在 S4 接线，本工具不新造账本；
  · 退出码：0 一致/已收敛；1 有漂移/缺失；2 配置或运行错误。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from meta.core.doc_conversion_contract import (
    DocConversionConfigError,
    load_declared_rule_catalog,
    normalize_rule_declaration,
    rule_content_hash,
)
from meta.core.doc_flow_rule_store import (
    RULE_COLUMNS,
    ensure_doc_flow_rule_table,
    upsert_rules,
)

TOOL = 'doc_flow_rule_seed'


def _issue(rule_id: str, code: str, message: str, *,
           field: str = '', fix_hint: str = '') -> Dict[str, Any]:
    return {
        'rule_id': rule_id,
        'code': code,
        'field': field,
        'message': message,
        'fix_hint': fix_hint or '运行 --check 查看差异；确认后使用 --sync 显式同步',
    }


def _table_exists(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='doc_flow_rule'"
    ).fetchone()
    return bool(row)


def _load_platform_rules(conn: sqlite3.Connection) -> Dict[str, Dict[str, Any]]:
    rows = conn.execute(
        "SELECT {0} FROM doc_flow_rule WHERE tenant_id = 0 ORDER BY rule_id".format(
            ', '.join(RULE_COLUMNS))
    ).fetchall()
    result: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        raw = dict(zip(RULE_COLUMNS, row))
        result[str(raw.get('rule_id'))] = raw
    return result


def _declaration_diff(declared: Dict[str, Any],
                      stored: Dict[str, Any]) -> List[str]:
    left = normalize_rule_declaration(declared)
    right = normalize_rule_declaration(stored)
    return sorted(key for key in left if left.get(key) != right.get(key))


def run_seed(catalog_path: Optional[str] = None, *,
             db_path: Optional[str] = None,
             apply: bool = False,
             sync: bool = False,
             conn=None) -> Dict[str, Any]:
    catalog = load_declared_rule_catalog(catalog_path)
    declared_by_id = {rule['rule_id']: rule for rule in catalog}
    if sync and not apply:
        raise ValueError('--sync 必须与 --apply 同时使用（默认 apply 不覆盖已有规则）')
    if conn is None:
        target_db = Path(db_path) if db_path else Path(_default_db_path())
        if not target_db.exists():
            raise ValueError('数据库不存在: %s' % target_db)
        conn = sqlite3.connect(str(target_db))
        own_conn = True
    else:
        target_db = Path(db_path) if db_path else None
        own_conn = False
    try:
        issues: List[Dict[str, Any]] = []
        rules_report: List[Dict[str, Any]] = []
        existing_before: Dict[str, Dict[str, Any]] = {}
        table_exists = _table_exists(conn)
        if table_exists:
            existing_before = _load_platform_rules(conn)
        elif not apply:
            issues.append(_issue(
                '', 'DOC_FLOW_RULE_TABLE_MISSING',
                'doc_flow_rule 表不存在（--check 不建表）',
                fix_hint='初始化平台库或执行 --apply 建表并补齐声明规则'))
        else:
            ensure_doc_flow_rule_table(conn)
            conn.commit()
            table_exists = True
            existing_before = {}

        missing_before: List[str] = []
        drift_before: Dict[str, List[str]] = {}
        for rule_id, rule in declared_by_id.items():
            stored = existing_before.get(rule_id)
            if stored is None:
                missing_before.append(rule_id)
            else:
                diff = _declaration_diff(rule, stored)
                if diff:
                    drift_before[rule_id] = diff

        applied_ids: List[str] = []
        synced_ids: List[str] = []
        if apply:
            to_write: List[Dict[str, Any]] = []
            if sync:
                to_write = [declared_by_id[rid] for rid in declared_by_id
                            if rid in missing_before or rid in drift_before]
                synced_ids = [rid for rid in drift_before if rid not in missing_before]
            else:
                to_write = [declared_by_id[rid] for rid in missing_before]
            if to_write:
                applied_ids = [rule['rule_id'] for rule in to_write]
                # [L25 S4-07] 种子写入走 admin service：产生 revision/审计（有 audit_logs 时）
                from meta.services.doc_flow_rule_admin_service import (
                    DocFlowRuleAdminService,
                )
                from meta.services.doc_flow_service import DocFlowServiceError
                admin = DocFlowRuleAdminService(conn)
                for item in to_write:
                    try:
                        admin.publish_definition(
                            item, tenant_id=0, actor='doc_flow_rule_seed',
                            change_summary='seed catalog apply/sync (%s)' % (
                                'sync' if sync else 'apply'),
                            package_ref='seed:doc_flow_rule_catalog',
                            activate=False, allow_duplicate=True)
                    except DocFlowServiceError as exc:
                        raise DocConversionConfigError(
                            exc.code, exc.message,
                            rule_id=item.get('rule_id'))
                conn.commit()
            # 应用后重新读取，给出收敛后的真实状态
            existing_after = _load_platform_rules(conn)
            missing_after = [rid for rid in declared_by_id if rid not in existing_after]
            drift_after = {
                rid: _declaration_diff(declared_by_id[rid], existing_after[rid])
                for rid in declared_by_id
                if rid in existing_after and
                _declaration_diff(declared_by_id[rid], existing_after[rid])
            }
        else:
            missing_after = list(missing_before)
            drift_after = dict(drift_before)

        for rule_id, rule in declared_by_id.items():
            status = 'ok'
            fields: List[str] = []
            if rule_id in missing_after:
                status = 'missing'
                fields = []
            elif rule_id in drift_after:
                status = 'drift'
                fields = drift_after[rule_id]
            rules_report.append({
                'rule_id': rule_id,
                'hash': rule_content_hash(rule),
                'status': status,
                'drift_fields': fields,
            })
            if status == 'missing':
                issues.append(_issue(
                    rule_id, 'DOC_FLOW_RULE_MISSING',
                    '声明目录规则不在平台库 tenant_id=0',
                    fix_hint='执行 --apply 补齐（不覆盖已有规则）'))
            elif status == 'drift':
                issues.append(_issue(
                    rule_id, 'DOC_FLOW_RULE_DRIFT',
                    '规则声明字段与声明目录不一致: %s' % ', '.join(fields),
                    field=fields[0] if fields else '',
                    fix_hint='核对差异；确认后执行 --apply --sync 显式同步'))

        summary = {
            'declared': len(declared_by_id),
            'existing': len(existing_before),
            'missing': len(missing_before),
            'drift': len(drift_before),
            'applied': len(applied_ids),
            'synced': len(synced_ids),
            'missing_after': len(missing_after),
            'drift_after': len(drift_after),
        }
        return {
            'ok': not issues,
            'tool': TOOL,
            'mode': 'apply' if apply else 'check',
            'sync': bool(sync),
            'catalog': str(catalog_path or 'meta/config/doc_flow_rules'),
            'db': str(target_db) if target_db is not None else '',
            'summary': summary,
            'rules': rules_report,
            'issues': issues,
        }
    finally:
        if own_conn:
            conn.close()


def _default_db_path() -> str:
    try:
        from meta.core.db_path import get_meta_db_path
        return str(get_meta_db_path())
    except Exception:  # noqa: BLE001
        return 'meta/architecture.db'


def main(argv: Optional[List[str]] = None, *, conn=None) -> int:
    parser = argparse.ArgumentParser(
        description='DocFlow 平台默认规则声明目录 seed/check')
    parser.add_argument('--catalog', default=None,
                        help='声明目录或单文件（默认 meta/config/doc_flow_rules）')
    parser.add_argument('--db', default=None, help='SQLite 数据库路径')
    parser.add_argument('--check', action='store_true',
                        help='只读比对（默认行为）')
    parser.add_argument('--apply', action='store_true', help='写入缺失规则')
    parser.add_argument('--sync', action='store_true',
                        help='与 --apply 连用：显式同步 drift 声明的字段')
    parser.add_argument('--json', action='store_true', help='JSON 输出')
    args = parser.parse_args(argv)
    if args.check and args.apply:
        message = '--check 与 --apply 不能同时使用'
        print(json.dumps({'ok': False, 'error': message}, ensure_ascii=False)
              if args.json else '[doc_flow_rule_seed] error: %s' % message)
        return 2
    try:
        result = run_seed(
            args.catalog, db_path=args.db, apply=args.apply, sync=args.sync,
            conn=conn)
    except (DocConversionConfigError, sqlite3.Error, OSError, ValueError) as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=False)
              if args.json else '[doc_flow_rule_seed] error: %s' % exc)
        return 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print('[doc_flow_rule_seed] ok=%s mode=%s summary=%s' % (
            result.get('ok'), result.get('mode'), result.get('summary')))
        for issue in result.get('issues') or []:
            print('  - [%s] %s: %s' % (
                issue.get('code'), issue.get('rule_id') or '-',
                issue.get('message')))
    return 0 if result.get('ok') else 1


if __name__ == '__main__':
    sys.exit(main())
