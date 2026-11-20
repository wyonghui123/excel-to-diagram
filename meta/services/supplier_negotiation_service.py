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

import json
import logging
from contextlib import contextmanager
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core.number_sequence_engine import NumberSequenceEngine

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


def _write_audit(ds, object_type: str, object_id: Any, action: str, *,
                 user_id: Any = None, extra: Optional[Dict[str, Any]] = None,
                 now: Any = None) -> None:
    """写 audit_logs；`extra_data` 序列化为 JSON。"""
    stamp = _now_text(now)
    payload = json.dumps(extra, ensure_ascii=False, default=str) if extra else None
    ds.execute(
        'INSERT INTO audit_logs (log_category, log_level, object_type, '
        ' object_id, action, user_id, extra_data, status, created_at) '
        "VALUES ('business', 'INFO', ?, ?, ?, ?, ?, 'written', ?)",
        [object_type, object_id if object_id is not None else 0,
         action, user_id, payload, stamp])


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


# ---------------------------------------------------------------------------
# 公开接口
# ---------------------------------------------------------------------------

def _load(ds, negotiation_id: Any) -> Dict[str, Any]:
    """读取谈判头；不存在抛 404 `NEGOTIATION_NOT_FOUND`。"""
    row = _first(ds, 'SELECT * FROM {0} WHERE id = ?'.format(NEGOTIATION_TABLE),
                 [negotiation_id])
    if not row:
        raise SupplierSourcingError(
            'NEGOTIATION_NOT_FOUND',
            '询价谈判 {0} 不存在'.format(negotiation_id),
            hint='请确认谈判 id 是否正确', status_code=404)
    return row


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
            "AND status = 'open'".format(NEGOTIATION_LINE_TABLE), [negotiation_id])
    if line_count < 1:
        raise SupplierSourcingError('NO_NEGOTIATION_LINES', '发布前至少需要 1 条报价行')
    supplier_count = _count(
        ds, 'SELECT COUNT(1) AS cnt FROM {0} WHERE negotiation_id = ? '
            "AND invitation_status <> 'withdrawn'".format(SUPPLIER_TABLE),
        [negotiation_id])
    if supplier_count < 1:
        raise SupplierSourcingError('NO_INVITED_SUPPLIERS', '发布前至少需要 1 家受邀供应商')

    stamp = _now_text(now)
    with _transaction(ds):
        ds.execute(
            'UPDATE {0} SET status = ?, published_at = ?, updated_at = ? '
            'WHERE id = ?'.format(NEGOTIATION_TABLE),
            ['published', stamp, stamp, negotiation_id])
        _write_audit(ds, AUDIT_OBJECT_TYPE, negotiation_id, 'publish',
                     user_id=user_id,
                     extra={'from_status': 'draft', 'to_status': 'published',
                            'due_at': negotiation.get('due_at'),
                            'line_count': line_count,
                            'supplier_count': supplier_count}, now=stamp)
    return _load(ds, negotiation_id)


def close(ds, negotiation_id: Any, *, user_id: Any = None,
          now: Any = None) -> Dict[str, Any]:
    """关闭谈判：published → closed，写 closed_at。"""
    negotiation = _load(ds, negotiation_id)
    if str(negotiation.get('status')) != 'published':
        raise SupplierSourcingError(
            'INVALID_STATUS',
            '谈判 {0} 当前状态 {1}，只有 published 才能关闭'.format(
                negotiation.get('negotiation_no'), negotiation.get('status')),
            status_code=409)
    stamp = _now_text(now)
    with _transaction(ds):
        ds.execute(
            'UPDATE {0} SET status = ?, closed_at = ?, updated_at = ? '
            'WHERE id = ?'.format(NEGOTIATION_TABLE),
            ['closed', stamp, stamp, negotiation_id])
        _write_audit(ds, AUDIT_OBJECT_TYPE, negotiation_id, 'close',
                     user_id=user_id,
                     extra={'from_status': 'published', 'to_status': 'closed'},
                     now=stamp)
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
        ds.execute(
            'UPDATE {0} SET status = ?, updated_at = ? WHERE id = ?'.format(
                NEGOTIATION_TABLE), ['evaluating', stamp, negotiation_id])
        ids = [int(rid) for rid in (response_ids or []) if rid not in (None, '')]
        if ids:
            placeholders = ', '.join('?' * len(ids))
            ds.execute(
                'UPDATE {0} SET status = ?, updated_at = ? '
                'WHERE negotiation_id = ? AND status = ? AND id IN ({1})'.format(
                    RESPONSE_TABLE, placeholders),
                ['shortlisted', stamp, negotiation_id, 'submitted'] + ids)
            shortlisted = ids
        _write_audit(ds, AUDIT_OBJECT_TYPE, negotiation_id, 'start_evaluation',
                     user_id=user_id,
                     extra={'from_status': 'closed', 'to_status': 'evaluating',
                            'response_ids': shortlisted}, now=stamp)
    return _load(ds, negotiation_id)


def cancel(ds, negotiation_id: Any, *, user_id: Any = None,
           reason: str = '') -> Dict[str, Any]:
    """取消谈判：头 + 行置 cancelled，审计记录原因。"""
    negotiation = _load(ds, negotiation_id)
    status = str(negotiation.get('status'))
    if status not in CANCELLABLE_STATUSES:
        raise SupplierSourcingError(
            'INVALID_STATUS',
            '谈判 {0} 当前状态 {1} 不允许取消'.format(
                negotiation.get('negotiation_no'), status),
            status_code=409)
    stamp = _now_text()
    with _transaction(ds):
        ds.execute(
            'UPDATE {0} SET status = ?, updated_at = ? WHERE id = ?'.format(
                NEGOTIATION_TABLE), ['cancelled', stamp, negotiation_id])
        ds.execute(
            'UPDATE {0} SET status = ?, updated_at = ? WHERE negotiation_id = ?'
            .format(NEGOTIATION_LINE_TABLE), ['cancelled', stamp, negotiation_id])
        _write_audit(ds, AUDIT_OBJECT_TYPE, negotiation_id, 'cancel',
                     user_id=user_id,
                     extra={'from_status': status, 'to_status': 'cancelled',
                            'reason': reason}, now=stamp)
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
            ' remarks, created_by, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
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
             source.get('remarks'), user_id, stamp, stamp])
        new_id = _inserted_id(cursor)

        lines = ds.query(
            'SELECT * FROM {0} WHERE negotiation_id = ? ORDER BY line_no'.format(
                NEGOTIATION_LINE_TABLE), [negotiation_id])
        for line in lines:
            ds.execute(
                'INSERT INTO {0} (negotiation_id, line_no, line_type, item_id, '
                ' description, uom_id, qty, need_date, lot_code, target_price, '
                ' requisition_line_id, status, remarks, created_by, created_at, '
                ' updated_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'.format(
                    NEGOTIATION_LINE_TABLE),
                [new_id, line.get('line_no'), line.get('line_type') or 'goods',
                 line.get('item_id'), line.get('description'), line.get('uom_id'),
                 line.get('qty'), line.get('need_date'), line.get('lot_code'),
                 line.get('target_price'), line.get('requisition_line_id'),
                 'open', line.get('remarks'), user_id, stamp, stamp])

        _write_audit(ds, AUDIT_OBJECT_TYPE, new_id, 'convert_to_rfq',
                     user_id=user_id,
                     extra={'source_negotiation_id': negotiation_id,
                            'source_negotiation_no': source.get('negotiation_no'),
                            'revision_no': revision_no}, now=stamp)
    return {'id': new_id, 'negotiation_no': negotiation_no,
            'revision_no': revision_no}


def effective_responses(ds, negotiation_id: Any) -> List[Dict[str, Any]]:
    """N-24 有效响应：同谈判同供应商 revision_no 最大且未撤回。"""
    return ds.query(
        'SELECT r.* FROM {0} r '
        '  JOIN (SELECT supplier_party_id, MAX(revision_no) AS max_revision '
        '          FROM {0} WHERE negotiation_id = ? '
        '         GROUP BY supplier_party_id) latest '
        '    ON latest.supplier_party_id = r.supplier_party_id '
        '   AND latest.max_revision = r.revision_no '
        " WHERE r.negotiation_id = ? AND r.status <> 'withdrawn' "
        ' ORDER BY r.supplier_party_id ASC, r.id ASC'.format(RESPONSE_TABLE),
        [negotiation_id, negotiation_id])


def line_awarded_qty(ds, negotiation_id: Any) -> Dict[int, float]:
    """按谈判行汇总已授标数量（award_status='awarded'）。"""
    rows = ds.query(
        'SELECT l.negotiation_line_id AS negotiation_line_id, '
        '       SUM(l.awarded_qty) AS awarded '
        '  FROM {0} l JOIN {1} r ON r.id = l.response_id '
        " WHERE r.negotiation_id = ? AND l.award_status = 'awarded' "
        ' GROUP BY l.negotiation_line_id'.format(RESPONSE_LINE_TABLE, RESPONSE_TABLE),
        [negotiation_id])
    return {int(row.get('negotiation_line_id')): float(row.get('awarded') or 0)
            for row in rows}
