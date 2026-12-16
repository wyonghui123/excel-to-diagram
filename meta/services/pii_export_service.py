# -*- coding: utf-8 -*-
"""L3 PII 导出闸门：申请 / 审批 / 水印文件生成（子规格 D-PII-09 / §8）。

口径:
  · L3 导出必须审批（复用 ``tasks`` + ``task_state_machine``，四眼原则）；
  · L4 字段一律禁止导出（硬阻断，不做审批）；
  · 审批通过签发一次性下载令牌（TTL 24h），下载时生成带水印文件；
  · 文件指纹（SHA-256）与行数由 API 层写入 ``access_audit_logs``；
  · 复用与揭示申请相同的状态转换声明，禁止裸写 ``SET status``。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from meta.core import pii_crypto
from meta.core.child_task import ensure_task
from meta.core.models import registry
from meta.core.parameter_reader import read_parameter
from meta.core.permission_gate import evaluate_code
from meta.core.state_action import apply_state
from meta.core.task_state_machine import (
    TaskTransitionError,
    TransitionContext,
    require_transition,
)
from meta.core.transition_service import TransitionConflict
from meta.core.pii_export_token import issue_export_token

#: 申请单据类型（tasks.doc_ref_type）
REQUEST_DOC_TYPE = 'person_pii_export_request'

#: 申请/审批共用同一权限码（四眼原则保证申请人 ≠ 审批人）
PERM_EXPORT = 'person_pii:export'

STATUS_OPEN = 'waiting_approval'
STATUS_APPROVED = 'done'
STATUS_REJECTED = 'failed'

TRANSITION_APPROVE = 'task_waiting_approval_to_done'
TRANSITION_REJECT = 'task_waiting_approval_to_failed'

CODE_NOT_FOUND = 'PII_EXPORT_NOT_FOUND'
CODE_INVALID = 'PII_EXPORT_INVALID'
CODE_FIELD_INVALID = 'PII_EXPORT_FIELD_INVALID'
CODE_CLOSED = 'PII_EXPORT_CLOSED'
CODE_FOUR_EYES = 'PII_EXPORT_FOUR_EYES_REQUIRED'
CODE_FORBIDDEN = 'PII_EXPORT_FORBIDDEN'
CODE_L4_FORBIDDEN = 'PII_EXPORT_L4_FORBIDDEN'
CODE_NO_FIELDS = 'PII_EXPORT_NO_FIELDS'
CODE_DECISION_INVALID = 'PII_EXPORT_DECISION_INVALID'
CODE_STATE_CONFLICT = 'PII_EXPORT_STATE_CONFLICT'
CODE_FORMAT_INVALID = 'PII_EXPORT_FORMAT_INVALID'
CODE_DECRYPT_FAILED = 'PII_EXPORT_DECRYPT_FAILED'
#: 回填期间禁止读取（与 pii_backfill_service 共用错误码口径）
CODE_BACKFILL_IN_PROGRESS = 'PII_BACKFILL_IN_PROGRESS'

#: 单次导出最大行数（防止内存与审计放大）
MAX_EXPORT_ROWS = 5000


def _max_export_rows(ds) -> int:
    """读取单次导出行数上限；配置非法 / 不可用时回落常量。"""
    value = read_parameter(ds, 'pii_export_max_rows', MAX_EXPORT_ROWS)
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return MAX_EXPORT_ROWS

SUPPORTED_FORMATS = ('csv', 'xlsx')


def _json_load(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(str(value))
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _pii_rule(field) -> Dict[str, Any]:
    semantics = getattr(field, 'semantics', None)
    pii = getattr(semantics, 'pii', None) if semantics is not None else None
    return pii if isinstance(pii, dict) else {}


def _level(field) -> str:
    return str(_pii_rule(field).get('level') or '').upper()


def _field_index(meta_obj) -> Dict[str, Any]:
    index: Dict[str, Any] = {}
    for field in meta_obj.fields:
        if getattr(field, 'id', None):
            index[str(field.id)] = field
        if getattr(field, 'db_column', None):
            index[str(field.db_column)] = field
    return index


def classify_export_fields(object_type: Any,
                           columns: Optional[Iterable[Any]] = None
                           ) -> Dict[str, Any]:
    """按 ``semantics.pii.level`` 归类待导出字段。

    返回 ``{'ok', 'code', 'level', 'fields', 'l3_fields', 'l4_fields'}``；
    ``level`` 取 ``L4`` / ``L3`` / ``NONE``（末位优先）。
    """
    meta_obj = registry.get(str(object_type or ''))
    if meta_obj is None:
        return {'ok': False, 'code': CODE_INVALID, 'fields': [],
                'l3_fields': [], 'l4_fields': [], 'level': 'NONE'}

    index = _field_index(meta_obj)
    requested = [str(col).strip() for col in (columns or []) if str(col).strip()]
    if requested:
        selected = []
        for col in requested:
            field = index.get(col)
            if field is None:
                return {'ok': False, 'code': CODE_FIELD_INVALID, 'fields': [],
                        'l3_fields': [], 'l4_fields': [], 'level': 'NONE'}
            if field not in selected:
                selected.append(field)
    else:
        selected = [field for field in meta_obj.fields if _pii_rule(field)]

    l3_fields = [field for field in selected if _level(field) == 'L3']
    l4_fields = [field for field in selected if _level(field) == 'L4']
    level = 'L4' if l4_fields else ('L3' if l3_fields else 'NONE')
    return {
        'ok': True,
        'code': '',
        'level': level,
        'fields': selected,
        'l3_fields': l3_fields,
        'l4_fields': l4_fields,
    }


def request_key(object_type: str, payload_signature: str,
                user_id: Any) -> str:
    """在途申请幂等键（申请人 + 对象 + 载荷签名）。"""
    return '%s:%s:%s' % (object_type, payload_signature, user_id)


def create_export_request(ds, *, user_id: Any, user_name: str,
                          object_type: str, columns: List[str],
                          filters: Dict[str, Any], fmt: str,
                          purpose_code: str, reason: str,
                          level: str) -> Dict[str, Any]:
    """创建（或复用）一条 L3 导出申请，返回 ``{task_id, created, status}``。"""
    payload = {
        'object_type': str(object_type),
        'columns': [str(col) for col in (columns or [])],
        'filters': dict(filters or {}),
        'format': str(fmt),
        'level': str(level),
        'purpose_code': str(purpose_code),
        'reason': str(reason or ''),
        'applicant_id': str(user_id),
        'applicant_name': str(user_name or ''),
        'applied_at': datetime.now().isoformat(),
    }
    # 幂等签名排除申请时刻（否则每次调用签名都不同，无法复用非终态申请）
    signature_payload = {k: v for k, v in payload.items() if k != 'applied_at'}
    signature = hashlib.sha256(
        json.dumps(signature_payload, ensure_ascii=False,
                   sort_keys=True).encode('utf-8')
    ).hexdigest()
    key = request_key(object_type, signature, user_id)

    def _factory() -> Dict[str, Any]:
        return {
            'title': 'PII 导出申请：%s' % object_type,
            'type': 'approval',
            'status': STATUS_OPEN,
            'priority': 'P1',
            'app_id': '',
            'executor_type': 'human',
            'assign_policy': 'claim',
            'executor_candidates': json.dumps([]),
            'executor_config': json.dumps({
                'completion_mode': 'any',
                'decision_actions': {
                    'approve': PERM_EXPORT,
                    'reject': PERM_EXPORT,
                },
            }),
            'inputs': json.dumps(payload, ensure_ascii=False),
            'doc_ref': str(object_type),
            'doc_ref_type': REQUEST_DOC_TYPE,
            'doc_ref_id': key,
            'created_by': str(user_id),
            'created_at': datetime.now().isoformat(),
        }

    task_id, created = ensure_task(
        ds,
        key={
            'type': 'approval',
            'doc_ref_type': REQUEST_DOC_TYPE,
            'doc_ref_id': key,
        },
        factory=_factory,
        reuse='non_terminal',
    )
    return {
        'task_id': task_id,
        'created': created,
        'status': STATUS_OPEN,
        'inputs': payload,
    }


def load_export_request_task(ds, task_id: Any,
                             tenant_id: int) -> Optional[Dict[str, Any]]:
    """按 ID 读取导出申请任务；非本租户或非本单据类型返回 None。"""
    rows = ds.query(
        'SELECT * FROM tasks WHERE id = ? AND (tenant_id = ? OR tenant_id IS NULL)',
        (str(task_id), int(tenant_id)))
    if not rows:
        return None
    row = rows[0]
    if str(row.get('doc_ref_type') or '') != REQUEST_DOC_TYPE:
        return None
    return row


def decide_export_request(ds, task_id: Any, *, decision: str,
                          comment: str, approver_id: Any,
                          approver_user: Optional[Dict[str, Any]],
                          tenant_id: int) -> Dict[str, Any]:
    """审批导出申请。

    返回 ``{'ok', 'code', 'task', 'inputs', 'token'}``；
    ``ok=True`` 时 approve 携带明文 ``token['token']``。
    """
    result: Dict[str, Any] = {
        'ok': False, 'code': '', 'task': None, 'inputs': {}, 'token': None,
    }
    task = load_export_request_task(ds, task_id, tenant_id)
    if task is None:
        result['code'] = CODE_NOT_FOUND
        return result
    result['task'] = task
    inputs = _json_load(task.get('inputs'))
    result['inputs'] = inputs

    if str(decision or '') not in ('approve', 'reject'):
        result['code'] = CODE_DECISION_INVALID
        return result
    if str(task.get('status') or '') != STATUS_OPEN:
        result['code'] = CODE_CLOSED
        return result

    if not evaluate_code(approver_user, PERM_EXPORT):
        result['code'] = CODE_FORBIDDEN
        return result

    applicant = str(task.get('created_by') or '')
    actor = str(approver_id)
    if not applicant or actor == applicant:
        result['code'] = CODE_FOUR_EYES
        return result

    ctx = TransitionContext(
        actor=actor,
        actor_has_review_permission=True,
        submitter_id=applicant,
        requires_four_eyes=True,
    )
    target_status = STATUS_APPROVED if decision == 'approve' else STATUS_REJECTED
    try:
        require_transition(STATUS_OPEN, target_status, ctx)
    except TaskTransitionError:
        result['code'] = CODE_STATE_CONFLICT
        return result

    now = datetime.now().isoformat()
    action = TRANSITION_APPROVE if decision == 'approve' else TRANSITION_REJECT
    outputs = json.dumps(
        {'approved_by' if decision == 'approve' else 'rejected_by': actor,
         'decided_at': now},
        ensure_ascii=False)
    extra_fields = {'finished_at': now, 'outputs': outputs}
    if decision == 'reject':
        extra_fields['fail_reason'] = str(comment or '')[:500]
    try:
        apply_state(
            ds, 'task', 'tasks', action, task.get('id'),
            extra_fields=extra_fields, record=task)
    except TransitionConflict:
        result['code'] = CODE_STATE_CONFLICT
        return result

    if decision == 'approve':
        result['token'] = issue_export_token(
            ds,
            tenant_id=tenant_id,
            user_id=applicant,
            user_name=str(inputs.get('applicant_name') or ''),
            object_type=str(inputs.get('object_type') or ''),
            payload=inputs,
            purpose_code=str(inputs.get('purpose_code') or ''),
            approval_instance_id=task.get('id'),
        )
    if not getattr(ds, 'in_transaction', False):
        ds.commit()

    result['ok'] = True
    return result


def _resolve_filter(meta_obj, filters: Dict[str, Any]) -> Dict[str, Any]:
    """把过滤条件键规范到数据库列（仅允许对象已声明的列）。"""
    index = _field_index(meta_obj)
    resolved: Dict[str, Any] = {}
    for key, value in (filters or {}).items():
        field = index.get(str(key))
        if field is None:
            raise ValueError(CODE_FIELD_INVALID)
        if isinstance(value, (dict, list, tuple)):
            raise ValueError(CODE_FIELD_INVALID)
        resolved[str(field.db_column)] = value
    return resolved


def validate_export_filters(object_type: Any,
                            filters: Optional[Dict[str, Any]]) -> bool:
    """校验过滤条件键是否为对象已声明字段（值必须是标量）。"""
    meta_obj = registry.get(str(object_type or ''))
    if meta_obj is None:
        return False
    try:
        _resolve_filter(meta_obj, filters or {})
    except ValueError:
        return False
    return True


def _watermark(token_row: Dict[str, Any], payload: Dict[str, Any],
               token: str, exported_at: str) -> str:
    return (
        '# 导出水印 | user_id=%s | user=%s | exported_at=%s | '
        'purpose_code=%s | request_id=%s | expires_at=%s'
        % (token_row.get('user_id'), token_row.get('user_name') or '',
           exported_at, payload.get('purpose_code') or '',
           token, token_row.get('expires_at') or ''))


def _render_csv(watermark: str, headers: List[str],
                rows: List[List[Any]]) -> bytes:
    buf = io.StringIO(newline='')
    buf.write(watermark + '\n')
    writer = csv.writer(buf)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    return ('\ufeff' + buf.getvalue()).encode('utf-8')


def _render_xlsx(watermark: str, headers: List[str],
                 rows: List[List[Any]], meta_lines: List[List[Any]]) -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = '导出数据'
    sheet.append([watermark])
    sheet.append(headers)
    for row in rows:
        sheet.append(row)

    meta_sheet = workbook.create_sheet('元数据')
    for line in meta_lines:
        meta_sheet.append(line)

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def build_export_file(ds, token_row: Dict[str, Any], token: str, *,
                      tenant_id: int) -> Dict[str, Any]:
    """按令牌载荷生成带水印文件（不消费令牌）。

    返回 ``{'content', 'filename', 'row_count', 'sha256', 'field_names'}``；
    失败抛 ``ValueError``（错误码见 ``CODE_*``），由 API 转响应并写拒绝审计。
    """
    payload = _json_load(token_row.get('payload'))
    object_type = str(payload.get('object_type') or '')
    meta_obj = registry.get(object_type)
    if meta_obj is None:
        raise ValueError(CODE_INVALID)

    from meta.services.pii_backfill_service import is_backfill_running
    if is_backfill_running(ds, meta_obj.table_name):
        raise ValueError(CODE_BACKFILL_IN_PROGRESS)

    classified = classify_export_fields(object_type, payload.get('columns'))
    if not classified['ok']:
        raise ValueError(classified['code'])
    if classified['level'] == 'L4':
        # 防御纵深：审批通过后字段声明若变为 L4，下载阶段同样硬阻断
        raise ValueError(CODE_L4_FORBIDDEN)
    if classified['level'] != 'L3':
        raise ValueError(CODE_NO_FIELDS)

    fields = classified['fields']
    table = meta_obj.table_name
    where_sql = 'tenant_id = ?'
    params: List[Any] = [int(tenant_id)]
    for column, value in _resolve_filter(meta_obj, payload.get('filters') or {}).items():
        where_sql += ' AND %s = ?' % column
        params.append(value)

    max_rows = _max_export_rows(ds)
    limit = payload.get('limit')
    try:
        limit = int(limit) if limit else max_rows
    except (TypeError, ValueError):
        raise ValueError(CODE_INVALID)
    limit = max(1, min(limit, max_rows))
    params.append(limit)

    records = ds.query(
        'SELECT * FROM %s WHERE %s ORDER BY id LIMIT ? '
        '/* tenant_id: where_sql 首条件为 tenant_id = ? */'
        % (table, where_sql),
        tuple(params))

    headers = ['id'] + [str(field.id) for field in fields]
    output_rows: List[List[Any]] = []
    for record in records:
        line: List[Any] = [record.get('id')]
        for field in fields:
            rule = _pii_rule(field)
            raw = record.get(field.db_column)
            if raw in (None, ''):
                line.append('')
                continue
            if rule.get('encrypted'):
                try:
                    line.append(pii_crypto.decrypt_field(
                        raw, tenant_id=int(tenant_id), table=table,
                        column=str(field.db_column),
                        level=str(rule.get('level') or 'L3')))
                except (pii_crypto.PiiDecryptError, pii_crypto.PiiConfigError):
                    raise ValueError(CODE_DECRYPT_FAILED)
            else:
                line.append(raw)
        output_rows.append(line)

    exported_at = datetime.now().isoformat()
    watermark = _watermark(token_row, payload, token, exported_at)
    fmt = str(payload.get('format') or 'csv')
    field_names = ','.join(headers)
    if fmt == 'xlsx':
        content = _render_xlsx(
            watermark, headers, output_rows,
            [['导出水印', watermark],
             ['user_id', token_row.get('user_id')],
             ['purpose_code', payload.get('purpose_code') or ''],
             ['request_id', token],
             ['expires_at', token_row.get('expires_at') or ''],
             ['row_count', len(output_rows)],
             ['fields', field_names]])
        extension = 'xlsx'
    elif fmt == 'csv':
        content = _render_csv(watermark, headers, output_rows)
        extension = 'csv'
    else:
        raise ValueError(CODE_FORMAT_INVALID)

    # 含微秒：同一秒内多次导出不再撞名（守卫 test_numbering_boundary 禁秒级戳）
    stamp = datetime.now().strftime('%Y%m%d%H%M%S%f')
    return {
        'content': content,
        'filename': 'pii_export_%s_%s.%s' % (object_type, stamp, extension),
        'row_count': len(output_rows),
        'sha256': pii_crypto.sha256_hex(content),
        'field_names': field_names,
    }