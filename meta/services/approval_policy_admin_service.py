# -*- coding: utf-8 -*-
"""审批策略配置服务（M3 / spec-approval-workflow §6）

真源 = ``approval_policies`` 三表（v178 建表 / v276 增 version）。
本模块只做配置期读写（校验 + 版本递增 + 子表整体替换），**不实现命中判定**：
试算一律委托 ``DocumentApprovalResolver``（D-AP-08，薄适配，零新逻辑）。

版本口径（D-AP-07）：
  · 新建 version = 1；
  · 每次保存 version + 1，并随任务快照冻结；策略变更不回溯在途任务。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from meta.core.approval_condition import (
    APPROVAL_CONDITION_GROUP_INVALID,
    APPROVAL_CONDITION_LOGIC_INVALID,
    CONDITION_MODES,
    DEFAULT_CONDITION_MODE,
    condition_groups_snapshot,
    normalize_condition_mode,
)
from meta.core.approval_meta_loader import get_approval_meta
from meta.core.models import registry
from meta.core.rule_predicate import OPERATOR_ALIASES, normalize_operator
from meta.core.guard_support import is_blank as _blank
from meta.core.coercion import now_str
from meta.core.sql_paging import page_query
from meta.core.tenant_sql_guard import (
    tenant_condition, tenant_scoped_execute, tenant_scoped_query,
)

logger = logging.getLogger(__name__)

POLICY_TABLE = 'approval_policies'
CONDITION_TABLE = 'approval_policy_conditions'
STEP_TABLE = 'approval_policy_steps'

_AP_ACTIVE = 'active'
_AP_INACTIVE = 'inactive'
_AP_DRAFT = 'draft'
VALID_STATUSES: Tuple[str, ...] = (_AP_ACTIVE, _AP_INACTIVE, _AP_DRAFT)
VALID_APPROVE_MODES: Tuple[str, ...] = ('any', 'all', 'serial')
#: [M5 2026-11-15] 取人器枚举（spec §9.5）；除 user 外均为运行期解析
VALID_APPROVER_TYPES: Tuple[str, ...] = (
    'user', 'role', 'org', 'position', 'group',
    'manager', 'manager_chain', 'position_hierarchy', 'job_level',
    'expression', 'initiator_choice',
)
#: [M5 2026-11-15] 动作三态（spec §9.4）：必审 / 自动通过 / 知会
VALID_ACTION_TYPES: Tuple[str, ...] = ('approve', 'auto', 'notify')
VALID_TASK_TYPES: Tuple[str, ...] = (
    'approval', 'work_order', 'review', 'inspection', 'reminder',
)
#: 与 rule_predicate.OPERATOR_ALIASES 同源，避免第二份运算符清单
OPERATORS: Tuple[str, ...] = tuple(sorted(set(OPERATOR_ALIASES.values())))


# ----------------------------------------------------------------------
# 小工具
# ----------------------------------------------------------------------
def _int(value: Any, default: Optional[int] = None, label: str = '') -> Optional[int]:
    if _blank(value):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError('%s 必须是整数' % (label or '取值'))


def _task_type(value: Any) -> str:
    """[M5] 任务类型（默认 approval）；审批只是枚举值之一（spec §9.4）。"""
    text = str(value or 'approval').strip().lower()
    if text not in VALID_TASK_TYPES:
        raise ValueError('task_type 必须是 %s' % '/'.join(VALID_TASK_TYPES))
    return text


def _float(value: Any, label: str = '') -> Optional[float]:
    if _blank(value):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValueError('%s 必须是数字' % (label or '取值'))


def _dt(value: Any, label: str = '') -> Optional[str]:
    if _blank(value):
        return None
    text = str(value).strip().replace('T', ' ')
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt).strftime('%Y-%m-%d %H:%M:%S')
        except ValueError:
            continue
    raise ValueError('%s 不是合法日期（YYYY-MM-DD[ HH:MM:SS]）' % (label or '时间'))


def _require_approvable(scope_bo: str) -> Dict[str, Any]:
    """策略只能挂在「已声明 approval.table」的对象上（D-AP-01 唯一接入判据）。"""
    meta = get_approval_meta(scope_bo)
    if not meta.get('table'):
        raise ValueError('对象 %s 未声明 approval.table，不能配置审批策略' % scope_bo)
    return meta


# ----------------------------------------------------------------------
# 条件 / 步骤归一
# ----------------------------------------------------------------------
def _condition_row(raw: Any, index: int) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError('条件 #%d 必须是对象' % (index + 1))
    field_id = str(raw.get('field_id') or '').strip()
    if not field_id:
        raise ValueError('条件 #%d 缺少 field_id' % (index + 1))

    operator = normalize_operator(raw.get('operator') or '=')
    if operator not in OPERATORS:
        raise ValueError('条件 #%d 运算符 %s 不受支持' % (index + 1, raw.get('operator')))

    logic = str(raw.get('logic') or 'and').strip().lower()
    if logic != 'and':
        # 每行 logic 固定 and；组间 OR 由策略 condition_mode=any_group 表达
        raise ValueError(
            '[%s] 条件 #%d 仅支持 and（组间 OR 请使用 condition_mode=any_group）'
            % (APPROVAL_CONDITION_LOGIC_INVALID, index + 1))

    raw_group = raw.get('group_no', 1)
    try:
        group_no = int(1 if _blank(raw_group) else raw_group)
    except (TypeError, ValueError):
        raise ValueError('[%s] 条件 #%d group_no 必须是正整数'
                         % (APPROVAL_CONDITION_GROUP_INVALID, index + 1))
    if isinstance(raw_group, bool) or group_no < 1:
        raise ValueError('[%s] 条件 #%d group_no 必须是正整数'
                         % (APPROVAL_CONDITION_GROUP_INVALID, index + 1))

    value_text = raw.get('value_text')
    value_number = raw.get('value_number')
    value_json = raw.get('value_json')
    if 'value' in raw and all(_blank(v) for v in
                              (value_text, value_number, value_json)):
        source = raw.get('value')
        if isinstance(source, bool):
            value_text = 'true' if source else 'false'
        elif isinstance(source, (int, float)):
            value_number = float(source)
        elif isinstance(source, (list, dict)):
            value_json = json.dumps(source, ensure_ascii=False)
        elif source is not None:
            value_text = str(source)

    if isinstance(value_json, (list, dict)):
        value_json = json.dumps(value_json, ensure_ascii=False)
    if isinstance(value_json, str) and value_json.strip():
        try:
            json.loads(value_json)
        except ValueError:
            raise ValueError('条件 #%d value_json 不是合法 JSON' % (index + 1))
    else:
        value_json = None

    return {
        'group_no': group_no,
        'logic': logic,
        'field_id': field_id,
        'operator': operator,
        'value_text': None if _blank(value_text) else str(value_text),
        'value_number': _float(value_number, '条件 value_number'),
        'value_json': value_json,
    }


def _step_row(raw: Any, index: int) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError('步骤 #%d 必须是对象' % (index + 1))
    step_no = _int(raw.get('step_no'), index + 1, '步骤 step_no')
    stage_no = _int(raw.get('stage_no'), 1, '步骤 stage_no')
    if stage_no < 1:
        raise ValueError('步骤 #%d stage_no 必须 >= 1' % (index + 1))
    approver_type = str(raw.get('approver_type') or 'role').strip()
    if approver_type not in VALID_APPROVER_TYPES:
        raise ValueError('步骤 #%d approver_type 必须是 %s'
                         % (index + 1, '/'.join(VALID_APPROVER_TYPES)))
    approver_ref = str(raw.get('approver_ref') or '').strip()
    if not approver_ref:
        raise ValueError('步骤 #%d 缺少 approver_ref' % (index + 1))
    approve_mode = str(raw.get('approve_mode') or 'any').strip().lower()
    if approve_mode not in VALID_APPROVE_MODES:
        raise ValueError('步骤 #%d approve_mode 必须是 %s'
                         % (index + 1, '/'.join(VALID_APPROVE_MODES)))
    action_type = str(raw.get('action_type') or 'approve').strip().lower()
    if action_type not in VALID_ACTION_TYPES:
        raise ValueError('步骤 #%d action_type 必须是 %s'
                         % (index + 1, '/'.join(VALID_ACTION_TYPES)))
    routing = raw.get('routing_json')
    if routing in (None, ''):
        routing_json = None
    elif isinstance(routing, dict):
        routing_json = json.dumps(routing, ensure_ascii=False, sort_keys=True)
    else:
        try:
            json.loads(str(routing))
        except ValueError:
            raise ValueError('步骤 #%d routing_json 不是合法 JSON' % (index + 1))
        routing_json = str(routing)
    return {
        'step_no': step_no,
        'stage_no': stage_no,
        'approver_type': approver_type,
        'approver_ref': approver_ref,
        'approve_mode': approve_mode,
        'action_type': action_type,
        'routing_json': routing_json,
        'sla_hours': _int(raw.get('sla_hours'), None, '步骤 sla_hours'),
        'min_amount': _float(raw.get('min_amount'), '步骤 min_amount'),
        'max_amount': _float(raw.get('max_amount'), '步骤 max_amount'),
    }


# ----------------------------------------------------------------------
# 读写
# ----------------------------------------------------------------------
def _condition_summary(conditions: List[Dict[str, Any]],
                       mode: str = DEFAULT_CONDITION_MODE) -> str:
    def _label(row: Dict[str, Any]) -> str:
        value = row.get('value_number')
        if value is None:
            value = row.get('value_text')
        if value is None:
            value = row.get('value_json')
        return '%s %s %s' % (row.get('field_id'), row.get('operator'),
                             '' if value is None else value)

    if str(mode or DEFAULT_CONDITION_MODE) == 'any_group':
        groups: Dict[int, List[Dict[str, Any]]] = {}
        for row in conditions:
            try:
                group_no = int(row.get('group_no') or 1)
            except (TypeError, ValueError):
                group_no = 1
            groups.setdefault(group_no, []).append(row)
        return ' OR '.join(
            '(%s)' % ' AND '.join(_label(row) for row in groups[key])
            for key in sorted(groups))
    parts = [_label(row) for row in conditions[:3]]
    if len(conditions) > 3:
        parts.append('…')
    return ' AND '.join(parts)


def _has_condition_mode(ds) -> bool:
    """兼容尚未执行 v608 的旧库/测试替身：缺列时按默认 all 处理。"""
    try:
        ds.query('SELECT condition_mode FROM %s LIMIT 1' % POLICY_TABLE, [])
        return True
    except Exception:  # noqa: BLE001
        return False


def list_policies(ds, *, scope_bo: Optional[str] = None,
                  status: Optional[str] = None, keyword: Optional[str] = None,
                  limit: int = 200, offset: int = 0) -> Dict[str, Any]:
    where: List[str] = []
    params: List[Any] = []
    if not _blank(scope_bo):
        where.append('scope_bo = ?')
        params.append(scope_bo)
    if not _blank(status):
        where.append('status = ?')
        params.append(status)
    if not _blank(keyword):
        where.append('(code LIKE ? OR name LIKE ?)')
        like = '%%%s%%' % keyword
        params.extend([like, like])
    t_clause, t_params = tenant_condition(POLICY_TABLE, ds)
    if t_clause:
        where.append(t_clause)
        params.extend(t_params)
    clause = (' WHERE ' + ' AND '.join(where)) if where else ''

    has_mode = _has_condition_mode(ds)
    mode_col = 'condition_mode' if has_mode else "'all' AS condition_mode"
    total, rows = page_query(
        ds,
        'SELECT COUNT(*) AS n FROM %s%s' % (POLICY_TABLE, clause),
        'SELECT id, code, name, scope_bo, trigger_action, priority, status, '
        '       task_type, version, effective_from, effective_to, description, '
        '       %s, updated_at '
        'FROM %s%s ORDER BY priority DESC, id DESC LIMIT ? OFFSET ?'
        % (mode_col, POLICY_TABLE, clause),
        params, limit=int(limit), offset=int(offset))

    ids = [row.get('id') for row in rows]
    conditions: Dict[Any, List[Dict[str, Any]]] = {}
    step_counts: Dict[Any, int] = {}
    if ids:
        marks = ','.join(['?'] * len(ids))
        for row in tenant_scoped_query(
                ds,
                'SELECT policy_id, group_no, field_id, operator, value_text, '
                '       value_number, value_json FROM %s WHERE policy_id IN (%s) '
                'ORDER BY group_no ASC, id ASC' % (CONDITION_TABLE, marks), ids):
            conditions.setdefault(row.get('policy_id'), []).append(row)
        for row in tenant_scoped_query(
                ds,
                'SELECT policy_id, COUNT(*) AS n FROM %s WHERE policy_id IN (%s) '
                'GROUP BY policy_id' % (STEP_TABLE, marks), ids):
            step_counts[row.get('policy_id')] = int(row.get('n') or 0)

    items = []
    for row in rows:
        item = dict(row)
        item['condition_mode'] = item.get('condition_mode') or DEFAULT_CONDITION_MODE
        own = conditions.get(row.get('id'), [])
        item['condition_count'] = len(own)
        item['step_count'] = step_counts.get(row.get('id'), 0)
        item['condition_summary'] = _condition_summary(
            own, item['condition_mode'])
        items.append(item)
    return {'items': items, 'total': total}


def get_policy(ds, policy_id: int) -> Optional[Dict[str, Any]]:
    rows = tenant_scoped_query(
        ds, 'SELECT * FROM %s WHERE id = ?' % POLICY_TABLE, [policy_id])
    if not rows:
        return None
    policy = dict(rows[0])
    policy['condition_mode'] = policy.get('condition_mode') or DEFAULT_CONDITION_MODE
    policy['conditions'] = tenant_scoped_query(
        ds,
        'SELECT * FROM %s WHERE policy_id = ? ORDER BY group_no ASC, id ASC'
        % CONDITION_TABLE, [policy_id])
    policy['condition_groups'] = condition_groups_snapshot(policy['conditions'])
    policy['steps'] = tenant_scoped_query(
        ds,
        'SELECT * FROM %s WHERE policy_id = ? ORDER BY step_no ASC'
        % STEP_TABLE, [policy_id])
    return policy


def _validate_header(payload: Dict[str, Any], base: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    base = base or {}

    def pick(key, default=None):
        return payload[key] if key in payload else base.get(key, default)

    code = str(pick('code') or '').strip()
    name = str(pick('name') or '').strip()
    scope_bo = str(pick('scope_bo') or '').strip()
    if not code:
        raise ValueError('code 不能为空')
    if not name:
        raise ValueError('name 不能为空')
    if not scope_bo:
        raise ValueError('scope_bo 不能为空')
    _require_approvable(scope_bo)

    status = str(pick('status') or 'active').strip().lower()
    if status not in VALID_STATUSES:
        raise ValueError('status 必须是 %s' % '/'.join(VALID_STATUSES))
    condition_mode = normalize_condition_mode(
        pick('condition_mode') or DEFAULT_CONDITION_MODE)

    return {
        'code': code,
        'name': name,
        'scope_bo': scope_bo,
        'trigger_action': str(pick('trigger_action') or 'submit').strip(),
        'task_type': _task_type(pick('task_type')),
        'priority': _int(pick('priority'), 100, 'priority'),
        'status': status,
        'condition_mode': condition_mode,
        'description': pick('description'),
        'effective_from': _dt(pick('effective_from'), 'effective_from'),
        'effective_to': _dt(pick('effective_to'), 'effective_to'),
    }


def _validate_children(payload: Dict[str, Any],
                       base: Optional[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]],
                                                                  List[Dict[str, Any]]]:
    raw_conditions = payload.get('conditions')
    if raw_conditions is None:
        raw_conditions = (base or {}).get('conditions') or []
    if not isinstance(raw_conditions, list):
        raise ValueError('conditions 必须是数组')
    conditions = [_condition_row(item, idx) for idx, item in enumerate(raw_conditions)]

    raw_steps = payload.get('steps')
    if raw_steps is None:
        raw_steps = (base or {}).get('steps') or []
    if not isinstance(raw_steps, list):
        raise ValueError('steps 必须是数组')
    steps = [_step_row(item, idx) for idx, item in enumerate(raw_steps)]
    step_keys = [(row['stage_no'], row['step_no']) for row in steps]
    if len(set(step_keys)) != len(step_keys):
        raise ValueError('同一阶段内 step_no 不能重复')
    return conditions, steps


def save_policy(ds, payload: Dict[str, Any], *, policy_id: Optional[int] = None,
                actor: str = '') -> Dict[str, Any]:
    """新建或保存策略；返回保存后的完整策略（含子表）。"""
    base = None
    if policy_id is not None:
        base = get_policy(ds, policy_id)
        if base is None:
            raise LookupError('审批策略不存在')
    before_audit = dict(base) if base else None

    header = _validate_header(payload, base)
    conditions, steps = _validate_children(payload, base)

    dup = tenant_scoped_query(
        ds, 'SELECT id FROM %s WHERE code = ?%s'
        % (POLICY_TABLE, ' AND id <> ?' if policy_id is not None else ''),
        [header['code']] + ([policy_id] if policy_id is not None else []))
    if dup:
        raise ValueError('策略编码 %s 已存在' % header['code'])

    now = now_str()
    has_mode = _has_condition_mode(ds)
    ds.begin_transaction()
    try:
        if policy_id is None:
            if has_mode:
                cursor = tenant_scoped_execute(
                    ds,
                    'INSERT INTO %s (code, name, scope_bo, trigger_action, task_type, priority, '
                    'status, condition_mode, description, effective_from, effective_to, version, '
                    'created_by, updated_by, created_at, updated_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)' % POLICY_TABLE,
                    [header['code'], header['name'], header['scope_bo'],
                     header['trigger_action'], header['task_type'], header['priority'],
                     header['status'], header['condition_mode'],
                     header['description'], header['effective_from'],
                     header['effective_to'], actor, actor, now, now])
            else:
                cursor = tenant_scoped_execute(
                    ds,
                    'INSERT INTO %s (code, name, scope_bo, trigger_action, task_type, priority, '
                    'status, description, effective_from, effective_to, version, '
                    'created_by, updated_by, created_at, updated_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)' % POLICY_TABLE,
                    [header['code'], header['name'], header['scope_bo'],
                     header['trigger_action'], header['task_type'], header['priority'],
                     header['status'],
                     header['description'], header['effective_from'],
                     header['effective_to'], actor, actor, now, now])
            policy_id = cursor.lastrowid
        else:
            version = int((base or {}).get('version') or 1) + 1
            if has_mode:
                tenant_scoped_execute(
                    ds,
                    'UPDATE %s SET code = ?, name = ?, scope_bo = ?, trigger_action = ?, '
                    'task_type = ?, priority = ?, status = ?, condition_mode = ?, description = ?, '
                    'effective_from = ?, effective_to = ?, version = ?, '
                    'updated_by = ?, updated_at = ? WHERE id = ?' % POLICY_TABLE,
                    [header['code'], header['name'], header['scope_bo'],
                     header['trigger_action'], header['task_type'], header['priority'],
                     header['status'], header['condition_mode'],
                     header['description'], header['effective_from'],
                     header['effective_to'], version, actor, now, policy_id])
            else:
                tenant_scoped_execute(
                    ds,
                    'UPDATE %s SET code = ?, name = ?, scope_bo = ?, trigger_action = ?, '
                    'task_type = ?, priority = ?, status = ?, description = ?, '
                    'effective_from = ?, effective_to = ?, version = ?, '
                    'updated_by = ?, updated_at = ? WHERE id = ?' % POLICY_TABLE,
                    [header['code'], header['name'], header['scope_bo'],
                     header['trigger_action'], header['task_type'], header['priority'],
                     header['status'],
                     header['description'], header['effective_from'],
                     header['effective_to'], version, actor, now, policy_id])

        # 子表整体替换（保存即全量语义，避免差量合并引入第二套口径）
        tenant_scoped_execute(
            ds, 'DELETE FROM %s WHERE policy_id = ?' % CONDITION_TABLE, [policy_id])
        tenant_scoped_execute(
            ds, 'DELETE FROM %s WHERE policy_id = ?' % STEP_TABLE, [policy_id])
        for row in conditions:
            tenant_scoped_execute(
                ds,
                'INSERT INTO %s (policy_id, group_no, logic, field_id, operator, '
                'value_text, value_number, value_json, created_by, updated_by, '
                'created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
                % CONDITION_TABLE,
                [policy_id, row['group_no'], row['logic'], row['field_id'],
                 row['operator'], row['value_text'], row['value_number'],
                 row['value_json'], actor, actor, now, now])
        for row in steps:
            tenant_scoped_execute(
                ds,
                'INSERT INTO %s (policy_id, step_no, stage_no, approver_type, approver_ref, '
                'min_amount, max_amount, approve_mode, action_type, routing_json, '
                'sla_hours, created_by, updated_by, created_at, updated_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)' % STEP_TABLE,
                [policy_id, row['step_no'], row['stage_no'], row['approver_type'],
                 row['approver_ref'], row['min_amount'], row['max_amount'],
                 row['approve_mode'], row['action_type'], row['routing_json'],
                 row['sla_hours'], actor, actor, now, now])
        ds.commit()
    except Exception:
        ds.rollback()
        raise

    result = get_policy(ds, policy_id)
    _audit_policy_save(
        ds, 'UPDATE' if policy_id is not None and before_audit else 'CREATE',
        before_audit, result, actor)
    return result


def _audit_policy_snapshot(policy: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not policy:
        return {}
    keys = (
        'id', 'code', 'name', 'scope_bo', 'trigger_action', 'task_type',
        'priority', 'status', 'version', 'effective_from', 'effective_to',
        'description', 'condition_mode', 'condition_groups', 'conditions',
        'steps',
    )
    return {key: policy.get(key) for key in keys}


def _audit_policy_save(ds, action: str, before: Optional[Dict[str, Any]],
                       after: Optional[Dict[str, Any]], actor: str) -> None:
    try:
        from meta.services.audit_service import AuditService

        old_data = _audit_policy_snapshot(before)
        new_data = _audit_policy_snapshot(after)
        AuditService(ds).log(
            object_type='approval_policy',
            object_id=str((after or before or {}).get('code') or ''),
            action=action,
            user_id=actor or None,
            user_name=actor or None,
            old_data=old_data or None,
            new_data=new_data or None,
            extra_data={
                'before_condition_mode': old_data.get('condition_mode'),
                'after_condition_mode': new_data.get('condition_mode'),
                'before_condition_groups': old_data.get('condition_groups'),
                'after_condition_groups': new_data.get('condition_groups'),
            },
        )
    except Exception:  # noqa: BLE001 - 审计失败不回滚业务写
        pass


def preview(ds, object_type: str, record_id: Any,
            trigger_action: str = 'submit') -> Dict[str, Any]:
    """命中试算：薄适配 DocumentApprovalResolver，不做任何判定逻辑。"""
    _require_approvable(object_type)
    from meta.services.document_approval_service import DocumentApprovalResolver

    return DocumentApprovalResolver(ds).resolve(
        object_type, record_id, trigger_action or 'submit')


def options() -> Dict[str, Any]:
    """编辑器下拉项：可审批对象 + 运算符 + 审批人类型 + 状态（元数据派生）。"""
    objects = []
    for object_type in registry.list_types():
        meta = get_approval_meta(object_type)
        if not meta.get('table'):
            continue
        obj = registry.get(object_type)
        fields = []
        for field in (getattr(obj, 'fields', None) or [])[:100]:
            fields.append({'id': getattr(field, 'id', ''),
                           'name': getattr(field, 'name', '')})
        objects.append({
            'object_type': object_type,
            'name': getattr(obj, 'name', object_type) or object_type,
            'table': meta.get('table'),
            'amount_fields': list(meta.get('amount_fields') or ()),
            'fields': fields,
        })
    objects.sort(key=lambda item: item['object_type'])
    return {
        'objects': objects,
        'operators': list(OPERATORS),
        'approver_types': list(VALID_APPROVER_TYPES),
        'action_types': list(VALID_ACTION_TYPES),
        'task_types': list(VALID_TASK_TYPES),
        'statuses': list(VALID_STATUSES),
        'approve_modes': list(VALID_APPROVE_MODES),
        'condition_modes': list(CONDITION_MODES),
        'default_condition_mode': DEFAULT_CONDITION_MODE,
        #: 路由参数键（spec §9.3），前端按其生成「多级审批」表单
        'routing_keys': ['approval_chain_of', 'start_with', 'levels',
                         'min_job_level', 'top_worker_id', 'include',
                         'org_scope', 'quorum'],
    }