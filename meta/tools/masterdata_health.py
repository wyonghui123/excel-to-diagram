# -*- coding: utf-8 -*-
"""主数据健康汇总（MGI spec §5.4）。

- 只读：不执行业务写操作、不自动修数据。
- 聚合 TM/WM 既有 health、并预留 quality/asset/production/scm 采集器；
  采集器无法运行（表缺失/未注册）时返回 None 并在报告标记 skipped（不静默 PASS）。

用法：
  python -m meta.tools.masterdata_health [--db path] [--tenant 1]
      [--domain <registered>|all] [--json] [--strict]
退出码：0 运行完成（strict 时存在 skipped/failed → 1）；2 运行异常。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from meta.governance import collector_manifest
from meta.governance.health import DataSourceUnavailable, SqliteReadOnlyDataSource
from meta.tools import masterdata_common as common

_SPEC = 'docs/specs/spec-masterdata-governance-infra-2026-12-21.md §5.4'
DEFAULT_DB = Path(__file__).resolve().parents[2] / 'data' / 'app.db'
_MANIFEST_REL = 'meta/config/masterdata_health_collectors.yaml'


def registered_domains(repo_root: Optional[Path] = None) -> List[str]:
    """从 collector manifest 推导已注册 domain（单一真源，禁止代码内硬编码清单）。"""
    root = Path(repo_root or Path(__file__).resolve().parents[2])
    path = root / _MANIFEST_REL
    if not path.is_file():
        return []
    try:
        data = common.load_yaml_file(path)
    except Exception:  # noqa: BLE001 - 解析失败由 load_domain_manifest 报出
        return []
    raw = data.get('domains') if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return []
    return [str(name) for name in raw.keys()]
# 复用共享治理内核只读数据源（单连接 + 表/列缓存），不再维护本地 sqlite 连接实现
_SqliteDataSource = SqliteReadOnlyDataSource


def _tenant_where(data_source: Any, table: str, tenant: int):
    """表含 tenant_id 时下沉 tenant 过滤；否则显式 1=1（不静默漏隔离）。"""
    if 'tenant_id' in set(data_source.table_columns(table)):
        return 'tenant_id = ?', (tenant,)
    return '1=1', ()


def _collect_tm(data_source: Any, tenant: int) -> Optional[Dict[str, Any]]:
    from meta.tools import tm_masterdata_health
    result = tm_masterdata_health.collect(data_source, tenant=tenant)
    if not isinstance(result, dict):
        return None
    return {'status': 'ok', 'metrics': result}


def _collect_wm(data_source: Any, tenant: int) -> Optional[Dict[str, Any]]:
    if not data_source.table_exists('locations') or not data_source.table_exists('work_areas'):
        return None
    if 'work_area_id' not in set(data_source.table_columns('locations')):
        return None
    tf, tp = _tenant_where(data_source, 'locations', tenant)
    total = data_source.query(
        'SELECT COUNT(*) AS c FROM locations WHERE %s AND COALESCE(is_deleted, 0) = 0' % tf,
        tp)[0]['c']
    missing = data_source.query(
        'SELECT COUNT(*) AS c FROM locations WHERE %s AND COALESCE(is_deleted, 0) = 0 '
        'AND work_area_id IS NULL' % tf, tp)[0]['c']
    return {'status': 'ok', 'metrics': {
        'location_total': int(total), 'work_area_unclassified': int(missing),
        'masterdata_backfill_unclassified': int(missing),
    }}


def _table_exists(data_source: Any, name: str) -> bool:
    return data_source.table_exists(name)


def _count(data_source: Any, sql: str, params: tuple = ()) -> int:
    return int(data_source.query(sql, params)[0]['c'])


def _collect_tm_lanes(data_source: Any, tenant: int) -> Optional[Dict[str, Any]]:
    """TM 采集：TM health（可用时）+ transport_lanes/transport_modes 基础指标合并。"""
    metrics: Dict[str, Any] = {}
    try:
        result = _collect_tm(data_source, tenant)
        if result is not None and isinstance(result.get('metrics'), dict):
            metrics.update(result['metrics'])
    except Exception:  # noqa: BLE001 - TM health 依赖较多表，缺表时用最小指标
        pass
    if _table_exists(data_source, 'transport_lanes'):
        tf, tp = _tenant_where(data_source, 'transport_lanes', tenant)
        metrics['transport_lane_total'] = _count(
            data_source, 'SELECT COUNT(*) AS c FROM transport_lanes WHERE %s' % tf, tp)
        metrics['transport_mode_unclassified'] = _count(
            data_source,
            'SELECT COUNT(*) AS c FROM transport_lanes WHERE %s AND transport_mode_id IS NULL' % tf,
            tp)
        if _table_exists(data_source, 'transport_modes'):
            tf2, tp2 = _tenant_where(data_source, 'transport_modes', tenant)
            metrics['transport_mode_total'] = _count(
                data_source, 'SELECT COUNT(*) AS c FROM transport_modes WHERE %s' % tf2, tp2)
    if not metrics:
        return None
    return {'status': 'ok', 'metrics': metrics}


def _collect_quality(data_source: Any, tenant: int) -> Optional[Dict[str, Any]]:
    if not _table_exists(data_source, 'inspection_plans'):
        return None
    tf, tp = _tenant_where(data_source, 'inspection_plans', tenant)
    total = _count(data_source, 'SELECT COUNT(*) AS c FROM inspection_plans WHERE %s' % tf, tp)
    unclassified = _count(
        data_source,
        "SELECT COUNT(*) AS c FROM inspection_plans WHERE %s "
        "AND (sampling_method IS NULL OR TRIM(sampling_method) = '')" % tf, tp)
    aql_missing = _count(
        data_source,
        "SELECT COUNT(*) AS c FROM inspection_plans WHERE %s "
        "AND LOWER(sampling_method) = 'aql' "
        "AND (sampling_standard_code IS NULL OR TRIM(sampling_standard_code) = '')" % tf, tp)
    return {'status': 'ok', 'metrics': {
        'inspection_plan_total': total,
        'sampling_method_unclassified': unclassified,
        'aql_missing_standard': aql_missing,
    }}


def _collect_asset(data_source: Any, tenant: int) -> Optional[Dict[str, Any]]:
    if not _table_exists(data_source, 'equipment'):
        return None
    tf, tp = _tenant_where(data_source, 'equipment', tenant)
    total = _count(data_source, 'SELECT COUNT(*) AS c FROM equipment WHERE %s' % tf, tp)
    kind_missing = _count(
        data_source,
        "SELECT COUNT(*) AS c FROM equipment WHERE %s "
        "AND (equipment_kind IS NULL OR TRIM(equipment_kind) = '')" % tf, tp)
    calib_missing = _count(
        data_source,
        "SELECT COUNT(*) AS c FROM equipment WHERE %s "
        "AND (calibration_status IS NULL OR TRIM(calibration_status) = '')" % tf, tp)
    return {'status': 'ok', 'metrics': {
        'equipment_total': total,
        'equipment_kind_unclassified': kind_missing,
        'calibration_status_unclassified': calib_missing,
    }}


def _collect_production(data_source: Any, tenant: int) -> Optional[Dict[str, Any]]:
    if not _table_exists(data_source, 'resource_groups'):
        return None
    tf, tp = _tenant_where(data_source, 'resource_groups', tenant)
    total = _count(data_source, 'SELECT COUNT(*) AS c FROM resource_groups WHERE %s' % tf, tp)
    org_missing = _count(
        data_source,
        'SELECT COUNT(*) AS c FROM resource_groups WHERE %s AND org_id IS NULL' % tf, tp)
    return {'status': 'ok', 'metrics': {
        'resource_group_total': total,
        'resource_group_org_unclassified': org_missing,
    }}


def _collect_scm(data_source: Any, tenant: int) -> Optional[Dict[str, Any]]:
    if not _table_exists(data_source, 'supplier_qualification'):
        return None
    tf, tp = _tenant_where(data_source, 'supplier_qualification', tenant)
    total = _count(
        data_source, 'SELECT COUNT(*) AS c FROM supplier_qualification WHERE %s' % tf, tp)
    expired = _count(
        data_source,
        "SELECT COUNT(*) AS c FROM supplier_qualification WHERE %s "
        "AND valid_to IS NOT NULL AND TRIM(valid_to) <> '' AND DATE(valid_to) < DATE('now')" % tf,
        tp)
    return {'status': 'ok', 'metrics': {
        'supplier_qualification_total': total,
        'supplier_qualification_expired': expired,
    }}


COLLECTORS: Dict[str, Callable[[Any, int], Optional[Dict[str, Any]]]] = {
    'tm': _collect_tm_lanes,
    'wm': _collect_wm,
    'quality': _collect_quality,
    'asset': _collect_asset,
    'production': _collect_production,
    'scm': _collect_scm,
}


def collect_health(
        db_path: Optional[Path] = None,
        *,
        tenant: int = 1,
        domain: str = 'all',
) -> Dict[str, Any]:
    db_path = Path(db_path or DEFAULT_DB)
    if not db_path.exists():
        raise DataSourceUnavailable('数据源不存在: %s' % db_path)
    if not db_path.is_file():
        raise DataSourceUnavailable('数据源不是文件: %s' % db_path)
    data_source = _SqliteDataSource(db_path)
    data_source.ensure_available()
    repo_root = Path(__file__).resolve().parents[2]
    domains = registered_domains(repo_root)
    manifest_domains, issues = collector_manifest.load_domain_manifest(
        repo_root, _MANIFEST_REL, domains, owner='masterdata-governance',
        spec_ref=_SPEC)
    if not domains:
        issues.append(common.make_issue(
            'HEALTH-COLLECTOR', 'collector manifest 未声明任何 domain：%s' % _MANIFEST_REL,
            check_id='HEALTH-COLLECTOR', file=_MANIFEST_REL, object='manifest',
            field='domains', reason='manifest_empty',
            fix_hint='在 %s 的 domains 下登记至少一个领域 collector' % _MANIFEST_REL,
            owner='masterdata-governance', spec_ref=_SPEC,
            baseline_key='HEALTH-COLLECTOR|%s|manifest|empty' % _MANIFEST_REL))
    if domain and domain not in ('all',) and domain not in domains:
        issues.append(common.make_issue(
            'HEALTH-COLLECTOR', 'unsupported_domain: %s（已注册：%s）' % (
                domain, ','.join(domains)),
            check_id='HEALTH-COLLECTOR', file=_MANIFEST_REL, object=domain,
            field='domain', reason='unsupported_domain',
            fix_hint='改用已注册 domain（%s）或 all，或在 %s 注册领域 collector'
            % ('/'.join(domains), _MANIFEST_REL),
            owner='masterdata-governance', spec_ref=_SPEC,
            baseline_key='HEALTH-COLLECTOR|%s|%s|unsupported' % (_MANIFEST_REL, domain)))
    selected = list(domains) if domain in ('', 'all') else [domain]
    results: Dict[str, Dict[str, Any]] = {}
    for name in selected:
        cfg = manifest_domains.get(name)
        if cfg is None:
            results[name] = {
                'status': 'skipped',
                'reason': 'collector 未注册（manifest 未声明该 domain；禁止用空指标伪造健康）',
                'spec_ref': _SPEC,
            }
            continue
        try:
            outcome = collector_manifest.run_domain(data_source, cfg, tenant)
            if outcome is not None and name == 'tm':
                # 保留 TM 既有 health 指标合并，不改变对外 metrics 口径
                try:
                    legacy = _collect_tm(data_source, tenant)
                    if legacy and isinstance(legacy.get('metrics'), dict):
                        outcome['metrics'].update(legacy['metrics'])
                except Exception:  # noqa: BLE001
                    pass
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
            results[name] = {'status': 'ok', 'metrics': outcome.get('metrics') or {}}
    summary = {
        'ok': sum(1 for r in results.values() if r.get('status') == 'ok'),
        'skipped': sum(1 for r in results.values() if r.get('status') == 'skipped'),
        'error': len(issues),
    }
    data_source.close()
    return {
        'version': common.CONTRACT_VERSION,
        'tool': 'masterdata_health',
        'ok': summary['skipped'] == 0 and summary['error'] == 0,
        'db': str(db_path),
        'tenant': tenant,
        'evaluation_scope': {
            'mode': 'manifest',
            'manifest': _MANIFEST_REL,
            'domains': selected, 'tenant': tenant,
            'db': str(db_path), 'readonly': True,
        },
        'summary': summary,
        'domains': results,
        'issues': issues,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='主数据健康汇总（只读）')
    parser.add_argument('--db', required=True,
                        help='只读数据库路径（必须显式指定，不得使用默认库跳过）')
    parser.add_argument('--tenant', type=int, default=1)
    parser.add_argument('--domain', default='all')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--strict', action='store_true')
    args = parser.parse_args(argv)
    try:
        report = collect_health(Path(args.db), tenant=args.tenant, domain=args.domain)
    except DataSourceUnavailable as exc:
        print('ERROR: masterdata_health db_unavailable: %s' % exc, file=sys.stderr)
        return 2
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
    if report.get('summary', {}).get('error', 0) > 0:
        return 1
    if args.strict and report.get('summary', {}).get('skipped', 0) > 0:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
