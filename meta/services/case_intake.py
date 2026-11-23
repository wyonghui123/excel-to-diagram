# -*- coding: utf-8 -*-
"""[K9c 2026-11-20] 服务/GRC 开案钩子与来源状态回写。

依据: docs/specs/spec-platform-case-2026-11-19/spec-k9-service-case-draft.md §6 / §7
分层纪律:
- 受理层 `service_requests` 不改造成 Case，仅单向开案；
- 适配器只负责「读来源 + 归一字段」，不写案件表；
- 严重度派生只读 `control_parameter_defs`（经 ControlParameterResolver），
  参数缺失不回落到代码常量，而是回退 `case_type.default_severity`；
- 幂等键 = (tenant_id, source_object_type, source_object_id, status<>'cancelled')；
- 回写只在关闭路径发生，且失败只记日志（不影响已关闭的案件）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Mapping, Optional

from meta.core.case_kernel.config import CaseTypeConfig
from meta.core.meta_repository import MetaRepository
from meta.core.state_action import apply_state
from meta.core.tenant_context import current_tenant_id
from meta.services.case_service import CaseError, CaseService
from meta.services.control_parameter_service import ControlParameterResolver

logger = logging.getLogger(__name__)

SOURCE_SERVICE_REQUEST = 'service_request'
SOURCE_DELIVERY = 'delivery'

CASE_TYPE_COMPLAINT = 'CUSTOMER_COMPLAINT'

#: 可开案来源状态
OPENABLE_SOURCE_STATUSES = ('submitted', 'approved')

#: 案件关闭时允许回写为 closed 的来源状态（与 transitions.close_on_case 一致）
CLOSABLE_SOURCE_STATUSES = ('submitted', 'approved', 'completed')

SEVERITY_CRITICAL_PARAM = 'case.severity.critical_threshold'
SEVERITY_MAJOR_PARAM = 'case.severity.major_threshold'


def _load_service_request(data_source: Any, source_id: Any,
                          tenant_id: int) -> Optional[Dict[str, Any]]:
    rows = data_source.query(
        'SELECT * FROM service_requests WHERE id = ? AND tenant_id = ?',
        [source_id, tenant_id])
    return rows[0] if rows else None


def _service_request_lines(data_source: Any, request_id: Any,
                           tenant_id: int) -> list:
    return data_source.query(
        'SELECT * FROM service_request_lines WHERE request_id = ? AND tenant_id = ? '
        'AND status <> ? ORDER BY id', [request_id, tenant_id, 'cancelled'])


#: 来源适配器：case_type_code + loader；enabled=False 表示「登记但不启用」
_ADAPTERS: Dict[str, Dict[str, Any]] = {
    SOURCE_SERVICE_REQUEST: {
        'enabled': True,
        'case_type_code': CASE_TYPE_COMPLAINT,
        'loader': _load_service_request,
    },
    SOURCE_DELIVERY: {
        'enabled': False,
        'case_type_code': None,
        'loader': None,
    },
}


def registered_source_types() -> tuple:
    return tuple(sorted(_ADAPTERS))


def _derive_severity(data_source: Any, cfg: CaseTypeConfig,
                     impact: Any, urgency: Any) -> Optional[str]:
    """impact + urgency → severity；缺任一维或参数缺失时返回 None（回落默认值）。"""
    if impact in (None, '') or urgency in (None, ''):
        return None
    try:
        total = float(impact) + float(urgency)
    except (TypeError, ValueError):
        raise CaseError(
            'CASE_TYPE_INVALID',
            'impact / urgency 必须是数字，实际 {0!r}/{1!r}'.format(impact, urgency))

    resolver = ControlParameterResolver(data_source)
    params = resolver.resolve_many(
        [SEVERITY_CRITICAL_PARAM, SEVERITY_MAJOR_PARAM], {})
    critical = params.get(SEVERITY_CRITICAL_PARAM)
    major = params.get(SEVERITY_MAJOR_PARAM)
    if critical is None or major is None:
        return None
    if total >= float(critical):
        return 'critical'
    if total >= float(major):
        return 'major'
    return 'minor'


def _find_open_case(data_source: Any, source_type: str, source_id: Any,
                    tenant_id: int) -> Optional[Dict[str, Any]]:
    rows = data_source.query(
        "SELECT * FROM cases WHERE tenant_id = ? AND source_object_type = ? "
        "AND source_object_id = ? AND status <> 'cancelled' ORDER BY id LIMIT 1",
        [tenant_id, source_type, str(source_id)])
    return rows[0] if rows else None


def open_from_source(
        data_source: Any,
        source_object_type: str,
        source_object_id: Any,
        *,
        reason_code: Optional[str] = None,
        severity: Optional[str] = None,
        impact: Any = None,
        urgency: Any = None,
        liability_party_type: Optional[str] = None,
        liability_party_id: Any = None,
        parent_case_id: Any = None,
        title: Optional[str] = None,
        description: Optional[str] = None,
        owner_user_id: Any = None,
        org_id: Any = None,
        actor: str = '',
        commit: bool = True,
        **extra: Any) -> Optional[Dict[str, Any]]:
    """从来源对象开案（幂等）。来源不可开案时返回 None。

    - 仅 `submitted` / `approved` 的来源开案；
    - 同一来源已有未取消案件 → 直接返回该案件；
    - 责任方：`liability_mode='required'` 必填且在类型清单内；
    - 严重度：显式 severity 优先，否则 impact+urgency 派生，参数缺失回落默认值。
    """
    src_type = str(source_object_type or '').strip()
    adapter = _ADAPTERS.get(src_type)
    if adapter is None or not adapter.get('enabled'):
        raise CaseError(
            'CASE_SOURCE_UNSUPPORTED',
            '来源类型 {0!r} 未启用开案适配器（已登记: {1}）'.format(
                src_type, list(_ADAPTERS)))

    tenant_id = int(current_tenant_id() or 1)
    loader = adapter['loader']
    source = loader(data_source, source_object_id, tenant_id) if loader else None
    if not source:
        return None
    if str(source.get('status') or '') not in OPENABLE_SOURCE_STATUSES:
        return None

    existing = _find_open_case(data_source, src_type, source_object_id, tenant_id)
    if existing:
        return existing

    service = CaseService(data_source)
    case_type_code = adapter['case_type_code']
    type_row = service._locate_case_type({'case_type_code': case_type_code})
    cfg = CaseTypeConfig.from_row(type_row)

    party_type = str(liability_party_type or '').strip() or None
    if cfg.liability_mode == 'required':
        if not party_type:
            raise CaseError(
                'CASE_LIABILITY_REQUIRED',
                '类型 {0} 责任方必填（liability_party_type）'.format(cfg.code))
        if cfg.liability_party_types and party_type not in cfg.liability_party_types:
            raise CaseError(
                'CASE_LIABILITY_INVALID',
                '责任方类型 {0!r} 不在 {1} 的允许值 {2} 内'.format(
                    party_type, cfg.code, list(cfg.liability_party_types)))

    derived_severity = severity or _derive_severity(data_source, cfg, impact, urgency)

    lines = []
    for row in _service_request_lines(data_source, source.get('id'), tenant_id):
        lines.append({
            'source_line_type': 'service_request_line',
            'source_line_id': row.get('id'),
            'item_id': row.get('item_id'),
            'uom_id': row.get('uom_id'),
            'qty_affected': row.get('qty') or 0,
            'remark': row.get('description'),
        })

    payload = {
        'case_type_code': case_type_code,
        'source_object_type': src_type,
        'source_object_id': source.get('id'),
        'source_doc_no': source.get('request_no'),
        'title': title or source.get('title'),
        'description': description or source.get('description'),
        'reason_code': reason_code,
        'severity': derived_severity,
        'liability_party_type': party_type,
        'liability_party_id': liability_party_id,
        'parent_case_id': parent_case_id,
        'owner_user_id': owner_user_id or source.get('owner_user_id'),
        'org_id': org_id or source.get('provider_org_id')
                or source.get('requester_org_id'),
        'lines': lines,
    }
    payload.update(extra)
    return service.open_case(payload, actor=actor, commit=commit)


def sync_source_on_close(data_source: Any, case_id: Any,
                         actor: str = '') -> bool:
    """案件关闭后单向回写来源状态；失败只记日志并返回 False。"""
    try:
        rows = data_source.query(
            'SELECT * FROM cases WHERE id = ? AND tenant_id = ?',
            [case_id, int(current_tenant_id() or 1)])
        if not rows:
            return False
        case = rows[0]
        src_type = str(case.get('source_object_type') or '')
        adapter = _ADAPTERS.get(src_type)
        if not adapter or not adapter.get('enabled'):
            return False
        if src_type != SOURCE_SERVICE_REQUEST:
            return False
        source_id = case.get('source_object_id')
        if source_id in (None, ''):
            return False
        # 来源状态经仓储读取（含租户谓词），再按声明迁移关闭
        source = MetaRepository(data_source, 'service_request').fetch(
            source_id, columns='*')
        if not source or str(source.get('status') or '') not in (
                CLOSABLE_SOURCE_STATUSES):
            return False
        apply_state(
            data_source, 'service_request', 'service_requests',
            'close_on_case', source.get('id'),
            extra_fields={'closed_at': _ts(), 'updated_by': actor or None},
            record=source)
        return True
    except Exception as exc:  # noqa: BLE001 - 回写失败不影响关闭
        logger.warning('sync_source_on_close 失败 case_id=%r: %s', case_id, exc)
        return False


def _ts() -> str:
    from datetime import datetime
    return datetime.now().isoformat(sep=' ', timespec='seconds')


__all__ = [
    'OPENABLE_SOURCE_STATUSES',
    'SOURCE_SERVICE_REQUEST',
    'open_from_source',
    'registered_source_types',
    'sync_source_on_close',
]
