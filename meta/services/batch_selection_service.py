# -*- coding: utf-8 -*-
"""批次选择服务 —— 单一 select_batches：默认可用性谓词 + 逐层策略 + 审计留痕（P5）。

依据: docs/specs/spec-routing-process-manufacturing-benchmark-2026-11-01.md §12.6
      docs/specs/p5-routing-branch-parallel-batch-selection/spec.md §5.3

口径:
  · 策略顺序 item → item_group → org；同层 priority 升序，首条命中即停。
  · 默认谓词先于策略过滤：可用 + 未关闭；allow_blocked 放开冻结/检验中，关闭永远排除。
  · 无策略 / 全部策略 0 条 ⇒ NoBatchMatchError，不静默取第一条。
  · 已落库规则解析失败 ⇒ InvalidSelectionRuleError（立即抛错，不跳下一条）。
  · qty / uom 只透传审计，不参与筛选。
"""

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from meta.core import stock_status_policy
from meta.services.audit_service import AuditService
from meta.services.batch_selection_policy_service import (
    BatchSelectionPolicyError,
    BatchSelectionPolicyService,
)
from meta.services.stock_segment_service import DEFAULT_SEGMENT, SEGMENT_COLUMNS

logger = logging.getLogger(__name__)

BATCH_TABLE = 'batches'
BAL_TABLE = 'inventory_balances'


def _to_int(value: Any) -> int:
    if value is None or value == '':
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _num(value: Any) -> float:
    if value is None or value == '':
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _parse_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or '').strip()
    if not text:
        return None
    try:
        return datetime.strptime(text[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


def _policy_table() -> str:
    """表名走元模型 SSOT；未声明时回退字面量。"""
    from meta.core.metadata_resolver import MetadataResolver
    return MetadataResolver.get_table_name(
        'batch_selection_policy') or 'batch_selection_policies'


SCOPE_ORDER = ('item', 'item_group', 'org')

PREDICATE_DEFAULT = "quality_status = 'unrestricted' AND status != 'closed'"
PREDICATE_ALLOW_BLOCKED = "status != 'closed'"


class InvalidSelectionRuleError(Exception):
    """已落库策略的规则解析 / 白名单错误。"""

    def __init__(self, message: str, policy_code: str = ''):
        super().__init__(message)
        self.policy_code = policy_code


class NoBatchMatchError(Exception):
    """无策略或全部策略均无匹配批次 / 数量不足。"""

    def __init__(self, message: str,
                 attempted_policy_codes: Optional[List[str]] = None,
                 reason: str = 'no_match',
                 allocated: Optional[List[Dict[str, Any]]] = None):
        super().__init__(message)
        self.attempted_policy_codes = list(attempted_policy_codes or [])
        self.reason = reason
        self.allocated = list(allocated or [])


@dataclass
class BatchSelectionResult:
    batch_ids: List[Any] = field(default_factory=list)
    policy_id: Any = None
    rule_hash: str = ''
    evaluated_policies: List[str] = field(default_factory=list)
    default_predicate: str = PREDICATE_DEFAULT
    allow_blocked: bool = False


class BatchSelectionService:
    """按显式策略挑选批次。"""

    def __init__(self, data_source, audit_service=None):
        self.ds = data_source
        self.audit = audit_service if audit_service is not None \
            else AuditService(data_source)
        self.policy_service = BatchSelectionPolicyService(data_source)

    def select_batches(self, item_id: Any, org_id: Any,
                       qty: Any = None, uom: Any = None,
                       segment: Optional[Dict[str, Any]] = None,
                       context: Optional[Dict[str, Any]] = None,
                       tenant_id: Any = 0,
                       audit_service=None) -> BatchSelectionResult:
        audit = audit_service if audit_service is not None else self.audit
        item_code, item_group_code, org_code = self._resolve_scopes(item_id, org_id)
        scopes = self._scope_pairs(item_code, item_group_code, org_code)

        attempted: List[str] = []
        last_policy: Optional[Dict[str, Any]] = None
        for scope_type, scope_ref in scopes:
            for policy in self._load_policies(scope_type, scope_ref):
                code = policy.get('code') or ''
                attempted.append(code)
                last_policy = policy
                rows, rule = self._candidate_rows(
                    policy, item_id, org_id, segment=segment)
                if not rows:
                    continue
                batch_ids = [row.get('id') for row in rows]
                result = BatchSelectionResult(
                    batch_ids=batch_ids,
                    policy_id=policy.get('id'),
                    rule_hash=self.policy_service.rule_hash(rule),
                    evaluated_policies=list(attempted),
                    default_predicate=PREDICATE_ALLOW_BLOCKED
                    if rule['allow_blocked'] else PREDICATE_DEFAULT,
                    allow_blocked=bool(rule['allow_blocked']),
                )
                self._audit_select(audit, policy, item_code, org_code, qty, uom,
                                   batch_ids, attempted, context, 'success', '',
                                   rule)
                return result

        reason = 'no_policy' if not attempted else 'no_match'
        message = (
            '未找到生效的批次选择策略。' if reason == 'no_policy'
            else '所有生效策略均未匹配到可用批次。')
        self._audit_failure(audit, last_policy, item_code, org_code, qty, uom,
                            attempted, context, reason)
        raise NoBatchMatchError(message, attempted_policy_codes=attempted,
                                reason=reason)

    def resolve_sort(self, item_id: Any,
                     org_id: Any) -> Optional[List[Dict[str, Any]]]:
        """物料级排序覆盖：命中 active 策略的首条 sort 返回，否则 None。

        供波次分配排序优先级使用（§12.3/§13）：物料级 `rule_json.sort` 覆盖
        波次级 `allocation_mode` 默认；只读策略，不查候选集、不写审计。
        """
        try:
            item_code, item_group_code, org_code = self._resolve_scopes(
                item_id, org_id)
        except Exception:  # noqa: BLE001 - 精简夹具缺 item_group_id 等
            return None
        for scope_type, scope_ref in self._scope_pairs(
                item_code, item_group_code, org_code):
            try:
                policies = self._load_policies(scope_type, scope_ref)
            except Exception:  # noqa: BLE001 - 策略表未建
                continue
            for policy in policies:
                try:
                    rule = self.policy_service.validate_rule_json(
                        policy.get('rule_json'))
                except BatchSelectionPolicyError:
                    continue
                sort = rule.get('sort') or []
                if sort:
                    return sort
        return None

    # ------------------------------------------------------------------
    # 策略执行（P3-2：候选集 JOIN 余额，按批聚合，0 可用批排除）
    # ------------------------------------------------------------------
    def _candidate_rows(self, policy: Dict[str, Any], item_id: Any,
                        org_id: Any, required_date: Any = None,
                        segment: Optional[Dict[str, Any]] = None,
                        location_id: Any = None
                        ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """按策略取候选批（含每批可用量），顺序即 sort 顺序。"""
        code = policy.get('code') or ''
        try:
            rule = self.policy_service.validate_rule_json(policy.get('rule_json'))
        except BatchSelectionPolicyError as error:
            raise InvalidSelectionRuleError(
                f'策略 {code} 的规则无效：{error}', policy_code=code)

        seg = dict(segment or DEFAULT_SEGMENT)
        statuses = stock_status_policy.pickable_statuses(
            bool(rule['allow_blocked']))
        placeholders, status_params = stock_status_policy.in_clause(statuses)

        seg_sql = ' AND ' + ' AND '.join(
            'b.%s = ?' % column for column in SEGMENT_COLUMNS)
        seg_params: List[Any] = [seg['stock_segment_type']]
        seg_params.extend(_to_int(seg[column])
                          for column in SEGMENT_COLUMNS[1:])

        clauses = ['b.org_id = ?', 'b.item_id = ?',
                   'bt.item_id = ?', 'bt.org_id = ?', 'bt.status != ?']
        params: List[Any] = [org_id, item_id, item_id, org_id,
                             stock_status_policy.CLOSED_LIFECYCLE]
        if not rule['allow_blocked']:
            clauses.append('bt.quality_status = ?')
            params.append(stock_status_policy.UNRESTRICTED)
        for item in rule['filters']:
            clause = self._filter_clause(item, params, prefix='bt.')
            if clause:
                clauses.append(clause)

        shelf_life_days = rule.get('shelf_life_days')
        if shelf_life_days is not None:
            base = _parse_date(required_date) or date.today()
            threshold = (base + timedelta(
                days=int(shelf_life_days))).isoformat()
            clauses.append('bt.expiry_date IS NOT NULL')
            clauses.append('date(bt.expiry_date) >= ?')
            params.append(threshold)

        if _to_int(location_id):
            clauses.append('b.location_id = ?')
            params.append(_to_int(location_id))

        sql = (
            'SELECT bt.id AS id, '
            'COALESCE(SUM(b.qty_on_hand), 0) AS on_hand, '
            'COALESCE(SUM(b.qty_reserved), 0) AS reserved, '
            'COALESCE(SUM(b.qty_on_hand - b.qty_reserved), 0) AS available, '
            'bt.expiry_date AS expiry_date '
            'FROM %s bt JOIN %s b ON b.batch_id = bt.id '
            'WHERE b.stock_status IN (%s)' % (BATCH_TABLE, BAL_TABLE,
                                              placeholders)
            + seg_sql + ' AND ' + ' AND '.join(clauses)
            + ' GROUP BY bt.id '
              'HAVING COALESCE(SUM(b.qty_on_hand - b.qty_reserved), 0) > 0'
        )
        order = self._order_clause(rule['sort'])
        sql += ' ORDER BY %s' % order
        sql += ' LIMIT ?'

        bind: List[Any] = list(status_params) + seg_params + list(params)
        bind.append(rule['limit'])
        rows = self.ds.query(sql, bind) or []
        return rows, rule

    def allocate(self, item_id: Any, org_id: Any, qty: Any,
                 required_date: Any = None,
                 segment: Optional[Dict[str, Any]] = None,
                 location_id: Any = None,
                 single_batch: Optional[bool] = None,
                 context: Optional[Dict[str, Any]] = None,
                 tenant_id: Any = 0,
                 audit_service=None) -> List[Dict[str, Any]]:
        """按策略把需求量拆分到批次：[(batch_id, qty)]（P3-2）。

        数量不足即报错，不静默部分分配；`single_batch=True` 时只允许单批承担。
        """
        audit = audit_service if audit_service is not None else self.audit
        need = _num(qty)
        if need <= 0:
            return []
        item_code, item_group_code, org_code = self._resolve_scopes(
            item_id, org_id)
        scopes = self._scope_pairs(item_code, item_group_code, org_code)

        attempted: List[str] = []
        last_policy: Optional[Dict[str, Any]] = None
        for scope_type, scope_ref in scopes:
            for policy in self._load_policies(scope_type, scope_ref):
                attempted.append(policy.get('code') or '')
                last_policy = policy
                rows, rule = self._candidate_rows(
                    policy, item_id, org_id, required_date, segment,
                    location_id)
                if not rows:
                    continue
                allow_single = bool(rule['single_batch']) \
                    if single_batch is None else bool(single_batch)
                allocations = self._split_allocations(rows, need, allow_single)
                if allocations is None:
                    reason = ('single_batch_shortage' if allow_single
                              else 'shortage')
                    self._audit_select(
                        audit, policy, item_code, org_code, qty, None, [],
                        attempted, context, 'failed', reason, rule,
                        action='allocate')
                    raise NoBatchMatchError(
                        '批次可用量不足，无法满足需求量。',
                        attempted_policy_codes=attempted, reason=reason)
                self._audit_select(
                    audit, policy, item_code, org_code, qty, None,
                    [entry['batch_id'] for entry in allocations], attempted,
                    context, 'success', '', rule, action='allocate',
                    extra_fields={'allocations': allocations,
                                  'required_date': required_date})
                return allocations

        reason = 'no_policy' if not attempted else 'no_match'
        message = (
            '未找到生效的批次选择策略。' if reason == 'no_policy'
            else '所有生效策略均未匹配到可用批次。')
        self._audit_failure(audit, last_policy, item_code, org_code, qty, None,
                            attempted, context, reason, action='allocate')
        raise NoBatchMatchError(message, attempted_policy_codes=attempted,
                                reason=reason)

    @staticmethod
    def _split_allocations(rows: List[Dict[str, Any]], need: float,
                           single_batch: bool
                           ) -> Optional[List[Dict[str, Any]]]:
        """按候选顺序切分数量；不足返回 None（不静默部分分配）。"""
        allocations: List[Dict[str, Any]] = []
        remaining = need
        for row in rows:
            available = _num(row.get('available'))
            if available <= 1e-9:
                continue
            if single_batch:
                if available + 1e-9 < remaining:
                    return None
                allocations.append({'batch_id': row.get('id'),
                                    'qty': round(remaining, 6)})
                return allocations
            take = min(available, remaining)
            allocations.append({'batch_id': row.get('id'),
                                'qty': round(take, 6)})
            remaining -= take
            if remaining <= 1e-9:
                break
        if remaining > 1e-9:
            return None
        return allocations

    @staticmethod
    def _filter_clause(item: Dict[str, Any], params: List[Any],
                       prefix: str = '') -> Optional[str]:
        column = '%s%s' % (prefix, item['field'])
        op = item['op']
        if op == 'is_null':
            return f'{column} IS NULL'
        if op == 'is_not_null':
            return f'{column} IS NOT NULL'
        value = item.get('value')
        if op == 'eq':
            params.append(value)
            return f'{column} = ?'
        if op == 'ne':
            params.append(value)
            return f'{column} != ?'
        if op == 'gt':
            params.append(value)
            return f'{column} > ?'
        if op == 'gte':
            params.append(value)
            return f'{column} >= ?'
        if op == 'lt':
            params.append(value)
            return f'{column} < ?'
        if op == 'lte':
            params.append(value)
            return f'{column} <= ?'
        if op == 'in':
            params.extend(list(value))
            return f'{column} IN ({", ".join("?" * len(value))})'
        if op == 'between':
            params.extend([value[0], value[1]])
            return f'{column} BETWEEN ? AND ?'
        return None

    @staticmethod
    def _order_clause(sort: List[Dict[str, Any]]) -> str:
        parts = []
        for item in sort:
            column = 'bt.%s' % item['field']
            direction = 'DESC' if item.get('dir') == 'desc' else 'ASC'
            parts.append(f'({column} IS NULL) ASC')
            parts.append(f'{column} {direction}')
        parts.append('bt.id ASC')
        return ', '.join(parts)

    # ------------------------------------------------------------------
    # 范围解析与策略读取
    # ------------------------------------------------------------------
    def _resolve_scopes(self, item_id: Any,
                        org_id: Any) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        item_code = None
        item_group_code = None
        item_group_id = None
        try:
            item = self._row(
                'SELECT code, item_group_id FROM items WHERE id = ?', [item_id])
        except Exception:  # noqa: BLE001 - 老库 / 精简夹具无 item_group_id
            item = self._row('SELECT code FROM items WHERE id = ?', [item_id])
        if item:
            item_code = item.get('code')
            item_group_id = item.get('item_group_id')
        if item_group_id is not None:
            group = self._row('SELECT code FROM item_groups WHERE id = ?',
                              [item_group_id])
            if group:
                item_group_code = group.get('code')
        org = self._row('SELECT code FROM orgs WHERE id = ?', [org_id])
        org_code = org.get('code') if org else None
        return item_code, item_group_code, org_code

    @staticmethod
    def _scope_pairs(item_code: Optional[str], item_group_code: Optional[str],
                     org_code: Optional[str]) -> List[Tuple[str, str]]:
        pairs = []
        if item_code:
            pairs.append(('item', item_code))
        if item_group_code:
            pairs.append(('item_group', item_group_code))
        if org_code:
            pairs.append(('org', org_code))
        return pairs

    def _load_policies(self, scope_type: str,
                       scope_ref: str) -> List[Dict[str, Any]]:
        return self.ds.query(
            f"SELECT * FROM {_policy_table()} WHERE status = 'active' "
            'AND scope_type = ? AND scope_ref = ? ORDER BY priority, id',
            [scope_type, scope_ref]) or []

    def _row(self, sql: str, params: List[Any]) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(sql, params) or []
        return rows[0] if rows else None

    # ------------------------------------------------------------------
    # 审计
    # ------------------------------------------------------------------
    def _audit_select(self, audit, policy: Dict[str, Any], item_code: Any,
                      org_code: Any, qty: Any, uom: Any, batch_ids: List[Any],
                      attempted: List[str], context: Optional[Dict[str, Any]],
                      outcome: str, reason: str,
                      rule: Optional[Dict[str, Any]] = None,
                      action: str = 'select',
                      extra_fields: Optional[Dict[str, Any]] = None) -> None:
        if rule is None:
            rule = self.policy_service.validate_rule_json(
                policy.get('rule_json'))
        extra = {
            'item_code': item_code,
            'org_code': org_code,
            'qty': qty,
            'uom': uom,
            'batch_ids': list(batch_ids),
            'policy_code': policy.get('code'),
            'priority': policy.get('priority'),
            'rule_hash': self.policy_service.rule_hash(rule),
            'default_predicate': PREDICATE_ALLOW_BLOCKED
            if rule['allow_blocked'] else PREDICATE_DEFAULT,
            'allow_blocked': bool(rule['allow_blocked']),
            'attempted_policy_codes': list(attempted),
            'context': context,
        }
        if outcome != 'success':
            extra['reason'] = reason
        if extra_fields:
            extra.update(extra_fields)
        self._write_audit(audit, policy.get('id'), extra, outcome,
                          action=action)

    def _audit_failure(self, audit, last_policy: Optional[Dict[str, Any]],
                       item_code: Any, org_code: Any, qty: Any, uom: Any,
                       attempted: List[str], context: Optional[Dict[str, Any]],
                       reason: str, action: str = 'select') -> None:
        extra = {
            'item_code': item_code,
            'org_code': org_code,
            'qty': qty,
            'uom': uom,
            'batch_ids': [],
            'policy_code': (last_policy or {}).get('code'),
            'attempted_policy_codes': list(attempted),
            'context': context,
            'reason': reason,
        }
        self._write_audit(audit, (last_policy or {}).get('id'), extra, 'failed',
                          action=action)

    def _write_audit(self, audit, policy_id: Any, extra: Dict[str, Any],
                     outcome: str, action: str = 'select') -> None:
        if audit is None:
            return
        try:
            audit.log(
                object_type='batch_selection_policy',
                object_id=policy_id,
                action=action,
                extra_data=extra,
                outcome=outcome,
            )
        except Exception as exc:  # 审计失败不阻断选择
            logger.warning(f'[batch_selection] 审计写入失败: {exc}')

