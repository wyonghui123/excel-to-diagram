# -*- coding: utf-8 -*-
"""AI-L9r 包交付/种子运维探针（只读健康摘要 + 告警映射 + 备份覆盖/恢复演练校验）。

约束（spec-layered-config-delivery-ai-coding §14.7）：
  · 只读查询账本/安装态/审计，不返回任何 payload（components_json/result_json 等）；
  · 告警复用 ops-topology 既有形状（id/severity/summary/detail，见 backup_ops），
    本模块不新定义阈值，只登记事件映射；
  · 备份覆盖：数据库级备份天然覆盖交付账本表，这里提供覆盖清单与恢复后校验。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
from datetime import datetime, timezone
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
    'governance_execution_refs',
    'seed_manifest_batches',
    'feature_flag_overrides',
    'feature_flag_targeting_rules',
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
        'approval_request_id', 'approver_id', 'decision', 'created_at'),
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
    'governance_execution_refs': (
        'ref_code', 'change_request_id', 'effect_kind', 'content_digest',
        'plan_hash', 'created_at'),
    'seed_manifest_batches': (
        'batch_code', 'tenant_id', 'env', 'seed_code', 'version',
        'manifest_sha256', 'content_digest', 'created_at'),
    'feature_flag_overrides': (
        'flag_name', 'state', 'updated_by', 'updated_at'),
    'feature_flag_targeting_rules': (
        'flag_name', 'priority', 'clauses_json', 'rollout_percentage',
        'enabled', 'updated_at'),
}

#: 质量 P2 新增主数据表（v643/v647）：纳入备份覆盖与恢复演练校验，
#: 最小列与既有 schema 声明一致（缺失/缺列 fail-closed）。
QUALITY_BACKUP_TABLES: Tuple[str, ...] = (
    'equipment_calibration_specs',
    'equipment_calibrations',
    'sampling_plans',
)
QUALITY_REQUIRED_COLUMNS: Dict[str, Tuple[str, ...]] = {
    'equipment_calibration_specs': (
        'spec_no', 'equipment_id', 'cycle_value', 'cycle_unit', 'status',
        'tenant_id'),
    'equipment_calibrations': (
        'calibration_no', 'equipment_id', 'calibrated_at', 'next_due_at',
        'result', 'status', 'tenant_id'),
    'sampling_plans': (
        'standard_code', 'standard_edition', 'inspection_level', 'aql',
        'lot_qty_min', 'status', 'tenant_id'),
}

#: 数据库级备份必须覆盖的交付账本表（恢复演练校验清单，含治理/质量新表）
BACKUP_COVERED_LEDGER_TABLES: Tuple[str, ...] = (
    PACKAGE_LEDGER_TABLE,
    SEED_LEDGER_TABLE,
    INSTALLATION_TABLE,
) + GOVERNANCE_BACKUP_TABLES + QUALITY_BACKUP_TABLES

#: 账本表必填列覆盖（由各 owner 契约派生，恢复后校验 plan_hash/幂等/状态可用）
REQUIRED_LEDGER_COLUMNS: Dict[str, Tuple[str, ...]] = {
    PACKAGE_LEDGER_TABLE: tuple(PACKAGE_LEDGER_REQUIRED_FIELDS),
    SEED_LEDGER_TABLE: tuple(SEED_LEDGER_REQUIRED_FIELDS),
    INSTALLATION_TABLE: tuple(INSTALLATION_FIELDS),
}
REQUIRED_LEDGER_COLUMNS.update(GOVERNANCE_REQUIRED_COLUMNS)
REQUIRED_LEDGER_COLUMNS.update(QUALITY_REQUIRED_COLUMNS)

#: 审计关键表（append-only/WORM）：审批决策、策略决策、工具调用、执行引用
APPEND_ONLY_AUDIT_TABLES: Tuple[str, ...] = (
    'governance_approval_decisions',
    'governance_policy_decisions',
    'agent_tool_invocations',
    'governance_execution_refs',
)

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
    'registry_signature_failed': {
        'id': 'registry_verification_failed',
        'severity': 'warning',
        'summary': '制品仓库验签失败（签名缺失/不匹配）',
    },
    'approval_expired': {
        'id': 'approval_expired',
        'severity': 'warning',
        'summary': '审批单已过期（需要重新提交/审批）',
    },
    'approval_expire_failed': {
        'id': 'approval_expire_failed',
        'severity': 'critical',
        'summary': '过期审批批量处置失败（expire_stale 任务异常）',
    },
    'change_apply_failed': {
        'id': 'change_apply_failed',
        'severity': 'critical',
        'summary': '变更执行失败（目标未应用，需要人工介入/重试）',
    },
    'change_partial': {
        'id': 'change_partial',
        'severity': 'warning',
        'summary': '变更部分目标成功（存在失败目标，需要跟进）',
    },
    'change_compensation_failed': {
        'id': 'change_compensation_failed',
        'severity': 'critical',
        'summary': '变更补偿/回滚失败（需要人工恢复/对账）',
    },
    'rollout_health_gate_failed': {
        'id': 'rollout_health_gate_failed',
        'severity': 'critical',
        'summary': '发布列车健康门控失败（步骤失败/暂停/回滚）',
    },
    'rollout_auto_rolled_back': {
        'id': 'rollout_auto_rolled_back',
        'severity': 'warning',
        'summary': '发布列车触发自动回滚',
    },
    'agent_budget_exceeded': {
        'id': 'agent_budget_exceeded',
        'severity': 'warning',
        'summary': 'Agent run 超出预算上限（已拒绝/终结）',
    },
    'agent_scope_denied_spike': {
        'id': 'agent_scope_denied_spike',
        'severity': 'warning',
        'summary': 'Agent scope 越界拒绝（异常频次需关注）',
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
    # 23.18 运营巡检：只按既有状态/过期事实派生，不新增第二套阈值
    now_iso = datetime.now(timezone.utc).isoformat(timespec='seconds')
    expired_rows = _rows(
        ds,
        "SELECT COUNT(*) AS cnt FROM governance_approval_requests "
        "WHERE status = 'pending' AND expires_at IS NOT NULL "
        "AND expires_at <= ?", (now_iso,))
    expired_pending = int(
        (expired_rows[0].get('cnt') or 0) if expired_rows else 0)
    change_by = (gov_counts['changes'].get('by_status') or {})
    approval_by = (gov_counts['approvals'].get('by_status') or {})
    change_counts = {
        'failed': int(change_by.get('failed') or 0),
        'partial': int(change_by.get('partially_applied') or 0),
        'compensation_failed': int(
            change_by.get('compensation_failed') or 0)
        + int(change_by.get('compensating_failed') or 0),
    }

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
            'expired_pending_approvals': expired_pending,
            'failed_changes': change_counts['failed'],
            'partial_changes': change_counts['partial'],
            'compensation_failed_changes': change_counts['compensation_failed'],
            'approvals_by_status': approval_by,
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
        if int(gov.get('expired_pending_approvals') or 0) > 0:
            alerts.append(map_package_delivery_event({
                'event': 'approval_expired',
                'tenant_id': summary.get('tenant_id'),
                'env': summary.get('env'),
                'detail': 'expired_pending_approvals=%s'
                          % gov.get('expired_pending_approvals'),
            }))
        if int(gov.get('failed_changes') or 0) > 0:
            alerts.append(map_package_delivery_event({
                'event': 'change_apply_failed',
                'tenant_id': summary.get('tenant_id'),
                'env': summary.get('env'),
                'detail': 'failed_changes=%s' % gov.get('failed_changes'),
            }))
        if int(gov.get('partial_changes') or 0) > 0:
            alerts.append(map_package_delivery_event({
                'event': 'change_partial',
                'tenant_id': summary.get('tenant_id'),
                'env': summary.get('env'),
                'detail': 'partial_changes=%s' % gov.get('partial_changes'),
            }))
        if int(gov.get('compensation_failed_changes') or 0) > 0:
            alerts.append(map_package_delivery_event({
                'event': 'change_compensation_failed',
                'tenant_id': summary.get('tenant_id'),
                'env': summary.get('env'),
                'detail': 'compensation_failed_changes=%s'
                          % gov.get('compensation_failed_changes'),
            }))
        if int(gov.get('break_glass_count') or 0) > 0:
            alerts.append(map_package_delivery_event({
                'event': 'break_glass_used',
                'tenant_id': summary.get('tenant_id'),
                'env': summary.get('env'),
                'detail': 'break_glass_count=%s' % gov.get('break_glass_count'),
            }))
    return alerts


def collect_governance_operations_report(
        ds, *, tenant_id: Optional[int] = None,
        env: Optional[str] = None) -> Dict[str, Any]:
    """治理运营只读巡检报告：健康摘要 + SLO 状态 + 告警（复用既有告警映射）。"""
    health = collect_package_delivery_health(
        ds, tenant_id=tenant_id, env=env)
    alerts = list(health.get('alerts') or [])
    critical = sum(1 for a in alerts if a.get('severity') == 'critical')
    warning = sum(1 for a in alerts if a.get('severity') == 'warning')
    by_event: Dict[str, int] = {}
    for alert in alerts:
        key = str(alert.get('event') or alert.get('id') or 'unknown')
        by_event[key] = by_event.get(key, 0) + 1
    gov = health.get('governance_control_plane') or {}
    status = 'unavailable' if gov.get('available') is False else (
        'critical' if critical else ('degraded' if warning else 'healthy'))
    slo = {
        'status': status,
        'healthy': not alerts,
        'alerts_total': len(alerts),
        'critical_alerts': critical,
        'warning_alerts': warning,
        'by_event': by_event,
        'checks': {
            'package_failed': int(
                (health.get('package_deployments') or {}).get('failed') or 0),
            'package_partial': int(
                (health.get('package_deployments') or {}).get('partial') or 0),
            'seed_failed': int(
                (health.get('seed_deployments') or {}).get('failed') or 0),
            'expired_pending_approvals': int(
                gov.get('expired_pending_approvals') or 0),
            'failed_changes': int(gov.get('failed_changes') or 0),
            'failed_rollouts': int(
                ((gov.get('rollouts') or {}).get('by_status') or {})
                .get('failed') or 0),
            'break_glass_count': int(gov.get('break_glass_count') or 0),
        },
    }
    return {
        'schema_version': '1.0',
        'generated_at': datetime.now(timezone.utc).isoformat(
            timespec='seconds'),
        'tenant_id': tenant_id,
        'env': env,
        'ok': not alerts,
        'slo': slo,
        'alerts': alerts,
        'health': health,
    }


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
        for status in ('failed', 'paused', 'revoked', 'suspended',
                       'pending', 'submitted', 'approved', 'rejected',
                       'expired', 'running', 'partially_applied'):
            if status in by_status:
                attrs['governance.%s.%s' % (key, status)] = int(
                    by_status.get(status) or 0)
    attrs['governance.alerts.count'] = len(summary.get('alerts') or ())
    return {key: value for key, value in attrs.items() if value is not None}


#: 治理事件 OTel 属性白名单（23.18 统一命名；唯一 owner 在本模块）
GOVERNANCE_OTEL_EVENT_FIELDS: Tuple[str, ...] = (
    'change_id', 'execution_ref', 'step_ref', 'artifact_digest',
    'tenant_id', 'env', 'agent_id', 'approval_ref', 'policy_version',
    'effect_kind', 'outcome', 'error_code', 'trace_id',
)
GOVERNANCE_OTEL_EVENT_PREFIX = 'governance'
#: 治理指标名（唯一 owner；exporter/bridge 只读引用）
GOVERNANCE_METRIC_NAMES: Dict[str, str] = {
    'policy_decisions': 'governance.policy.decisions',
    'policy_denied': 'governance.policy.denied',
    'policy_require_approval': 'governance.policy.require_approval',
    'approval_decisions': 'governance.approval.decisions',
    'approval_rejected': 'governance.approval.rejected',
    'approval_expired': 'governance.approval.expired',
    'approval_duration_ms': 'governance.approval.duration_ms',
    'change_total': 'governance.change.executions',
    'step_total': 'governance.step.executions',
    'compensation_total': 'governance.compensation.executions',
    'compensation_failed': 'governance.compensation.failed',
    'effect_unknown': 'governance.effect.unknown',
    'rollout_health_gate_failed': 'governance.rollout.health_gate_failed',
    'registry_verified': 'governance.registry.verifications',
    'registry_verify_failed': 'governance.registry.verify_failed',
    'registry_revoked': 'governance.registry.revoked',
    'flag_evaluations': 'governance.flag.evaluations',
    'flag_rejected': 'governance.flag.rejected',
    'agent_scope_denied': 'governance.agent.scope_denied',
    'agent_budget_exceeded': 'governance.agent.budget_exceeded',
}
#: 事件中禁止进入属性/证据的敏感键（payload/密钥/prompt）
SENSITIVE_EVENT_KEYS = frozenset(
    set(PAYLOAD_FIELDS) | {
        'payload', 'secret', 'token', 'access_token', 'password',
        'api_key', 'authorization', 'prompt', 'rows', 'content_json',
    })


def _attr_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    return str(value)[:256]


def governance_event_attributes(event: Optional[Mapping[str, Any]]
                               ) -> Dict[str, Any]:
    """结构化治理事件 → OTel 属性白名单（禁止 payload/密钥/prompt）。"""
    if not isinstance(event, Mapping) or not event:
        return {}
    attrs: Dict[str, Any] = {}
    event_name = str(event.get('event') or '').strip()
    if event_name:
        attrs['governance.event'] = _attr_value(event_name)
    for field in GOVERNANCE_OTEL_EVENT_FIELDS:
        if field in SENSITIVE_EVENT_KEYS:
            continue
        value = event.get(field)
        if value is None and field == 'tenant_id':
            value = event.get('tenant_id')
        if value is None:
            continue
        if field == 'tenant_id':
            try:
                attrs['governance.tenant_id'] = int(value)
            except (TypeError, ValueError):
                continue
        else:
            attrs['governance.%s' % field] = _attr_value(value)
    if 'governance.trace_id' not in attrs:
        try:
            from telemetry.tracing import TraceContext
            ctx = TraceContext.current()
            if ctx is not None:
                attrs['governance.trace_id'] = str(ctx.trace_id)
        except Exception:  # noqa: BLE001 - 无 telemetry 时不阻断
            pass
    return {key: value for key, value in attrs.items() if value is not None}


def _outcome_of(event: Mapping[str, Any]) -> str:
    return str(
        event.get('outcome') or event.get('status') or event.get('effect')
        or event.get('decision') or '').strip().lower()


def governance_metric_points(event: Optional[Mapping[str, Any]]
                             ) -> List[Dict[str, Any]]:
    """结构化治理事件 → 指标增量点（name/value/unit/attributes）。"""
    if not isinstance(event, Mapping) or not event:
        return []
    name = str(event.get('event') or '').strip()
    attrs = governance_event_attributes(event)
    outcome = _outcome_of(event)
    points: List[Dict[str, Any]] = []

    def add(key: str, value: Any = 1, unit: str = 'count') -> None:
        points.append({
            'name': GOVERNANCE_METRIC_NAMES[key],
            'value': value,
            'unit': unit,
            'attributes': dict(attrs),
        })

    if name == 'policy_decision':
        add('policy_decisions')
        if outcome == 'deny':
            add('policy_denied')
        elif outcome == 'require_approval':
            add('policy_require_approval')
    elif name == 'approval_decided':
        add('approval_decisions')
        if outcome in ('reject', 'rejected'):
            add('approval_rejected')
        duration = event.get('duration_ms')
        if isinstance(duration, (int, float)) and not isinstance(duration, bool):
            add('approval_duration_ms', float(duration), 'ms')
    elif name == 'approval_expired':
        add('approval_expired')
    elif name in ('change_executed', 'change_applied'):
        add('change_total')
    elif name == 'change_step':
        add('step_total')
    elif name in ('change_compensated', 'effect_compensated'):
        add('compensation_total')
        if outcome in ('failed', 'compensation_failed', 'error'):
            add('compensation_failed')
    elif name in ('effect_status_unknown', 'effect_unknown'):
        add('effect_unknown')
    elif name == 'rollout_health_gate_failed':
        add('rollout_health_gate_failed')
    elif name == 'registry_verified':
        add('registry_verified')
        if outcome in ('failed', 'failure', 'error'):
            add('registry_verify_failed')
    elif name in ('registry_verification_failed', 'registry_signature_failed'):
        add('registry_verify_failed')
    elif name == 'registry_revoked':
        add('registry_revoked')
    elif name == 'flag_evaluated':
        add('flag_evaluations')
        reason = str(event.get('reason_code') or '').upper()
        if outcome in ('rejected', 'denied') or any(
                token in reason for token in ('DENIED', 'REJECTED', 'ERROR')):
            add('flag_rejected')
    elif name == 'agent_run_denied':
        code = str(event.get('error_code') or '').upper()
        if code == 'AGENT_SCOPE_DENIED' or outcome == 'scope_denied':
            add('agent_scope_denied')
        elif code == 'AGENT_BUDGET_EXCEEDED' or outcome == 'budget_exceeded':
            add('agent_budget_exceeded')
    elif name == 'agent_budget_exceeded':
        add('agent_budget_exceeded')
    return points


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
        report['append_only_audit'] = append_only_triggers_report(conn)
        return report
    finally:
        if owned:
            conn.close()


# ---------------------------------------------------------------------------
# 审计关键表 append-only / WORM（复用既有备份状态根目录，不建第二备份体系）
# ---------------------------------------------------------------------------

def _trigger_names(conn) -> set:
    try:
        return {str(row[0]) for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()}
    except Exception:  # noqa: BLE001
        return set()


def append_only_triggers_report(db_path_or_conn) -> Dict[str, Any]:
    """校验审计关键表的 append-only 触发器是否齐全（缺失 fail-closed）。"""
    conn, owned = _as_conn(db_path_or_conn)
    try:
        tables = _tables_of(conn)
        triggers = _trigger_names(conn)
        details: Dict[str, Any] = {}
        missing_tables: List[str] = []
        missing_triggers: Dict[str, List[str]] = {}
        for table in APPEND_ONLY_AUDIT_TABLES:
            present = table in tables
            expected = ['trg_%s_no_update' % table, 'trg_%s_no_delete' % table]
            missing = [name for name in expected if name not in triggers]
            details[table] = {
                'present': present,
                'triggers': {
                    name: (name in triggers) for name in expected},
                'missing_triggers': missing if present else [],
            }
            if not present:
                missing_tables.append(table)
            elif missing:
                missing_triggers[table] = missing
        ok = not missing_tables and not missing_triggers
        return {
            'ok': ok,
            'tables': details,
            'missing_tables': missing_tables,
            'missing_triggers': missing_triggers,
        }
    finally:
        if owned:
            conn.close()


def ensure_append_only_triggers(db_path_or_conn) -> Dict[str, Any]:
    """幂等安装 append-only 触发器（SQLite；阻止 UPDATE/DELETE 审计历史）。"""
    conn, owned = _as_conn(db_path_or_conn)
    try:
        tables = _tables_of(conn)
        for table in APPEND_ONLY_AUDIT_TABLES:
            if table not in tables:
                continue
            for suffix, operation in (
                    ('no_update', 'UPDATE'), ('no_delete', 'DELETE')):
                trigger = 'trg_%s_%s' % (table, suffix)
                conn.execute(
                    'CREATE TRIGGER IF NOT EXISTS {0} BEFORE {1} ON {2} '
                    'FOR EACH ROW BEGIN SELECT RAISE(ABORT, '
                    "'{2} is append-only'); END".format(
                        trigger, operation, table))
        if owned:
            conn.commit()
        return append_only_triggers_report(conn)
    finally:
        if owned:
            conn.close()


def _canonical_row(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {str(key): row.get(key) for key in sorted(row.keys())}


def archive_append_only_ledgers(
    db_path_or_conn,
    archive_dir: Optional[Any] = None,
    *,
    environment: str = 'production',
    now: Optional[str] = None,
) -> Dict[str, Any]:
    """归档审计关键表到既有备份状态根目录下的只读 WORM 文件（链式摘要）。"""
    conn, owned = _as_conn(db_path_or_conn)
    try:
        trigger_report = append_only_triggers_report(conn)
        if not trigger_report.get('ok'):
            return {
                'ok': False,
                'error': 'append-only 触发器不齐全（请先 ensure_append_only_triggers）',
                'trigger_report': trigger_report,
            }
        if archive_dir is None:
            from tools.lib import backup_ops
            archive_dir = Path(
                backup_ops.backup_status_path(environment).parent) / 'audit_archive'
        archive_root = Path(archive_dir)
        archive_root.mkdir(parents=True, exist_ok=True)
        created_at = str(now or datetime.now(timezone.utc).isoformat(
            timespec='seconds'))
        index_path = archive_root / 'archive_index.json'
        previous_digest = None
        history: List[Dict[str, Any]] = []
        if index_path.exists():
            try:
                index_data = json.loads(index_path.read_text(encoding='utf-8'))
                history = list(index_data.get('entries') or [])
                if history:
                    previous_digest = history[-1].get('digest')
            except Exception:  # noqa: BLE001 - 索引损坏按无历史但 fail-safe 继续
                previous_digest = None
        tables_payload: Dict[str, List[Dict[str, Any]]] = {}
        row_counts: Dict[str, int] = {}
        tables = _tables_of(conn)
        for table in APPEND_ONLY_AUDIT_TABLES:
            if table not in tables:
                return {
                    'ok': False,
                    'error': '审计关键表缺失: %s' % table,
                    'trigger_report': trigger_report,
                }
            cur = conn.execute(
                'SELECT * FROM {0} ORDER BY rowid ASC'.format(table))
            cols = [desc[0] for desc in cur.description or ()]
            rows = [_canonical_row(dict(zip(cols, row)))
                    for row in cur.fetchall()]
            tables_payload[table] = rows
            row_counts[table] = len(rows)
        stamp = created_at.replace(':', '').replace('-', '')
        stamp = stamp.replace('+0000', 'Z').replace('T', '_')
        file_name = 'audit_archive_%s_%s.jsonl' % (
            stamp, hashlib.sha256(created_at.encode('utf-8')).hexdigest()[:8])
        archive_path = archive_root / file_name
        lines = []
        for table in APPEND_ONLY_AUDIT_TABLES:
            for row in tables_payload[table]:
                lines.append(json.dumps(
                    {'table': table, 'row': row}, ensure_ascii=False,
                    sort_keys=True, separators=(',', ':')))
        body = '\n'.join(lines)
        digest = hashlib.sha256(
            ((previous_digest or '') + '\n' + body).encode('utf-8')
        ).hexdigest()
        try:
            with open(archive_path, 'x', encoding='utf-8', newline='\n') as fh:
                fh.write(body)
                if body:
                    fh.write('\n')
        except FileExistsError:
            return {'ok': False, 'error': '归档文件已存在（拒绝覆盖）: %s'
                    % archive_path}
        try:
            os.chmod(str(archive_path), stat.S_IREAD)
        except OSError:
            pass
        entry = {
            'created_at': created_at,
            'environment': environment,
            'file': str(archive_path),
            'digest': digest,
            'previous_digest': previous_digest,
            'row_counts': row_counts,
            'trigger_report_ok': True,
        }
        history.append(entry)
        index_payload = {
            'schema_version': 1,
            'updated_at': created_at,
            'entries': history[-200:],
        }
        tmp_path = archive_root / '.archive_index.tmp'
        tmp_path.write_text(
            json.dumps(index_payload, ensure_ascii=False, sort_keys=True),
            encoding='utf-8')
        os.replace(str(tmp_path), str(index_path))
        return {
            'ok': True,
            'archive_path': str(archive_path),
            'index_path': str(index_path),
            'digest': digest,
            'previous_digest': previous_digest,
            'row_counts': row_counts,
            'created_at': created_at,
            'read_only': not os.access(str(archive_path), os.W_OK),
        }
    finally:
        if owned:
            conn.close()
