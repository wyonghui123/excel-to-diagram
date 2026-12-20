# -*- coding: utf-8 -*-
"""治理控制面只读投影 PoC（TG-0.3 / PR-0.3）。

边界（spec-saas-transport-agent-governance §0.3/§4.1/§17.7）：
  · 纯只读：仅执行 SELECT/读取既有 release_history 记录，聚合“虚拟 change 视图”，
    不建表、不写库、不改变任何 API 默认行为；
  · 既有账本为事实源：package_deployments / seed_deployments /
    extension_package_installations / release_history.jsonl；
  · 不读取/返回 payload 列（components_json/result_json/managed_json 等），
    缺失表/查询失败按降级处理并记录 warning。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from meta.core.extension_package_contract import (
    EXTENSION_PACKAGE_TYPES,
    INSTALLATION_TABLE,
)
from meta.core.master_data_seed_contract import SEED_LEDGER_TABLE
from tools.lib.package_delivery_contract import PACKAGE_LEDGER_TABLE

GOVERNANCE_PROJECTION_OWNER = 'meta/core/governance_projection.py'
PROJECTION_VERSION = '0.1'

#: 来源清单（顺序固定，便于幂等输出）
PROJECTION_SOURCES: Tuple[str, ...] = (
    PACKAGE_LEDGER_TABLE,
    SEED_LEDGER_TABLE,
    INSTALLATION_TABLE,
    'release_history',
)

_PACKAGE_COLUMNS = (
    'id, tenant_id, env, package_code, package_type, version, '
    'package_sha256, plan_hash, status, previous_version, operator, '
    'approval, code_release_id, created_at, updated_at')
_SEED_COLUMNS = (
    'id, tenant_id, env, seed_code, version, seed_sha256, plan_hash, '
    'status, approval, applied_by, applied_at, code_release_id, '
    'created_at, updated_at')
_INSTALL_COLUMNS = (
    'id, tenant_id, publisher, namespace, package_code, installed_version, '
    'package_type, status, source_deployment_id, installed_at, updated_at')

_PACKAGE_STATUS_MAP = {
    'pending': 'submitted',
    'applied': 'applied',
    'partial': 'partially_applied',
    'failed': 'failed',
    'reverted': 'rolled_back',
}
_SEED_STATUS_MAP = dict(_PACKAGE_STATUS_MAP)
_INSTALL_STATUS_MAP = {
    'installed': 'applied',
    'active': 'applied',
    'enabled': 'applied',
    'upgraded': 'applied',
    'pending': 'submitted',
    'upgrading': 'applying',
    'disabled': 'skipped',
    'uninstalled': 'rolled_back',
    'failed': 'failed',
}
_RELEASE_RESULT_MAP = {
    'DEPLOYED': 'applied',
    'success': 'applied',
    'FAILED': 'failed',
    'ROLLED_BACK': 'rolled_back',
    'PENDING_VERIFY': 'applying',
}
_RELEASE_RECORD_FIELDS = (
    'id', 'env', 'action', 'version', 'previous_version', 'commit',
    'artifact_sha256', 'operator', 'approval', 'result', 'started_at',
    'finished_at',
)


def _rows(ds: Any, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    try:
        return [dict(row) for row in ds.query(sql, tuple(params)) or ()]
    except Exception as exc:  # noqa: BLE001 - 表缺失/后端差异降级
        raise _SourceUnavailable(str(exc)) from exc


class _SourceUnavailable(RuntimeError):
    pass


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


def _select(table: str, columns: str, clauses: List[str]) -> str:
    where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
    return 'SELECT {0} FROM {1}{2}'.format(columns, table, where)


def _text(value: Any) -> str:
    return str(value or '').strip()


def _map_status(
    mapping: Mapping[str, str],
    raw: Any,
    *,
    source: str,
    warnings: List[Dict[str, Any]],
) -> str:
    text = _text(raw)
    if text in mapping:
        return mapping[text]
    lowered = text.lower()
    for key, value in mapping.items():
        if key.lower() == lowered:
            return value
    warnings.append({
        'code': 'PROJECTION_STATUS_UNMAPPED',
        'source': source,
        'status': raw,
    })
    return 'failed'


def _sanitize_approval(value: Any) -> Optional[Dict[str, Any]]:
    if isinstance(value, Mapping):
        return {
            key: value.get(key)
            for key in ('deploy', 'rollback', 'migration')
            if key in value
        }
    return None


def _package_item(row: Mapping[str, Any], warnings: List[Dict[str, Any]]
                  ) -> Dict[str, Any]:
    ledger_id = row.get('id')
    package_type = _text(row.get('package_type'))
    change_type = 'extension_package' \
        if package_type in EXTENSION_PACKAGE_TYPES else 'config_package'
    code = _text(row.get('package_code'))
    version = _text(row.get('version'))
    return {
        'change_code': 'LDG-PKG-%s' % ledger_id,
        'source': PACKAGE_LEDGER_TABLE,
        'source_id': ledger_id,
        'change_type': change_type,
        'title': '%s@%s' % (code, version) if code else 'package',
        'tenant_id': row.get('tenant_id'),
        'env': _text(row.get('env')) or None,
        'ring_code': None,
        'publisher': None,
        'namespace': None,
        'package_code': code or None,
        'package_version': version or None,
        'artifact_sha256': _text(row.get('package_sha256')) or None,
        'plan_hash': _text(row.get('plan_hash')) or None,
        'status': _map_status(
            _PACKAGE_STATUS_MAP, row.get('status'),
            source=PACKAGE_LEDGER_TABLE, warnings=warnings),
        'ledger_status': _text(row.get('status')),
        'requested_by': _text(row.get('operator')) or None,
        'approval': _sanitize_approval(row.get('approval')),
        'result_ref': '%s:%s' % (PACKAGE_LEDGER_TABLE, ledger_id),
        'updated_at': row.get('updated_at') or row.get('created_at'),
        'projection_only': True,
    }


def _seed_item(row: Mapping[str, Any], warnings: List[Dict[str, Any]]
               ) -> Dict[str, Any]:
    ledger_id = row.get('id')
    code = _text(row.get('seed_code'))
    version = _text(row.get('version'))
    return {
        'change_code': 'LDG-SEED-%s' % ledger_id,
        'source': SEED_LEDGER_TABLE,
        'source_id': ledger_id,
        'change_type': 'seed',
        'title': '%s@%s' % (code, version) if code else 'seed',
        'tenant_id': row.get('tenant_id'),
        'env': _text(row.get('env')) or None,
        'ring_code': None,
        'publisher': None,
        'namespace': None,
        'package_code': code or None,
        'package_version': version or None,
        'artifact_sha256': _text(row.get('seed_sha256')) or None,
        'plan_hash': _text(row.get('plan_hash')) or None,
        'status': _map_status(
            _SEED_STATUS_MAP, row.get('status'),
            source=SEED_LEDGER_TABLE, warnings=warnings),
        'ledger_status': _text(row.get('status')),
        'requested_by': _text(row.get('applied_by')) or None,
        'approval': _sanitize_approval(row.get('approval')),
        'result_ref': '%s:%s' % (SEED_LEDGER_TABLE, ledger_id),
        'updated_at': row.get('updated_at') or row.get('applied_at'),
        'projection_only': True,
    }


def _install_item(row: Mapping[str, Any], warnings: List[Dict[str, Any]]
                  ) -> Dict[str, Any]:
    ledger_id = row.get('id')
    code = _text(row.get('package_code'))
    version = _text(row.get('installed_version'))
    return {
        'change_code': 'LDG-EPI-%s' % ledger_id,
        'source': INSTALLATION_TABLE,
        'source_id': ledger_id,
        'change_type': 'extension_package',
        'title': '%s@%s' % (code, version) if code else 'installation',
        'tenant_id': row.get('tenant_id'),
        'env': None,
        'ring_code': None,
        'publisher': _text(row.get('publisher')) or None,
        'namespace': _text(row.get('namespace')) or None,
        'package_code': code or None,
        'package_version': version or None,
        'artifact_sha256': None,
        'plan_hash': None,
        'status': _map_status(
            _INSTALL_STATUS_MAP, row.get('status'),
            source=INSTALLATION_TABLE, warnings=warnings),
        'ledger_status': _text(row.get('status')),
        'requested_by': None,
        'approval': None,
        'result_ref': '%s:%s' % (INSTALLATION_TABLE, ledger_id),
        'updated_at': row.get('updated_at') or row.get('installed_at'),
        'projection_only': True,
        'source_deployment_id': row.get('source_deployment_id'),
    }


def _release_item(record: Mapping[str, Any], warnings: List[Dict[str, Any]]
                  ) -> Optional[Dict[str, Any]]:
    clean = {
        key: record.get(key) for key in _RELEASE_RECORD_FIELDS
        if key in record}
    record_id = _text(clean.get('id'))
    if not record_id:
        return None
    env = _text(clean.get('env')) or None
    action = _text(clean.get('action')) or None
    return {
        'change_code': 'LDG-REL-%s' % record_id,
        'source': 'release_history',
        'source_id': record_id,
        'change_type': 'code_release',
        'title': _text(clean.get('version')) or record_id,
        'tenant_id': 0,
        'env': env,
        'ring_code': None,
        'publisher': None,
        'namespace': None,
        'package_code': None,
        'package_version': _text(clean.get('version')) or None,
        'artifact_sha256': _text(clean.get('artifact_sha256')) or None,
        'plan_hash': None,
        'status': _map_status(
            _RELEASE_RESULT_MAP, clean.get('result'),
            source='release_history', warnings=warnings),
        'ledger_status': _text(clean.get('result')),
        'requested_by': _text(clean.get('operator')) or None,
        'approval': _sanitize_approval(clean.get('approval')),
        'result_ref': 'release_history:%s' % record_id,
        'updated_at': clean.get('finished_at') or clean.get('started_at'),
        'projection_only': True,
        'action': action,
    }


def project_virtual_changes(
    ds: Any,
    *,
    release_records: Optional[Iterable[Mapping[str, Any]]] = None,
    tenant_id: Optional[int] = None,
    env: Optional[str] = None,
    limit: Optional[int] = None,
) -> Dict[str, Any]:
    """从既有账本 + release_history 聚合只读虚拟 change 视图（幂等）。"""
    warnings: List[Dict[str, Any]] = []
    sources: Dict[str, Dict[str, Any]] = {}
    counts: Dict[str, int] = {}
    items: List[Dict[str, Any]] = []

    def _collect(
        name: str,
        table: str,
        columns: str,
        *,
        has_env: bool,
        mapper: Any,
    ) -> None:
        clauses, params = _filters(tenant_id, env, has_env=has_env)
        try:
            rows = _rows(ds, _select(table, columns, clauses), params)
        except _SourceUnavailable as exc:
            sources[name] = {'available': False, 'error': str(exc)[:200]}
            counts[name] = 0
            warnings.append({
                'code': 'PROJECTION_SOURCE_UNAVAILABLE',
                'source': name,
                'message': str(exc)[:200],
            })
            return
        sources[name] = {'available': True}
        counts[name] = len(rows)
        for row in rows:
            items.append(mapper(row, warnings))

    _collect(PACKAGE_LEDGER_TABLE, PACKAGE_LEDGER_TABLE, _PACKAGE_COLUMNS,
             has_env=True, mapper=_package_item)
    _collect(SEED_LEDGER_TABLE, SEED_LEDGER_TABLE, _SEED_COLUMNS,
             has_env=True, mapper=_seed_item)
    _collect(INSTALLATION_TABLE, INSTALLATION_TABLE, _INSTALL_COLUMNS,
             has_env=False, mapper=_install_item)

    release_count = 0
    release_error: Optional[str] = None
    if release_records is None:
        sources['release_history'] = {'available': True, 'provided': False}
    else:
        try:
            for record in release_records:
                if not isinstance(record, Mapping):
                    continue
                item = _release_item(record, warnings)
                if item is not None:
                    items.append(item)
                    release_count += 1
            sources['release_history'] = {'available': True, 'provided': True}
        except Exception as exc:  # noqa: BLE001 - 降级
            release_error = str(exc)[:200]
            sources['release_history'] = {
                'available': False, 'provided': True, 'error': release_error}
            warnings.append({
                'code': 'PROJECTION_SOURCE_UNAVAILABLE',
                'source': 'release_history',
                'message': release_error,
            })
    counts['release_history'] = release_count

    if env not in (None, ''):
        env_text = str(env)
        items = [item for item in items if item.get('env') == env_text]
    if tenant_id is not None:
        items = [
            item for item in items
            if item.get('tenant_id') == int(tenant_id)]
    items.sort(key=lambda item: (
        str(item.get('updated_at') or ''), str(item.get('change_code'))))
    total = len(items)
    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise ValueError('limit 必须为非负整数')
        items = items[:limit]
    return {
        'projection_version': PROJECTION_VERSION,
        'read_only': True,
        'sources_generated_from': PROJECTION_SOURCES,
        'filters': {'tenant_id': tenant_id, 'env': env, 'limit': limit},
        'items': items,
        'total': total,
        'counts': counts,
        'sources': sources,
        'warnings': warnings,
    }


__all__ = [
    'GOVERNANCE_PROJECTION_OWNER',
    'PROJECTION_VERSION',
    'PROJECTION_SOURCES',
    'project_virtual_changes',
]
