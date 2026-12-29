# -*- coding: utf-8 -*-
"""供应商资质服务：有效状态派生、准入强制资质校验、到期标记、资格结论写入。

Spec: docs/superpowers/specs/2026-12-05-supplier-lifecycle-spec.md
      docs/specs/spec-supplier-crm-app-ssot-2026-12-29.md §4-B1（D-SS-1 = A）
FR-P1-02（资质类型/证书 + 强制资质有效期校验）、FR-P1-03（到期预警）。

口径：
- 资质事实（证书）真源 = ``supplier_qualifications.status`` + ``valid_to``；
- 资格结论真源 = ``supplier_qualification``（单数投影，generic_api_mode=read_only）；
  唯一生产写方 = 本服务的 ``record_conclusion`` / ``refresh_conclusion_status`` /
  ``revoke_conclusion``，由 ``party_relation.qualify`` 从生命周期动作调用；
- 证书 ``status`` 由 ``valid_to`` 与类型 ``reminder_days`` 派生（valid/expiring/expired），
  由到期任务刷新，业务代码不得手工改写；
- ``qualified`` 前置校验：所有 ``is_required_for_qualify=1`` 的类型都必须存在
  未过期证书；缺失或过期一律拒绝并给出 ``SUPPLIER_QUALIFICATION_EXPIRED``。

老库 / 精简测试库缺表时证书校验按「无强制资质」处理，不阻断既有动作；
结论写入（record_conclusion）不吞异常，失败必须暴露稳定错误码。
"""

import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

def _table_name(object_id: str, fallback: str) -> str:
    """表名唯一真源：YAML ``table_name``；解析失败回退常量便于精简测试库。"""
    try:
        from meta.core.metadata_resolver import MetadataResolver

        return MetadataResolver.get_table_name(object_id) or fallback
    except Exception:  # noqa: BLE001 - 元数据不可用时回退
        return fallback


QUALIFICATION_TABLE = _table_name(
    'supplier_certificate', 'supplier_qualifications')
TYPE_TABLE = _table_name(
    'supplier_qualification_type', 'supplier_qualification_types')
CONCLUSION_TABLE = 'supplier_qualification'

STATUS_VALID = 'valid'
STATUS_EXPIRING = 'expiring'
STATUS_EXPIRED = 'expired'
DEFAULT_REMINDER_DAYS = 30

CONCLUSION_STATUS_ACTIVE = 'active'
CONCLUSION_STATUS_EXPIRED = 'expired'
CONCLUSION_STATUS_REVOKED = 'revoked'
CONCLUSION_STATUS_SUPERSEDED = 'superseded'

DECISION_QUALIFIED = 'qualified'
DECISION_CONDITIONALLY_QUALIFIED = 'conditionally_qualified'
DECISION_NOT_QUALIFIED = 'not_qualified'
VALID_DECISIONS = (
    DECISION_QUALIFIED, DECISION_CONDITIONALLY_QUALIFIED, DECISION_NOT_QUALIFIED)

ERROR_QUALIFICATION_EXPIRED = 'SUPPLIER_QUALIFICATION_EXPIRED'
ERROR_DECISION_INVALID = 'SUPPLIER_QUALIFICATION_DECISION_INVALID'
ERROR_RELATION_NOT_FOUND = 'SUPPLIER_QUALIFICATION_RELATION_NOT_FOUND'
ERROR_NOT_VENDOR = 'SUPPLIER_QUALIFICATION_NOT_VENDOR'
ERROR_STAGE_INVALID = 'SUPPLIER_QUALIFICATION_STAGE_INVALID'
ERROR_VALIDITY_INVALID = 'SUPPLIER_QUALIFICATION_VALIDITY_INVALID'
ERROR_OVERLAP = 'SUPPLIER_QUALIFICATION_OVERLAP'
ERROR_CONCLUSION_NOT_FOUND = 'SUPPLIER_QUALIFICATION_NOT_FOUND'
ERROR_CONCLUSION_STATE_INVALID = 'SUPPLIER_QUALIFICATION_STATE_INVALID'


class SupplierQualificationError(Exception):
    """资质校验失败（携带稳定错误码）。"""

    def __init__(self, code: str, message: str, *,
                 field_name: str = 'qualification_id',
                 details: Optional[List[Dict[str, Any]]] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.field_name = field_name
        self.details = details or []


def _today(value: Any = None) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str) and value.strip():
        return date.fromisoformat(value.strip()[:10])
    return date.today()


def _as_date(value: Any) -> Optional[date]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _date_text(value: date) -> str:
    return value.strftime('%Y-%m-%d')


def compute_status(valid_to: Any, reminder_days: Any = DEFAULT_REMINDER_DAYS,
                   today: Any = None) -> str:
    """按有效期派生状态：已过期 / 即将到期 / 有效。"""
    valid_to_date = _as_date(valid_to)
    if valid_to_date is None:
        return STATUS_VALID
    current = _today(today)
    if valid_to_date < current:
        return STATUS_EXPIRED
    try:
        days = int(reminder_days)
    except (TypeError, ValueError):
        days = DEFAULT_REMINDER_DAYS
    if valid_to_date <= current + timedelta(days=max(days, 0)):
        return STATUS_EXPIRING
    return STATUS_VALID


def _now_text() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _strict_date(value: Any, field_name: str) -> Optional[date]:
    """严格解析日期：空返回 None；非空但非法抛稳定错误码。"""
    if value in (None, ''):
        return None
    parsed = _as_date(value)
    if parsed is None:
        raise SupplierQualificationError(
            ERROR_VALIDITY_INVALID,
            '{0} 不是合法日期: {1}'.format(field_name, value),
            field_name=field_name)
    return parsed


def _interval_overlap(new_from: date, new_to: Optional[date],
                      old_from: Optional[date],
                      old_to: Optional[date]) -> bool:
    """半开区间 [from, to) 重叠判定；to 为空表示长期有效。"""
    if old_from is None:
        return False
    if new_to is not None and new_to <= old_from:
        return False
    if old_to is not None and old_to <= new_from:
        return False
    return True


class SupplierQualificationService:
    """资质证书有效性与准入强制校验。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------
    # 准入前置校验
    # ------------------------------------------------------------------
    def required_types(self) -> List[Dict[str, Any]]:
        try:
            rows = self.ds.query(
                'SELECT id, code, name, reminder_days '
                'FROM %s WHERE status = \'active\' '
                '  AND is_required_for_qualify = 1' % TYPE_TABLE)
        except Exception as error:  # noqa: BLE001 - 缺表按无强制资质
            logger.debug('[supplier_qualification] 强制资质类型读取失败: %s', error)
            return []
        return [dict(row) for row in (rows or [])]

    def missing_or_expired(self, relation_id: Any,
                           today: Any = None) -> List[Dict[str, Any]]:
        """返回准入强制资质的缺失/过期项；空列表表示全部满足。"""
        required = self.required_types()
        if not required or relation_id in (None, ''):
            return []
        current_text = _date_text(_today(today))
        problems: List[Dict[str, Any]] = []
        for type_row in required:
            try:
                rows = self.ds.query(
                    'SELECT id, status, valid_to FROM %s '
                    'WHERE party_relation_id = ? AND qualification_type_id = ? '
                    'ORDER BY id DESC' % QUALIFICATION_TABLE,
                    [relation_id, type_row.get('id')])
            except Exception as error:  # noqa: BLE001 - 缺表按无证书
                logger.debug('[supplier_qualification] 资质证书读取失败: %s', error)
                rows = []
            valid_row = None
            for row in rows or []:
                valid_to = row.get('valid_to')
                if str(row.get('status') or '').strip() == STATUS_EXPIRED:
                    continue
                if valid_to in (None, '') or str(valid_to)[:10] >= current_text:
                    valid_row = row
                    break
            if valid_row is None:
                problems.append({
                    'qualification_type_id': type_row.get('id'),
                    'code': type_row.get('code'),
                    'name': type_row.get('name'),
                    'reason': 'expired' if rows else 'missing',
                })
        return problems

    def reassessment_required(self, relation_id: Any,
                              today: Any = None) -> bool:
        """关系是否因准入强制资质**过期**而需要复评（派生，不落库）。

        FR-P1-03「过期后关系标记待复评」：以资质事实为准实时派生，
        避免 party_relations 再存一份有效性真源。
        """
        return any(item.get('reason') == 'expired'
                   for item in self.missing_or_expired(relation_id,
                                                       today=today))

    def verify_for_qualify(self, relation_id: Any, today: Any = None) -> None:
        """合格前置：强制资质全部有效，否则抛 ``SUPPLIER_QUALIFICATION_EXPIRED``。"""
        problems = self.missing_or_expired(relation_id, today=today)
        if not problems:
            return
        missing = [p.get('name') or p.get('code') for p in problems
                   if p.get('reason') == 'missing']
        expired = [p.get('name') or p.get('code') for p in problems
                   if p.get('reason') == 'expired']
        parts = []
        if missing:
            parts.append('缺失：%s' % '、'.join(str(x) for x in missing))
        if expired:
            parts.append('已过期：%s' % '、'.join(str(x) for x in expired))
        raise SupplierQualificationError(
            ERROR_QUALIFICATION_EXPIRED,
            '供应商资质未满足准入要求（%s），请先补齐有效证书' % '；'.join(parts),
            field_name='party_relation_id', details=problems)

    def required_valid_to(self, relation_id: Any,
                          today: Any = None) -> Optional[date]:
        """准入强制证书的最早失效日（结论默认有效期上限）；无约束返回 None。"""
        required = self.required_types()
        if not required or relation_id in (None, ''):
            return None
        current_text = _date_text(_today(today))
        ends: List[date] = []
        for type_row in required:
            try:
                rows = self.ds.query(
                    'SELECT id, status, valid_to FROM %s '
                    'WHERE party_relation_id = ? AND qualification_type_id = ? '
                    'ORDER BY id DESC' % QUALIFICATION_TABLE,
                    [relation_id, type_row.get('id')])
            except Exception:  # noqa: BLE001 - 缺表按无证书
                rows = []
            picked = None
            for row in rows or []:
                valid_to = row.get('valid_to')
                if str(row.get('status') or '').strip() == STATUS_EXPIRED:
                    continue
                if valid_to in (None, '') or str(valid_to)[:10] >= current_text:
                    picked = row
                    break
            if picked is None:
                return None
            end = _as_date(picked.get('valid_to'))
            if end is not None:
                ends.append(end)
        return min(ends) if ends else None

    # ------------------------------------------------------------------
    # 到期任务
    # ------------------------------------------------------------------
    def mark_expiring(self, today: Any = None) -> Dict[str, List[Any]]:
        """刷新有效状态：过期 → expired；进入提醒窗口 → expiring。

        返回受影响 id 列表，供待办 / 通知系统消费（FR-P1-03）。
        """
        current = _today(today)
        current_text = _date_text(current)
        result: Dict[str, List[Any]] = {'expired_ids': [], 'expiring_ids': []}
        try:
            expired_rows = self.ds.query(
                'SELECT id FROM %s '
                "WHERE status IN ('valid', 'expiring') "
                '  AND valid_to IS NOT NULL AND valid_to < ?' % QUALIFICATION_TABLE,
                [current_text])
            result['expired_ids'] = [row.get('id') for row in (expired_rows or [])]
            if result['expired_ids']:
                self.ds.execute(
                    'UPDATE %s SET status = ? '
                    "WHERE status IN ('valid', 'expiring') "
                    '  AND valid_to IS NOT NULL AND valid_to < ?'
                    % QUALIFICATION_TABLE,
                    [STATUS_EXPIRED, current_text])
        except Exception as error:  # noqa: BLE001 - 缺表不阻断任务
            logger.debug('[supplier_qualification] 过期标记失败: %s', error)
            return result
        try:
            expiring_rows = self.ds.query(
                'SELECT q.id FROM %s q '
                'LEFT JOIN %s t ON t.id = q.qualification_type_id '
                "WHERE q.status = 'valid' AND q.valid_to IS NOT NULL "
                '  AND q.valid_to >= ? '
                '  AND julianday(q.valid_to) - julianday(?) '
                '      <= COALESCE(t.reminder_days, ?)' % (
                    QUALIFICATION_TABLE, TYPE_TABLE),
                [current_text, current_text, DEFAULT_REMINDER_DAYS])
            result['expiring_ids'] = [row.get('id') for row in (expiring_rows or [])]
            if result['expiring_ids']:
                marks = ','.join('?' for _ in result['expiring_ids'])
                self.ds.execute(
                    'UPDATE %s SET status = ? '
                    'WHERE id IN (%s)' % (QUALIFICATION_TABLE, marks),
                    [STATUS_EXPIRING] + list(result['expiring_ids']))
        except Exception as error:  # noqa: BLE001 - 缺表不阻断任务
            logger.debug('[supplier_qualification] 即将到期标记失败: %s', error)
        return result

    # ------------------------------------------------------------------
    # 资格结论写入（supplier_qualification 唯一生产写方）
    # ------------------------------------------------------------------
    def _load_relation(self, relation_id: Any) -> Dict[str, Any]:
        sql = 'SELECT id, role, lifecycle_stage FROM party_relations WHERE id = ?'
        sql, params = apply_tenant_scope(
            sql, [relation_id], 'party_relations', data_source=self.ds)
        rows = self.ds.query(sql, params)
        if not rows:
            raise SupplierQualificationError(
                ERROR_RELATION_NOT_FOUND,
                '供应商关系不存在: {0}'.format(relation_id),
                field_name='relation_id')
        return dict(rows[0])

    def _scope_rows(self, relation_id: Any, category_id: Any = None,
                    org_id: Any = None, site_id: Any = None) -> List[Dict[str, Any]]:
        sql = (
            'SELECT id, status, valid_from, valid_to FROM %s '
            'WHERE relation_id = ? '
            '  AND COALESCE(category_id, 0) = COALESCE(?, 0) '
            '  AND COALESCE(org_id, 0) = COALESCE(?, 0) '
            '  AND COALESCE(site_id, 0) = COALESCE(?, 0) '
            "  AND status IN ('active', 'expired')"
        ) % CONCLUSION_TABLE
        params: List[Any] = [relation_id, category_id, org_id, site_id]
        sql, params = apply_tenant_scope(
            sql, params, CONCLUSION_TABLE, data_source=self.ds)
        return [dict(row) for row in (self.ds.query(sql, params) or [])]

    def record_conclusion(self, relation_id: Any, decision: str,
                          actor: Any = None, valid_from: Any = None,
                          valid_to: Any = None, category_id: Any = None,
                          org_id: Any = None, site_id: Any = None,
                          conditions: Any = None, evidence_ref: Any = None,
                          next_review_at: Any = None,
                          source_process_id: Any = None,
                          vendor_account_id: Any = None,
                          today: Any = None) -> Dict[str, Any]:
        """写入一条供应商资格结论（relation 级 + 可选 scope 收窄）。

        规则（D-SS-1 = A / A-03 / A-04 / A-05）：
        - 仅 vendor 关系且生命周期阶段为 qualified/temporary 可产出结论；
        - 同 scope 旧 active 结论被新结论覆盖时置 superseded + superseded_by_id，
          valid_to 截断到新结论生效日；
        - 与同 scope 其他 active（起点晚于新结论）/ expired 结论区间重叠时抛
          ``SUPPLIER_QUALIFICATION_OVERLAP``；
        - 编号走既有编号服务（未声明 numbering 时回退 SQ 序号），不直连 number_sequences。
        """
        decision_text = str(decision or '').strip()
        if decision_text not in VALID_DECISIONS:
            raise SupplierQualificationError(
                ERROR_DECISION_INVALID,
                '未支持的资格决定: {0}'.format(decision),
                field_name='qualification_decision')

        relation = self._load_relation(relation_id)
        if str(relation.get('role') or '').strip() != 'vendor':
            raise SupplierQualificationError(
                ERROR_NOT_VENDOR,
                '仅供应商关系可记录资格结论（当前角色: {0}）'.format(relation.get('role')),
                field_name='relation_id')
        stage = str(relation.get('lifecycle_stage') or '').strip()
        if stage not in ('qualified', 'temporary'):
            raise SupplierQualificationError(
                ERROR_STAGE_INVALID,
                '生命周期阶段 {0} 不允许记录资格结论（需 qualified/temporary）'.format(stage),
                field_name='lifecycle_stage')

        from_date = _today(valid_from or today)
        to_date = _strict_date(valid_to, 'qualification_valid_to')
        if to_date is not None and to_date < from_date:
            raise SupplierQualificationError(
                ERROR_VALIDITY_INVALID,
                '失效日不能早于生效日（{0} < {1}）'.format(
                    _date_text(to_date), _date_text(from_date)),
                field_name='qualification_valid_to')
        next_review_date = _strict_date(next_review_at, 'next_review_at')

        existing = self._scope_rows(
            relation_id, category_id=category_id, org_id=org_id, site_id=site_id)
        supersede_targets: List[Dict[str, Any]] = []
        for row in existing:
            old_from = _as_date(row.get('valid_from'))
            old_to = _as_date(row.get('valid_to'))
            overlap = _interval_overlap(from_date, to_date, old_from, old_to)
            if str(row.get('status') or '').strip() == CONCLUSION_STATUS_ACTIVE:
                if old_from is not None and old_from <= from_date:
                    supersede_targets.append(row)
                    continue
                if overlap:
                    raise SupplierQualificationError(
                        ERROR_OVERLAP,
                        '与既有有效资格结论区间重叠（qualification_id={0}）'.format(
                            row.get('id')),
                        field_name='qualification_valid_from')
            elif overlap:
                raise SupplierQualificationError(
                    ERROR_OVERLAP,
                    '与既有资格结论区间重叠（qualification_id={0}）'.format(
                        row.get('id')),
                    field_name='qualification_valid_from')

        from meta.services.document_number_service import (
            DocumentNumberService, fallback_number)
        number, _via = DocumentNumberService(self.ds).allocate_or_fallback(
            CONCLUSION_TABLE, {},
            lambda: fallback_number(self.ds, CONCLUSION_TABLE, 'SQ'))
        now_text = _now_text()
        actor_text = str(actor) if actor not in (None, '') else None
        payload: Dict[str, Any] = {
            'qualification_no': number,
            'relation_id': relation_id,
            'vendor_account_id': vendor_account_id,
            'category_id': category_id,
            'org_id': org_id,
            'site_id': site_id,
            'decision': decision_text,
            'valid_from': _date_text(from_date),
            'valid_to': _date_text(to_date) if to_date else None,
            'status': CONCLUSION_STATUS_ACTIVE,
            'source_process_id': source_process_id,
            'evidence_ref': evidence_ref,
            'next_review_at': _date_text(next_review_date) if next_review_date else None,
            'conditions': conditions,
            'created_by': actor_text,
            'updated_by': actor_text,
            'created_at': now_text,
            'updated_at': now_text,
        }
        with self.ds.transaction():
            for row in supersede_targets:
                old_to = _as_date(row.get('valid_to'))
                truncated = old_to if old_to is not None and old_to <= from_date else from_date
                self.ds.update('supplier_qualification', row.get('id'), {
                    'status': CONCLUSION_STATUS_SUPERSEDED,
                    'valid_to': _date_text(truncated),
                    'updated_by': actor_text,
                    'updated_at': now_text,
                })
            new_id = self.ds.insert('supplier_qualification', payload)
            for row in supersede_targets:
                self.ds.update('supplier_qualification', row.get('id'), {
                    'superseded_by_id': new_id,
                    'updated_at': now_text,
                })
        result = dict(payload)
        result['id'] = new_id
        result['superseded_ids'] = [row.get('id') for row in supersede_targets]
        return result

    def refresh_conclusion_status(self, today: Any = None) -> List[Any]:
        """到期任务：把 valid_to 已过的 active 资格结论置为 expired。"""
        current_text = _date_text(_today(today))
        try:
            sql = (
                'SELECT id FROM %s '
                "WHERE status = 'active' AND valid_to IS NOT NULL AND valid_to < ?"
            ) % CONCLUSION_TABLE
            params: List[Any] = [current_text]
            sql, params = apply_tenant_scope(
                sql, params, CONCLUSION_TABLE, data_source=self.ds)
            rows = self.ds.query(sql, params) or []
        except Exception as error:  # noqa: BLE001 - 缺表不阻断到期任务
            logger.debug('[supplier_qualification] 结论到期扫描失败: %s', error)
            return []
        expired_ids = [row.get('id') for row in rows]
        if not expired_ids:
            return []
        now_text = _now_text()
        with self.ds.transaction():
            for conclusion_id in expired_ids:
                self.ds.update('supplier_qualification', conclusion_id, {
                    'status': CONCLUSION_STATUS_EXPIRED,
                    'updated_at': now_text,
                })
        return expired_ids

    def revoke_conclusion(self, conclusion_id: Any, actor: Any = None,
                          reason: Any = None,
                          revoked_by_process_id: Any = None,
                          revoked_at: Any = None) -> Dict[str, Any]:
        """撤销一条资格结论（active/expired → revoked，记录撤销时间与原因）。"""
        sql = (
            'SELECT id, status FROM %s WHERE id = ?'
        ) % CONCLUSION_TABLE
        params: List[Any] = [conclusion_id]
        sql, params = apply_tenant_scope(
            sql, params, CONCLUSION_TABLE, data_source=self.ds)
        rows = self.ds.query(sql, params) or []
        if not rows:
            raise SupplierQualificationError(
                ERROR_CONCLUSION_NOT_FOUND,
                '资格结论不存在: {0}'.format(conclusion_id),
                field_name='qualification_id')
        row = dict(rows[0])
        current_status = str(row.get('status') or '').strip()
        if current_status not in (CONCLUSION_STATUS_ACTIVE, CONCLUSION_STATUS_EXPIRED):
            raise SupplierQualificationError(
                ERROR_CONCLUSION_STATE_INVALID,
                '资格结论状态 {0} 不允许撤销'.format(current_status),
                field_name='qualification_status')
        revoked_time = revoked_at
        if not revoked_time:
            revoked_time = _now_text()
        update = {
            'status': CONCLUSION_STATUS_REVOKED,
            'revoked_at': revoked_time,
            'revoked_reason': reason,
            'revoked_by_process_id': revoked_by_process_id,
            'updated_at': _now_text(),
        }
        if actor not in (None, ''):
            update['updated_by'] = str(actor)
        with self.ds.transaction():
            self.ds.update('supplier_qualification', conclusion_id, update)
        result = dict(row)
        result.update(update)
        return result

    # ------------------------------------------------------------------
    # 查询辅助
    # ------------------------------------------------------------------
    def list_for_relation(self, relation_id: Any) -> List[Dict[str, Any]]:
        try:
            rows = self.ds.query(
                'SELECT id, qualification_type_id, cert_no, valid_to, status '
                'FROM %s WHERE party_relation_id = ? ORDER BY id DESC'
                % QUALIFICATION_TABLE, [relation_id])
        except Exception:  # noqa: BLE001
            return []
        return [dict(row) for row in (rows or [])]

    @staticmethod
    def status_of(valid_to: Any,
                  reminder_days: Any = DEFAULT_REMINDER_DAYS) -> str:
        return compute_status(valid_to, reminder_days)


def refresh_qualification_statuses(data_source,
                                   today: Any = None) -> Dict[str, List[Any]]:
    return SupplierQualificationService(data_source).mark_expiring(today=today)