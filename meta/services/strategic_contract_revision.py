# -*- coding: utf-8 -*-
"""[v442 2026-12-03] 战略合同修订编排服务（ContractRevisionService）。

依据: docs/specs/spec-strategic-contract-2026-12-03.md v1.4 §8.4 / §8.9

四类修订的分流:
  · administrative: 仅审计，不动版本/合同状态/运营链接；
  · amendment: 绑定已发布的新版本，切换 current_version_id，链接置 out_of_sync；
  · termination: 合同 published → terminated，写 terminated_at / reason；
  · price_update: 只落 payload_json，链接置 out_of_sync（价格条件待重下发）。

边界:
  · start 只建修订单；仅 amendment 把合同置 draft_amendment（其余三类保持 published）；
  · apply 幂等：修订单已是 applied 时直接返回 already_applied；
  · 修订状态必须 approved 才能应用；版本/合同引用不存在均拒绝。
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime
from typing import Any, Dict, Optional

from meta.core.metadata_resolver import MetadataResolver
from meta.core.meta_repository import MetaRepository
from meta.core.action_kernel import inject_user_context
from meta.core.contract_errors import ContractError, ContractErrorCode
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

CONTRACT_OBJECT = 'contract'
CONTRACT_TABLE = MetadataResolver.table_name('contract', 'contracts')
CONTRACT_VERSION_OBJECT = 'contract_version'
REVISION_OBJECT = 'contract_revision'
REVISION_TABLE = MetadataResolver.table_name('contract_revision', 'contract_revisions')
VERSION_TABLE = MetadataResolver.table_name('contract_version', 'contract_versions')
LINK_TABLE = MetadataResolver.table_name('contract_link', 'contract_links')

REVISION_TYPES = ('administrative', 'amendment', 'termination', 'price_update')
STATUS_PUBLISHED = 'published'
STATUS_APPROVED = 'approved'
STATUS_APPLIED = 'applied'
STATUS_DRAFT_AMENDMENT = 'draft_amendment'


def _as_date(value: Any) -> Optional[date]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


class ContractRevisionService:
    """修订服务；依赖可注入，便于契约测试。"""

    def __init__(self, data_source=None, framework=None):
        self._ds = data_source
        self._framework = framework

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    @property
    def framework(self):
        if self._framework is None:
            from meta.core.bo_framework import bo_framework
            self._framework = bo_framework
        return self._framework

    # ------------------------------------------------------------------ start
    def start(self, contract_id: Any, revision_type: str,
              payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """创建修订单；amendment 需 payload.to_version_id。"""
        payload = dict(payload or {})
        revision_type = str(revision_type or '').strip().lower()
        if revision_type not in REVISION_TYPES:
            raise ContractError(
                ContractErrorCode.REVISION_TYPE_MISMATCH,
                '未知修订类型: {0}'.format(revision_type),
                {'revision_type': revision_type,
                 'allowed': list(REVISION_TYPES)})

        contract = self._load_contract(contract_id)
        if str(contract.get('status') or '') != STATUS_PUBLISHED:
            raise ContractError(
                ContractErrorCode.CONTRACT_NOT_PUBLISHED,
                '仅 published 合同可发起修订（当前 {0}）'.format(
                    contract.get('status')),
                {'contract_id': contract_id,
                 'contract_status': contract.get('status')})

        to_version_id = payload.get('to_version_id')
        if revision_type == 'amendment':
            if to_version_id in (None, ''):
                raise ContractError(
                    ContractErrorCode.REVISION_TYPE_MISMATCH,
                    'Amendment 必须提供 to_version_id',
                    {'contract_id': contract_id})
            self._load_version(contract_id, to_version_id)
        elif to_version_id not in (None, ''):
            raise ContractError(
                ContractErrorCode.REVISION_TYPE_MISMATCH,
                '仅 Amendment 允许填写 to_version_id',
                {'contract_id': contract_id,
                 'revision_type': revision_type})

        reason = str(payload.get('reason') or '').strip()
        if not reason:
            raise ContractError(
                ContractErrorCode.ACTION_ERROR, '修订原因 reason 必填',
                {'contract_id': contract_id})
        effective_date = _as_date(payload.get('effective_date'))
        if effective_date is None:
            raise ContractError(
                ContractErrorCode.ACTION_ERROR, '修订生效日 effective_date 必填',
                {'contract_id': contract_id})
        requested_by = payload.get('requested_by') or contract.get('owner_id')
        if requested_by in (None, ''):
            raise ContractError(
                ContractErrorCode.ACTION_ERROR, '缺少 requested_by',
                {'contract_id': contract_id})

        from_version_id = payload.get('from_version_id') or contract.get(
            'current_version_id')
        data = {
            'contract_id': contract_id,
            'revision_type': revision_type,
            'from_version_id': from_version_id,
            'payload_json': json.dumps(payload, ensure_ascii=False,
                                       sort_keys=True),
            'reason': reason,
            'effective_date': effective_date.isoformat(),
            'requested_by': requested_by,
        }
        if revision_type == 'amendment':
            data['to_version_id'] = to_version_id

        with self.framework.transaction():
            created = self.framework.execute(
                REVISION_OBJECT, 'crud_create', data)
            if not created or not getattr(created, 'success', False):
                raise ContractError(
                    ContractErrorCode.ACTION_ERROR,
                    '创建修订单失败: {0}'.format(
                        getattr(created, 'message', None) or '未知错误'),
                    {'contract_id': contract_id})
            revision_id = (created.data or {}).get('id')
            if revision_type == 'amendment':
                self._apply(CONTRACT_OBJECT, CONTRACT_TABLE,
                            'start_amendment', contract_id, record=contract)

        return {
            'revision_id': revision_id,
            'contract_id': contract_id,
            'revision_type': revision_type,
            'status': 'draft',
            'to_version_id': to_version_id,
        }

    # ------------------------------------------------------------------ apply
    def apply(self, revision_id: Any) -> Dict[str, Any]:
        """应用已批准的修订单；已应用时幂等返回。"""
        revision = self._load_revision(revision_id)
        status = str(revision.get('status') or '')
        if status == STATUS_APPLIED:
            return {'revision_id': revision_id, 'status': STATUS_APPLIED,
                    'already_applied': True}
        if status != STATUS_APPROVED:
            raise ContractError(
                ContractErrorCode.REVISION_STATE_INVALID,
                '仅 approved 修订单可应用（当前 {0}）'.format(status),
                {'revision_id': revision_id, 'revision_status': status})

        revision_type = str(revision.get('revision_type') or '')
        if revision_type not in REVISION_TYPES:
            raise ContractError(
                ContractErrorCode.REVISION_TYPE_MISMATCH,
                '未知修订类型: {0}'.format(revision_type),
                {'revision_id': revision_id,
                 'revision_type': revision_type})

        contract = self._load_contract(revision.get('contract_id'))
        now = datetime.now().isoformat()

        with self.framework.transaction():
            if revision_type == 'amendment':
                self._apply_amendment(revision, contract)
            elif revision_type == 'termination':
                self._apply_termination(revision, contract, now)
            elif revision_type == 'price_update':
                self._mark_links_out_of_sync(
                    contract.get('id'), revision.get('to_version_id'),
                    revision.get('requested_by'))
            # administrative: 仅审计，不动业务对象

            self._apply(REVISION_OBJECT, REVISION_TABLE, 'apply',
                        revision_id, record=revision,
                        extra_fields={'applied_at': now})

        return {
            'revision_id': revision_id,
            'contract_id': contract.get('id'),
            'revision_type': revision_type,
            'status': STATUS_APPLIED,
            'already_applied': False,
        }

    # ------------------------------------------------------------------ 分支
    def _apply_amendment(self, revision: Dict[str, Any],
                         contract: Dict[str, Any]) -> None:
        to_version_id = revision.get('to_version_id')
        if to_version_id in (None, ''):
            raise ContractError(
                ContractErrorCode.REVISION_STATE_INVALID,
                '修订单缺少 to_version_id',
                {'revision_id': revision.get('id')})
        version = self._load_version(contract.get('id'), to_version_id)
        if str(version.get('status') or '') != STATUS_PUBLISHED:
            raise ContractError(
                ContractErrorCode.REVISION_STATE_INVALID,
                '修订版本尚未发布（当前 {0}）'.format(version.get('status')),
                {'revision_id': revision.get('id'),
                 'version_id': to_version_id,
                 'version_status': version.get('status')})
        if contract.get('current_version_id') != to_version_id:
            self.ds.update(CONTRACT_TABLE, contract.get('id'),
                           {'current_version_id': to_version_id})
        self._mark_links_out_of_sync(
            contract.get('id'), to_version_id, revision.get('requested_by'))

    def _apply_termination(self, revision: Dict[str, Any],
                           contract: Dict[str, Any], now: str) -> None:
        if str(contract.get('status') or '') != STATUS_PUBLISHED:
            raise ContractError(
                ContractErrorCode.REVISION_STATE_INVALID,
                '仅 published 合同可终止（当前 {0}）'.format(
                    contract.get('status')),
                {'contract_id': contract.get('id'),
                 'contract_status': contract.get('status')})
        self._apply(CONTRACT_OBJECT, CONTRACT_TABLE, 'terminate',
                    contract.get('id'), record=contract,
                    extra_fields={'terminated_at': now,
                                  'terminated_reason': revision.get('reason')})
        version_id = contract.get('current_version_id')
        if version_id not in (None, ''):
            version = self._load_version(contract.get('id'), version_id)
            if str(version.get('status') or '') == STATUS_PUBLISHED:
                self._apply(CONTRACT_VERSION_OBJECT, VERSION_TABLE,
                            'terminate', version_id, record=version)
        # 合同终止后运营侧链接不再代表有效约定，统一置 out_of_sync
        self._mark_links_out_of_sync(
            contract.get('id'), version_id, revision.get('requested_by'))

    def _mark_links_out_of_sync(self, contract_id: Any, version_id: Any,
                                actor: Any) -> None:
        repo = MetaRepository(self.ds, 'contract_link')
        for row in repo.query('contract_id = ?', [contract_id], columns='id'):
            # 链接同步标记沿用原批量 SQL 口径：只改标记，不产生字段级审计
            repo.update_allowed(row['id'], {
                'sync_status': 'out_of_sync',
                'synced_version_id': version_id,
                'updated_by': actor,
            }, audit=False)

    # ------------------------------------------------------------------ 读取
    def _load_contract(self, contract_id: Any) -> Dict[str, Any]:
        sql, params = apply_tenant_scope(
            'SELECT * FROM contracts WHERE id = ?', [contract_id],
            CONTRACT_TABLE, data_source=self.ds)
        rows = self.ds.query(sql, params)
        if not rows:
            raise ContractError(
                ContractErrorCode.CONTRACT_NOT_FOUND,
                '合同不存在: {0}'.format(contract_id),
                {'contract_id': contract_id})
        return rows[0]

    def _load_revision(self, revision_id: Any) -> Dict[str, Any]:
        sql, params = apply_tenant_scope(
            'SELECT * FROM contract_revisions WHERE id = ?', [revision_id],
            REVISION_TABLE, data_source=self.ds)
        rows = self.ds.query(sql, params)
        if not rows:
            raise ContractError(
                ContractErrorCode.REVISION_STATE_INVALID,
                '修订单不存在: {0}'.format(revision_id),
                {'revision_id': revision_id})
        return rows[0]

    def _load_version(self, contract_id: Any,
                      version_id: Any) -> Dict[str, Any]:
        sql, params = apply_tenant_scope(
            'SELECT * FROM contract_versions WHERE id = ? AND contract_id = ?',
            [version_id, contract_id], VERSION_TABLE, data_source=self.ds)
        rows = self.ds.query(sql, params)
        if not rows:
            raise ContractError(
                ContractErrorCode.VERSION_NOT_FOUND,
                '版本不存在或不属于该合同: {0}'.format(version_id),
                {'contract_id': contract_id, 'version_id': version_id})
        return rows[0]

    # ------------------------------------------------------------------ 状态迁移
    def _apply(self, object_type: str, table: str, action: str,
               record_id: Any, *, record: Optional[Dict[str, Any]] = None,
               extra_fields: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        from meta.core.state_action import apply_state
        return apply_state(
            self.ds, object_type, table, action, record_id,
            record=record, extra_fields=extra_fields, updated_at_column=None)


# ---------------------------------------------------------------------- BO Action
def revision_apply_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`contract_revision.apply`（按类型联动版本/合同/运营链接）。"""
    inject_user_context()
    params = params or {}
    revision_id = params.get('revision_id') or params.get('id')
    if revision_id in (None, ''):
        return ContractError(
            ContractErrorCode.ACTION_ERROR, '缺少 revision_id'
        ).to_receipt()
    try:
        data = ContractRevisionService().apply(revision_id)
        return {'success': True, 'data': data, 'message': '修订已应用',
                'code': 'OK'}
    except ContractError as error:
        logger.info('[ContractRevision] 应用被拒绝 id=%s code=%s: %s',
                    revision_id, error.code, error.message)
        return error.to_receipt()
    except Exception as error:  # noqa: BLE001 - 框架异常统一转动作失败回执
        logger.exception('[ContractRevision] 应用失败 id=%s', revision_id)
        return {'success': False, 'data': None, 'message': str(error),
                'code': ContractErrorCode.ACTION_ERROR}


def termination_request_handler(params: Dict[str, Any],
                                context=None) -> Dict[str, Any]:
    """BO Action：`contract.terminate` 发起终止修订（审批通过后落终态）。

    直接推进 published → terminated 会绕过终止审批；这里只创建 termination
    修订单，合同状态保持不变，待修订单 approved 后由 ``apply`` 落终态。
    """
    inject_user_context()
    params = params or {}
    contract_id = params.get('id') or params.get('contract_id')
    if contract_id in (None, ''):
        return ContractError(
            ContractErrorCode.ACTION_ERROR, '缺少 id'
        ).to_receipt()
    payload = {
        'reason': params.get('reason'),
        'effective_date': params.get('effective_date'),
        'requested_by': params.get('requested_by'),
        'from_version_id': params.get('from_version_id'),
    }
    try:
        data = ContractRevisionService().start(
            contract_id, 'termination', payload)
        return {'success': True, 'data': data,
                'message': '终止修订单已创建（草稿），提交审批通过后生效',
                'code': 'OK'}
    except ContractError as error:
        logger.info('[ContractRevision] 终止申请被拒绝 contract_id=%s code=%s: %s',
                    contract_id, error.code, error.message)
        return error.to_receipt()
    except Exception as error:  # noqa: BLE001 - 框架异常统一转动作失败回执
        logger.exception('[ContractRevision] 终止申请失败 contract_id=%s',
                         contract_id)
        return {'success': False, 'data': None, 'message': str(error),
                'code': ContractErrorCode.ACTION_ERROR}