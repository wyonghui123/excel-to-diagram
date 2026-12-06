# -*- coding: utf-8 -*-
"""[v443 2026-12-03] 战略合同运营下发服务（ContractLinkService）。

依据: docs/specs/spec-strategic-contract-2026-12-03.md v1.6 §4.5 / §8.3 / §8.9
      AC-05 / AC-06 / AC-07 / AC-08

下发语义:
  1. 仅已发布且处于生效区间内的合同可下发（AC-06 / S-05：未发布或未生效的
     合同不能被运营合同引用；生效期未维护时放行，避免误拦历史合同）；
  2. is_allow_release=false 的纯文书合同直接跳过，不产生任何挂接（AC-07）；
  3. 目标运营合同由调用方显式传入（targets）或按
     `sales_contracts/purchase_contracts.strategic_contract_id = contract_id`
     反查；本期不自动创建运营合同（运营合同必填字段与战略合同无一一映射，
     登记为 D-SC-16 例外，Spec §8.3 同步）；
  4. 逐目标写回 strategic_contract_id + 按 uq_contract_link 幂等 upsert；
     单个目标失败只记 failed（可在 retry 重试），不阻塞发布。

幂等:
  contract_links 以 (contract_id, target_bo, target_id) 唯一；重复下发
  只更新 sync_attempts / last_synced_at，不新增行。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

from meta.core.metadata_resolver import MetadataResolver
from meta.core.action_kernel import inject_user_context
from meta.core.contract_errors import ContractError, ContractErrorCode
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

CONTRACT_TABLE = MetadataResolver.table_name('contract', 'contracts')
LINK_OBJECT = 'contract_link'
LINK_TABLE = MetadataResolver.table_name('contract_link', 'contract_links')

STATUS_PUBLISHED = 'published'

#: target_bo -> 运营合同物理表（仅这两个对象携带 strategic_contract_id）
TARGET_TABLES = {
    'sales_contract': 'sales_contracts',
    'purchase_contract': 'purchase_contracts',
}
#: 运营合同与战略合同是执行关系
TARGET_LINK_ROLES = {
    'sales_contract': 'execution',
    'purchase_contract': 'execution',
}


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'y')
    return bool(value)


def _row_get(row: Any, key: str, default: Any = None) -> Any:
    try:
        return row.get(key, default)
    except AttributeError:
        return default


def _date_bound(value: Any) -> str:
    """生效边界归一为 ``YYYY-MM-DD``；空值视为无边界（fail-open）。"""
    text = str(value or '').strip()
    return text[:10]


def _assert_effective(contract: Any, contract_id: Any) -> None:
    """S-05：仅 published 且处于生效区间内的战略合同可被运营合同引用。

    日期缺失保持放行（历史合同未维护生效期时不被误拦）；只要填了边界就按
    ``[effective_from, effective_to]`` 闭区间校验。
    """
    today = datetime.now().strftime('%Y-%m-%d')
    start = _date_bound(_row_get(contract, 'effective_from'))
    end = _date_bound(_row_get(contract, 'effective_to'))
    if start and today < start:
        raise ContractError(
            ContractErrorCode.CONTRACT_NOT_EFFECTIVE,
            '合同尚未生效，不能下发运营层（effective_from {0}）'.format(start),
            {'contract_id': contract_id, 'effective_from': start})
    if end and today > end:
        raise ContractError(
            ContractErrorCode.CONTRACT_NOT_EFFECTIVE,
            '合同已过生效期，不能下发运营层（effective_to {0}）'.format(end),
            {'contract_id': contract_id, 'effective_to': end})


class ContractLinkService:
    """运营下发服务；依赖可注入，便于契约测试。"""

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

    # ------------------------------------------------------------------ 主流程
    def sync(self, contract_id: Any, target_bo: Optional[str] = None,
             targets: Optional[Sequence[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """下发当前发布版本到运营合同。

        返回 ``{contract_id, version_id, skipped, reason, synced, failed}``；
        单个目标失败写入 ``failed``（含 link_id），由调用方决定是否重试。
        """
        contract = self._load_contract(contract_id)
        if str(_row_get(contract, 'status') or '') != STATUS_PUBLISHED:
            raise ContractError(
                ContractErrorCode.CONTRACT_NOT_PUBLISHED,
                '合同未发布，不能下发运营层（当前 {0}）'.format(
                    _row_get(contract, 'status') or '空'),
                {'contract_id': contract_id})

        _assert_effective(contract, contract_id)

        version_id = _row_get(contract, 'current_version_id')
        if version_id in (None, ''):
            raise ContractError(
                ContractErrorCode.CONTRACT_NOT_PUBLISHED,
                '合同没有已发布版本',
                {'contract_id': contract_id})

        contract_type = self._load_contract_type(
            _row_get(contract, 'contract_type_id'))
        if not _truthy(_row_get(contract_type, 'is_allow_release')):
            return {
                'contract_id': contract_id,
                'version_id': version_id,
                'skipped': True,
                'reason': 'allow_release_disabled',
                'synced': [],
                'failed': [],
            }

        resolved = self._resolve_targets(contract_id, target_bo, targets)
        if not resolved:
            return {
                'contract_id': contract_id,
                'version_id': version_id,
                'skipped': True,
                'reason': 'no_operational_contract',
                'synced': [],
                'failed': [],
            }

        synced: List[Dict[str, Any]] = []
        failed: List[Dict[str, Any]] = []
        for item in resolved:
            bo = item['target_bo']
            target_id = item['target_id']
            try:
                self._sync_one(contract_id, bo, target_id, version_id)
            except Exception as error:  # noqa: BLE001 - 单目标失败不影响其它目标
                logger.warning('[ContractLink] 下发失败 contract=%s %s#%s: %s',
                               contract_id, bo, target_id, error)
                link = self._upsert_link(
                    contract_id, bo, target_id, version_id,
                    error=str(error))
                failed.append({
                    'target_bo': bo,
                    'target_id': target_id,
                    'link_id': link.get('id'),
                    'error': str(error),
                })
            else:
                link = self._upsert_link(
                    contract_id, bo, target_id, version_id)
                synced.append({
                    'target_bo': bo,
                    'target_id': target_id,
                    'link_id': link.get('id'),
                })

        return {
            'contract_id': contract_id,
            'version_id': version_id,
            'skipped': False,
            'reason': None,
            'synced': synced,
            'failed': failed,
        }

    def retry(self, link_id: Any) -> Dict[str, Any]:
        """重试单条挂接；仍失败时抛 SC_LINK_SYNC_FAILED。"""
        links_sql, links_params = apply_tenant_scope(
            'SELECT * FROM contract_links WHERE id = ?', [link_id],
            LINK_TABLE, data_source=self.ds)
        links = self.ds.query(links_sql, links_params)
        if not links:
            raise ContractError(
                ContractErrorCode.CONTRACT_NOT_FOUND,
                '挂接记录不存在: {0}'.format(link_id),
                {'link_id': link_id})
        link = links[0]
        contract_id = _row_get(link, 'contract_id')
        target_bo = str(_row_get(link, 'target_bo') or '')
        target_id = _row_get(link, 'target_id')

        contract = self._load_contract(contract_id)
        if str(_row_get(contract, 'status') or '') != STATUS_PUBLISHED:
            raise ContractError(
                ContractErrorCode.CONTRACT_NOT_PUBLISHED,
                '合同未发布，不能重试下发',
                {'contract_id': contract_id, 'link_id': link_id})
        _assert_effective(contract, contract_id)
        version_id = _row_get(contract, 'current_version_id')

        try:
            self._sync_one(contract_id, target_bo, target_id, version_id)
        except Exception as error:  # noqa: BLE001 - 统一转业务错误码
            self._upsert_link(contract_id, target_bo, target_id, version_id,
                              error=str(error))
            raise ContractError(
                ContractErrorCode.LINK_SYNC_FAILED,
                '下发重试失败: {0}'.format(error),
                {'link_id': link_id, 'target_bo': target_bo,
                 'target_id': target_id})

        link_row = self._upsert_link(contract_id, target_bo, target_id,
                                     version_id)
        return {
            'link_id': link_row.get('id'),
            'contract_id': contract_id,
            'target_bo': target_bo,
            'target_id': target_id,
            'synced_version_id': version_id,
            'sync_status': 'synced',
        }

    # ------------------------------------------------------------------ 读取
    def _load_contract(self, contract_id: Any) -> Dict[str, Any]:
        rows_sql, rows_params = apply_tenant_scope(
            'SELECT * FROM contracts WHERE id = ?', [contract_id],
            CONTRACT_TABLE, data_source=self.ds)
        rows = self.ds.query(rows_sql, rows_params)
        if not rows:
            raise ContractError(
                ContractErrorCode.CONTRACT_NOT_FOUND,
                '合同不存在: {0}'.format(contract_id),
                {'contract_id': contract_id})
        return rows[0]

    def _load_contract_type(self, type_id: Any) -> Dict[str, Any]:
        if type_id in (None, ''):
            return {}
        rows_sql, rows_params = apply_tenant_scope(
            'SELECT * FROM contract_types WHERE id = ?', [type_id],
            'contract_types', data_source=self.ds)
        rows = self.ds.query(rows_sql, rows_params)
        return rows[0] if rows else {}

    def _resolve_targets(self, contract_id: Any, target_bo: Optional[str],
                         targets: Optional[Sequence[Dict[str, Any]]]
                         ) -> List[Dict[str, Any]]:
        if targets:
            resolved = []
            for item in targets:
                bo = str(item.get('target_bo') or target_bo or '')
                self._check_target_bo(bo)
                resolved.append({'target_bo': bo,
                                 'target_id': item.get('target_id')})
            return resolved

        bos = [target_bo] if target_bo else list(TARGET_TABLES.keys())
        resolved = []
        for bo in bos:
            self._check_target_bo(bo)
            table = TARGET_TABLES[bo]
            rows_sql, rows_params = apply_tenant_scope(
                'SELECT id FROM {0} WHERE strategic_contract_id = ?'.format(table),
                [contract_id], table, data_source=self.ds)
            rows = self.ds.query(rows_sql, rows_params)
            for row in rows or []:
                resolved.append({'target_bo': bo,
                                 'target_id': _row_get(row, 'id')})
        return resolved

    def _sync_one(self, contract_id: Any, target_bo: str, target_id: Any,
                  version_id: Any) -> Dict[str, Any]:
        self._check_target_bo(target_bo)
        table = TARGET_TABLES[target_bo]
        rows_sql, rows_params = apply_tenant_scope(
            'SELECT * FROM {0} WHERE id = ?'.format(table), [target_id],
            table, data_source=self.ds)
        rows = self.ds.query(rows_sql, rows_params)
        if not rows:
            raise ContractError(
                ContractErrorCode.CONTRACT_NOT_FOUND,
                '运营合同不存在: {0}#{1}'.format(target_bo, target_id),
                {'target_bo': target_bo, 'target_id': target_id})
        current = _row_get(rows[0], 'strategic_contract_id')
        if current not in (None, '', contract_id):
            raise ContractError(
                ContractErrorCode.LINK_SYNC_FAILED,
                '运营合同已关联其他战略合同: {0}#{1}'.format(target_bo, target_id),
                {'target_bo': target_bo, 'target_id': target_id,
                 'existing_contract_id': current})
        if current != contract_id:
            self.ds.update(table, target_id,
                           {'strategic_contract_id': contract_id})
        return rows[0]

    @staticmethod
    def _check_target_bo(target_bo: str) -> None:
        if target_bo not in TARGET_TABLES:
            raise ContractError(
                ContractErrorCode.LINK_SYNC_FAILED,
                '不支持的运营对象类型: {0}'.format(target_bo or '空'),
                {'target_bo': target_bo})

    # ------------------------------------------------------------------ 链接
    def _upsert_link(self, contract_id: Any, target_bo: str, target_id: Any,
                     version_id: Any, *, error: Optional[str] = None
                     ) -> Dict[str, Any]:
        """按 uq_contract_link 幂等写入挂接行（成功 / 失败共用）。"""
        rows_sql, rows_params = apply_tenant_scope(
            'SELECT * FROM contract_links WHERE contract_id = ? '
            'AND target_bo = ? AND target_id = ?',
            [contract_id, target_bo, target_id], LINK_TABLE,
            data_source=self.ds)
        rows = self.ds.query(rows_sql, rows_params)
        attempts = int(_row_get(rows[0], 'sync_attempts', 0) or 0) + 1 \
            if rows else 1

        if rows:
            fields: Dict[str, Any] = {
                'sync_status': 'failed' if error else 'synced',
                'sync_error': str(error)[:400] if error else None,
                'sync_attempts': attempts,
            }
            if not error:
                fields['synced_version_id'] = version_id
                fields['last_synced_at'] = datetime.now().isoformat()
            self.ds.update(LINK_TABLE, _row_get(rows[0], 'id'), fields)
            return {'id': _row_get(rows[0], 'id'), **fields}

        data = {
            'contract_id': contract_id,
            'target_bo': target_bo,
            'target_id': target_id,
            'link_role': TARGET_LINK_ROLES[target_bo],
            'synced_version_id': None if error else version_id,
            'sync_status': 'failed' if error else 'synced',
            'sync_error': str(error)[:400] if error else None,
            'sync_attempts': attempts,
            'last_synced_at': None if error else datetime.now().isoformat(),
        }
        result = self.framework.execute(LINK_OBJECT, 'crud_create', data)
        if not getattr(result, 'success', False):
            raise ContractError(
                ContractErrorCode.LINK_SYNC_FAILED,
                '写挂接记录失败: {0}'.format(
                    getattr(result, 'message', None) or '未知错误'),
                {'contract_id': contract_id, 'target_bo': target_bo,
                 'target_id': target_id})
        created = getattr(result, 'data', None) or {}
        return {'id': created.get('id'), **data}


# ---------------------------------------------------------------------- BO Action
def link_sync_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`contract.link_sync`（发布后由订阅方调用）。"""
    inject_user_context()
    params = params or {}
    contract_id = (params.get('contract_id') or params.get('contract')
                   or params.get('id'))
    if contract_id in (None, ''):
        return ContractError(
            ContractErrorCode.ACTION_ERROR, '缺少 contract_id'
        ).to_receipt()
    try:
        data = ContractLinkService().sync(
            contract_id,
            target_bo=params.get('target_bo'),
            targets=params.get('targets'))
    except ContractError as error:
        logger.info('[ContractLink] 下发被拒绝 contract=%s code=%s: %s',
                    contract_id, error.code, error.message)
        return error.to_receipt()
    except Exception as error:  # noqa: BLE001 - 框架异常统一转动作失败回执
        logger.exception('[ContractLink] 下发失败 contract=%s', contract_id)
        return {'success': False, 'data': None, 'message': str(error),
                'code': ContractErrorCode.ACTION_ERROR}

    if data.get('failed'):
        return {'success': False, 'data': data,
                'message': '部分运营合同下发失败',
                'code': ContractErrorCode.LINK_SYNC_FAILED}
    message = '无需下发' if data.get('skipped') else '下发成功'
    return {'success': True, 'data': data, 'message': message, 'code': 'OK'}


def link_retry_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`contract_link.retry`（失败挂接重试）。"""
    inject_user_context()
    params = params or {}
    link_id = params.get('link_id') or params.get('id')
    if link_id in (None, ''):
        return ContractError(
            ContractErrorCode.ACTION_ERROR, '缺少 link_id'
        ).to_receipt()
    try:
        data = ContractLinkService().retry(link_id)
        return {'success': True, 'data': data, 'message': '重试成功',
                'code': 'OK'}
    except ContractError as error:
        logger.info('[ContractLink] 重试失败 link=%s code=%s: %s',
                    link_id, error.code, error.message)
        return error.to_receipt()
    except Exception as error:  # noqa: BLE001 - 框架异常统一转动作失败回执
        logger.exception('[ContractLink] 重试异常 link=%s', link_id)
        return {'success': False, 'data': None, 'message': str(error),
                'code': ContractErrorCode.ACTION_ERROR}


__all__ = ['ContractLinkService', 'link_sync_handler', 'link_retry_handler']