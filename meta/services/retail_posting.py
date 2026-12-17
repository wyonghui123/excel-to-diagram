# -*- coding: utf-8 -*-
"""零售 D11 · R4 库存过账薄适配（D-R43 / D-R52 / §12.7.9 E）。

口径:
  · 库存事实唯一来源是既有 ``inventory_issue``（销售出库）；本模块只做
    「交易 → 出库单」的字段映射与幂等编排，**不直改 ``inventory_balance``**；
  · 幂等键 = ``(source_doc_type='retail_transaction', source_doc_id=transaction_id)``，
    命中已 ``issued`` 的出库单直接回放（不产生第二笔库存事实）；
  · 失败不抛给交易：调用方只把 ``posting_state='failed'`` + ``posting_error``
    落回交易并建 ``tasks``，交易事实不回滚（D-R49）；
  · 冲正（作废）优先复用既有 ``InventoryIssueService.reverse``；无出库单时
    视为无需冲正（交易从未过账）。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from meta.core.coercion import now_str
from meta.core.tenant_sql_guard import tenant_condition
from meta.services.retail_common import tenant_id

logger = logging.getLogger(__name__)

SOURCE_DOC_TYPE = 'retail_transaction'
HEADER_TABLE = 'inventory_issues'
LINE_TABLE = 'inventory_issue_lines'
LOCATION_TABLE = 'locations'

ISSUE_TYPE = 'other_issue'
CHARGE_BASIS = 'inventory'


def _issue_service(data_source):
    """可注入点：测试替换为 fake，避免依赖出库单类型 / 序列等外部配置。"""
    from meta.services.inventory_issue_service import InventoryIssueService

    return InventoryIssueService(data_source)


def find_issue(data_source: Any, transaction_id: Any) -> Optional[Dict[str, Any]]:
    """按零售交易查既有出库单（表缺失返回 ``None``）。"""
    try:
        clause, extra = tenant_condition(HEADER_TABLE, data_source)
        sql = ('SELECT id, issue_no, status FROM %s '
               'WHERE source_doc_type = ? AND source_doc_id = ?'
               % HEADER_TABLE)
        params = [SOURCE_DOC_TYPE, transaction_id]
        if clause:
            sql += ' AND ' + clause
            params += extra
        sql += ' ORDER BY id LIMIT 1'
        rows = data_source.query(sql, params)
    except Exception:  # noqa: BLE001 - 精简夹具缺表
        return None
    return dict(rows[0]) if rows else None


def _store_org(data_source: Any, store_id: Any) -> Any:
    try:
        clause, extra = tenant_condition(LOCATION_TABLE, data_source)
        sql = 'SELECT org_id FROM %s WHERE id = ?' % LOCATION_TABLE
        params = [store_id]
        if clause:
            sql += ' AND ' + clause
            params += extra
        rows = data_source.query(sql, params)
    except Exception:  # noqa: BLE001 - 夹具缺表
        return None
    return rows[0].get('org_id') if rows else None


def _create_issue(data_source: Any, transaction: Dict[str, Any],
                  lines: List[Dict[str, Any]],
                  actor: Optional[str]) -> Any:
    """建出库单草稿（头 + 行）；取号 / 过账由 ``InventoryIssueService`` 完成。"""
    stamp = now_str()
    header = {
        'issue_no': '',
        'issue_date': transaction.get('business_date'),
        'org_id': _store_org(data_source, transaction.get('store_id')),
        'location_id': transaction.get('store_id'),
        'issue_type': ISSUE_TYPE,
        'source_doc_type': SOURCE_DOC_TYPE,
        'source_doc_id': transaction.get('id'),
        'requested_by': actor,
        'status': 'draft',
        'version': 0,
        'remark': 'POS 交易 %s 销售出库' % (transaction.get('receipt_no') or ''),
        'created_by': actor,
        'created_at': stamp,
        'updated_at': stamp,
        'tenant_id': tenant_id(),
    }
    issue_id = data_source.insert(HEADER_TABLE, header)
    for index, line in enumerate(lines, start=1):
        data_source.insert(LINE_TABLE, {
            'inventory_issue_id': issue_id,
            'line_no': line.get('line_no') or index,
            'item_id': line.get('item_id'),
            'uom_id': line.get('uom_id'),
            'qty': line.get('quantity'),
            'from_location_id': transaction.get('store_id'),
            'charge_basis': CHARGE_BASIS,
            'line_status': 'draft',
            'issued_qty': 0,
            'created_at': stamp,
            'updated_at': stamp,
            'tenant_id': tenant_id(),
        })
    return issue_id


def post_transaction(data_source: Any, transaction: Dict[str, Any],
                     lines: List[Dict[str, Any]],
                     actor: Optional[str] = None) -> Dict[str, Any]:
    """销售出库过账（幂等）；返回 ``{posted, duplicate, issue_id, error}``。"""
    existing = find_issue(data_source, transaction.get('id'))
    if existing and str(existing.get('status') or '') == 'issued':
        return {'posted': True, 'duplicate': True,
                'issue_id': existing.get('id'), 'error': None}

    service = _issue_service(data_source)
    issue_id = existing.get('id') if existing else None
    try:
        if issue_id is None:
            issue_id = _create_issue(data_source, transaction, lines, actor)
        status = str((existing or {}).get('status') or 'draft')
        if status == 'draft':
            service.submit(issue_id, actor=actor)
            status = 'submitted'
        if status in ('draft', 'submitted'):
            service.approve(issue_id, actor=actor)
            status = 'approved'
        if status == 'approved':
            service.issue(issue_id, actor=actor)
        return {'posted': True, 'duplicate': False, 'issue_id': issue_id,
                'error': None}
    except Exception as exc:  # noqa: BLE001 - 失败隔离：交易事实不回滚
        logger.warning('[retail_posting] 交易 %s 过账失败：%s',
                       transaction.get('id'), exc)
        return {'posted': False, 'duplicate': False, 'issue_id': issue_id,
                'error': str(exc)}


def stock_doc_status(data_source: Any,
                     transaction_id: Any) -> List[Dict[str, Any]]:
    """作废回执用：当前出库单状态投影（无出库单返回空列表）。"""
    existing = find_issue(data_source, transaction_id)
    if not existing:
        return []
    return [{'doc_type': 'inventory_issue',
             'doc_id': existing.get('id'),
             'status': str(existing.get('status') or '')}]


def reverse_transaction(data_source: Any, transaction_id: Any,
                        actor: Optional[str] = None) -> Dict[str, Any]:
    """库存冲正（作废）：按出库单状态清理并留痕。

    craft/submitted/approved → 取消（``cancel``）；issued → 红冲（``reverse``）；
    已 cancelled/reversed 幂等跳过；任一失败返回 ``reversed=False`` 交调用方落
    ``posting_state='failed'`` + 任务。
    """
    existing = find_issue(data_source, transaction_id)
    if not existing:
        return {'reversed': True, 'skipped': True, 'error': None,
                'stock_docs': []}
    doc_id = existing.get('id')
    status = str(existing.get('status') or '')
    docs = [{'doc_type': 'inventory_issue', 'doc_id': doc_id, 'status': status}]
    if status in ('cancelled', 'reversed'):
        return {'reversed': True, 'skipped': True, 'error': None,
                'stock_docs': docs}
    service = _issue_service(data_source)
    try:
        if status in ('draft', 'submitted', 'approved'):
            result = service.cancel(doc_id, remark='POS 交易作废取消',
                                    actor=actor)
            final_status = str((result or {}).get('status') or 'cancelled')
            return {'reversed': True, 'skipped': False, 'error': None,
                    'stock_docs': [{'doc_type': 'inventory_issue',
                                    'doc_id': doc_id,
                                    'status': final_status}]}
        if status == 'issued':
            service.reverse(doc_id, remark='POS 交易作废冲正', actor=actor)
            return {'reversed': True, 'skipped': False, 'error': None,
                    'stock_docs': [{'doc_type': 'inventory_issue',
                                    'doc_id': doc_id,
                                    'status': 'reversed'}]}
        raise ValueError('不支持的出库单状态：%s' % status)
    except Exception as exc:  # noqa: BLE001 - 失败隔离
        logger.warning('[retail_posting] 交易 %s 库存冲正失败：%s',
                       transaction_id, exc)
        return {'reversed': False, 'skipped': False, 'error': str(exc),
                'stock_docs': docs}
