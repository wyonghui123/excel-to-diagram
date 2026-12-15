# -*- coding: utf-8 -*-
"""Case 领域动作可用性规则（平台 provider 的一个实现）。

只声明「当前记录上哪些 Case 动作可用、动态下拉有什么选项」；
动作本身仍由 BO Action 执行，权限仍由注册表 + PermissionService 判定。
状态口径与 ``case_service`` 保持一致，避免 UI 与写面各说一套。
"""
from typing import Any, Dict, List, Optional

from meta.core.case_kernel.config import CaseTypeConfig
from meta.core.case_kernel.executors import get_case_action_def
from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.services.object_ref_resolver import object_type_options
from meta.services.ui_action_availability import register_availability

#: 可推进阶段 / 提出处置 / 取消的状态
_ACTIVE_STATUSES = frozenset({'open', 'in_progress'})
_TERMINAL_STATUSES = frozenset({'closed', 'cancelled'})
#: 与 CaseService.EDITABLE_CASE_STATUSES 对齐（可增删行/关联）
_EDITABLE_STATUSES = frozenset({'draft', 'open', 'in_progress'})

#: Case 动作决策（case_action 子对象）可执行的状态
_ACTION_PENDING_STATUSES = frozenset({'approval_pending'})
_ACTION_CANCELLABLE_STATUSES = frozenset({'proposed', 'approval_pending', 'approved'})

#: [B6-T6] 服务台通用动作 → HelpdeskService.available_actions 动作码
_HELPDESK_ACTION_CODES = {
    'case.claim': 'claim',
    'case.assign': 'assign',
    'case.escalate': 'escalate',
    'case.helpdesk_resolve': 'helpdesk_resolve',
    'case.helpdesk_close': 'helpdesk_close',
    'case.helpdesk_reopen': 'helpdesk_reopen',
}
#: 服务台 profile 判定键（与 helpdesk.HELPDESK_PROFILE_KEY 一致）
_HELPDESK_PROFILE_KEY = 'first_response_hours'


def register_case_availability() -> None:
    """注册 Case / CaseAction 的可用性 provider（幂等）。"""
    register_availability('case', case_availability)
    register_availability('case_action', case_action_availability)


def case_availability(record: Dict[str, Any], action_id: str,
                      base: Dict[str, Any], data_source) -> Optional[Dict[str, Any]]:
    status = str(record.get('status') or '')
    cfg = _case_type_config(data_source, record)

    if action_id == 'case.change_stage':
        if status not in _ACTIVE_STATUSES:
            return _deny('仅进行中的案例可推进阶段')
        return {'input_fields': [_stage_field(cfg, record)]}

    if action_id == 'case.propose_action':
        if status not in _ACTIVE_STATUSES:
            return _deny('仅进行中的案例可提出处置动作')
        return {'input_fields': [_action_code_field(cfg), _remark_field()]}

    if action_id == 'case.resolve':
        if status not in _ACTIVE_STATUSES:
            return _deny('仅进行中的案例可提交解决')
        return None

    if action_id == 'case.verify_effectiveness':
        # 与 CaseService.verify_effectiveness 对齐：仅 resolved 可验证
        if status != 'resolved':
            return _deny('仅已解决案例可做效果验证')
        return {'input_fields': [
            {'field': 'effective', 'label': '验证结论', 'type': 'select',
             'required': True,
             'options': [{'value': True, 'label': '有效'},
                         {'value': False, 'label': '无效'}]},
            {'field': 'evidence_ref', 'label': '证据引用', 'type': 'text'},
        ]}

    if action_id == 'case.close':
        if status != 'resolved':
            return _deny('仅已解决案例可关闭')
        if cfg is not None and cfg.close_requires_verification:
            if not _has_executed_verification(data_source, record.get('id')):
                return _deny('关闭前必须完成效果验证')
        fields: List[Dict[str, Any]] = []
        if cfg is not None and cfg.close_evidence_required:
            fields.append({'field': 'evidence_ref', 'label': '证据引用',
                           'type': 'text', 'required': True})
        return {'input_fields': fields} if fields else None

    if action_id == 'case.reopen':
        if status != 'closed':
            return _deny('仅已关闭案例可重开')
        return {'input_fields': [{'field': 'reason', 'label': '重开原因',
                                  'type': 'textarea', 'required': True}]}

    if action_id == 'case.cancel':
        if status in _TERMINAL_STATUSES:
            return _deny('已关闭或已取消的案例不可取消')
        return {'input_fields': [{'field': 'reason', 'label': '取消原因',
                                  'type': 'textarea', 'required': True}]}

    if action_id == 'case.add_line':
        if status not in _EDITABLE_STATUSES:
            return _deny('仅草稿或处理中的案例可新增受影响行')
        return None

    if action_id == 'case.add_link':
        if status not in _EDITABLE_STATUSES:
            return _deny('仅草稿或处理中的案例可新增关联')
        return {'input_fields': [
            {'field': 'object_type', 'label': '对象类型', 'type': 'select',
             'required': True, 'options': object_type_options()},
            {'field': 'object_id', 'label': '对象 ID', 'type': 'number',
             'required': True},
            {'field': 'relation', 'label': '关系', 'type': 'select',
             'required': True, 'options': _relation_options()},
            {'field': 'remark', 'label': '备注', 'type': 'textarea'},
        ]}

    if action_id == 'case.remove_link':
        if status not in _EDITABLE_STATUSES:
            return _deny('仅草稿或处理中的案例可移除关联')
        return {'input_fields': [{
            'field': 'link_id', 'label': '关联记录', 'type': 'select',
            'required': True, 'options': _link_options(data_source, record.get('id')),
        }]}

    if action_id in _HELPDESK_ACTION_CODES:
        return _helpdesk_action_availability(
            cfg, record, action_id, data_source)

    if action_id in ('case.post_message', 'case.add_internal_note'):
        if cfg is None or _HELPDESK_PROFILE_KEY not in (cfg.config or {}):
            return _deny('该工单类型不是服务台类型')
        if status in _TERMINAL_STATUSES:
            return _deny('已关闭或已取消的工单不可发送消息')
        label = '回复内容' if action_id == 'case.post_message' else '内部备注'
        return {'input_fields': [{
            'field': 'body', 'label': label, 'type': 'textarea',
            'rows': 3, 'required': True}]}

    return None


def case_action_availability(record: Dict[str, Any], action_id: str,
                             base: Dict[str, Any], data_source) -> Optional[Dict[str, Any]]:
    status = str(record.get('status') or '')
    if action_id in ('case.approve_action', 'case.reject_action'):
        if status not in _ACTION_PENDING_STATUSES:
            return _deny('仅待审批的处置动作可审批')
        return None
    if action_id == 'case.cancel_action':
        if status not in _ACTION_CANCELLABLE_STATUSES:
            return _deny('当前状态的处置动作不可取消')
        return None
    if action_id == 'case.execute_action':
        # 与 CaseService.execute_action 对齐：仅 approved 可执行
        if status != 'approved':
            return _deny('仅已批准的处置动作可执行')
        return None
    return None


# ── 动态选项 ──────────────────────────────────────────────────────────

def _case_type_config(data_source, record) -> Optional[CaseTypeConfig]:
    code = str(record.get('case_type_code') or '').strip()
    if not code or data_source is None:
        return None
    try:
        sql, params = apply_tenant_scope(
            'SELECT * FROM case_types WHERE code = ?',
            [code], table='case_types', data_source=data_source)
        rows = data_source.query(sql, params)
        if not rows:
            return None
        return CaseTypeConfig.from_row(rows[0])
    except Exception:  # noqa: BLE001 - 配置缺失时退化为静态动作条
        return None


def _stage_field(cfg: Optional[CaseTypeConfig], record) -> Dict[str, Any]:
    current = str(record.get('stage') or '')
    stages = list(getattr(cfg, 'stages', ()) or ())
    options = [{'value': stage, 'label': stage}
               for stage in stages if stage != current]
    return {'field': 'stage', 'label': '目标阶段', 'type': 'select',
            'required': True, 'options': options}


def _action_code_field(cfg: Optional[CaseTypeConfig]) -> Dict[str, Any]:
    codes = list(getattr(cfg, 'allowed_action_codes', ()) or ())
    options = []
    for code in codes:
        definition = None
        if cfg is not None:
            try:
                definition = get_case_action_def(cfg.code, code)
            except Exception:  # noqa: BLE001
                definition = None
        options.append({'value': code,
                        'label': getattr(definition, 'name', '') or code})
    return {'field': 'action_code', 'label': '处置动作', 'type': 'select',
            'required': True, 'options': options}


def _remark_field() -> Dict[str, Any]:
    return {'field': 'remark', 'label': '说明', 'type': 'textarea', 'rows': 3}


def _relation_options() -> List[Dict[str, str]]:
    """与 case_link.relation 的 DB 枚举保持一致。"""
    return [
        {'value': 'counterparty_document', 'label': '往来单据'},
        {'value': 'finance_document', 'label': '财务单据'},
        {'value': 'claim', 'label': '索赔'},
        {'value': 'inventory_txn', 'label': '库存事务'},
        {'value': 'service_request', 'label': '服务请求'},
        {'value': 'other', 'label': '其他'},
    ]


def _link_options(data_source, case_id) -> List[Dict[str, Any]]:
    if data_source is None or case_id in (None, ''):
        return []
    try:
        sql, params = apply_tenant_scope(
            'SELECT id, object_type, object_id FROM case_links WHERE case_id = ? '
            'ORDER BY id', [case_id], table='case_links', data_source=data_source)
        rows = data_source.query(sql, params)
    except Exception:  # noqa: BLE001
        return []
    return [{'value': row.get('id'),
             'label': '%s #%s' % (row.get('object_type') or '', row.get('object_id'))}
            for row in rows]


def _has_executed_verification(data_source, case_id) -> bool:
    if data_source is None or case_id in (None, ''):
        return False
    try:
        rows = data_source.query(
            "SELECT 1 FROM case_actions WHERE case_id = ? AND action_group = ? "
            "AND status = 'executed' LIMIT 1",
            [case_id, 'verification'])
        return bool(rows)
    except Exception:  # noqa: BLE001
        return False


def _helpdesk_action_availability(cfg: Optional[CaseTypeConfig], record,
                                  action_id: str,
                                  data_source) -> Dict[str, Any]:
    """服务台动作可用性唯一来源 = HelpdeskService.available_actions。"""
    if cfg is None or _HELPDESK_PROFILE_KEY not in (cfg.config or {}):
        return _deny('该工单类型不是服务台类型')
    code = _HELPDESK_ACTION_CODES[action_id]
    try:
        from meta.services.helpdesk import HelpdeskService
        items = HelpdeskService(data_source).available_actions(record.get('id'))
    except Exception:  # noqa: BLE001 - 可用性判定失败按不可用处理
        return _deny('无法判定工单动作可用性')
    matched = next(
        (item for item in (items or []) if item.get('code') == code), None)
    if matched is None:
        return _deny('该工单类型未开启此动作')
    result: Dict[str, Any] = {
        'enabled': bool(matched.get('enabled')),
        'reason': matched.get('reason') or '',
    }
    config = cfg.config or {}
    if action_id == 'case.escalate':
        result['input_fields'] = [
            {'field': 'severity', 'label': '严重度', 'type': 'select',
             'required': True,
             'options': [{'value': 'major', 'label': 'major'},
                         {'value': 'critical', 'label': 'critical'}]},
            {'field': 'reason', 'label': '升级原因', 'type': 'textarea'},
        ]
    elif action_id == 'case.helpdesk_resolve':
        close_codes = list(config.get('close_codes') or [])
        if close_codes:
            result['input_fields'] = [
                {'field': 'resolution_note', 'label': '解决说明',
                 'type': 'textarea', 'rows': 3, 'required': True},
                {'field': 'close_code', 'label': '关闭原因', 'type': 'select',
                 'required': bool(cfg.close_requires_verification),
                 'options': [{'value': code, 'label': code}
                             for code in close_codes]},
            ]
    return result


def _deny(reason: str) -> Dict[str, Any]:
    return {'enabled': False, 'reason': reason}
