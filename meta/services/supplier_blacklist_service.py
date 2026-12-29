# -*- coding: utf-8 -*-
"""供应商黑名单服务（party 级事实 + 到期释放 + 阶段级联）。

Spec: docs/superpowers/specs/2026-12-05-supplier-lifecycle-spec.md
FR-P1-06（party 级黑名单，group/legal_entity 范围）、FR-P1-07（到期 released 且阶段→exited）。

口径：
- 黑名单事实只在 ``supplier_blacklists.status='active'``；
- 范围 ``group`` 覆盖全部法人，``legal_entity`` 仅覆盖指定 ``le_org_id``；
- 到期 / 人工解除只解除黑名单记录，随后把范围内处于 ``blacklisted`` 的供应商关系
  置为 ``exited``（经生命周期动作，保留审计），**不自动恢复 qualified**；
- 老库缺表时按「无黑名单」处理，不阻断既有动作。
"""

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core.state_action import apply_state
from meta.core.transition_service import TransitionConflict, TransitionService

logger = logging.getLogger(__name__)

OBJECT_TYPE = 'supplier_blacklist'
TABLE = 'supplier_blacklists'
STATUS_COLUMN = 'status'

STATUS_ACTIVE = 'active'
STATUS_RELEASED = 'released'
STATUS_EXPIRED = 'expired'
SCOPE_GROUP = 'group'
SCOPE_LEGAL_ENTITY = 'legal_entity'

ERROR_NOT_FOUND = 'SUPPLIER_BLACKLIST_NOT_FOUND'
ERROR_NOT_ACTIVE = 'SUPPLIER_BLACKLIST_NOT_ACTIVE'
ERROR_SCOPE_INVALID = 'SUPPLIER_BLACKLIST_SCOPE_INVALID'


class SupplierBlacklistError(Exception):
    def __init__(self, code: str, message: str, *,
                 field_name: str = 'blacklist_id'):
        super().__init__(message)
        self.code = code
        self.message = message
        self.field_name = field_name


def _today_text(value: Any = None) -> str:
    if isinstance(value, datetime):
        return value.date().strftime('%Y-%m-%d')
    if isinstance(value, date):
        return value.strftime('%Y-%m-%d')
    if isinstance(value, str) and value.strip():
        return value.strip()[:10]
    return date.today().strftime('%Y-%m-%d')


class SupplierBlacklistService:
    """黑名单查询、登记、解除与到期处理。"""

    def __init__(self, data_source):
        self.ds = data_source
        self._transitions = TransitionService(
            data_source, OBJECT_TYPE, TABLE, status_column=STATUS_COLUMN,
            updated_at_column=None)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def active_records(self, party_id: Any, le_org_id: Any = None,
                       today: Any = None) -> List[Dict[str, Any]]:
        if party_id in (None, ''):
            return []
        current = _today_text(today)
        params: List[Any] = [party_id, current, current]
        scope_sql = "scope = 'group'"
        if le_org_id not in (None, ''):
            scope_sql = "(scope = 'group' OR (scope = 'legal_entity' AND le_org_id = ?))"
            params.append(le_org_id)
        try:
            rows = self.ds.query(
                'SELECT id, party_id, scope, le_org_id, reason_code, reason, '
                '       effective_from, effective_to, status '
                'FROM %s '
                "WHERE party_id = ? AND status = 'active' "
                '  AND (effective_from IS NULL OR effective_from <= ?) '
                '  AND (effective_to IS NULL OR effective_to >= ?) '
                '  AND %s' % (TABLE, scope_sql),
                params)
        except Exception as error:  # noqa: BLE001 - 缺表按无黑名单
            logger.debug('[supplier_blacklist] 黑名单查询失败: %s', error)
            return []
        return [dict(row) for row in (rows or [])]

    def is_blacklisted(self, party_id: Any, le_org_id: Any = None,
                       today: Any = None) -> bool:
        return bool(self.active_records(party_id, le_org_id=le_org_id,
                                        today=today))

    # ------------------------------------------------------------------
    # 登记
    # ------------------------------------------------------------------
    def ensure_active(self, party_id: Any, *, relation_id: Any = None,
                      scope: str = SCOPE_GROUP, le_org_id: Any = None,
                      reason: str = '', reason_code: Any = None,
                      actor: Any = None, effective_from: Any = None,
                      effective_to: Any = None) -> Optional[Any]:
        """幂等登记一条 active 黑名单；同 party + 范围已存在则复用。"""
        if party_id in (None, ''):
            return None
        scope = (scope or SCOPE_GROUP).strip()
        if scope not in (SCOPE_GROUP, SCOPE_LEGAL_ENTITY):
            raise SupplierBlacklistError(
                ERROR_SCOPE_INVALID, '黑名单范围仅支持 group / legal_entity')
        if scope == SCOPE_LEGAL_ENTITY and le_org_id in (None, ''):
            raise SupplierBlacklistError(
                ERROR_SCOPE_INVALID, '法人范围黑名单必须指定 le_org_id',
                field_name='le_org_id')
        try:
            existing = self.ds.query(
                'SELECT id FROM %s WHERE party_id = ? AND status = ? '
                '  AND scope = ? AND COALESCE(le_org_id, 0) = ? '
                'ORDER BY id DESC LIMIT 1' % TABLE,
                [party_id, STATUS_ACTIVE, scope,
                 0 if le_org_id in (None, '') else le_org_id])
        except Exception as error:  # noqa: BLE001 - 缺表不阻断动作
            logger.debug('[supplier_blacklist] 黑名单登记跳过（缺表）: %s', error)
            return None
        if existing:
            return existing[0].get('id')

        stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        reason_text = (reason or '').strip() or '未填写原因'
        try:
            cursor = self.ds.execute(
                'INSERT INTO %s (party_id, scope, le_org_id, reason_code, reason, '
                '  effective_from, effective_to, status, blacklisted_by, '
                '  blacklisted_at, origin_relation_id, created_by, updated_by, '
                '  created_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)' % TABLE,
                [party_id, scope, le_org_id or None,
                 (reason_code or '').strip() or None, reason_text,
                 effective_from or None, effective_to or None, STATUS_ACTIVE,
                 str(actor or 'system')[:64], stamp, relation_id,
                 str(actor or 'system')[:64], str(actor or 'system')[:64],
                 stamp])
            return getattr(cursor, 'lastrowid', None)
        except Exception as error:  # noqa: BLE001 - 缺表不阻断动作
            logger.debug('[supplier_blacklist] 黑名单登记失败: %s', error)
            return None

    # ------------------------------------------------------------------
    # 解除 / 到期
    # ------------------------------------------------------------------
    def release(self, blacklist_id: Any, *, actor: Any = None,
                reason: str = '') -> Dict[str, Any]:
        row = self._load(blacklist_id)
        if str(row.get('status')) != STATUS_ACTIVE:
            raise SupplierBlacklistError(
                ERROR_NOT_ACTIVE, '黑名单当前状态 %s 不可解除' % row.get('status'))
        stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        actor_text = str(actor or 'system')[:64]
        release_reason = (reason or '').strip() or None
        self._apply('release', row, extra_fields={
            STATUS_COLUMN: STATUS_RELEASED,
            'released_at': stamp,
            'released_by': actor_text,
            'release_reason': release_reason,
        })
        exited = self._cascade_exit(
            row.get('party_id'), row.get('scope'), row.get('le_org_id'),
            actor_text, release_reason or '黑名单解除',
            reason_code='blacklist_released')
        return {'id': blacklist_id, 'status': STATUS_RELEASED,
                'exited_relation_ids': exited}

    def expire(self, today: Any = None) -> Dict[str, Any]:
        """到期处理：active 且 effective_to < today → expired，并级联 exited。"""
        current = _today_text(today)
        try:
            rows = self.ds.query(
                'SELECT id, party_id, scope, le_org_id, reason, status '
                'FROM %s WHERE status = ? AND effective_to IS NOT NULL '
                '  AND effective_to < ?' % TABLE,
                [STATUS_ACTIVE, current])
        except Exception as error:  # noqa: BLE001 - 缺表不阻断任务
            logger.debug('[supplier_blacklist] 到期查询失败: %s', error)
            return {'expired_ids': [], 'exited_relation_ids': []}
        stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        expired_ids: List[Any] = []
        exited_ids: List[Any] = []
        for raw in rows or []:
            row = dict(raw)
            try:
                self._apply('expire', row, extra_fields={
                    STATUS_COLUMN: STATUS_EXPIRED,
                    'released_at': stamp,
                    'released_by': 'system',
                    'release_reason': '黑名单到期自动解除',
                })
            except (SupplierBlacklistError, TransitionConflict) as error:
                logger.debug('[supplier_blacklist] 到期迁移跳过 id=%s: %s',
                             row.get('id'), error)
                continue
            expired_ids.append(row.get('id'))
            exited_ids.extend(self._cascade_exit(
                row.get('party_id'), row.get('scope'), row.get('le_org_id'),
                'system', '黑名单到期', reason_code='blacklist_expired'))
        return {'expired_ids': expired_ids, 'exited_relation_ids': exited_ids}

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _apply(self, action: str, row: Dict[str, Any], *,
               extra_fields: Dict[str, Any]) -> None:
        try:
            transition = self._transitions.resolve(
                action, row.get(STATUS_COLUMN), record=row)
        except TransitionConflict as error:
            raise SupplierBlacklistError(ERROR_NOT_ACTIVE, str(error))
        if transition is None:
            raise SupplierBlacklistError(
                ERROR_NOT_ACTIVE, '黑名单当前状态不允许执行 %s' % action)
        try:
            apply_state(
                self.ds, OBJECT_TYPE, TABLE, action, row.get('id'),
                extra_fields=extra_fields, status_column=STATUS_COLUMN,
                updated_at_column=None, record=row)
        except TransitionConflict as error:
            raise SupplierBlacklistError(ERROR_NOT_ACTIVE, str(error))

    def _load(self, blacklist_id: Any) -> Dict[str, Any]:
        if blacklist_id in (None, ''):
            raise SupplierBlacklistError(ERROR_NOT_FOUND, 'blacklist_id 必填')
        rows = self.ds.query(
            'SELECT id, party_id, scope, le_org_id, reason, status '
            'FROM %s WHERE id = ?' % TABLE, [blacklist_id])
        if not rows:
            raise SupplierBlacklistError(
                ERROR_NOT_FOUND, '黑名单 id=%s 不存在' % blacklist_id)
        return dict(rows[0])

    def _cascade_exit(self, party_id: Any, scope: Any, le_org_id: Any,
                      actor: str, reason: str, *, reason_code: str) -> List[Any]:
        if party_id in (None, ''):
            return []
        sql = ("SELECT id FROM party_relations "
               "WHERE party2_id = ? AND role = 'vendor' "
               "  AND lifecycle_stage = 'blacklisted'")
        params: List[Any] = [party_id]
        if str(scope) == SCOPE_LEGAL_ENTITY and le_org_id not in (None, ''):
            sql += ' AND le_org_id = ?'
            params.append(le_org_id)
        try:
            rows = self.ds.query(sql, params)
        except Exception as error:  # noqa: BLE001
            logger.debug('[supplier_blacklist] 级联退出查询失败: %s', error)
            return []
        from meta.services.supplier_lifecycle_service import (
            SupplierLifecycleService)

        service = SupplierLifecycleService(self.ds)
        exited: List[Any] = []
        for row in rows or []:
            relation_id = row.get('id')
            try:
                service.exit(relation_id, actor=actor, reason=reason,
                             reason_code=reason_code, force=True)
                exited.append(relation_id)
            except Exception as error:  # noqa: BLE001 - 单行失败不影响其余
                logger.warning('[supplier_blacklist] 级联退出失败 id=%s: %s',
                               relation_id, error)
        return exited

    def list_active(self, party_id: Any = None,
                    today: Any = None) -> List[Dict[str, Any]]:
        if party_id in (None, ''):
            return []
        return self.active_records(party_id, today=today)


def expire_blacklists(data_source, today: Any = None) -> Dict[str, Any]:
    return SupplierBlacklistService(data_source).expire(today=today)