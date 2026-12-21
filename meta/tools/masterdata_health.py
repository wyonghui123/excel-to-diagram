# -*- coding: utf-8 -*-
"""主数据健康汇总（MGI spec §5.4）。

- 只读：不执行业务写操作、不自动修数据。
- 聚合 TM/WM 既有 health、并预留 quality/asset/production/scm 采集器；
  采集器无法运行（表缺失/未注册）时返回 None 并在报告标记 skipped（不静默 PASS）。

用法：
  python -m meta.tools.masterdata_health [--db path] [--tenant 1]
      [--domain tm|wm|all] [--json] [--strict]
退出码：0 运行完成（strict 时存在 skipped/failed → 1）；2 运行异常。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from meta.tools import masterdata_common as common

_SPEC = 'docs/specs/spec-masterdata-governance-infra-2026-12-21.md §5.4'
DOMAINS = ('tm', 'wm', 'quality', 'asset', 'production', 'scm')
DEFAULT_DB = Path(__file__).resolve().parents[2] / 'data' / 'app.db'


class _SqliteDataSource:
    """最小只读数据源（兼容 tm_masterdata_health 的 query 契约）。"""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)

    def query(self, sql: str, params: tuple = ()):
        if not self.db_path.exists():
            raise FileNotFoundError(str(self.db_path))
        conn = sqlite3.connect('file:%s?mode=ro' % self.db_path.as_posix(), uri=True)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()


def _collect_tm(data_source: Any, tenant: int) -> Optional[Dict[str, Any]]:
    from meta.tools import tm_masterdata_health
    result = tm_masterdata_health.collect(data_source, tenant=tenant)
    if not isinstance(result, dict):
        return None
    return {'status': 'ok', 'metrics': result}


def _collect_wm(data_source: Any, tenant: int) -> Optional[Dict[str, Any]]:
    tables = {row['name'] for row in data_source.query(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    if 'locations' not in tables or 'work_areas' not in tables:
        return None
    cols = {row['name'] for row in data_source.query('PRAGMA table_info(locations)')}
    if 'work_area_id' not in cols:
        return None
    total = data_source.query(
        'SELECT COUNT(*) AS c FROM locations WHERE COALESCE(is_deleted, 0) = 0')[0]['c']
    missing = data_source.query(
        'SELECT COUNT(*) AS c FROM locations WHERE COALESCE(is_deleted, 0) = 0 '
        'AND work_area_id IS NULL')[0]['c']
    return {'status': 'ok', 'metrics': {
        'location_total': int(total), 'work_area_unclassified': int(missing),
        'masterdata_backfill_unclassified': int(missing),
    }}


COLLECTORS: Dict[str, Callable[[Any, int], Optional[Dict[str, Any]]]] = {
    'tm': _collect_tm,
    'wm': _collect_wm,
}


def collect_health(
        db_path: Optional[Path] = None,
        *,
        tenant: int = 1,
        domain: str = 'all',
) -> Dict[str, Any]:
    db_path = Path(db_path or DEFAULT_DB)
    data_source = _SqliteDataSource(db_path)
    selected = list(DOMAINS) if domain in ('', 'all') else [domain]
    results: Dict[str, Dict[str, Any]] = {}
    for name in selected:
        if not db_path.exists():
            results[name] = {
                'status': 'skipped',
                'reason': '数据源不存在: %s' % db_path,
                'spec_ref': _SPEC,
            }
            continue
        collector = COLLECTORS.get(name)
        if collector is None:
            results[name] = {
                'status': 'skipped',
                'reason': 'collector 未注册（§5.4 P1 follow-up；禁止用空指标伪造健康）',
                'spec_ref': _SPEC,
            }
            continue
        try:
            outcome = collector(data_source, tenant)
        except Exception as exc:  # noqa: BLE001
            results[name] = {
                'status': 'skipped',
                'reason': '采集失败（表/列缺失或数据源不可用）：%s: %s'
                          % (type(exc).__name__, exc),
                'spec_ref': _SPEC,
            }
            continue
        if outcome is None:
            results[name] = {
                'status': 'skipped',
                'reason': '所需主数据表/列不存在，无法采集',
                'spec_ref': _SPEC,
            }
        else:
            results[name] = outcome
    summary = {
        'ok': sum(1 for r in results.values() if r.get('status') == 'ok'),
        'skipped': sum(1 for r in results.values() if r.get('status') == 'skipped'),
    }
    return {
        'version': common.CONTRACT_VERSION,
        'tool': 'masterdata_health',
        'ok': summary['skipped'] == 0,
        'db': str(db_path),
        'tenant': tenant,
        'summary': summary,
        'domains': results,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='主数据健康汇总（只读）')
    parser.add_argument('--db', default=str(DEFAULT_DB))
    parser.add_argument('--tenant', type=int, default=1)
    parser.add_argument('--domain', default='all')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--strict', action='store_true')
    args = parser.parse_args(argv)
    try:
        report = collect_health(Path(args.db), tenant=args.tenant, domain=args.domain)
    except Exception as exc:  # noqa: BLE001
        print('ERROR: masterdata_health 运行异常: %s' % exc, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print('masterdata_health db=%s tenant=%s' % (report['db'], report['tenant']))
        for name, item in report['domains'].items():
            if item.get('status') == 'ok':
                print('  [ok] %s %s' % (name, item.get('metrics')))
            else:
                print('  [skipped] %s (%s)' % (name, item.get('reason')))
    if args.strict and report.get('summary', {}).get('skipped', 0) > 0:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
