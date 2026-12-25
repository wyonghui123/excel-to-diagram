# -*- coding: utf-8 -*-
"""CAP-31 过账段编排内核 —— 「生成事件键 → 过账 → 回查事务 → 挂转单边」。

现状收敛：领料 / 调拨 / 发运曾在各自服务里复制同一段样板
（拼 `event_key` → `InventoryPostingService.post` → 回查 `inventory_transactions`
建 `line_id→txn_id` → `attach_edge`），本模块把编排收成一处。

硬约束:
  · `event_key` 格式与历史逐字一致（历史红冲按段键定位），因此键由
    `doc_type:doc_id:stage[:seq]` 拼装，序号沿用「同单据同阶段的事件键去重计数 + 1」，
    不得引入秒级时间戳。
  · 不 commit、不改单据状态：事务边界与状态推进仍由调用方负责。
  · `InventoryPostingService.post` 仍是唯一过账入口（CAP-15 红字创建器不变）。
  · 过账被跳过（开关关闭 / 零数量）时返回 `skipped=True`，由调用方决定是否报错。
  · 转单边挂载失败策略由 `on_edge_error` 显式声明（`warn` 仅告警 / `fail` 抛出），
    不隐式吞掉。
"""

import logging
import re
from typing import Any, Dict, NamedTuple, Optional

from meta.core.doc_flow_attach import attach_edge
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

TXN_TABLE = 'inventory_transactions'
DEFAULT_LINE_KEY = 'source_line_id'
_IDENT_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


class StageResult(NamedTuple):
    """单个过账段的结果。"""

    txns: Dict[int, Any]      # source_line_id -> inventory_transactions.id
    skipped: bool
    event_key: str


def _ident(name: str) -> str:
    if not _IDENT_RE.match(str(name or '')):
        raise ValueError('非法列名: %r' % (name,))
    return str(name)


def next_event_key(ds, *, doc_type: str, doc_id: Any, stage: str,
                   sequential: bool = False) -> str:
    """生成过账事件键。

    `sequential=False` → `'{doc_type}:{doc_id}:{stage}'`（发运在途段的固定键）；
    `sequential=True` → 追加序号 `'{...}:{n}'`（调拨同单据可多次发货）。
    序号口径与迁移前一致：统计同单据同阶段已存在的去重事件键（排除 `:in` 子键）。
    """
    base = '%s:%s:%s' % (doc_type, doc_id, stage)
    if not sequential:
        return base
    sql, params = apply_tenant_scope(
        'SELECT COUNT(DISTINCT source_event_key) AS c FROM %s '
        'WHERE source_doc_type = ? AND source_doc_id = ? '
        'AND source_event_key LIKE ? AND source_event_key NOT LIKE ?'
        % TXN_TABLE,
        [doc_type, str(doc_id), base + ':%', '%:in'], TXN_TABLE,
        data_source=ds)
    rows = ds.query(sql, params)
    seq = int((rows[0].get('c') if rows else 0) or 0) + 1
    return '%s:%s' % (base, seq)


def _txn_map(ds, event_key: str, line_key: str) -> Dict[int, Any]:
    """按事件键回查行事务：`{source_line_id: txn_id}`。"""
    sql, params = apply_tenant_scope(
        'SELECT id, %s FROM %s WHERE source_event_key = ? ORDER BY id'
        % (_ident(line_key), TXN_TABLE), [event_key], TXN_TABLE,
        data_source=ds)
    rows = ds.query(sql, params)
    result: Dict[int, Any] = {}
    for row in rows:
        line_id = row.get(line_key)
        if line_id is None:
            continue
        result[int(line_id)] = row.get('id')
    return result


def _edge_target_value(entry: Dict[str, Any], line_id: Any,
                       edge_target: str) -> str:
    if edge_target == 'item':
        return str(entry.get('item_id'))
    return str(line_id)


def _attach_edges(ds, platform_ds, rule: str, entries, txns: Dict[int, Any],
                  line_key: str, edge_target: str, derived_by: str,
                  on_edge_error: str) -> None:
    for entry in entries:
        line_id = entry.get(line_key)
        if line_id in (None, ''):
            continue
        txn_id = txns.get(int(line_id))
        if not txn_id:
            continue
        ok = attach_edge(
            ds, platform_ds, rule, line_id, txn_id,
            float(entry.get('qty') or 0),
            target_item=_edge_target_value(entry, line_id, edge_target),
            unit=str(entry.get('uom_id') or ''), derived_by=derived_by)
        if ok:
            continue
        message = ('DOC_FLOW 边 %s 挂载失败（line=%s txn=%s）'
                   % (rule, line_id, txn_id))
        if on_edge_error == 'fail':
            raise RuntimeError(message)
        logger.warning('[posting_stage] %s', message)


def post_stage(ds, *, doc_type: str, doc_id: Any, stage: str, entries,
               source: Optional[Dict[str, Any]] = None,
               event_key: Optional[str] = None,
               sequential: bool = False,
               edge_rule: Optional[str] = None,
               line_key: str = DEFAULT_LINE_KEY,
               edge_target: str = 'line',
               on_edge_error: str = 'warn',
               platform_ds=None,
               derived_by: str = '') -> StageResult:
    """过账一个段并回查事务；可选挂载「源单行 → 库存事务」转单边。

    `entries` 为空时不过账，返回 `skipped=True`（`event_key` 仍回传，便于调用方
    继续用同一键做后续动作）。
    """
    if not entries:
        if event_key is None:
            event_key = next_event_key(
                ds, doc_type=doc_type, doc_id=doc_id, stage=stage,
                sequential=sequential)
        return StageResult({}, True, event_key)

    if event_key is None:
        event_key = next_event_key(
            ds, doc_type=doc_type, doc_id=doc_id, stage=stage,
            sequential=sequential)

    payload = dict(source or {})
    payload.setdefault('source_doc_type', doc_type)
    payload.setdefault('source_doc_id', doc_id)
    payload['source_event_key'] = event_key

    from meta.core.hook_registry import get_hook

    posted = get_hook('posting.ledger')(ds).post_entries(entries, payload)
    txns = _txn_map(ds, event_key, line_key)
    if edge_rule:
        _attach_edges(ds, platform_ds, edge_rule, entries, txns, line_key,
                      edge_target, derived_by, on_edge_error)
    return StageResult(txns, bool(posted.get('skipped')), event_key)


def post_transit(ds, *, doc_type: str, doc_id: Any, stage: str,
                 out_entries, in_entries,
                 source: Optional[Dict[str, Any]] = None,
                 sequential: bool = False,
                 in_suffix: str = ':in',
                 edge_rule: Optional[str] = None,
                 line_key: str = DEFAULT_LINE_KEY,
                 edge_target: str = 'line',
                 on_edge_error: str = 'warn',
                 platform_ds=None,
                 derived_by: str = '') -> tuple:
    """在途双段：`out`（调出库位 → 在途）与 `in`（在途库位），拆两个事件键。

    `inventory_transactions` 唯一键是 `(source_event_key, source_line_id)`，
    同一行在同一键下只能一条分录，故拆键并让红冲面可按段键精确冲销。
    返回 `(StageResult, StageResult)`，事务映射只从 `out` 侧取（与迁移前一致）。
    """
    out_key = next_event_key(
        ds, doc_type=doc_type, doc_id=doc_id, stage=stage,
        sequential=sequential)
    in_key = out_key + in_suffix
    out_result = post_stage(
        ds, doc_type=doc_type, doc_id=doc_id, stage=stage,
        entries=out_entries, source=source, event_key=out_key,
        edge_rule=edge_rule, line_key=line_key, edge_target=edge_target,
        on_edge_error=on_edge_error, platform_ds=platform_ds,
        derived_by=derived_by)
    in_result = post_stage(
        ds, doc_type=doc_type, doc_id=doc_id, stage=stage,
        entries=in_entries, source=source, event_key=in_key,
        platform_ds=platform_ds)
    return out_result, in_result