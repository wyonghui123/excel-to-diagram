# -*- coding: utf-8 -*-
"""[v442 2026-12-03] 战略合同发布服务（ContractPublishService）。

依据: docs/specs/spec-strategic-contract-2026-12-03.md v1.4 §8.1 / §8.2 / §8.9 /
      S-01 / S-02 / S-03

S-02 发布门禁（逐项缺失均拒绝）:
  1. 审批已通过：tasks(type='approval', doc_ref_type='contract') 最新一条
     status='done'；无审批任务视为免审批（与平台其它单据同口径）。
  2. 需签已签：is_signature_required 为真时，signature_requests 至少一条
     status='completed'。
  3. 强制条款齐全：contract_type.required_clause_codes 是版本条款编码集合的子集。
  4. 金额/日期合法：amount 非空且 >= 0；effective_from 必填；
     effective_to 为空或 >= effective_from。

事务顺序（S-01 部分唯一索引的硬约束）:
  旧版本 superseded → 目标版本 pending→published → 写快照 → 更新
  current_version_id → 合同 pending→published。
  §8.9 文字顺序把「版本发布」写在「旧版替代」之前，但部分唯一索引会在
  published 语句上直接冲突，故实现必须先替代旧版；最终语义等价。

边界:
  · 仅 pending 版本可发布，重复发布返回 SC_VERSION_CONFLICT；
  · 快照一旦存在即不再写入（S-03 不可变）；
  · 并发发布由 uq_contract_version_published 兜底，冲突转 SC_VERSION_CONFLICT。
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

from meta.core.metadata_resolver import MetadataResolver
from meta.core.action_kernel import inject_user_context
from meta.core.contract_errors import ContractError, ContractErrorCode
from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.services.strategic_contract_clause_triggers import (
    rule_snapshot,
    triggered_clause_codes,
)
from meta.services.strategic_contract_redline import diff as diff_text

logger = logging.getLogger(__name__)

CONTRACT_OBJECT = 'contract'
CONTRACT_TABLE = MetadataResolver.table_name('contract', 'contracts')
VERSION_OBJECT = 'contract_version'
VERSION_TABLE = MetadataResolver.table_name('contract_version', 'contract_versions')
SNAPSHOT_OBJECT = 'contract_clause_snapshot'
SNAPSHOT_TABLE = MetadataResolver.table_name('contract_clause_snapshot', 'contract_clause_snapshots')

STATUS_PENDING = 'pending'
STATUS_PUBLISHED = 'published'
APPROVAL_DONE = 'done'
SIGNATURE_COMPLETED = 'completed'


def _as_date(value: Any) -> Optional[date]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'y')
    return bool(value)


def _is_unique_conflict(error: Exception) -> bool:
    text = str(error).lower()
    return ('unique constraint' in text
            or 'uq_contract_version_published' in text)


class ContractPublishService:
    """发布服务；依赖可注入，便于契约测试。"""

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
    def publish(self, contract_id: Any, version_id: Any = None) -> Dict[str, Any]:
        """执行发布；成功返回数据摘要，失败抛 ContractError。"""
        contract = self._load_contract(contract_id)
        contract_status = str(contract.get('status') or '')
        if contract_status not in (STATUS_PENDING, STATUS_PUBLISHED):
            raise ContractError(
                ContractErrorCode.VERSION_CONFLICT,
                '合同状态 {0} 不允许发布'.format(contract_status or '空'),
                {'contract_id': contract_id, 'contract_status': contract_status})

        version = self._resolve_version(contract_id, version_id)
        if str(version.get('status') or '') != STATUS_PENDING:
            raise ContractError(
                ContractErrorCode.VERSION_CONFLICT,
                '仅 pending 版本可发布（当前 {0}）'.format(version.get('status')),
                {'version_id': version.get('id'),
                 'version_status': version.get('status')})

        superseded = self._published_version(contract_id, version.get('id'))
        candidates, has_snapshots = self._clause_candidates(
            contract, version, superseded)
        self._gate_approval(contract_id)
        self._gate_signature(contract)
        rule_snapshot_data = self._gate_clauses(contract, candidates)
        self._gate_amount_and_dates(contract)

        content_hash = (str(version.get('content_hash') or '').strip()
                        or self._compute_content_hash(version, candidates))
        snapshot_rows = [] if has_snapshots else candidates

        try:
            with self.framework.transaction():
                # 先替代旧版：部分唯一索引要求 published 只有一行
                if superseded:
                    self._apply(VERSION_OBJECT, VERSION_TABLE, 'supersede',
                                superseded.get('id'), record=superseded)
                self._apply(
                    VERSION_OBJECT, VERSION_TABLE, 'publish', version.get('id'),
                    record=version,
                    extra_fields={'published_at': datetime.now().isoformat(),
                                  'content_hash': content_hash,
                                  'rule_snapshot': json.dumps(
                                      rule_snapshot_data, ensure_ascii=False,
                                      sort_keys=True,
                                      separators=(',', ':'))})
                for row in snapshot_rows:
                    result = self.framework.execute(
                        SNAPSHOT_OBJECT, 'crud_create', row)
                    if not getattr(result, 'success', False):
                        raise ContractError(
                            ContractErrorCode.SNAPSHOT_WRITE_FAILED,
                            '写条款快照失败: {0}'.format(
                                getattr(result, 'message', None) or '未知错误'),
                            {'version_id': version.get('id'),
                             'clause_code': row.get('clause_code')})
                self.ds.update(CONTRACT_TABLE, contract_id,
                               {'current_version_id': version.get('id')})
                if contract_status == STATUS_PENDING:
                    self._apply(CONTRACT_OBJECT, CONTRACT_TABLE, 'publish',
                                contract_id, record=contract)
        except ContractError:
            raise
        except Exception as error:  # noqa: BLE001 - 并发冲突统一转业务错误码
            if _is_unique_conflict(error):
                raise ContractError(
                    ContractErrorCode.VERSION_CONFLICT,
                    '并发发布冲突：该合同已存在 published 版本',
                    {'contract_id': contract_id,
                     'version_id': version.get('id')})
            raise

        result = {
            'contract_id': contract_id,
            'version_id': version.get('id'),
            'version_no': version.get('version_no'),
            'content_hash': content_hash,
            'superseded_version_id': (superseded or {}).get('id'),
            'snapshot_count': len(snapshot_rows),
            'required_clause_codes': rule_snapshot_data.get(
                'gate_required_clause_codes', []),
        }
        # 事务提交后 best-effort 下发运营合同；失败不阻塞发布（§8.9）
        result['link_sync'] = self._sync_links(contract_id)
        return result

    def _sync_links(self, contract_id: Any) -> Dict[str, Any]:
        """发布成功后尝试下发；任何异常均降级为 skipped，不影响发布结果。"""
        try:
            from meta.services.strategic_contract_link import ContractLinkService
            return ContractLinkService(self.ds, self.framework).sync(contract_id)
        except Exception as error:  # noqa: BLE001 - 下发失败不阻塞发布
            logger.warning('战略合同 %s 发布后下发失败: %s', contract_id, error)
            return {'skipped': True, 'reason': 'sync_failed',
                    'error': str(error)}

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

    def _resolve_version(self, contract_id: Any,
                         version_id: Any) -> Dict[str, Any]:
        if version_id not in (None, ''):
            rows_sql, rows_params = apply_tenant_scope(
                'SELECT * FROM contract_versions WHERE id = ? AND contract_id = ?',
                [version_id, contract_id], VERSION_TABLE, data_source=self.ds)
            rows = self.ds.query(rows_sql, rows_params)
            if not rows:
                raise ContractError(
                    ContractErrorCode.VERSION_NOT_FOUND,
                    '版本不存在或不属于该合同: {0}'.format(version_id),
                    {'contract_id': contract_id, 'version_id': version_id})
            return rows[0]

        rows_sql, rows_params = apply_tenant_scope(
            "SELECT * FROM contract_versions WHERE contract_id = ? "
            "AND status = 'pending' ORDER BY version_no DESC LIMIT 1",
            [contract_id], VERSION_TABLE, data_source=self.ds)
        rows = self.ds.query(rows_sql, rows_params)
        if not rows:
            raise ContractError(
                ContractErrorCode.VERSION_CONFLICT,
                '合同没有待发布版本',
                {'contract_id': contract_id})
        return rows[0]

    def _published_version(self, contract_id: Any,
                           exclude_version_id: Any) -> Optional[Dict[str, Any]]:
        rows_sql, rows_params = apply_tenant_scope(
            "SELECT * FROM contract_versions WHERE contract_id = ? "
            "AND status = 'published' AND id <> ?",
            [contract_id, exclude_version_id], VERSION_TABLE,
            data_source=self.ds)
        rows = self.ds.query(rows_sql, rows_params)
        return rows[0] if rows else None

    def _load_contract_type(self, type_id: Any) -> Dict[str, Any]:
        rows_sql, rows_params = apply_tenant_scope(
            'SELECT * FROM contract_types WHERE id = ?', [type_id],
            'contract_types', data_source=self.ds)
        rows = self.ds.query(rows_sql, rows_params)
        return rows[0] if rows else {}

    # ------------------------------------------------------------------ 条款候选
    def _clause_candidates(
            self, contract: Dict[str, Any], version: Dict[str, Any],
            previous_version: Optional[Dict[str, Any]] = None
    ) -> Tuple[List[Dict[str, Any]], bool]:
        """返回 (候选快照行, 是否已存在快照)。

        已有快照 → 直接复用（S-03 不可变，不再重写）；
        否则按 source_template_version_id 复制条款库正文并计算 text_hash。
        存在上一 published 版本时，按 clause_code 比对正文定级偏离（§8.10）。
        """
        existing_sql, existing_params = apply_tenant_scope(
            'SELECT clause_id, clause_code, clause_version_no, title, body_text, '
            'is_mandatory, text_hash FROM contract_clause_snapshots '
            'WHERE version_id = ? ORDER BY id', [version.get('id')],
            SNAPSHOT_TABLE, data_source=self.ds)
        existing = self.ds.query(existing_sql, existing_params)
        if existing:
            return [dict(row) for row in existing], True

        template_version_id = contract.get('source_template_version_id')
        if template_version_id in (None, ''):
            return [], False

        rows_sql, rows_params = apply_tenant_scope(
            'SELECT tc.clause_id, c.clause_code, '
            'COALESCE(tc.clause_version_no, c.version_no) AS clause_version_no, '
            'c.title, c.body_text, '
            'CASE WHEN tc.is_required = 1 OR c.is_mandatory = 1 '
            'THEN 1 ELSE 0 END '
            'AS is_mandatory '
            'FROM contract_template_clauses tc '
            'JOIN contract_clauses c ON c.id = tc.clause_id '
            'WHERE tc.template_version_id = ? '
            'ORDER BY tc.sort_no, tc.id', [template_version_id],
            'contract_template_clauses', data_source=self.ds)
        rows = self.ds.query(rows_sql, rows_params)

        previous_texts = self._previous_clause_texts(previous_version)
        candidates: List[Dict[str, Any]] = []
        for row in rows or []:
            item = dict(row)
            item['version_id'] = version.get('id')
            item['deviation_level'] = self._deviation_level(
                item.get('clause_code'), item.get('body_text'), previous_texts)
            item['text_hash'] = self._text_hash(item.get('body_text'))
            candidates.append(item)
        return candidates, False

    def _previous_clause_texts(
            self, previous_version: Optional[Dict[str, Any]]
    ) -> Dict[str, str]:
        """上一 published 版本的 clause_code → body_text；无上一版返回空。"""
        if not previous_version:
            return {}
        rows_sql, rows_params = apply_tenant_scope(
            'SELECT clause_code, body_text FROM contract_clause_snapshots '
            'WHERE version_id = ? ORDER BY clause_code',
            [previous_version.get('id')], SNAPSHOT_TABLE, data_source=self.ds)
        rows = self.ds.query(rows_sql, rows_params)
        return {str(row.get('clause_code')): str(row.get('body_text') or '')
                for row in rows or []}

    @staticmethod
    def _deviation_level(clause_code: Any, body_text: Any,
                         previous_texts: Dict[str, str]) -> str:
        """按上一版本同编码正文比对；无上一版时无偏离。"""
        if not previous_texts:
            return 'none'
        return diff_text(previous_texts.get(str(clause_code), ''),
                         body_text)['deviation_level']

    @staticmethod
    def _text_hash(body_text: Any) -> str:
        return hashlib.sha256(
            str(body_text or '').encode('utf-8')).hexdigest()

    def _compute_content_hash(self, version: Dict[str, Any],
                              candidates: List[Dict[str, Any]]) -> str:
        hashes = sorted(str(row.get('text_hash') or '')
                        for row in candidates if row.get('text_hash'))
        payload = '|'.join(hashes) or str(version.get('main_attachment_id') or '')
        return hashlib.sha256(payload.encode('utf-8')).hexdigest()

    # ------------------------------------------------------------------ 门禁
    def _gate_approval(self, contract_id: Any) -> None:
        rows_sql, rows_params = apply_tenant_scope(
            "SELECT status FROM tasks WHERE type = 'approval' "
            "AND doc_ref_type = ? AND doc_ref_id = ? ORDER BY id DESC LIMIT 1",
            [CONTRACT_OBJECT, str(contract_id)], 'tasks', data_source=self.ds)
        rows = self.ds.query(rows_sql, rows_params)
        if not rows:
            return
        status = str(rows[0].get('status') or '')
        if status == APPROVAL_DONE:
            return
        raise ContractError(
            ContractErrorCode.PUBLISH_GATE_APPROVAL,
            '审批未通过（当前 {0}）'.format(status or '空'),
            {'contract_id': contract_id, 'approval_status': status or 'missing'})

    def _gate_signature(self, contract: Dict[str, Any]) -> None:
        if not _truthy(contract.get('is_signature_required')):
            return
        rows_sql, rows_params = apply_tenant_scope(
            'SELECT status FROM signature_requests '
            'WHERE business_object_type = ? AND business_object_id = ? '
            'ORDER BY id DESC', [CONTRACT_OBJECT, contract.get('id')],
            'signature_requests', data_source=self.ds)
        rows = self.ds.query(rows_sql, rows_params)
        statuses = [str(row.get('status') or '') for row in rows or []]
        if SIGNATURE_COMPLETED in statuses:
            return
        latest = statuses[0] if statuses else 'missing'
        raise ContractError(
            ContractErrorCode.PUBLISH_GATE_SIGNATURE,
            '需签合同尚未完成签署（当前 {0}）'.format(latest),
            {'contract_id': contract.get('id'), 'signature_status': latest})

    def _gate_clauses(self, contract: Dict[str, Any],
                      candidates: List[Dict[str, Any]]) -> Dict[str, Any]:
        contract_type = self._load_contract_type(contract.get('contract_type_id'))
        raw = contract_type.get('required_clause_codes') or '[]'
        try:
            static_required = (json.loads(raw) if isinstance(raw, str)
                               else list(raw or []))
        except (TypeError, ValueError):
            logger.warning('合同类型 %s required_clause_codes 解析失败: %r',
                           contract.get('contract_type_id'), raw)
            static_required = []
        # §8.10 条件触发条款与静态强制条款取并集（配置为空时行为不变）
        triggered = triggered_clause_codes(contract)
        required = list(dict.fromkeys(
            [str(code) for code in static_required] + list(triggered)))
        # [M3] 发布期规则快照：记录本次求值使用的规则键/版本/命中结果。
        snapshot = rule_snapshot(contract)
        snapshot['static_clause_codes'] = [str(code) for code in static_required]
        snapshot['triggered_clause_codes'] = [str(code) for code in triggered]
        snapshot['required_clause_codes'] = list(required)
        snapshot['gate_required_clause_codes'] = list(required)

        if required:
            present = {str(row.get('clause_code')) for row in candidates}
            missing = [str(code) for code in required if str(code) not in present]
            if missing:
                raise ContractError(
                    ContractErrorCode.PUBLISH_GATE_CLAUSE,
                    '缺少强制条款: {0}'.format(', '.join(missing)),
                    {'contract_id': contract.get('id'),
                     'missing_clause_codes': missing})
        return snapshot

    def _gate_amount_and_dates(self, contract: Dict[str, Any]) -> None:
        amount = contract.get('amount')
        if amount in (None, ''):
            self._invalid('金额为空', 'amount')
        try:
            if float(amount) < 0:
                self._invalid('金额不能为负', 'amount')
        except (TypeError, ValueError):
            self._invalid('金额格式非法: {0!r}'.format(amount), 'amount')

        effective_from = _as_date(contract.get('effective_from'))
        if effective_from is None:
            self._invalid('生效日期为空', 'effective_from')
        effective_to = _as_date(contract.get('effective_to'))
        if effective_to is not None and effective_to < effective_from:
            self._invalid('失效日期早于生效日期', 'effective_to')

    @staticmethod
    def _invalid(message: str, field: str) -> None:
        raise ContractError(
            ContractErrorCode.PUBLISH_GATE_INVALID, message, {'field': field})

    # ------------------------------------------------------------------ 状态迁移
    def _apply(self, object_type: str, table: str, action: str,
               record_id: Any, *, record: Optional[Dict[str, Any]] = None,
               extra_fields: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        from meta.core.state_action import apply_state
        return apply_state(
            self.ds, object_type, table, action, record_id,
            record=record, extra_fields=extra_fields, updated_at_column=None)


# ---------------------------------------------------------------------- BO Action
def publish_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`contract.publish`（S-02 门禁 + 版本/快照/当前版本联动）。"""
    inject_user_context()
    params = params or {}
    contract_id = (params.get('contract_id') or params.get('contract')
                   or params.get('id'))
    if contract_id in (None, ''):
        return ContractError(
            ContractErrorCode.ACTION_ERROR, '缺少 contract_id'
        ).to_receipt()
    try:
        data = ContractPublishService().publish(
            contract_id, version_id=params.get('version_id'))
        return {'success': True, 'data': data, 'message': '发布成功',
                'code': 'OK'}
    except ContractError as error:
        logger.info('[ContractPublish] 发布被拒绝 id=%s code=%s: %s',
                    contract_id, error.code, error.message)
        return error.to_receipt()
    except Exception as error:  # noqa: BLE001 - 框架异常统一转动作失败回执
        logger.exception('[ContractPublish] 发布失败 id=%s', contract_id)
        return {'success': False, 'data': None, 'message': str(error),
                'code': ContractErrorCode.ACTION_ERROR}