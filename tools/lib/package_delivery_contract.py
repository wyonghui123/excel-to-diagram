# -*- coding: utf-8 -*-
"""分层包交付契约映射（AI-L9 / spec-layered-config-delivery §9 决策 5/8、§11）。

本模块固定**契约**；运行时账本/导入由 `meta/services/rule_package_delivery_service.py`
与 `meta/migrations/v624__package_deployments.py` 落地（CD-4 2026-12-19，用户授权门禁）：
- 扩展包/配置包/计划 hash 复用 ``release_manifest.canonical_json_sha256``；
- 包/配置/种子动作审批环境变量以 ``release_gate.APPROVAL_ENV_VARS`` 为唯一 owner；
- ``package_deployments`` 独立账本字段契约（与 ``app_deployments``/``release_history`` 分轨）；
- topology 包/扩展路径键与 deploy_topology.yaml 校验对齐。
"""
from __future__ import annotations

import re
from typing import Any, Dict, Mapping, Tuple

from tools.lib.release_gate import APPROVAL_ENV_VARS
from tools.lib.release_manifest import canonical_json_sha256

#: 包/配置/种子专用审批动作（必须在 APPROVAL_ENV_VARS 中 fail-closed）
PACKAGE_APPROVAL_ACTIONS: Tuple[str, ...] = (
    'package-install', 'package-upgrade', 'config-apply',
    'config-revert', 'seed-apply',
)

#: topology 新增包/扩展根路径键（与 deploy_topology.yaml / validate 对齐）
TOPOLOGY_PACKAGE_PATH_KEYS: Tuple[str, ...] = (
    'packages_root', 'extensions_root',
)

#: 独立包部署账本（§9 决策 8；不复用 app_deployments / release_history.jsonl）
PACKAGE_LEDGER_TABLE = 'package_deployments'
PACKAGE_LEDGER_FIELDS: Tuple[str, ...] = (
    'package_code', 'package_type', 'version', 'package_sha256',
    'plan_hash', 'tenant_id', 'env', 'status', 'previous_version',
    'rollback_ref', 'approval', 'operator', 'code_release_id',
    'components',
)
PACKAGE_LEDGER_REQUIRED_FIELDS: Tuple[str, ...] = (
    'package_code', 'package_type', 'version', 'package_sha256',
    'plan_hash', 'tenant_id', 'env', 'status',
)
PACKAGE_LEDGER_STATUSES: Tuple[str, ...] = (
    'pending', 'applied', 'partial', 'failed', 'reverted',
)
_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')


class PackageDeliveryContractError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def package_plan_hash(plan_payload: Any) -> str:
    """确定性计划 hash（无时间戳/随机数；复用 release_manifest 规范）。"""
    return canonical_json_sha256(plan_payload)


def package_approval_env(action: str) -> str:
    """返回动作审批环境变量；未登记动作 fail-closed。"""
    env_var = APPROVAL_ENV_VARS.get(action)
    if not env_var:
        raise PackageDeliveryContractError(
            'PACKAGE_APPROVAL_ACTION_UNKNOWN',
            '包/配置动作未登记审批环境变量: %r' % (action,))
    return env_var


def validate_package_deployment_record(record: Mapping[str, Any]) -> Dict[str, Any]:
    """校验独立 package_deployments 账本记录契约（纯校验，不写库）。"""
    if not isinstance(record, Mapping):
        raise PackageDeliveryContractError(
            'PACKAGE_LEDGER_INVALID', '部署账本记录必须是对象')
    missing = [
        field for field in PACKAGE_LEDGER_REQUIRED_FIELDS
        if record.get(field) in (None, '')
    ]
    if missing:
        raise PackageDeliveryContractError(
            'PACKAGE_LEDGER_INVALID',
            '部署账本记录缺少必填字段: %s' % ','.join(missing))
    for field in ('package_sha256', 'plan_hash'):
        value = str(record.get(field))
        if not _SHA256_RE.match(value):
            raise PackageDeliveryContractError(
                'PACKAGE_LEDGER_INVALID',
                '%s 必须为 64 位小写 sha256: %r' % (field, value))
    status = str(record.get('status'))
    if status not in PACKAGE_LEDGER_STATUSES:
        raise PackageDeliveryContractError(
            'PACKAGE_LEDGER_INVALID',
            'status 非法: %r（合法: %s）'
            % (status, '/'.join(PACKAGE_LEDGER_STATUSES)))
    components = record.get('components')
    if components is not None and not isinstance(components, (list, tuple)):
        raise PackageDeliveryContractError(
            'PACKAGE_LEDGER_INVALID', 'components 必须为结果明细列表')
    return dict(record)


__all__ = [
    'PACKAGE_APPROVAL_ACTIONS',
    'TOPOLOGY_PACKAGE_PATH_KEYS',
    'PACKAGE_LEDGER_TABLE',
    'PACKAGE_LEDGER_FIELDS',
    'PACKAGE_LEDGER_REQUIRED_FIELDS',
    'PACKAGE_LEDGER_STATUSES',
    'PackageDeliveryContractError',
    'package_plan_hash',
    'package_approval_env',
    'validate_package_deployment_record',
]
