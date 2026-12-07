# -*- coding: utf-8 -*-
"""供应商谈判（RFQ / RFI）状态机服务。

依据: spec.md §6.1（实现契约）
      docs/specs/spec-supplier-sourcing-object-model-2026-11-20.md v1.2（业务真源）

口径:
  · 状态机 draft → published → closed → evaluating → awarded；任意可编辑态可 cancelled；
  · 状态不通过 BOFramework.update 写，避免与只读档位 / 权限拦截器冲突（spec §6）；
  · 读用 `ds.query`，写用 `ds.execute`，尽量包在 `ds.transaction()` 内；
  · 每次写操作后写一条 `audit_logs`（object_type='supplier_negotiation'）；
  · 有效响应按 N-24：同谈判同供应商 `revision_no` 最大且未撤回；
  · 取号（convert_to_rfq）必须在业务事务外，`NumberSequenceEngine` 拒绝事务内取号。
"""

import logging
from contextlib import contextmanager
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core.number_sequence_engine import NumberSequenceEngine
from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition
from meta.services.audit_service import write_business_audit
from meta.core.state_action import apply_state

logger = logging.getLogger(__name__)

NEGOTIATION_TABLE = 'supplier_negotiations'
NEGOTIATION_LINE_TABLE = 'supplier_negotiation_lines'
SUPPLIER_TABLE = 'supplier_negotiation_suppliers'
RESPONSE_TABLE = 'supplier_responses'
RESPONSE_LINE_TABLE = 'supplier_response_lines'

AUDIT_OBJECT_TYPE = 'supplier_negotiation'

#: 允许取消的谈判状态
CANCELLABLE_STATUSES = ('draft', 'published', 'closed', 'evaluating')

#: 谈判类型 → 编号序列 code（v325 种子）
_SEQUENCE_CODE_BY_TYPE = {'rfq': 'RFQ', 'rfi': 'RFI'}
_SEQUENCE_SQL = (
    'SELECT code, pattern, scope_fields, date_field, start_value, on_exhaust '
    'FROM number_sequences WHERE code = ? ORDER BY id LIMIT 1')


class SupplierSourcingError(ValueError):
    """供应商寻源执行失败。`code` 供前端 / API 做错误分流。"""

    def __init__(self, code: str, message: str, hint: str | None = None,
                 status_code: int = 422, extra: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.status_code = status_code
        self.extra = extra or {}

    def to_dict(self) -> dict:
        """输出给 API 的结构：固定三键 + extra 合并（extra 不覆盖三键）。"""
        data = {
            'code': self.code,
            'message': self.message,
            'hint': self.hint,
        }
        for key, value in self.extra.items():
            data.setdefault(key, value)
        return data


# ---------------------------------------------------------------------------
# 模块私有辅助
# ---------------------------------------------------------------------------

def _now_text(now: Any = None) -> str:
    """统一时间文本口径（`YYYY-MM-DD HH:MM:SS`）。"""
    if now is None:
        return datetime.now().isoformat(sep=' ', timespec='seconds')
    if isinstance(now, datetime):
        return now.isoformat(sep=' ', timespec='seconds')
    return str(now)


def _parse_datetime(value: Any) -> Optional[datetime]:
    """解析库内 DATETIME 文本，失败返回 None。"""
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    text = str(value).strip()
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d'):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return False


def _first(ds, sql: str, params: List[Any]) -> Optional[Dict[str, Any]]:
    rows = ds.query(sql, params)
    return rows[0] if rows else None


def _apply_transition(ds, negotiation: Dict[str, Any], action: str, *,
                      extra_sets: Dict[str, Any]) -> None:
    """[P4-0] 表头状态写入统一走 apply_state（读状态 → guard → CAS）。

    目标状态只来自 YAML `transitions:` 声明；时间戳沿用调用方 `stamp`，
    经 extra_sets 显式写入，故关闭自动 updated_at。
    """
    apply_state(
        ds, 'supplier_negotiation', NEGOTIATION_TABLE, action,
        negotiation.get('id'),
        extra_fields=extra_sets,
        updated_at_column=None,
        error_factory=lambda error: SupplierSourcingError(
            'INVALID_STATUS', '状态已被并发修改，请刷新后重试',
            status_code=409))


@contextmanager
def _transaction(ds):
    """优先使用 ds.transaction()；无该能力时直接执行并在末尾提交。"""
    factory = getattr(ds, 'transaction', None)
    if callable(factory):
        with factory():
            yield
        return
    yield
    commit = getattr(ds, 'commit', None)
    if callable(commit) and not getattr(ds, 'in_transaction', False):
        commit()


def _count(ds, sql: str, params: List[Any]) -> int:
    row = _first(ds, sql, params)
    if not row:
        return 0
    return int(row.get('cnt') or 0)


def _inserted_id(cursor: Any) -> int:
    """取 INSERT 自增 id；取不到说明写入链路异常，直接报错。"""
    value = int(getattr(cursor, 'lastrowid', 0) or 0)
    if not value:
        raise SupplierSourcingError(
            'INSERT_FAILED', '写入失败：未取得自增主键 id', status_code=500)
    return value


def _write_requisition_edges(ds, lines: List[Dict[str, Any]],
                             line_ids: List[int]) -> None:
    """请购行 → 谈判行（REQ_TO_SOURCING，attach 模式）。

    规则未注册或派生失败时 `attach_edge` 只告警、不阻断建单（与调拨一致）。
    """
    from meta.core.doc_flow_attach import attach_edge
    for line, target_id in zip(lines, line_ids):
        source_id = line.get('requisition_line_id')
        if source_id in (None, ''):
            continue
        attach_edge(
            ds, None, 'REQ_TO_SOURCING', source_id, target_id,
            float(line.get('qty') or 0),
            derived_by='supplier_negotiation_service')


def _release_sourcing_edges(ds, negotiation_id: Any, *,
                            ref_id: str = '') -> int:
    """释放本谈判全部谈判行的 REQ_TO_SOURCING 未消费边（追加补偿）。

    规则/边表缺失或补偿失败只告警，不阻断关闭 / 取消（与 attach 同口径）。
    """
    from meta.core.doc_flow_attach import reverse_edges_by_target
    sql, params = apply_tenant_scope(
        'SELECT id FROM %s WHERE negotiation_id = ?' % NEGOTIATION_LINE_TABLE,
        [negotiation_id], NEGOTIATION_LINE_TABLE, data_source=ds)
    rows = ds.query(sql, params)
    released = 0
    for row in rows:
        released += reverse_edges_by_target(
            ds, 'REQ_TO_SOURCING', 'supplier_negotiation_line',
            row.get('id'), ref_id=ref_id,
            derived_by='supplier_negotiation_service')
    return released


# ---------------------------------------------------------------------------
# 公开接口
# ---------------------------------------------------------------------------

def _load(ds, negotiation_id: Any) -> Dict[str, Any]:
    """读取谈判头；不存在抛 404 `NEGOTIATION_NOT_FOUND`。"""
    row = _first(
        ds,
        'SELECT * FROM {0} WHERE id = ? AND tenant_id = ?'.format(NEGOTIATION_TABLE),
        [negotiation_id, current_tenant_id()])
    if not row:
        raise SupplierSourcingError(
            'NEGOTIATION_NOT_FOUND',
            '询价谈判 {0} 不存在'.format(negotiation_id),
            hint='请确认谈判 id 是否正确', status_code=404)
    return row


def _invalid(field: str, message: str) -> SupplierSourcingError:
    return SupplierSourcingError(
        'VALIDATION_FAILED', message, hint='请检查字段：{0}'.format(field),
        status_code=422, extra={'field': field})


def _required_text(payload: Dict[str, Any], field: str, label: str,
                   max_length: Optional[int] = None) -> str:
    value = str(payload.get(field) or '').strip()
    if not value:
        raise _invalid(field, '{0}不能为空'.format(label))
    if max_length and len(value) > max_length:
        raise _invalid(field, '{0}长度不能超过 {1}'.format(label, max_length))
    return value


def _required_int(payload: Dict[str, Any], field: str, label: str) -> int:
    value = payload.get(field)
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise _invalid(field, '{0}必须是整数'.format(label))
    if parsed <= 0:
        raise _invalid(field, '{0}必须大于 0'.format(label))
    return parsed


def create_negotiation(ds, payload: Dict[str, Any], *,
                       user_id: Any = None,
                       now: Any = None) -> Dict[str, Any]:
    """组合创建谈判（头 + 行 + 受邀供应商，单事务）。

    写入口径：头对象仍为只读档位，创建统一经本服务 / `supplier_negotiation.create`
    BO action；所有行在写库前完成校验，避免部分写入。
    """
    if not isinstance(payload, dict):
        raise _invalid('payload', '请求体必须是对象')

    title = _required_text(payload, 'title', '标题', 200)
    negotiation_type = str(payload.get('negotiation_type') or 'rfq').strip().lower()
    # P0 只开放 RFQ / RFI（各有独立序列）；auction 待 P1 补序列与规则
    if negotiation_type not in ('rfq', 'rfi'):
        raise _invalid('negotiation_type', '谈判类型当前只支持 rfq / rfi')
    purchase_org_id = _required_int(payload, 'purchase_org_id', '采购组织')
    buyer_user_id = _required_int(payload, 'buyer_user_id', '采购员')

    due_at = str(payload.get('due_at') or '').strip()
    if not due_at:
        raise _invalid('due_at', '截止时间不能为空')
    if _parse_datetime(due_at) is None:
        raise _invalid('due_at', '截止时间格式不合法')

    visibility_mode = str(payload.get('visibility_mode') or 'sealed').strip().lower()
    if visibility_mode not in ('open', 'blind', 'sealed'):
        raise _invalid('visibility_mode', '可见性只能是 open / blind / sealed')
    award_outcome = str(payload.get('award_outcome') or 'po').strip().lower()
    if award_outcome not in ('po', 'price_only', 'contract'):
        raise _invalid('award_outcome', '授标产出只能是 po / price_only / contract')

    raw_lines = payload.get('lines')
    if not isinstance(raw_lines, list) or not raw_lines:
        raise _invalid('lines', '至少需要一行需求')
    lines: List[Dict[str, Any]] = []
    for index, raw in enumerate(raw_lines, start=1):
        if not isinstance(raw, dict):
            raise _invalid('lines[{0}]'.format(index), '需求行必须是对象')
        description = _required_text(raw, 'description', '行描述', 500)
        line_type = str(raw.get('line_type') or 'goods').strip().lower()
        if line_type not in ('goods', 'service'):
            raise _invalid('lines[{0}].line_type'.format(index),
                           '行类型只能是 goods / service')
        uom_id = _required_int(raw, 'uom_id', '计量单位')
        try:
            qty = float(raw.get('qty'))
        except (TypeError, ValueError):
            raise _invalid('lines[{0}].qty'.format(index), '数量必须是数字')
        if qty <= 0:
            raise _invalid('lines[{0}].qty'.format(index), '数量必须大于 0')
        lines.append({
            'line_no': index,
            'line_type': line_type,
            'item_id': raw.get('item_id'),
            'description': description,
            'uom_id': uom_id,
            'qty': qty,
            'need_date': raw.get('need_date'),
            'lot_code': raw.get('lot_code'),
            'target_price': raw.get('target_price'),
            'requisition_line_id': raw.get('requisition_line_id'),
            'remarks': raw.get('remarks'),
        })

    raw_suppliers = payload.get('supplier_ids') or []
    if not isinstance(raw_suppliers, list):
        raise _invalid('supplier_ids', '受邀供应商必须是数组')
    supplier_ids: List[int] = []
    for value in raw_suppliers:
        try:
            supplier_id = int(value)
        except (TypeError, ValueError):
            raise _invalid('supplier_ids', '供应商 id 必须是整数')
        if supplier_id <= 0:
            raise _invalid('supplier_ids', '供应商 id 必须大于 0')
        if supplier_id not in supplier_ids:
            supplier_ids.append(supplier_id)

    # 取号必须在业务事务外（NumberSequenceEngine 硬约束）
    negotiation_no = _allocate_negotiation_no(ds, negotiation_type)
    if not negotiation_no:
        raise SupplierSourcingError(
            'NUMBER_SEQUENCE_MISSING',
            '编号序列 {0} 缺失，无法创建询价单'.format(
                _SEQUENCE_CODE_BY_TYPE.get(negotiation_type, 'RFQ')),
            hint='请检查 number_sequences / type_definitions 种子',
            status_code=500)

    stamp = _now_text(now)
    actor = str(user_id) if user_id not in (None, '') else 'system'
    currency_id = payload.get('currency_id')
    if currency_id in ('', None):
        currency_id = None
    else:
        try:
            currency_id = int(currency_id)
        except (TypeError, ValueError):
            raise _invalid('currency_id', '币种 id 必须是整数')

    with _transaction(ds):
        cursor = ds.execute(
            'INSERT INTO {0} (negotiation_no, title, negotiation_type, status, '
            ' purchase_org_id, buyer_user_id, currency_id, due_at, visibility_mode, '
            ' allow_late_response, allow_over_award, allow_multi_currency, '
            ' award_outcome, parent_negotiation_id, requisition_id, revision_no, '
            ' approval_status, default_payment_term_id, incoterm_code, remarks, '
            ' created_by, updated_by, created_at, updated_at, tenant_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
            .format(NEGOTIATION_TABLE),
            [negotiation_no, title, negotiation_type, 'draft',
             purchase_org_id, buyer_user_id, currency_id, due_at, visibility_mode,
             1 if payload.get('allow_late_response') else 0,
             1 if payload.get('allow_over_award') else 0,
             1 if payload.get('allow_multi_currency') else 0,
             award_outcome, None, None, 1, 'none',
             payload.get('default_payment_term_id'), payload.get('incoterm_code'),
             payload.get('remarks'), actor, actor, stamp, stamp,
             current_tenant_id()])
        negotiation_id = _inserted_id(cursor)

        line_ids: List[int] = []
        for line in lines:
            line_cursor = ds.execute(
                'INSERT INTO {0} (negotiation_id, line_no, line_type, item_id, '
                ' description, uom_id, qty, need_date, lot_code, target_price, '
                ' requisition_line_id, status, remarks, created_by, created_at, '
                ' updated_at, tenant_id) '
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?)"
                .format(NEGOTIATION_LINE_TABLE),
                [negotiation_id, line['line_no'], line['line_type'],
                 line['item_id'], line['description'], line['uom_id'], line['qty'],
                 line['need_date'], line['lot_code'], line['target_price'],
                 line['requisition_line_id'], line['remarks'], actor, stamp, stamp,
                 current_tenant_id()])
            line_ids.append(_inserted_id(line_cursor))

        invited_ids: List[int] = []
        for supplier_id in supplier_ids:
            supplier_cursor = ds.execute(
                'INSERT INTO {0} (negotiation_id, supplier_party_id, '
                ' invitation_status, invited_at, invitation_source, created_by, '
                ' created_at, updated_at, tenant_id) '
                "VALUES (?, ?, 'invited', ?, 'manual', ?, ?, ?, ?)"
                .format(SUPPLIER_TABLE),
                [negotiation_id, supplier_id, stamp, actor, stamp, stamp,
                 current_tenant_id()])
            invited_ids.append(_inserted_id(supplier_cursor))

        _write_requisition_edges(ds, lines, line_ids)

        write_business_audit(ds, AUDIT_OBJECT_TYPE, negotiation_id, 'create',
                     user_id=user_id,
                     extra={'negotiation_no': negotiation_no,
                            'line_count': len(line_ids),
                            'supplier_count': len(invited_ids)},
                     )

    return {
        'negotiation_id': negotiation_id,
        'negotiation_no': negotiation_no,
        'line_ids': line_ids,
        'supplier_ids': invited_ids,
        'status': 'draft',
    }


def create_from_requisition(ds, payload: Dict[str, Any], *,
                            user_id: Any = None,
                            now: Any = None) -> Dict[str, Any]:
    """请购转寻源：选定请购行 → 组合创建询价单。

    口径（spec §17.3.2）:
      · 只有 approved 请购单、且行为 open 才可转；
      · 同一请购行不得被多张未取消的询价单重复占用；
      · 请购归属只落行级 `requisition_line_id`，不写头级 `requisition_id`；
      · 行写入同事务补 `REQ_TO_SOURCING` 单据流边（规则由 v327 种子注册）。
    """
    if not isinstance(payload, dict):
        raise _invalid('payload', '请求体必须是对象')
    try:
        requisition_id = int(payload.get('requisition_id'))
    except (TypeError, ValueError):
        raise _invalid('requisition_id', '请购单 id 必须是整数')

    raw_ids = payload.get('line_ids')
    if not isinstance(raw_ids, list) or not raw_ids:
        raise _invalid('line_ids', '至少选择一行请购行')
    line_ids: List[int] = []
    for value in raw_ids:
        try:
            line_id = int(value)
        except (TypeError, ValueError):
            raise _invalid('line_ids', '请购行 id 必须是整数')
        if line_id not in line_ids:
            line_ids.append(line_id)

    buyer_user_id = _required_int(payload, 'buyer_user_id', '采购员')
    due_at = str(payload.get('due_at') or '').strip()
    if not due_at or _parse_datetime(due_at) is None:
        raise _invalid('due_at', '截止时间不能为空且格式合法')

    req_sql, req_params = apply_tenant_scope(
        'SELECT * FROM requisitions WHERE id = ? LIMIT 1', [requisition_id],
        'requisitions', data_source=ds)
    requisition_rows = ds.query(req_sql, req_params)
    if not requisition_rows:
        raise _invalid('requisition_id', '请购单不存在')
    requisition = dict(requisition_rows[0])
    if str(requisition.get('status') or '') != 'approved':
        raise _invalid('requisition_id', '仅已批准的请购单可转寻源')

    placeholders = ','.join('?' for _ in line_ids)
    rows = ds.query(
        'SELECT * FROM requisition_lines WHERE requisition_id = ? '
        'AND id IN ({0}) AND tenant_id = ?'.format(placeholders),
        [requisition_id] + line_ids + [current_tenant_id()])
    if len(rows) != len(line_ids):
        raise _invalid('line_ids', '请购行不存在或不属于该请购单')
    mapping = {int(row['id']): dict(row) for row in rows}
    if any(str(row.get('status') or '') != 'open' for row in mapping.values()):
        raise _invalid('line_ids', '已关闭或取消的请购行不可转寻源')

    duplicated = ds.query(
        'SELECT l.requisition_line_id AS rid FROM supplier_negotiation_lines l '
        'JOIN supplier_negotiations n ON n.id = l.negotiation_id '
        'WHERE l.requisition_line_id IN ({0}) AND l.tenant_id = ? '
        'AND n.tenant_id = ? AND n.status <> ?'
        .format(placeholders), line_ids + [current_tenant_id(), current_tenant_id(), 'cancelled'])
    if duplicated:
        raise _invalid('line_ids', '请购行已被其他询价单占用')

    lines: List[Dict[str, Any]] = []
    for line_id in line_ids:
        row = mapping[line_id]
        uom_id = row.get('uom_id')
        if uom_id in (None, ''):
            raise _invalid('line_ids', '请购行 {0} 缺少计量单位'.format(
                row.get('line_no') or line_id))
        lines.append({
            'line_type': str(row.get('line_type') or 'goods'),
            'item_id': row.get('item_id'),
            'description': str(row.get('description') or '').strip()
            or '请购行 {0}'.format(row.get('line_no') or line_id),
            'uom_id': int(uom_id),
            'qty': float(row.get('qty') or 0),
            'need_date': row.get('need_date'),
            'requisition_line_id': line_id,
        })

    create_payload = {
        'title': str(payload.get('title') or '').strip()
        or '{0} 寻源'.format(requisition.get('requisition_no') or requisition_id),
        'negotiation_type': payload.get('negotiation_type') or 'rfq',
        'purchase_org_id': int(requisition.get('requester_org_id')),
        'buyer_user_id': buyer_user_id,
        'currency_id': payload.get('currency_id'),
        'due_at': due_at,
        'visibility_mode': payload.get('visibility_mode') or 'sealed',
        'award_outcome': payload.get('award_outcome') or 'po',
        'remarks': payload.get('remarks'),
        'supplier_ids': payload.get('supplier_ids') or [],
        'lines': lines,
    }
    result = create_negotiation(ds, create_payload, user_id=user_id, now=now)
    result['requisition_id'] = requisition_id
    return result


def publish(ds, negotiation_id: Any, *, user_id: Any = None,
            now: Any = None) -> Dict[str, Any]:
    """发布谈判：draft → published，校验截止时间 / 行 / 受邀供应商。"""
    negotiation = _load(ds, negotiation_id)
    if str(negotiation.get('status')) != 'draft':
        raise SupplierSourcingError(
            'INVALID_STATUS',
            '谈判 {0} 当前状态 {1}，只有 draft 才能发布'.format(
                negotiation.get('negotiation_no'), negotiation.get('status')),
            status_code=409)
    if _is_blank(negotiation.get('due_at')):
        raise SupplierSourcingError('DUE_AT_REQUIRED', '发布前必须设置报价截止时间',
                                    hint='请先填写 due_at')
    line_count = _count(
        ds, 'SELECT COUNT(1) AS cnt FROM {0} WHERE negotiation_id = ? '
            "AND status = 'open' AND tenant_id = ?".format(NEGOTIATION_LINE_TABLE),
        [negotiation_id, current_tenant_id()])
    if line_count < 1:
        raise SupplierSourcingError('NO_NEGOTIATION_LINES', '发布前至少需要 1 条报价行')
    supplier_count = _count(
        ds, 'SELECT COUNT(1) AS cnt FROM {0} WHERE negotiation_id = ? '
            "AND invitation_status <> 'withdrawn' AND tenant_id = ?".format(SUPPLIER_TABLE),
        [negotiation_id, current_tenant_id()])
    if supplier_count < 1:
        raise SupplierSourcingError('NO_INVITED_SUPPLIERS', '发布前至少需要 1 家受邀供应商')

    stamp = _now_text(now)
    with _transaction(ds):
        # [P4-0] 表头状态写入统一走 apply_state（目标状态来自声明）
        _apply_transition(
            ds, negotiation, 'publish',
            extra_sets={'published_at': stamp, 'updated_at': stamp})
        write_business_audit(ds, AUDIT_OBJECT_TYPE, negotiation_id, 'publish',
                     user_id=user_id,
                     extra={'from_status': 'draft', 'to_status': 'published',
                            'due_at': negotiation.get('due_at'),
                            'line_count': line_count,
                            'supplier_count': supplier_count}, )
    return _load(ds, negotiation_id)


def close(ds, negotiation_id: Any, *, user_id: Any = None,
          now: Any = None, conclusion: str = '',
          reason: str = '') -> Dict[str, Any]:
    """关闭谈判：published → closed，写 closed_at。

    无中标口径（spec §17.5.1）：带 `conclusion` / `reason` 的关闭视为“无中标”
    终态——未授标行置 `cancelled`，释放请购→寻源边，结论与原因写入审计；
    不带结论的关闭仍是 `published → closed → evaluating` 的普通流转，不动行与边。
    """
    negotiation = _load(ds, negotiation_id)
    if str(negotiation.get('status')) != 'published':
        raise SupplierSourcingError(
            'INVALID_STATUS',
            '谈判 {0} 当前状态 {1}，只有 published 才能关闭'.format(
                negotiation.get('negotiation_no'), negotiation.get('status')),
            status_code=409)
    stamp = _now_text(now)
    no_award = bool(str(conclusion or '').strip() or str(reason or '').strip())
    awarded = line_awarded_qty(ds, negotiation_id) if no_award else {}
    unawarded_ids: List[int] = []
    if no_award:
        lines = ds.query(
            'SELECT id, status FROM {0} WHERE negotiation_id = ? AND tenant_id = ?'.format(
                NEGOTIATION_LINE_TABLE), [negotiation_id, current_tenant_id()])
        unawarded_ids = [
            int(row['id']) for row in lines
            if str(row.get('status')) != 'cancelled'
            and awarded.get(int(row['id']), 0.0) <= 0]
    released = 0
    with _transaction(ds):
        # [P4-0] 表头状态写入统一走 apply_state（目标状态来自声明）
        _apply_transition(
            ds, negotiation, 'close',
            extra_sets={'closed_at': stamp, 'updated_at': stamp})
        if unawarded_ids:
            placeholders = ', '.join('?' * len(unawarded_ids))
            ds.execute(
                'UPDATE {0} SET status = ?, updated_at = ? '
                'WHERE id IN ({1}) AND tenant_id = ?'.format(NEGOTIATION_LINE_TABLE, placeholders),
                ['cancelled', stamp] + unawarded_ids + [current_tenant_id()])
        if no_award:
            released = _release_sourcing_edges(
                ds, negotiation_id, ref_id='close:{0}:{1}'.format(
                    negotiation_id, stamp))
        write_business_audit(ds, AUDIT_OBJECT_TYPE, negotiation_id, 'close',
                     user_id=user_id,
                     extra={'from_status': 'published', 'to_status': 'closed',
                            'conclusion': conclusion, 'reason': reason,
                            'cancelled_line_count': len(unawarded_ids),
                            'released_edges': released},
                     )
    return _load(ds, negotiation_id)


def start_evaluation(ds, negotiation_id: Any, *, user_id: Any = None,
                     response_ids: Optional[List[Any]] = None,
                     now: Any = None) -> Dict[str, Any]:
    """开始评估：closed → evaluating；可选把指定响应置 shortlisted。"""
    negotiation = _load(ds, negotiation_id)
    if str(negotiation.get('status')) != 'closed':
        raise SupplierSourcingError(
            'INVALID_STATUS',
            '谈判 {0} 当前状态 {1}，只有 closed 才能开始评估'.format(
                negotiation.get('negotiation_no'), negotiation.get('status')),
            status_code=409)
    stamp = _now_text(now)
    shortlisted: List[Any] = []
    with _transaction(ds):
        # [P4-0] 表头状态写入统一走 apply_state（目标状态来自声明）
        _apply_transition(
            ds, negotiation, 'start_evaluation',
            extra_sets={'updated_at': stamp})
        ids = [int(rid) for rid in (response_ids or []) if rid not in (None, '')]
        if ids:
            placeholders = ', '.join('?' * len(ids))
            ds.execute(
                'UPDATE {0} SET status = ?, updated_at = ? '
                'WHERE negotiation_id = ? AND status = ? AND id IN ({1}) '
                'AND tenant_id = ?'.format(RESPONSE_TABLE, placeholders),
                ['shortlisted', stamp, negotiation_id, 'submitted'] + ids
                + [current_tenant_id()])
            shortlisted = ids
        write_business_audit(ds, AUDIT_OBJECT_TYPE, negotiation_id, 'start_evaluation',
                     user_id=user_id,
                     extra={'from_status': 'closed', 'to_status': 'evaluating',
                            'response_ids': shortlisted}, )
    return _load(ds, negotiation_id)


def cancel(ds, negotiation_id: Any, *, user_id: Any = None,
           reason: str = '', conclusion: str = '') -> Dict[str, Any]:
    """取消谈判：头 + 行置 cancelled，释放请购→寻源边，审计记录结论/原因。"""
    negotiation = _load(ds, negotiation_id)
    status = str(negotiation.get('status'))
    if status not in CANCELLABLE_STATUSES:
        raise SupplierSourcingError(
            'INVALID_STATUS',
            '谈判 {0} 当前状态 {1} 不允许取消'.format(
                negotiation.get('negotiation_no'), status),
            status_code=409)
    stamp = _now_text()
    released = 0
    with _transaction(ds):
        # [P4-0] 表头状态写入统一走 apply_state（目标状态来自声明）
        _apply_transition(
            ds, negotiation, 'cancel',
            extra_sets={'updated_at': stamp})
        ds.execute(
            'UPDATE {0} SET status = ?, updated_at = ? '
            'WHERE negotiation_id = ? AND tenant_id = ?'
            .format(NEGOTIATION_LINE_TABLE),
            ['cancelled', stamp, negotiation_id, current_tenant_id()])
        released = _release_sourcing_edges(
            ds, negotiation_id, ref_id='cancel:{0}:{1}'.format(
                negotiation_id, stamp))
        write_business_audit(ds, AUDIT_OBJECT_TYPE, negotiation_id, 'cancel',
                     user_id=user_id,
                     extra={'from_status': status, 'to_status': 'cancelled',
                            'conclusion': conclusion, 'reason': reason,
                            'released_edges': released}, )
    return _load(ds, negotiation_id)


def _allocate_negotiation_no(ds, negotiation_type: str) -> Optional[str]:
    """按谈判类型取号（RFQ / RFI）；序列缺失返回 None 由调用方兜底。"""
    code = _SEQUENCE_CODE_BY_TYPE.get(str(negotiation_type or 'rfq'), 'RFQ')
    rows = ds.query(_SEQUENCE_SQL, [code])
    if not rows:
        logger.warning('[supplier_negotiation] 编号序列 %s 缺失', code)
        return None
    return NumberSequenceEngine(ds).allocate(
        dict(rows[0]), {}, {'created_at': datetime.now()})


def convert_to_rfq(ds, negotiation_id: Any, *, user_id: Any = None) -> Dict[str, Any]:
    """复制谈判头 / 行为新 draft RFQ（parent_negotiation_id + revision_no+1）。"""
    source = _load(ds, negotiation_id)
    revision_no = int(source.get('revision_no') or 1) + 1
    target_type = 'rfq'
    # 取号必须在业务事务外（NumberSequenceEngine 硬约束）
    negotiation_no = _allocate_negotiation_no(ds, target_type)
    if not negotiation_no:
        negotiation_no = '{0}-R{1}'.format(source.get('negotiation_no'), revision_no)

    stamp = _now_text()
    with _transaction(ds):
        cursor = ds.execute(
            'INSERT INTO {0} (negotiation_no, title, negotiation_type, status, '
            ' purchase_org_id, buyer_user_id, currency_id, due_at, visibility_mode, '
            ' allow_late_response, allow_over_award, allow_multi_currency, '
            ' award_outcome, requisition_id, parent_negotiation_id, revision_no, '
            ' style_code, approval_status, default_payment_term_id, incoterm_code, '
            ' remarks, created_by, created_at, updated_at, tenant_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
            .format(NEGOTIATION_TABLE),
            [negotiation_no, source.get('title'), target_type, 'draft',
             source.get('purchase_org_id'),
             source.get('buyer_user_id') or user_id,
             source.get('currency_id'), source.get('due_at'),
             source.get('visibility_mode') or 'sealed',
             source.get('allow_late_response') or 0,
             source.get('allow_over_award') or 0,
             source.get('allow_multi_currency') or 0,
             source.get('award_outcome') or 'po',
             source.get('requisition_id'), negotiation_id, revision_no,
             source.get('style_code'), 'none',
             source.get('default_payment_term_id'), source.get('incoterm_code'),
             source.get('remarks'), user_id, stamp, stamp,
             current_tenant_id()])
        new_id = _inserted_id(cursor)

        lines = ds.query(
            'SELECT * FROM {0} WHERE negotiation_id = ? AND tenant_id = ? '
            'ORDER BY line_no'.format(NEGOTIATION_LINE_TABLE),
            [negotiation_id, current_tenant_id()])
        for line in lines:
            ds.execute(
                'INSERT INTO {0} (negotiation_id, line_no, line_type, item_id, '
                ' description, uom_id, qty, need_date, lot_code, target_price, '
                ' requisition_line_id, status, remarks, created_by, created_at, '
                ' updated_at, tenant_id) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'.format(
                    NEGOTIATION_LINE_TABLE),
                [new_id, line.get('line_no'), line.get('line_type') or 'goods',
                 line.get('item_id'), line.get('description'), line.get('uom_id'),
                 line.get('qty'), line.get('need_date'), line.get('lot_code'),
                 line.get('target_price'), line.get('requisition_line_id'),
                 'open', line.get('remarks'), user_id, stamp, stamp,
                 current_tenant_id()])

        write_business_audit(ds, AUDIT_OBJECT_TYPE, new_id, 'convert_to_rfq',
                     user_id=user_id,
                     extra={'source_negotiation_id': negotiation_id,
                            'source_negotiation_no': source.get('negotiation_no'),
                            'revision_no': revision_no}, )
    return {'id': new_id, 'negotiation_no': negotiation_no,
            'revision_no': revision_no}


def effective_responses(ds, negotiation_id: Any, *,
                        now: Any = None) -> List[Dict[str, Any]]:
    """N-24 有效响应：同谈判同供应商 revision_no 最大、未撤回且未过期。

    报价有效期（spec §17.4）：
      · `status = 'expired'` 直接排除；
      · 头级 `valid_to` 早于当前日期时排除（空值视为长期有效）。
    """
    stamp = _now_text(now)
    tid = current_tenant_id()
    return ds.query(
        'SELECT r.* FROM {0} r '
        '  JOIN (SELECT supplier_party_id, MAX(revision_no) AS max_revision '
        '          FROM {0} WHERE negotiation_id = ? AND tenant_id = ? '
        '         GROUP BY supplier_party_id) latest '
        '    ON latest.supplier_party_id = r.supplier_party_id '
        '   AND latest.max_revision = r.revision_no '
        " WHERE r.negotiation_id = ? AND r.tenant_id = ? "
        "   AND r.status NOT IN ('withdrawn', 'expired') "
        "   AND (r.valid_to IS NULL OR r.valid_to = '' "
        '        OR date(r.valid_to) >= date(?)) '
        ' ORDER BY r.supplier_party_id ASC, r.id ASC'.format(RESPONSE_TABLE),
        [negotiation_id, tid, negotiation_id, tid, stamp])


def line_awarded_qty(ds, negotiation_id: Any) -> Dict[int, float]:
    """按谈判行汇总已授标数量（award_status='awarded'）。"""
    rows = ds.query(
        'SELECT l.negotiation_line_id AS negotiation_line_id, '
        '       SUM(l.awarded_qty) AS awarded '
        '  FROM {0} l JOIN {1} r ON r.id = l.response_id '
        " WHERE r.negotiation_id = ? AND r.tenant_id = ? "
        "   AND l.award_status = 'awarded' "
        ' GROUP BY l.negotiation_line_id'.format(RESPONSE_LINE_TABLE, RESPONSE_TABLE),
        [negotiation_id, current_tenant_id()])
    return {int(row.get('negotiation_line_id')): float(row.get('awarded') or 0)
            for row in rows}
