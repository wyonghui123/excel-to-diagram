# -*- coding: utf-8 -*-
"""供应商地点（vendor_site）服务 — P2-04。

Spec: docs/superpowers/specs/2026-12-05-supplier-lifecycle-spec.md §4.6

口径（单一事实）：
  · 绑定事实只在 ``vendor_sites``；site 身份/地址/编码在 ``locations``
    （``location_type='supplier_site'``）。
  · 有效状态 = ``status`` + ``valid_from/valid_to`` 读时派生：
      inactive / scheduled / active / expired，不落库、不用 computed。
  · 默认 site 唯一真源 = ``vendor_accounts.default_outsourcing_location_id``；
    本服务只做解析，不回写。
  · site 启停/到期不回写 ``party_relations.lifecycle_stage/status``。

视图 ``v_vendor_site_effective``（migration v711）与本服务派生口径一致。
"""

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core.state_action import apply_state
from meta.core.transition_service import TransitionConflict, TransitionService

logger = logging.getLogger(__name__)

OBJECT_TYPE = 'vendor_site'
TABLE = 'vendor_sites'
STATUS_COLUMN = 'status'

EFFECTIVE_INACTIVE = 'inactive'
EFFECTIVE_SCHEDULED = 'scheduled'
EFFECTIVE_ACTIVE = 'active'
EFFECTIVE_EXPIRED = 'expired'

ERROR_SITE_NOT_FOUND = 'VENDOR_SITE_NOT_FOUND'
ERROR_TRANSITION_INVALID = 'VENDOR_SITE_TRANSITION_INVALID'


class VendorSiteError(Exception):
    """供应商地点动作失败（携带稳定错误码）。"""

    def __init__(self, code: str, message: str, *, field_name: str = ''):
        super().__init__(message)
        self.code = code
        self.message = message
        self.field_name = field_name


def _as_date(value: Any) -> Optional[date]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()[:10]
    try:
        return datetime.strptime(text, '%Y-%m-%d').date()
    except ValueError:
        return None


class VendorSiteService:
    """供应商地点绑定：启停动作 + 有效状态派生 + 默认 site 解析。"""

    def __init__(self, data_source):
        self.ds = data_source
        self._transitions = TransitionService(
            data_source, OBJECT_TYPE, TABLE,
            status_column=STATUS_COLUMN, updated_at_column=None)

    # ── 动作入口（action_runtime 按方法名调用）──

    def activate(self, site_id, actor=None):
        return self._apply('activate', site_id, actor=actor)

    def deactivate(self, site_id, actor=None):
        return self._apply('deactivate', site_id, actor=actor)

    def _apply(self, action: str, site_id, *, actor=None) -> Dict[str, Any]:
        row = self._load_site(site_id)
        if not row:
            raise VendorSiteError(
                ERROR_SITE_NOT_FOUND,
                '供应商地点不存在（id=%s）' % site_id, field_name='id')
        from_status = row.get(STATUS_COLUMN)
        try:
            transition = self._transitions.resolve(
                action, from_status, record=row)
        except TransitionConflict as exc:
            raise VendorSiteError(
                ERROR_TRANSITION_INVALID, str(exc), field_name=STATUS_COLUMN)
        if transition is None:
            raise VendorSiteError(
                ERROR_TRANSITION_INVALID,
                '供应商地点当前状态 %s 不允许执行 %s' % (from_status, action),
                field_name=STATUS_COLUMN)
        try:
            apply_state(
                self.ds, OBJECT_TYPE, TABLE, action, row.get('id'),
                extra_fields={},
                status_column=STATUS_COLUMN,
                updated_at_column=None,
                record=row,
            )
        except TransitionConflict as exc:
            raise VendorSiteError(
                ERROR_TRANSITION_INVALID, str(exc), field_name=STATUS_COLUMN)
        logger.info('[vendor_site] %s site=%s by=%s', action, site_id, actor)
        return {
            'id': row.get('id'),
            'action': action,
            'from_status': from_status,
            'status': transition.to_state,
        }

    # ── 有效状态（读时派生；与 v711 视图同口径）──

    @staticmethod
    def effective_status(record: Any, on_date: Any = None) -> str:
        """按 status + 生效期派生有效状态。

        ``record`` 支持 dict 或对象属性；缺字段按长期有效处理。
        """
        def pick(key):
            if isinstance(record, dict):
                return record.get(key)
            return getattr(record, key, None)

        today = _as_date(on_date) or date.today()
        if str(pick(STATUS_COLUMN) or '').strip().lower() == EFFECTIVE_INACTIVE:
            return EFFECTIVE_INACTIVE
        valid_from = _as_date(pick('valid_from'))
        valid_to = _as_date(pick('valid_to'))
        if valid_from and today < valid_from:
            return EFFECTIVE_SCHEDULED
        if valid_to and today > valid_to:
            return EFFECTIVE_EXPIRED
        return EFFECTIVE_ACTIVE

    def get_effective_status(self, site_id: Any,
                             on_date: Any = None) -> Optional[str]:
        row = self._load_site(site_id)
        if not row:
            return None
        return self.effective_status(row, on_date)

    def is_effective(self, site_id: Any, on_date: Any = None) -> bool:
        return self.get_effective_status(site_id, on_date) == EFFECTIVE_ACTIVE

    def list_for_relation(self, relation_id: Any,
                          on_date: Any = None) -> List[Dict[str, Any]]:
        rows = list(self.ds.query(
            'SELECT * FROM vendor_sites WHERE party_relation_id = ? '
            'ORDER BY valid_from DESC, id DESC', [relation_id]) or [])
        for row in rows:
            row['effective_status'] = self.effective_status(row, on_date)
        return rows

    # ── 默认 site 解析（真源 = vendor_account）──

    def resolve_default_site(self, *, account_id: Any = None,
                             relation_id: Any = None,
                             account_row: Optional[Dict[str, Any]] = None
                             ) -> Optional[Dict[str, Any]]:
        """解析默认 site 绑定行；无默认/未回填/地点非 supplier_site 时返回 None。"""
        account = account_row or self._load_account(account_id)
        if not account:
            return None
        location_id = account.get('default_outsourcing_location_id')
        if location_id in (None, ''):
            return None
        relation_id = relation_id or account.get('relation_id')
        if relation_id in (None, ''):
            return None
        rows = self.ds.query(
            'SELECT * FROM vendor_sites '
            'WHERE party_relation_id = ? AND location_id = ? LIMIT 1',
            [relation_id, location_id])
        if not rows:
            return None
        row = dict(rows[0])
        row['effective_status'] = self.effective_status(row)
        return row

    # ── 内部 ──

    def _load_site(self, site_id: Any) -> Optional[Dict[str, Any]]:
        if site_id in (None, ''):
            return None
        try:
            rows = self.ds.query(
                'SELECT * FROM vendor_sites WHERE id = ? LIMIT 1', [site_id])
        except Exception as error:  # noqa: BLE001 - 表缺失时按不存在处理
            logger.debug('[vendor_site] 读取失败: %s', error)
            return None
        return dict(rows[0]) if rows else None

    def _load_account(self, account_id: Any) -> Optional[Dict[str, Any]]:
        if account_id in (None, ''):
            return None
        try:
            rows = self.ds.query(
                'SELECT id, relation_id, default_outsourcing_location_id '
                'FROM vendor_accounts WHERE id = ? LIMIT 1', [account_id])
        except Exception as error:  # noqa: BLE001
            logger.debug('[vendor_site] 读取供应商档案失败: %s', error)
            return None
        return dict(rows[0]) if rows else None