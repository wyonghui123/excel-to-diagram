# -*- coding: utf-8 -*-
"""供应商资质服务：有效状态派生、准入强制资质校验、到期标记。

Spec: docs/superpowers/specs/2026-12-05-supplier-lifecycle-spec.md
FR-P1-02（资质类型/证书 + 强制资质有效期校验）、FR-P1-03（到期预警）。

口径：
- 资质有效性真源 = ``supplier_qualifications.status`` + ``valid_to``；
- ``status`` 由 ``valid_to`` 与类型 ``reminder_days`` 派生（valid/expiring/expired），
  由到期任务刷新，业务代码不得手工改写；
- ``qualified`` 前置校验：所有 ``is_required_for_qualify=1`` 的类型都必须存在
  未过期证书；缺失或过期一律拒绝并给出 ``SUPPLIER_QUALIFICATION_EXPIRED``。

老库 / 精简测试库缺表时按「无强制资质」处理，不阻断既有动作。
"""

import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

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

STATUS_VALID = 'valid'
STATUS_EXPIRING = 'expiring'
STATUS_EXPIRED = 'expired'
DEFAULT_REMINDER_DAYS = 30

ERROR_QUALIFICATION_EXPIRED = 'SUPPLIER_QUALIFICATION_EXPIRED'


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