# -*- coding: utf-8 -*-
"""权限集影子比对作业（P0-1b，只读）。

在同一租户 / 同一 ``as_of`` 上，逐用户比较统一解析器与 5 个旧实现的差异，
并按已知缺陷分类输出可复现 JSON：

  - missing_direct      : 旧实现缺「用户直授」来源
  - missing_ancestor    : 旧实现缺「组织祖先链」继承
  - missing_position    : 旧实现缺「职位」来源（P0 建表前恒为 0）
  - missing_assignment  : 旧实现缺「临时授权」来源（P0 建表前恒为 0）
  - extra_unexplained   : 旧实现多出、或解析器多出但无法归因的权限集

作业不依赖请求上下文，也不产生任何写事务；输出按键排序，保证相同输入
两次运行字节级一致。

用法::

    python -m meta.jobs.permission_resolver_shadow --tenant 1 \
        --as-of 2026-12-08 --limit 200 --output shadow.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from meta.core.permission_grant_resolver import resolve_permission_set_ids_by_source
from meta.core.tenant_sql_guard import tenant_condition

LEGACY_ENTRIES = (
    'legacy_auth',
    'legacy_service',
    'legacy_data_interceptor',
    'legacy_write_scope',
    'legacy_runtime',
)

CATEGORIES = (
    'missing_direct',
    'missing_ancestor',
    'missing_position',
    'missing_assignment',
    'extra_unexplained',
)


def _default_data_source():
    from meta.services.query_service import _get_data_source
    try:
        return _get_data_source()
    except Exception:  # noqa: BLE001 - 作业允许无库运行并输出错误
        return None


def _list_user_ids(ds: Any, tenant: Optional[int]) -> List[int]:
    clause, params = tenant_condition('users', ds, tenant_id=tenant)
    sql = 'SELECT id FROM users'
    if clause:
        sql += f' WHERE {clause}'
    sql += ' ORDER BY id'
    cursor = ds.execute(sql, params)
    return [int(row[0]) for row in cursor.fetchall() if row[0] is not None]


def _legacy_sets(sources: Dict[str, set]) -> Dict[str, set]:
    """只读复刻 5 个旧实现的口径。"""
    org_all = set(sources['org'])
    return {
        'legacy_auth': org_all | set(sources['user']),
        'legacy_service': set(org_all),
        'legacy_data_interceptor': set(org_all),
        'legacy_write_scope': set(org_all),
        # 运行期维度解析器直查 org_members，不含祖先链
        'legacy_runtime': set(sources['org_direct']),
    }


def _classify_missing(missing_ids: Sequence[int], sources: Dict[str, set]
                      ) -> Dict[str, List[int]]:
    buckets: Dict[str, List[int]] = {category: [] for category in CATEGORIES}
    for permission_set_id in missing_ids:
        if permission_set_id in sources['user']:
            buckets['missing_direct'].append(permission_set_id)
        elif permission_set_id in sources['org_ancestor']:
            buckets['missing_ancestor'].append(permission_set_id)
        elif permission_set_id in sources['position']:
            buckets['missing_position'].append(permission_set_id)
        elif permission_set_id in sources['assignment']:
            buckets['missing_assignment'].append(permission_set_id)
        else:
            buckets['extra_unexplained'].append(permission_set_id)
    return buckets


def compare_user(ds: Any, user_id: int, as_of: Optional[str]) -> Dict[str, Any]:
    """比较单个用户；返回 {入口: 差异明细}。"""
    sources = resolve_permission_set_ids_by_source(ds, user_id, as_of=as_of)
    resolver_ids = set(sources['user']) | set(sources['org']) \
        | set(sources['position']) | set(sources['assignment'])
    result: Dict[str, Any] = {}
    for entry, legacy_ids in _legacy_sets(sources).items():
        missing = sorted(resolver_ids - legacy_ids)
        extra = sorted(legacy_ids - resolver_ids)
        if not missing and not extra:
            continue
        buckets = _classify_missing(missing, sources)
        buckets['extra_unexplained'].extend(extra)
        result[entry] = {
            'missing': missing,
            'extra': extra,
            'categories': {key: sorted(value) for key, value in buckets.items()},
        }
    return result


def run(data_source: Any = None, tenant: Optional[int] = None,
        as_of: Optional[str] = None, limit: Optional[int] = None) -> Dict[str, Any]:
    """执行影子比对，返回可序列化报告。"""
    ds = data_source or _default_data_source()
    as_of_text = str(as_of)[:10] if as_of else date.today().isoformat()
    if ds is None:
        return {
            'tenant': tenant,
            'as_of': as_of_text,
            'users_scanned': 0,
            'entries': {entry: {'diff_users': [], 'missing': 0, 'extra': 0}
                        for entry in LEGACY_ENTRIES},
            'classification_totals': {category: 0 for category in CATEGORIES},
            'error': 'data_source_unavailable',
        }

    user_ids = _list_user_ids(ds, tenant)
    if limit is not None and limit >= 0:
        user_ids = user_ids[:limit]

    entries: Dict[str, Dict[str, Any]] = {
        entry: {'diff_users': [], 'missing': 0, 'extra': 0}
        for entry in LEGACY_ENTRIES
    }
    totals: Dict[str, int] = {category: 0 for category in CATEGORIES}

    for user_id in user_ids:
        diffs = compare_user(ds, user_id, as_of_text)
        for entry, detail in diffs.items():
            bucket = entries[entry]
            bucket['diff_users'].append({
                'user_id': user_id,
                'missing': detail['missing'],
                'extra': detail['extra'],
                'categories': detail['categories'],
            })
            bucket['missing'] += len(detail['missing'])
            bucket['extra'] += len(detail['extra'])
            for category, ids in detail['categories'].items():
                totals[category] += len(ids)

    return {
        'tenant': tenant,
        'as_of': as_of_text,
        'users_scanned': len(user_ids),
        'entries': entries,
        'classification_totals': totals,
    }


def dumps(report: Dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + '\n'


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='权限集影子比对（只读）')
    parser.add_argument('--tenant', type=int, default=None)
    parser.add_argument('--as-of', dest='as_of', default=None,
                        help='业务日 YYYY-MM-DD，缺省取系统当天')
    parser.add_argument('--limit', type=int, default=None)
    parser.add_argument('--output', default=None, help='JSON 输出路径')
    args = parser.parse_args(argv)

    report = run(tenant=args.tenant, as_of=args.as_of, limit=args.limit)
    text = dumps(report)
    if args.output:
        Path(args.output).write_text(text, encoding='utf-8')
    else:
        sys.stdout.write(text)
    return 0 if 'error' not in report else 1


if __name__ == '__main__':
    raise SystemExit(main())