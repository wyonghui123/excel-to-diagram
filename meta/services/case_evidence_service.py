# -*- coding: utf-8 -*-
"""通用举证 `case_evidence` 服务（append-only，多态主体）。

依据:
  docs/specs/spec-commerce-after-sales-customer-service-2026-12-17.md §2.3 / §5.2 / §8 T3

口径:
  - 举证不是售后专属：subject_type 支持 case / channel_after_sale / rma_order /
    work_order / sales_order / customer_invoice；case_id 与 (subject_type, subject_id)
    至少一个非空；
  - 除 result / result_by / result_at / remark 外不可更新（DB 触发器 + 本服务兜底）；
  - 文件本体不在本表，走 attachments + attachment_links(target_type='case_evidence')；
  - scene / evidence_type 为可扩展业务字典（enum_values 校验，字典缺失时放行非空）。
"""
from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional

from meta.core.coercion import now_str
from meta.core.tenant_context import current_tenant_id


# ── 本地 SQL 原语（L1 案例内核只依赖 L0，不引入全渠道域 L4 共享模块）──
def now() -> str:
    return now_str()


def tenant_id() -> int:
    return current_tenant_id()


def as_int(value: Any, default: int = 0) -> int:
    if value is None or value == '':
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default


def dumps_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def rows(data_source: Any, sql: str, params: Optional[Iterable[Any]] = None) -> List[Dict[str, Any]]:
    query = getattr(data_source, 'query', None)
    if callable(query):
        return [dict(row) for row in query(sql, list(params or []))]
    cursor = data_source.execute(sql, list(params or []))
    columns = [item[0] for item in (cursor.description or [])]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def table_has_column(data_source: Any, table: str, column: str) -> bool:
    try:
        info = rows(data_source, 'PRAGMA table_info("%s")' % table)
    except Exception:  # noqa: BLE001
        return False
    return any(str(row.get('name')) == column for row in info)


def write_audit(data_source: Any, object_type: str, object_id: int,
                action: str, old: Any = None, new: Any = None,
                actor: Any = None, extra: Any = None) -> None:
    """审计辅助：audit_logs 不可用或写入失败时静默降级，不阻断业务。"""
    if not table_has_column(data_source, 'audit_logs', 'action'):
        return
    try:
        data_source.execute(
            'INSERT INTO audit_logs (created_by, updated_by, log_category, '
            'log_level, object_type, object_id, action, field_name, old_value, '
            'new_value, extra_data, created_at) '
            "VALUES (?, ?, 'business', 'INFO', ?, ?, ?, '*', ?, ?, ?, ?)",
            [str(actor or 'system'), str(actor or 'system'), object_type,
             as_int(object_id), action,
             dumps_json(old) if old is not None else None,
             dumps_json(new) if new is not None else None,
             dumps_json(extra) if extra is not None else None, now()])
    except Exception:  # noqa: BLE001 - 审计失败不阻断业务
        pass

SUBJECT_TYPES = (
    'case', 'channel_after_sale', 'rma_order', 'work_order',
    'sales_order', 'customer_invoice',
)
SUBMITTED_BY_TYPES = ('CUSTOMER', 'AGENT', 'PLATFORM', 'SUPPLIER')
RESULTS = ('PENDING', 'ACCEPTED', 'REJECTED')
EVIDENCE_TARGET_TYPE = 'case_evidence'
DEFAULT_LIMIT = 200
MAX_LIMIT = 500


class CaseEvidenceError(ValueError):
    """举证服务业务错误（带错误码 / HTTP 状态）。"""

    def __init__(self, code: str, message: str, details: Any = None,
                 http_status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        self.http_status = http_status

    def to_dict(self) -> Dict[str, Any]:
        return {
            'code': self.code,
            'message': self.message,
            'details': self.details,
            'http_status': self.http_status,
        }


def _json_loads(raw: Any, default: Any) -> Any:
    if raw is None or raw == '':
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _has_table(data_source: Any, table: str) -> bool:
    try:
        found = rows(
            data_source,
            "SELECT name FROM sqlite_master WHERE type='table' AND name = ?",
            [table])
    except Exception:  # noqa: BLE001
        return False
    return bool(found)


def _enum_values(data_source: Any, enum_type_id: str) -> Optional[set]:
    """读取可扩展字典值集合；表 / 字典缺失返回 None（不阻断）。"""
    if not _has_table(data_source, 'enum_values'):
        return None
    try:
        found = rows(
            data_source,
            'SELECT code FROM enum_values WHERE enum_type_id = ? AND is_active = 1',
            [enum_type_id])
    except Exception:  # noqa: BLE001
        return None
    if not found:
        return None
    return {str(item.get('code')) for item in found}


def _validate_enum(data_source: Any, enum_type_id: str, value: Any,
                   field: str) -> str:
    text = str(value or '').strip()
    if not text:
        raise CaseEvidenceError(
            'CASE_EVIDENCE_FIELD_REQUIRED', '%s 不能为空' % field,
            {'field': field}, http_status=400)
    allowed = _enum_values(data_source, enum_type_id)
    if allowed is not None and text not in allowed:
        raise CaseEvidenceError(
            'CASE_EVIDENCE_ENUM_INVALID', '%s 取值不在字典 %s 中' % (field, enum_type_id),
            {'field': field, 'value': text, 'allowed': sorted(allowed)},
            http_status=400)
    return text


def _tenant_clause(data_source: Any, table: str, alias: str = '') -> tuple:
    """返回 (不等式片段不含前导 AND, 参数)；无 tenant_id 列时返回 ('', [])。"""
    if not table_has_column(data_source, table, 'tenant_id'):
        return '', []
    prefix = (alias + '.') if alias else ''
    return '%stenant_id = ?' % prefix, [tenant_id()]


def _attachment_rows(data_source: Any, evidence_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    result: Dict[int, List[Dict[str, Any]]] = {}
    if not evidence_ids or not _has_table(data_source, 'attachment_links'):
        return result
    placeholders = ', '.join('?' for _ in evidence_ids)
    links = rows(
        data_source,
        'SELECT * FROM attachment_links WHERE target_type = ? '
        'AND target_id IN (%s) ORDER BY id ASC' % placeholders,
        [EVIDENCE_TARGET_TYPE] + [str(i) for i in evidence_ids])
    for link in links:
        evidence_id = as_int(link.get('target_id'))
        result.setdefault(evidence_id, []).append({
            'id': link.get('id'),
            'attachment_id': link.get('attachment_id'),
            'link_role': link.get('link_role'),
            'visibility': link.get('visibility'),
            'status': link.get('status'),
        })
    return result


def _serialize(row: Dict[str, Any], attachments: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    item = dict(row or {})
    item['id'] = as_int(item.get('id'))
    item['case_id'] = as_int(item.get('case_id')) or None
    item['subject_id'] = as_int(item.get('subject_id')) or None
    item['submitted_by_id'] = as_int(item.get('submitted_by_id')) or None
    item['result_by'] = as_int(item.get('result_by')) or None
    item['attachments'] = attachments or []
    return item


def get_evidence(data_source: Any, evidence_id: Any) -> Dict[str, Any]:
    scope_sql, scope_params = _tenant_clause(data_source, 'case_evidence')
    extra = (' AND ' + scope_sql) if scope_sql else ''
    found = rows(
        data_source,
        'SELECT * FROM case_evidence WHERE id = ?' + extra,
        [as_int(evidence_id)] + scope_params)
    if not found:
        raise CaseEvidenceError(
            'CASE_EVIDENCE_NOT_FOUND', '举证记录不存在',
            {'evidence_id': evidence_id}, http_status=404)
    row = found[0]
    attachments = _attachment_rows(data_source, [as_int(row.get('id'))])
    return _serialize(row, attachments.get(as_int(row.get('id'))))


def submit_evidence(data_source: Any, payload: Dict[str, Any],
                    actor: Any = None, at: Optional[str] = None) -> Dict[str, Any]:
    """提交一条举证（append-only）。"""
    if not _has_table(data_source, 'case_evidence'):
        raise CaseEvidenceError(
            'CASE_EVIDENCE_TABLE_MISSING', 'case_evidence 表不存在',
            http_status=500)
    payload = dict(payload or {})
    case_id = as_int(payload.get('case_id')) or None
    subject_type = str(payload.get('subject_type') or '').strip() or None
    subject_id = as_int(payload.get('subject_id')) or None
    if case_id is None and not (subject_type and subject_id):
        raise CaseEvidenceError(
            'CASE_EVIDENCE_SUBJECT_REQUIRED',
            'case_id 与 (subject_type, subject_id) 至少一个非空',
            {'case_id': case_id, 'subject_type': subject_type,
             'subject_id': subject_id}, http_status=400)
    if subject_type is not None and subject_type not in SUBJECT_TYPES:
        raise CaseEvidenceError(
            'CASE_EVIDENCE_SUBJECT_TYPE_INVALID', 'subject_type 非法',
            {'subject_type': subject_type, 'allowed': list(SUBJECT_TYPES)},
            http_status=400)
    if subject_type is not None and subject_id is None:
        raise CaseEvidenceError(
            'CASE_EVIDENCE_SUBJECT_ID_REQUIRED', 'subject_id 不能为空',
            {'subject_type': subject_type}, http_status=400)

    scene = _validate_enum(data_source, 'case_evidence_scene',
                           payload.get('scene'), 'scene')
    evidence_type = _validate_enum(data_source, 'case_evidence_type',
                                   payload.get('evidence_type'), 'evidence_type')
    submitted_by_type = str(payload.get('submitted_by_type') or 'AGENT').strip().upper()
    if submitted_by_type not in SUBMITTED_BY_TYPES:
        raise CaseEvidenceError(
            'CASE_EVIDENCE_SUBMITTER_INVALID', 'submitted_by_type 非法',
            {'submitted_by_type': submitted_by_type,
             'allowed': list(SUBMITTED_BY_TYPES)}, http_status=400)
    moment = str(at or payload.get('submitted_at') or now())
    values: Dict[str, Any] = {
        'case_id': case_id,
        'subject_type': subject_type,
        'subject_id': subject_id,
        'scene': scene,
        'evidence_type': evidence_type,
        'content': payload.get('content'),
        'submitted_by_type': submitted_by_type,
        'submitted_by_id': as_int(payload.get('submitted_by_id')) or None,
        'submitted_at': moment,
        'result': 'PENDING',
        'remark': payload.get('remark'),
        'tenant_id': tenant_id(),
        'created_at': moment,
        'created_by': str(actor or 'system'),
        'updated_by': str(actor or 'system'),
    }
    if table_has_column(data_source, 'case_evidence', 'updated_at'):
        values['updated_at'] = moment
    cols = list(values.keys())
    cursor = data_source.execute(
        'INSERT INTO case_evidence (%s) VALUES (%s)'
        % (', '.join(cols), ', '.join('?' for _ in cols)),
        [values[col] for col in cols])
    evidence_id = int(getattr(cursor, 'lastrowid', 0) or 0)
    if not evidence_id:
        found = rows(
            data_source,
            'SELECT id FROM case_evidence ORDER BY id DESC LIMIT 1')
        evidence_id = as_int(found[0].get('id')) if found else 0
    attachment_ids = payload.get('attachment_ids') or payload.get('attachments') or []
    if attachment_ids:
        link_attachments(data_source, evidence_id, attachment_ids,
                         actor=actor, link_role=payload.get('link_role'),
                         visibility=payload.get('visibility'))
    write_audit(data_source, 'case_evidence', evidence_id,
                'case_evidence.submitted', new={
                    'case_id': case_id, 'subject_type': subject_type,
                    'subject_id': subject_id, 'scene': scene,
                    'evidence_type': evidence_type,
                    'submitted_by_type': submitted_by_type,
                }, actor=actor)
    return get_evidence(data_source, evidence_id)


def link_attachments(data_source: Any, evidence_id: int,
                     attachment_ids: Iterable[Any], actor: Any = None,
                     link_role: Optional[str] = None,
                     visibility: Optional[str] = None) -> List[Dict[str, Any]]:
    """把附件挂到举证记录（attachment_links.target_type='case_evidence'）。"""
    if not _has_table(data_source, 'attachment_links'):
        return []
    linked: List[Dict[str, Any]] = []
    for raw_id in attachment_ids:
        attachment_id = as_int(raw_id)
        if not attachment_id:
            continue
        if _has_table(data_source, 'attachments'):
            exists = rows(data_source,
                          'SELECT id FROM attachments WHERE id = ?',
                          [attachment_id])
            if not exists:
                raise CaseEvidenceError(
                    'CASE_EVIDENCE_ATTACHMENT_NOT_FOUND', '附件不存在',
                    {'attachment_id': attachment_id}, http_status=400)
        existing = rows(
            data_source,
            'SELECT * FROM attachment_links WHERE attachment_id = ? '
            'AND target_type = ? AND target_id = ?',
            [attachment_id, EVIDENCE_TARGET_TYPE, str(evidence_id)])
        if existing:
            linked.append(existing[0])
            continue
        values: Dict[str, Any] = {
            'attachment_id': attachment_id,
            'target_type': EVIDENCE_TARGET_TYPE,
            'target_id': str(evidence_id),
            'link_role': link_role or 'supporting',
            'visibility': visibility or 'internal',
            'status': 'active',
            'created_by': str(actor or 'system'),
            'created_at': now(),
        }
        cols = [col for col in values
                if table_has_column(data_source, 'attachment_links', col)]
        data_source.execute(
            'INSERT INTO attachment_links (%s) VALUES (%s)'
            % (', '.join(cols), ', '.join('?' for _ in cols)),
            [values[col] for col in cols])
        linked.append(values)
    return linked


def list_evidence(data_source: Any, *, case_id: Any = None,
                  subject_type: Optional[str] = None,
                  subject_id: Any = None, scene: Optional[str] = None,
                  evidence_type: Optional[str] = None,
                  result: Optional[str] = None,
                  limit: Any = DEFAULT_LIMIT) -> Dict[str, Any]:
    if not _has_table(data_source, 'case_evidence'):
        return {'items': [], 'total': 0}
    clauses: List[str] = []
    params: List[Any] = []
    if case_id is not None and str(case_id) != '':
        clauses.append('case_id = ?')
        params.append(as_int(case_id))
    if subject_type:
        clauses.append('subject_type = ?')
        params.append(str(subject_type).strip())
    if subject_id is not None and str(subject_id) != '':
        clauses.append('subject_id = ?')
        params.append(as_int(subject_id))
    if scene:
        clauses.append('scene = ?')
        params.append(str(scene).strip())
    if evidence_type:
        clauses.append('evidence_type = ?')
        params.append(str(evidence_type).strip())
    if result:
        clauses.append('result = ?')
        params.append(str(result).strip().upper())
    scope_sql, scope_params = _tenant_clause(data_source, 'case_evidence')
    if scope_sql:
        clauses.append(scope_sql)
        params.extend(scope_params)
    where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
    size = as_int(limit, DEFAULT_LIMIT) or DEFAULT_LIMIT
    size = max(1, min(size, MAX_LIMIT))
    order_col = ('submitted_at DESC, id DESC'
                 if table_has_column(data_source, 'case_evidence', 'submitted_at')
                 else 'id DESC')
    found = rows(
        data_source,
        'SELECT * FROM case_evidence%s ORDER BY %s LIMIT ?' % (where, order_col),
        params + [size])
    ids = [as_int(item.get('id')) for item in found]
    attachment_map = _attachment_rows(data_source, ids)
    items = [_serialize(item, attachment_map.get(as_int(item.get('id'))))
             for item in found]
    return {'items': items, 'total': len(items)}


def set_result(data_source: Any, evidence_id: Any, payload: Dict[str, Any],
               actor: Any = None, at: Optional[str] = None) -> Dict[str, Any]:
    """更新举证审核结果（唯一允许更新的字段组）。"""
    payload = dict(payload or {})
    existing = get_evidence(data_source, evidence_id)
    result = str(payload.get('result') or '').strip().upper()
    if result not in RESULTS:
        raise CaseEvidenceError(
            'CASE_EVIDENCE_RESULT_INVALID', 'result 非法',
            {'result': result, 'allowed': list(RESULTS)}, http_status=400)
    moment = str(at or payload.get('result_at') or now())
    result_by = as_int(payload.get('result_by')) or as_int(actor) or None
    values: Dict[str, Any] = {
        'result': result,
        'result_by': result_by,
        'result_at': moment,
    }
    if 'remark' in payload:
        values['remark'] = payload.get('remark')
    if table_has_column(data_source, 'case_evidence', 'updated_by'):
        values['updated_by'] = str(actor or 'system')
    assignments = ', '.join('%s = ?' % col for col in values)
    scope_sql, scope_params = _tenant_clause(data_source, 'case_evidence')
    extra = (' AND ' + scope_sql) if scope_sql else ''
    data_source.execute(
        'UPDATE case_evidence SET %s WHERE id = ?%s' % (assignments, extra),
        list(values.values()) + [as_int(existing.get('id'))] + scope_params)
    write_audit(data_source, 'case_evidence', as_int(existing.get('id')),
                'case_evidence.result_updated',
                old={'result': existing.get('result')},
                new={'result': result, 'result_by': result_by,
                     'remark': values.get('remark', existing.get('remark'))},
                actor=actor)
    return get_evidence(data_source, evidence_id)


__all__ = [
    'CaseEvidenceError', 'SUBJECT_TYPES', 'SUBMITTED_BY_TYPES', 'RESULTS',
    'EVIDENCE_TARGET_TYPE', 'submit_evidence', 'list_evidence',
    'set_result', 'get_evidence', 'link_attachments',
]
