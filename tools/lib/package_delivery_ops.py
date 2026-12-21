# -*- coding: utf-8 -*-
"""AI-L9r 包交付/种子运维探针（只读健康摘要 + 告警映射 + 备份覆盖/恢复演练校验）。

约束（spec-layered-config-delivery-ai-coding §14.7）：
  · 只读查询账本/安装态/审计，不返回任何 payload（components_json/result_json 等）；
  · 告警复用 ops-topology 既有形状（id/severity/summary/detail，见 backup_ops），
    本模块不新定义阈值，只登记事件映射；
  · 备份覆盖：数据库级备份天然覆盖交付账本表，这里提供覆盖清单与恢复后校验。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

# 表名/必填字段唯一真源：复用既有 owner，不在本模块复制第二份清单
from meta.core.extension_package_contract import (
    INSTALLATION_FIELDS,
    INSTALLATION_TABLE,
)
from meta.core.master_data_seed_contract import (
    SEED_LEDGER_REQUIRED_FIELDS,
    SEED_LEDGER_TABLE,
)
from tools.lib.package_delivery_contract import (
    PACKAGE_LEDGER_REQUIRED_FIELDS,
    PACKAGE_LEDGER_TABLE,
)

#: 治理控制面表（PR-1.6 / TG-1.5）：纳入数据库级备份覆盖与恢复演练校验，
#: 表/最小列与 v633–v640 迁移契约保持一致（缺失/缺列即 fail-closed）。
GOVERNANCE_BACKUP_TABLES: Tuple[str, ...] = (
    'governance_change_requests',
    'governance_change_request_targets',
    'governance_approval_requests',
    'governance_approval_decisions',
    'governance_policy_decisions',
    'rollout_plans',
    'rollout_steps',
    'package_registry_artifacts',
    'agent_principals',
    'agent_runs',
    'agent_tool_invocations',
)
GOVERNANCE_REQUIRED_COLUMNS: Dict[str, Tuple[str, ...]] = {
    'governance_change_requests': (
        'change_code', 'change_type', 'status', 'plan_hash',
        'rollout_plan_id', 'created_at', 'updated_at'),
    'governance_change_request_targets': (
        'change_request_id', 'tenant_id', 'env', 'ring_code', 'status'),
    'governance_approval_requests': (
        'change_request_id', 'action', 'status', 'plan_hash', 'expires_at'),
    'governance_approval_decisions': (
        'approval_request_id', 'approver_id', 'decision', 'decided_at'),
    'governance_policy_decisions': (
        'decision_code', 'action', 'subject_type', 'subject_id',
        'effect', 'evaluated_at'),
    'rollout_plans': (
        'change_request_id', 'strategy', 'status', 'auto_rollback',
        'updated_at'),
    'rollout_steps': (
        'rollout_plan_id', 'sequence', 'ring_code', 'tenant_id', 'env',
        'status'),
    'package_registry_artifacts': (
        'publisher', 'namespace', 'package_code', 'package_version',
        'package_sha256', 'status'),
    'agent_principals': (
        'principal_code', 'principal_type', 'autonomy_level', 'status'),
    'agent_runs': (
        'run_code', 'agent_principal_id', 'status', 'policy_decision_id',
        'created_at'),
    'agent_tool_invocations': (
        'agent_run_id', 'tool_name', 'args_hash', 'decision_effect', 'status'),
}

#: 数据库级备份必须覆盖的交付账本表（恢复演练校验清单，含治理控制面表）
BACKUP_COVERED_LEDGER_TABLES: Tuple[str, ...] = (
    PACKAGE_LEDGER_TABLE,
    SEED_LEDGER_TABLE,
    INSTALLATION_TABLE,
) + GOVERNANCE_BACKUP_TABLES

#: 账本表必填列覆盖（由各 owner 契约派生，恢复后校验 plan_hash/幂等/状态可用）
REQUIRED_LEDGER_COLUMNS: Dict[str, Tuple[str, ...]] = {
    PACKAGE_LEDGER_TABLE: tuple(PACKAGE_LEDGER_REQUIRED_FIELDS),
    SEED_LEDGER_TABLE: tuple(SEED_LEDGER_REQUIRED_FIELDS),
    INSTALLATION_TABLE: tuple(INSTALLATION_FIELDS),
}
REQUIRED_LEDGER_COLUMNS.update(GOVERNANCE_REQUIRED_COLUMNS)

#: 禁止出现在健康摘要/告警中的 payload 字段
PAYLOAD_FIELDS = frozenset({
    'components_json', 'result_json', 'managed_json',
    'manifest', 'baseline_manifest', 'old_data', 'new_data',
})

#: 包交付/种子事件 → 告警映射（复用既有告警形状，不新造阈值）
EVENT_ALERT_MAP: Dict[str, Dict[str, str]] = {
    'package_deploy_failed': {
        'id': 'package_deployment_failed',
        'severity': 'critical',
        'summary': '包部署失败（package_deployments 存在 failed 记录）',
    },
    'package_deploy_partial': {
        'id': 'package_deployment_partial',
        'severity': 'warning',
        'summary': '包部署部分成功（package_deployments 存在 partial 记录）',
    },
    'seed_deploy_failed': {
        'id': 'seed_deployment_failed',
        'severity': 'critical',
        'summary': '主数据种子导入失败（seed_deployments 存在 failed 记录）',
    },
    'seed_deploy_partial': {
        'id': 'seed_deployment_partial',
        'severity': 'warning',
        'summary': '主数据种子导入部分成功（seed_deployments 存在 partial 记录）',
    },
    'package_replay_conflict': {
        'id': 'package_delivery_replay_conflict',
        'severity': 'warning',
        'summary': '包账本重放冲突（同发布键不同 plan_hash 被拒）',
    },
    'package_delivery_store_unavailable': {
        'id': 'package_delivery_store_unavailable',
        'severity': 'warning',
        'summary': '包交付账本/安装态表不可用（无法确认交付状态，按不健康告警）',
    },
    'break_glass_used': {
        'id': 'break_glass_used',
        'severity': 'critical',
        'summary': '控制面 break-glass 环境变量绕过审批执行（高优告警）',
    },
    'governance_store_unavailable': {
        'id': 'governance_store_unavailable',
        'severity': 'warning',
        'summary': '治理控制面表不可用（无法确认控制面状态，按不健康告警）',
    },
    'governance_rollout_failed': {
        'id': 'governance_rollout_failed',
        'severity': 'critical',
        'summary': '舰队发布存在 failed 计划（需要人工介入/回退）',
    },
    'registry_artifact_revoked': {
        'id': 'registry_artifact_revoked',
        'severity': 'critical',
        'summary': '制品仓库制品被撤销（下游引用/安装需按 fail-closed 处置）',
    },
    'registry_verification_failed': {
        'id': 'registry_verification_failed',
        'severity': 'warning',
        'summary': '制品仓库验签失败（签名缺失/不匹配）',
    },
}


def map_package_delivery_event(event: Mapping[str, Any]) -> Dict[str, Any]:
    """事件 → 告警映射（未知事件 fail-closed 抛出 ValueError）。"""
    if not isinstance(event, Mapping):
        raise ValueError('事件必须为对象')
    name = str(event.get('event') or '').strip()
    mapping = EVENT_ALERT_MAP.get(name)
    if mapping is None:
        raise ValueError('未知包交付事件: %r' % (event.get('event'),))
    alert = dict(mapping)
    alert['event'] = name
    alert['tenant_id'] = event.get('tenant_id')
    alert['env'] = event.get('env')
    alert['package_code'] = event.get('package_code')
    alert['detail'] = str(event.get('detail') or '')[:300]
    return alert


def _rows(ds, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    try:
        return [dict(row) for row in ds.query(sql, tuple(params)) or ()]
    except Exception:  # noqa: BLE001 - 表缺失/后端差异按不可用处理
        return []


def _status_counts(
        ds, table: str, *, tenant_id: Optional[int] = None,
        env: Optional[str] = None, has_env: bool = True
) -> Dict[str, Any]:
    clauses: List[str] = []
    params: List[Any] = []
    if tenant_id is not None:
        clauses.append('tenant_id = ?')
        params.append(int(tenant_id))
    if env not in (None, '') and has_env:
        clauses.append('env = ?')
        params.append(str(env))
    where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
    rows = _rows(
        ds,
        'SELECT status, COUNT(*) AS cnt FROM {0}{1} GROUP BY status'.format(
            table, where),
        params)
    if not rows:
        exists = _rows(
            ds, "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table,))
        if not exists:
            # PG/非 sqlite 场景回退探测
            exists = _rows(ds, 'SELECT COUNT(*) AS cnt FROM {0}'.format(table))
        if not exists:
            return {'available': False, 'total': 0, 'by_status': {}}
    by_status = {str(r.get('status') or ''): int(r.get('cnt') or 0)
                 for r in rows}
    return {
        'available': True,
        'total': sum(by_status.values()),
        'by_status': by_status,
    }


def _filters(tenant_id: Optional[int], env: Optional[str],
             *, has_env: bool = True) -> Tuple[List[str], List[Any]]:
    clauses: List[str] = []
    params: List[Any] = []
    if tenant_id is not None:
        clauses.append('tenant_id = ?')
        params.append(int(tenant_id))
    if env not in (None, '') and has_env:
        clauses.append('env = ?')
        params.append(str(env))
    return clauses, params


def _select_where(table: str, columns: str, clauses: List[str],
                  params: List[Any]) -> Tuple[str, List[Any]]:
    where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
    return 'SELECT {0} FROM {1}{2}'.format(columns, table, where), params


def collect_package_delivery_health(
        ds, *, tenant_id: Optional[int] = None,
        env: Optional[str] = None) -> Dict[str, Any]:
    """只读健康摘要：包账本/种子账本失败与 partial 计数、最近成功/失败、重放冲突。"""
    package_filters, package_params = _filters(tenant_id, env)
    package_counts = _status_counts(
        ds, PACKAGE_LEDGER_TABLE, tenant_id=tenant_id, env=env)
    seed_counts = _status_counts(
        ds, SEED_LEDGER_TABLE, tenant_id=tenant_id, env=env)
    install_counts = _status_counts(
        ds, INSTALLATION_TABLE, tenant_id=tenant_id, has_env=False)

    last_success: Optional[str] = None
    recent_failures: List[Dict[str, Any]] = []
    if package_counts.get('available'):
        sql, params = _select_where(
            PACKAGE_LEDGER_TABLE, 'MAX(updated_at) AS last_success_at',
            package_filters + ["status = 'applied'"], package_params)
        rows = _rows(ds, sql, params)
        last_success = rows[0].get('last_success_at') if rows else None
        fail_sql, fail_params = _select_where(
            PACKAGE_LEDGER_TABLE,
            'id, tenant_id, env, package_code, version, status, updated_at',
            package_filters + ["status IN ('failed', 'partial')"],
            package_params)
        recent_failures = _rows(
            ds, fail_sql + ' ORDER BY id DESC LIMIT 5', fail_params)

    seed_last_success: Optional[str] = None
    if seed_counts.get('available'):
        seed_filters, seed_params = _filters(tenant_id, env)
        sql, params = _select_where(
            SEED_LEDGER_TABLE, 'MAX(applied_at) AS last_success_at',
            seed_filters + ["status = 'applied'"], seed_params)
        rows = _rows(ds, sql, params)
        seed_last_success = rows[0].get('last_success_at') if rows else None

    audit_clauses = ["object_type = ?", "action = 'REPLAY_CONFLICT'"]
    audit_params: List[Any] = ['package_deployment']
    if env not in (None, ''):
        audit_clauses.append('extra_data LIKE ?')
        audit_params.append(f'%"env": "{env}"%')
    conflict_rows = _rows(
        ds,
        'SELECT COUNT(*) AS cnt FROM audit_logs WHERE '
        + ' AND '.join(audit_clauses),
        audit_params)
    replay_conflicts = int(
        (conflict_rows[0].get('cnt') or 0) if conflict_rows else 0)

    # 治理控制面只读摘要（PR-1.6）：仅计数/状态分布，不返回 payload/内容
    gov_counts: Dict[str, Any] = {}
    for label, table in (
            ('changes', 'governance_change_requests'),
            ('approvals', 'governance_approval_requests'),
            ('rollouts', 'rollout_plans'),
            ('registry_artifacts', 'package_registry_artifacts'),
            ('agent_principals', 'agent_principals'),
            ('agent_runs', 'agent_runs')):
        counts = _status_counts(ds, table, has_env=False)
        gov_counts[label] = {
            'available': bool(counts.get('available')),
            'total': int(counts.get('total') or 0),
            'by_status': counts.get('by_status', {}),
        }
    gov_available = all(
        bool(item.get('available')) for item in gov_counts.values())
    break_glass_rows = _rows(
        ds,
        "SELECT COUNT(*) AS cnt FROM audit_logs WHERE action = "
        "'GOV_BREAK_GLASS_USED'")
    break_glass_count = int(
        (break_glass_rows[0].get('cnt') or 0) if break_glass_rows else 0)

    pkg_by = package_counts.get('by_status', {})
    seed_by = seed_counts.get('by_status', {})
    summary: Dict[str, Any] = {
        'tenant_id': tenant_id,
        'env': env,
        'package_deployments': {
            'available': package_counts.get('available', False),
            'total': package_counts.get('total', 0),
            'applied': int(pkg_by.get('applied', 0)),
            'partial': int(pkg_by.get('partial', 0)),
            'failed': int(pkg_by.get('failed', 0)),
            'reverted': int(pkg_by.get('reverted', 0)),
            'last_success_at': last_success,
            'replay_conflicts': replay_conflicts,
            'recent_failures': recent_failures,
        },
        'seed_deployments': {
            'available': seed_counts.get('available', False),
            'total': seed_counts.get('total', 0),
            'applied': int(seed_by.get('applied', 0)),
            'partial': int(seed_by.get('partial', 0)),
            'failed': int(seed_by.get('failed', 0)),
            'last_success_at': seed_last_success,
        },
        'installations': {
            'available': install_counts.get('available', False),
            'total': install_counts.get('total', 0),
            'by_status': install_counts.get('by_status', {}),
        },
        'governance_control_plane': {
            'available': gov_available,
            'changes': gov_counts['changes'],
            'approvals': gov_counts['approvals'],
            'rollouts': gov_counts['rollouts'],
            'registry_artifacts': gov_counts['registry_artifacts'],
            'agent_principals': gov_counts['agent_principals'],
            'agent_runs': gov_counts['agent_runs'],
            'break_glass_count': break_glass_count,
        },
    }
    alerts = evaluate_package_delivery_alerts(summary)
    summary['healthy'] = not alerts
    summary['alerts'] = alerts
    return summary


def evaluate_package_delivery_alerts(
        summary: Optional[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """按健康摘要产出既有形状告警列表（空 = 健康）。"""
    if not isinstance(summary, Mapping) or not summary:
        return [{
            'id': 'package_delivery_health_missing',
            'severity': 'warning',
            'summary': '包交付健康摘要不可用',
            'detail': '未获取到 package_delivery 健康摘要，无法确认包交付状态',
        }]
    alerts: List[Dict[str, Any]] = []
    package = summary.get('package_deployments') or {}
    seed = summary.get('seed_deployments') or {}
    installations = summary.get('installations') or {}
    for label, section in (
            ('package_deployments', package),
            ('seed_deployments', seed),
            ('installations', installations)):
        if section.get('available') is False:
            alerts.append(map_package_delivery_event({
                'event': 'package_delivery_store_unavailable',
                'tenant_id': summary.get('tenant_id'),
                'env': summary.get('env'),
                'detail': '%s 不可用（表缺失/查询失败）' % label,
            }))
    if int(package.get('failed') or 0) > 0:
        failures = package.get('recent_failures') or []
        latest = failures[0] if failures else {}
        alerts.append(map_package_delivery_event({
            'event': 'package_deploy_failed',
            'tenant_id': summary.get('tenant_id'),
            'env': summary.get('env'),
            'package_code': latest.get('package_code'),
            'detail': 'failed=%s latest=%s@%s status=%s' % (
                package.get('failed'), latest.get('package_code'),
                latest.get('version'), latest.get('status')),
        }))
    if int(package.get('partial') or 0) > 0:
        alerts.append(map_package_delivery_event({
            'event': 'package_deploy_partial',
            'tenant_id': summary.get('tenant_id'),
            'env': summary.get('env'),
            'detail': 'partial=%s' % package.get('partial'),
        }))
    if int(package.get('replay_conflicts') or 0) > 0:
        alerts.append(map_package_delivery_event({
            'event': 'package_replay_conflict',
            'tenant_id': summary.get('tenant_id'),
            'env': summary.get('env'),
            'detail': 'replay_conflicts=%s' % package.get('replay_conflicts'),
        }))
    if int(seed.get('failed') or 0) > 0:
        alerts.append(map_package_delivery_event({
            'event': 'seed_deploy_failed',
            'tenant_id': summary.get('tenant_id'),
            'env': summary.get('env'),
            'detail': 'seed_failed=%s' % seed.get('failed'),
        }))
    if int(seed.get('partial') or 0) > 0:
        alerts.append(map_package_delivery_event({
            'event': 'seed_deploy_partial',
            'tenant_id': summary.get('tenant_id'),
            'env': summary.get('env'),
            'detail': 'seed_partial=%s' % seed.get('partial'),
        }))
    gov = summary.get('governance_control_plane') or {}
    if gov:
        if gov.get('available') is False:
            alerts.append(map_package_delivery_event({
                'event': 'governance_store_unavailable',
                'tenant_id': summary.get('tenant_id'),
                'env': summary.get('env'),
                'detail': '治理控制面表缺失/查询失败',
            }))
        rollouts = gov.get('rollouts') or {}
        failed_rollouts = int(
            (rollouts.get('by_status') or {}).get('failed') or 0)
        if failed_rollouts > 0:
            alerts.append(map_package_delivery_event({
                'event': 'governance_rollout_failed',
                'tenant_id': summary.get('tenant_id'),
                'env': summary.get('env'),
                'detail': 'failed_rollouts=%s' % failed_rollouts,
            }))
        if int(gov.get('break_glass_count') or 0) > 0:
            alerts.append(map_package_delivery_event({
                'event': 'break_glass_used',
                'tenant_id': summary.get('tenant_id'),
                'env': summary.get('env'),
                'detail': 'break_glass_count=%s' % gov.get('break_glass_count'),
            }))
    return alerts


def governance_otel_attributes(summary: Optional[Mapping[str, Any]]
                               ) -> Dict[str, Any]:
    """治理控制面 OTel 属性白名单（仅健康/计数/租户/env，无 payload/标识明细）。"""
    if not isinstance(summary, Mapping) or not summary:
        return {'governance.health': 'unknown'}
    gov = summary.get('governance_control_plane') or {}
    attrs: Dict[str, Any] = {
        'governance.health': (
            'healthy' if summary.get('healthy') else 'unhealthy'),
        'governance.tenant_id': summary.get('tenant_id'),
        'governance.env': summary.get('env'),
        'governance.break_glass_count': int(
            gov.get('break_glass_count') or 0),
    }
    for key in ('changes', 'approvals', 'rollouts',
                'registry_artifacts', 'agent_principals', 'agent_runs'):
        section = gov.get(key) or {}
        attrs['governance.%s.total' % key] = int(section.get('total') or 0)
        by_status = section.get('by_status') or {}
        for status in ('failed', 'paused', 'revoked', 'suspended'):
            if status in by_status:
                attrs['governance.%s.%s' % (key, status)] = int(
                    by_status.get(status) or 0)
    return {key: value for key, value in attrs.items() if value is not None}


# ---------------------------------------------------------------------------
# 备份覆盖清单 / 恢复演练校验
# ---------------------------------------------------------------------------

def _columns_of(conn, table: str) -> List[str]:
    try:
        return [str(row[1]) for row in conn.execute(
            'PRAGMA table_info({0})'.format(table)).fetchall()]
    except Exception:  # noqa: BLE001
        return []


def _tables_of(conn) -> set:
    try:
        return {str(row[0]) for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    except Exception:  # noqa: BLE001
        return set()


def _as_conn(db_path_or_conn) -> Tuple[Any, bool]:
    if isinstance(db_path_or_conn, (str, Path)):
        conn = sqlite3.connect(str(db_path_or_conn), timeout=10)
        return conn, True
    return db_path_or_conn, False


def backup_coverage_report(db_path_or_conn) -> Dict[str, Any]:
    """校验数据库备份覆盖清单：交付账本表与最小列是否齐全。"""
    conn, owned = _as_conn(db_path_or_conn)
    try:
        tables = _tables_of(conn)
        details: Dict[str, Any] = {}
        missing_tables: List[str] = []
        missing_columns: Dict[str, List[str]] = {}
        for table in BACKUP_COVERED_LEDGER_TABLES:
            present = table in tables
            columns = _columns_of(conn, table) if present else []
            required = list(REQUIRED_LEDGER_COLUMNS.get(table, ()))
            missing = sorted(set(required) - set(columns)) if present else []
            details[table] = {
                'present': present,
                'missing_columns': missing,
            }
            if not present:
                missing_tables.append(table)
            if missing:
                missing_columns[table] = missing
        ok = not missing_tables and not missing_columns
        return {
            'ok': ok,
            'covered_tables': list(BACKUP_COVERED_LEDGER_TABLES),
            'tables': details,
            'missing_tables': missing_tables,
            'missing_columns': missing_columns,
        }
    finally:
        if owned:
            conn.close()


def inspect_restored_ledgers(db_path_or_conn) -> Dict[str, Any]:
    """恢复演练校验：平台库场景要求交付账本表齐全；非平台最小库返回 not_applicable。"""
    conn, owned = _as_conn(db_path_or_conn)
    try:
        tables = _tables_of(conn)
        ledger_hit = any(t in tables for t in BACKUP_COVERED_LEDGER_TABLES)
        platform_like = 'schema_migrations' in tables
        if not ledger_hit and not platform_like:
            return {
                'applicable': False,
                'status': 'not_applicable',
                'ok': True,
                'reason': '临时/最小库未包含平台迁移与交付账本表',
            }
        report = backup_coverage_report(conn)
        report['applicable'] = True
        report['status'] = 'ok' if report['ok'] else 'fail'
        return report
    finally:
        if owned:
            conn.close()
