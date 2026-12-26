# -*- coding: utf-8 -*-
"""返利合同服务（W1：默认值下沉 / 版本 / 状态 / 追溯 / 资格与条件）。

口径（见 `docs/superpowers/specs/2026-12-02-rebate-domain-spec.md`）：

  · 类型默认值只在创建合同时**下沉一次**，运行时不回读类型；
  · 合同变更生成新版本（`version + 1`，`parent_version_id` 指向旧版本），
    旧版本置 `locked` 只读；只有 `released` 参与业务量聚合；
  · `backdate` 仅允许未结算期间，已结算期间返回业务错误；
  · 资格按 `key_schema` 校验引用与匹配键；条件校验 `rate_record` 归属与
    阶梯连续性（区间含下不含上）。

本模块是返利合同域的唯一写入方；事务在此自持，动作 handler 只做参数收敛。
"""
from meta.core.meta_repository import MetaRepository
from meta.core.metadata_resolver import MetadataResolver

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional
from meta.core.guard_support import is_blank as _blank

CONTRACT_TABLE = MetadataResolver.table_name('rebate_contract', 'rebate_contract')
TYPE_TABLE = MetadataResolver.table_name('rebate_contract_type', 'rebate_contract_type')
ELIGIBILITY_TABLE = MetadataResolver.table_name('rebate_eligibility', 'rebate_eligibility')
CONDITION_TABLE = MetadataResolver.table_name('rebate_condition', 'rebate_condition')
CALENDAR_TABLE = MetadataResolver.table_name('rebate_settlement_calendar', 'rebate_settlement_calendar')
SETTLEMENT_TABLE = MetadataResolver.table_name('rebate_settlement', 'rebate_settlement')
ACCRUAL_TABLE = MetadataResolver.table_name('rebate_accrual', 'rebate_accrual')
KEY_SCHEMA_TABLE = MetadataResolver.table_name('key_schema', 'key_schemas')
RATE_RECORD_TABLE = MetadataResolver.table_name('rate_record', 'rate_records')
RATE_TYPE_TABLE = MetadataResolver.table_name('rate_type', 'rate_types')

logger = logging.getLogger(__name__)


def _apply_eligibility_defaults(payload: Dict[str, Any]) -> Dict[str, Any]:
    """[DTBO-17 T5 batch4 2026-12-26] 资格行入口补挂 apply_defaults（DEFAULT 规则）。

    priority 默认值由 `rebate_eligibility.yaml` 的
    `default_rebate_eligibility_priority` 规则声明，替代原
    `data.setdefault('priority', 0)`；解析失败时回退原默认值（行为等价）。
    """
    try:
        from meta.core.models import registry
        from meta.core.rule_executor import RuleEngine
        meta_obj = registry.get('rebate_eligibility')
        if meta_obj is None:
            raise RuntimeError('registry 未加载 rebate_eligibility')
        data, _logs = RuleEngine().apply_defaults(meta_obj, payload)
        return data
    except Exception as exc:  # noqa: BLE001 - 默认值解析失败不阻断写入
        logger.warning('[rebate] apply_defaults 失败（回退默认值）: %s', exc)
        payload.setdefault('priority', 0)
        return payload


# 只有 released 才可聚合业务量（locked 是旧版本/人工锁定的只读态）
AGGREGATABLE_STATUSES = ('released',)
# 可编辑资格/条件的合同状态（发布后条款只读，变更走新版本）
EDITABLE_STATUSES = ('draft', 'approved')
# 可发起版本变更的状态
REVISABLE_STATUSES = ('draft', 'approved', 'released', 'locked')
# 已发布的只读字段（与 YAML field_policies 对齐）
RELEASED_READONLY_FIELDS = (
    'contract_type_id', 'direction', 'partner_id', 'currency',
    'valid_from', 'valid_to', 'settlement_basis', 'accrual_basis',
    'accrual_frequency', 'tier_mode', 'achievement_mode', 'partial_mode',
    'settlement_method', 'rounding_mode', 'rounding_scale', 'tax_inclusive',
    'tax_code_id', 'conversion_date_type', 'fixed_rate',
)
APPROVED_READONLY_FIELDS = ('approval_required',)

# 类型默认值 → 合同字段（同名字段仅 direction / approval_required）
TYPE_DEFAULT_MAP = (
    ('direction', 'direction'),
    ('settlement_basis', 'default_settlement_basis'),
    ('accrual_basis', 'default_accrual_basis'),
    ('accrual_frequency', 'default_accrual_frequency'),
    ('tier_mode', 'default_tier_mode'),
    ('partial_mode', 'default_partial_mode'),
    ('settlement_method', 'default_settlement_method'),
    ('rounding_mode', 'default_rounding_mode'),
    ('rounding_scale', 'default_rounding_scale'),
    ('conversion_date_type', 'default_conversion_date_type'),
    ('fixed_rate', 'default_fixed_rate'),
    ('tax_code_id', 'default_tax_code_id'),
    ('approval_required', 'approval_required'),
)

CONTRACT_REQUIRED_FIELDS = (
    'contract_type_id', 'name', 'partner_id', 'currency',
    'valid_from', 'valid_to', 'achievement_mode',
)

CONTRACT_COPY_FIELDS = (
    'code', 'contract_type_id', 'direction', 'name', 'partner_id', 'currency',
    'valid_from', 'valid_to', 'settlement_basis', 'accrual_basis',
    'accrual_frequency', 'tier_mode', 'achievement_mode', 'partial_mode',
    'settlement_method', 'rounding_mode', 'rounding_scale',
    'approval_required', 'tax_inclusive', 'tax_code_id',
    'conversion_date_type', 'fixed_rate',
    'remark',
)

# 状态迁移表：action → (允许的起始状态, 目标状态, 回写时间戳字段)
TRANSITIONS = {
    'approve': (('draft',), 'approved', 'approved_at'),
    'release': (('approved',), 'released', 'released_at'),
    'lock': (('released',), 'locked', None),
    'unlock': (('locked',), 'released', None),
    'close': (('released', 'locked'), 'closed', 'closed_at'),
    'cancel': (('draft', 'approved'), 'cancelled', None),
    'expire': (('released', 'locked'), 'expired', None),
}


def _date_part(value: Any) -> str:
    if value is None:
        return ''
    return str(value)[:10]


class RebateContractError(ValueError):
    """返利合同业务错误（带稳定 code 供 handler 翻译）。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__('{0}: {1}'.format(code, message))


class RebateContractService(object):
    """返利合同域的唯一写入方。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    # ------------------------------------------------------------------ 读取
    def get_contract(self, contract_id: Any) -> Dict[str, Any]:
        row = self.ds.find_by_id(CONTRACT_TABLE, contract_id)
        if not row:
            raise RebateContractError(
                'CONTRACT_NOT_FOUND', '返利合同不存在：{0}'.format(contract_id))
        return row

    def is_aggregatable(self, contract_id: Any) -> bool:
        return self.get_contract(contract_id).get('status') in AGGREGATABLE_STATUSES

    def ensure_aggregatable(self, contract_id: Any) -> Dict[str, Any]:
        contract = self.get_contract(contract_id)
        if contract.get('status') not in AGGREGATABLE_STATUSES:
            raise RebateContractError(
                'CONTRACT_NOT_RELEASED',
                '合同未发布，不能参与业务量聚合：{0}'.format(contract.get('status')))
        return contract

    # -------------------------------------------------------- RB-05 创建下沉
    def create_contract(self, payload: Dict[str, Any], actor: Optional[str] = None) -> Dict[str, Any]:
        """创建合同：必填校验 + 类型默认值一次性下沉 + 取号。"""
        data = dict(payload or {})
        missing = [field for field in CONTRACT_REQUIRED_FIELDS if _blank(data.get(field))]
        if missing:
            raise RebateContractError(
                'REQUIRED_FIELD', '缺少必填字段：{0}'.format(', '.join(missing)))

        contract_type = self.ds.find_by_id(TYPE_TABLE, data['contract_type_id'])
        if not contract_type:
            raise RebateContractError(
                'CONTRACT_TYPE_NOT_FOUND',
                '返利合同类型不存在：{0}'.format(data['contract_type_id']))

        # 默认值只在创建时下沉；创建后再改类型不回写
        for field, source in TYPE_DEFAULT_MAP:
            if _blank(data.get(field)) and not _blank(contract_type.get(source)):
                data[field] = contract_type.get(source)
        if data.get('tax_inclusive') is None:
            data['tax_inclusive'] = 0

        data['status'] = 'draft'
        data['version'] = int(data.get('version') or 1)
        data['parent_version_id'] = None
        now = MetaRepository.now()
        data['created_at'] = now
        data['updated_at'] = now
        data['created_by'] = actor or data.get('created_by') or 'system'
        data['updated_by'] = actor or data.get('updated_by') or 'system'

        code = data.get('code')
        if _blank(code):
            data['code'] = self._allocate_code(data)

        duplicate = self.ds.find(
            CONTRACT_TABLE, {'code': data['code'], 'version': data['version']})
        if duplicate:
            raise RebateContractError(
                'DUPLICATE_VERSION',
                '合同编号与版本已存在：{0} v{1}'.format(data['code'], data['version']))

        with self.ds.transaction():
            contract_id = self.ds.insert(CONTRACT_TABLE, data)
        return self.get_contract(contract_id)

    def _allocate_code(self, data: Dict[str, Any]) -> str:
        from meta.services.document_number_service import DocumentNumberService
        code = DocumentNumberService(self.ds).allocate_for(
            CONTRACT_TABLE, data, required=True)
        if _blank(code):
            raise RebateContractError(
                'NUMBER_NOT_CONFIGURED', '合同类型未配置可用编号规则')
        return code

    # ----------------------------------------------------- RB-05 更新不重下沉
    def update_contract(self, contract_id: Any, changes: Dict[str, Any],
                        actor: Optional[str] = None) -> Dict[str, Any]:
        """更新合同字段：不重新读取类型默认值；只读状态与字段受 YAML 策略约束。"""
        contract = self.get_contract(contract_id)
        updates = dict(changes or {})
        for blocked in ('id', 'code', 'status', 'version', 'parent_version_id',
                        'created_at', 'created_by'):
            updates.pop(blocked, None)
        if not updates:
            return contract

        if self._is_superseded(contract['id']):
            raise RebateContractError(
                'CONTRACT_READONLY', '旧版本合同只读，请在新版本上修改')

        status = contract.get('status')
        if status in ('released', 'locked', 'closed', 'expired', 'cancelled'):
            readonly = set(RELEASED_READONLY_FIELDS) | set(APPROVED_READONLY_FIELDS)
            blocked = sorted(field for field in updates if field in readonly)
            if blocked:
                raise RebateContractError(
                    'CONTRACT_READONLY',
                    '合同已只读（{0}），不可修改：{1}'.format(status, ', '.join(blocked)))
        elif status == 'approved':
            blocked = sorted(
                field for field in updates if field in APPROVED_READONLY_FIELDS)
            if blocked:
                raise RebateContractError(
                    'CONTRACT_READONLY',
                    '合同已审批，不可修改：{0}'.format(', '.join(blocked)))

        updates['updated_at'] = MetaRepository.now()
        updates['updated_by'] = actor or 'system'
        with self.ds.transaction():
            self.ds.update(CONTRACT_TABLE, contract_id, updates)
        return self.get_contract(contract_id)

    # ------------------------------------------------- RB-06 版本与状态流转
    def revise_contract(self, contract_id: Any, changes: Optional[Dict[str, Any]] = None,
                        actor: Optional[str] = None) -> Dict[str, Any]:
        """变更生成新版本；旧版本置 locked 只读，配置子行随版本复制。"""
        current = self.get_contract(contract_id)
        status = current.get('status')
        if status not in REVISABLE_STATUSES:
            raise RebateContractError(
                'CONTRACT_NOT_REVISABLE', '合同状态 {0} 不允许变更版本'.format(status))
        if self._has_runtime_dependencies(current['id']):
            raise RebateContractError(
                'CONTRACT_IN_USE', '合同已产生应计或结算，不能变更版本')

        data = {field: current.get(field) for field in CONTRACT_COPY_FIELDS}
        data.update(changes or {})
        data['version'] = int(current.get('version') or 1) + 1
        data['parent_version_id'] = current['id']
        data['status'] = 'draft'
        data['approved_at'] = None
        data['released_at'] = None
        data['closed_at'] = None
        now = MetaRepository.now()
        data['created_at'] = now
        data['updated_at'] = now
        data['created_by'] = actor or 'system'
        data['updated_by'] = actor or 'system'

        with self.ds.transaction():
            new_id = self.ds.insert(CONTRACT_TABLE, data)
            self._copy_children(current['id'], new_id, actor)
            self.ds.update(CONTRACT_TABLE, current['id'], {
                'status': 'locked',
                'updated_at': now,
                'updated_by': actor or 'system',
            })
        return self.get_contract(new_id)

    def transition(self, contract_id: Any, action: str,
                   actor: Optional[str] = None) -> Dict[str, Any]:
        """按元数据声明的状态机迁移；同状态重复调用幂等返回。"""
        if action not in TRANSITIONS:
            raise RebateContractError(
                'UNKNOWN_ACTION', '未知合同动作：{0}'.format(action))
        contract = self.get_contract(contract_id)
        allowed_from, target, timestamp_field = TRANSITIONS[action]
        current_status = contract.get('status')
        if current_status == target:
            return contract
        if current_status not in allowed_from:
            raise RebateContractError(
                'INVALID_STATE_TRANSITION',
                '合同状态 {0} 不能执行 {1}（允许：{2}）'.format(
                    current_status, action, ', '.join(allowed_from)))

        now = MetaRepository.now()
        updates = {
            'status': target,
            'updated_at': now,
            'updated_by': actor or 'system',
        }
        if timestamp_field:
            updates[timestamp_field] = now
        with self.ds.transaction():
            self.ds.update(CONTRACT_TABLE, contract_id, updates)
        if target == 'released':
            # TBD-11：发布时按有效期生成应计日历；失败不阻断发布（任务会补行）
            try:
                from meta.services.rebate_accrual_service import RebateAccrualService
                RebateAccrualService(self.ds).ensure_calendar(
                    contract_id, actor=actor)
            except Exception:
                pass
        return self.get_contract(contract_id)

    def expire_contracts(self, as_of: Optional[str] = None,
                         actor: Optional[str] = None) -> List[Dict[str, Any]]:
        """到期作业：released/locked 且 valid_to < as_of 的合同置 expired。"""
        cutoff = _date_part(as_of) or _date_part(MetaRepository.now())
        rows = self.ds.query(
            "SELECT * FROM {0} WHERE status IN ('released', 'locked')".format(
                CONTRACT_TABLE))
        expired = []
        for row in rows:
            valid_to = _date_part(row.get('valid_to'))
            if valid_to and valid_to < cutoff:
                expired.append(self.transition(row['id'], 'expire', actor=actor))
        return expired

    # ------------------------------------------------------ RB-07 受控追溯
    def backdate(self, contract_id: Any, from_date: str, to_date: str,
                 reason: str, actor: Optional[str] = None) -> Dict[str, Any]:
        """校验追溯区间：仅未结算期间可重算。"""
        contract = self.get_contract(contract_id)
        if contract.get('status') not in ('released', 'locked'):
            raise RebateContractError(
                'CONTRACT_NOT_ACTIVE',
                '合同状态 {0} 不允许追溯'.format(contract.get('status')))
        if _blank(reason):
            raise RebateContractError('REASON_REQUIRED', '追溯必须填写原因')
        start = _date_part(from_date)
        end = _date_part(to_date)
        if not start or not end or start > end:
            raise RebateContractError(
                'INVALID_PERIOD', '追溯区间无效：{0} ~ {1}'.format(from_date, to_date))

        settled = self._find_settled_overlap(contract['id'], start, end)
        if settled:
            raise RebateContractError(
                'BACKDATE_PERIOD_SETTLED',
                '追溯区间包含已结算期间，不能重算：{0}'.format(', '.join(settled)))
        try:
            # TBD-11：只把区间内已计提未结算的日历行退回 open，由任务重算
            from meta.services.rebate_accrual_service import RebateAccrualService
            service = RebateAccrualService(self.ds)
            service.reopen_for_backdate(contract['id'], start, end, actor=actor)
            service.ensure_calendar(contract['id'], through=end, actor=actor)
        except Exception:
            pass
        return {
            'contract_id': contract['id'],
            'from_date': start,
            'to_date': end,
            'reason': reason,
            'actor': actor or 'system',
        }

    # ------------------------------------------------ RB-08 资格与条件维护
    def save_eligibility(self, payload: Dict[str, Any],
                         actor: Optional[str] = None) -> Dict[str, Any]:
        data = dict(payload or {})
        contract = self._editable_contract(data.get('contract_id'))
        match_level = data.get('match_level') or 'all'
        data['match_level'] = match_level
        if match_level not in ('item', 'category', 'all'):
            raise RebateContractError(
                'INVALID_MATCH_LEVEL', '匹配层级无效：{0}'.format(match_level))

        key_schema = None
        if not _blank(data.get('key_schema_id')):
            key_schema = self.ds.find_by_id(KEY_SCHEMA_TABLE, data['key_schema_id'])
            if not key_schema:
                raise RebateContractError(
                    'KEY_SCHEMA_NOT_FOUND',
                    'key_schema 不存在：{0}'.format(data['key_schema_id']))
        elif match_level != 'all':
            raise RebateContractError(
                'KEY_SCHEMA_REQUIRED', '按 {0} 匹配必须引用 key_schema'.format(match_level))

        match_values = self._parse_match_values(data.get('match_values'))
        if match_level == 'all':
            if match_values:
                raise RebateContractError(
                    'MATCH_VALUES_NOT_ALLOWED', '全部匹配时不应提供 match_values')
        elif key_schema:
            required_keys = self._parse_key_fields(key_schema.get('key_fields'))
            missing_keys = [key for key in required_keys if _blank(match_values.get(key))]
            if missing_keys:
                raise RebateContractError(
                    'KEY_SCHEMA_MISMATCH',
                    'match_values 缺少 key_schema 字段：{0}'.format(', '.join(missing_keys)))

        if _blank(data.get('amount_basis')):
            raise RebateContractError('REQUIRED_FIELD', '缺少必填字段：amount_basis')
        data['contract_id'] = contract['id']
        data['match_values'] = json.dumps(match_values, ensure_ascii=False) if match_values else None
        data['include_exclude'] = data.get('include_exclude') or 'include'
        data['status'] = data.get('status') or 'active'
        data['seq'] = data.get('seq') or self._next_seq(ELIGIBILITY_TABLE, contract['id'])
        data = _apply_eligibility_defaults(data)

        exists = self.ds.find(
            ELIGIBILITY_TABLE, {'contract_id': contract['id'], 'seq': data['seq']})
        if exists:
            raise RebateContractError(
                'DUPLICATE_SEQ',
                '资格行序号已存在：{0}'.format(data['seq']))

        now = MetaRepository.now()
        data['created_at'] = now
        data['updated_at'] = now
        data['created_by'] = actor or 'system'
        data['updated_by'] = actor or 'system'
        with self.ds.transaction():
            eligibility_id = self.ds.insert(ELIGIBILITY_TABLE, data)
        return self.ds.find_by_id(ELIGIBILITY_TABLE, eligibility_id)

    def save_condition(self, payload: Dict[str, Any],
                       actor: Optional[str] = None) -> Dict[str, Any]:
        data = dict(payload or {})
        contract = self._editable_contract(data.get('contract_id'))
        if data.get('role') not in ('settlement', 'accrual'):
            raise RebateContractError(
                'INVALID_ROLE', '条件角色无效：{0}'.format(data.get('role')))
        missing = [
            field for field in ('rate_type_id', 'rate_record_id')
            if _blank(data.get(field))
        ]
        if missing:
            raise RebateContractError(
                'REQUIRED_FIELD', '缺少必填字段：{0}'.format(', '.join(missing)))

        if not self.ds.find_by_id(RATE_TYPE_TABLE, data['rate_type_id']):
            raise RebateContractError(
                'RATE_TYPE_NOT_FOUND',
                'rate_type 不存在：{0}'.format(data['rate_type_id']))
        rate_record = self.ds.find_by_id(RATE_RECORD_TABLE, data['rate_record_id'])
        if not rate_record:
            raise RebateContractError(
                'RATE_RECORD_NOT_FOUND',
                'rate_record 不存在：{0}'.format(data['rate_record_id']))
        if str(rate_record.get('rate_type_id')) != str(data['rate_type_id']):
            raise RebateContractError(
                'RATE_TYPE_MISMATCH',
                'rate_record 不属于所选 rate_type：{0}'.format(data['rate_record_id']))
        if data.get('tax_inclusive'):
            raise RebateContractError(
                'TAX_INCLUSIVE_UNSUPPORTED', '首期仅支持不含税净额（tax_inclusive=false）')
        self._validate_scale(rate_record.get('scale'))

        start = _date_part(data.get('valid_from'))
        end = _date_part(data.get('valid_to'))
        if start and end and start > end:
            raise RebateContractError(
                'INVALID_PERIOD', '条件有效期无效：{0} ~ {1}'.format(start, end))

        data['contract_id'] = contract['id']
        data['tax_inclusive'] = 0
        data['status'] = data.get('status') or 'active'
        now = MetaRepository.now()
        data['created_at'] = now
        data['updated_at'] = now
        data['created_by'] = actor or 'system'
        data['updated_by'] = actor or 'system'
        with self.ds.transaction():
            condition_id = self.ds.insert(CONDITION_TABLE, data)
        return self.ds.find_by_id(CONDITION_TABLE, condition_id)

    # ------------------------------------------------------------------ 内部
    def _editable_contract(self, contract_id: Any) -> Dict[str, Any]:
        contract = self.get_contract(contract_id)
        if contract.get('status') not in EDITABLE_STATUSES:
            raise RebateContractError(
                'CONTRACT_READONLY',
                '合同状态 {0} 只读，变更请生成新版本'.format(contract.get('status')))
        return contract

    def _next_seq(self, table: str, contract_id: Any) -> int:
        rows = self.ds.query(
            'SELECT MAX(seq) AS max_seq FROM {0} WHERE contract_id = ?'.format(table),
            [contract_id])
        current = rows[0].get('max_seq') if rows else None
        return int(current or 0) + 1

    def _parse_match_values(self, value: Any) -> Dict[str, Any]:
        if _blank(value):
            return {}
        if isinstance(value, dict):
            return dict(value)
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            raise RebateContractError('INVALID_MATCH_VALUES', 'match_values 不是合法 JSON')
        if not isinstance(parsed, dict):
            raise RebateContractError(
                'INVALID_MATCH_VALUES', 'match_values 必须是对象（键 → 值）')
        return parsed

    def _parse_key_fields(self, value: Any) -> List[str]:
        if _blank(value):
            return []
        if isinstance(value, list):
            return [str(item) for item in value]
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            raise RebateContractError(
                'INVALID_KEY_SCHEMA', 'key_schema.key_fields 不是合法 JSON')
        if not isinstance(parsed, list):
            raise RebateContractError(
                'INVALID_KEY_SCHEMA', 'key_schema.key_fields 必须是数组')
        return [str(item) for item in parsed]

    def _validate_scale(self, value: Any) -> None:
        """阶梯连续性：区间含下不含上，首尾相接，from < to。"""
        if _blank(value):
            return
        tiers = value if isinstance(value, list) else None
        if tiers is None:
            try:
                tiers = json.loads(value)
            except (TypeError, ValueError):
                raise RebateContractError(
                    'TIER_SCALE_INVALID', '阶梯配置不是合法 JSON')
        if not tiers:
            return
        if not isinstance(tiers, list):
            raise RebateContractError('TIER_SCALE_INVALID', '阶梯配置必须是数组')

        normalized = []
        for index, tier in enumerate(tiers):
            if not isinstance(tier, dict) or tier.get('from') in (None, ''):
                raise RebateContractError(
                    'TIER_SCALE_INVALID', '第 {0} 档缺少 from'.format(index + 1))
            low = float(tier['from'])
            high = tier.get('to')
            high = None if high in (None, '') else float(high)
            if high is not None and low >= high:
                raise RebateContractError(
                    'TIER_SCALE_INVALID',
                    '第 {0} 档区间无效：[{1}, {2})'.format(index + 1, low, high))
            normalized.append((low, high))

        normalized.sort(key=lambda item: item[0])
        for index in range(1, len(normalized)):
            prev_high = normalized[index - 1][1]
            low = normalized[index][0]
            if prev_high is None:
                raise RebateContractError(
                    'TIER_SCALE_INVALID', '最后一档（开口区间）后仍有档位')
            if prev_high != low:
                raise RebateContractError(
                    'TIER_SCALE_INVALID',
                    '档位不连续：{0} 与 {1}'.format(prev_high, low))

    def _is_superseded(self, contract_id: Any) -> bool:
        """是否存在指向本行的新版本（旧版本从此整体只读）。"""
        return bool(self.ds.find(
            CONTRACT_TABLE, {'parent_version_id': contract_id}, limit=1))

    def _has_runtime_dependencies(self, contract_id: Any) -> bool:
        checks = (
            (ACCRUAL_TABLE, "SELECT 1 FROM {0} WHERE contract_id = ? "
                            "AND status != 'cancelled' LIMIT 1"),
            (SETTLEMENT_TABLE, "SELECT 1 FROM {0} WHERE contract_id = ? "
                               "AND status != 'cancelled' LIMIT 1"),
        )
        for table, template in checks:
            if not self.ds.table_exists(table):
                continue
            if self.ds.query(template.format(table), [contract_id]):
                return True
        return False

    def _find_settled_overlap(self, contract_id: Any, start: str, end: str) -> List[str]:
        overlaps = []
        sources = (
            (CALENDAR_TABLE,
             "SELECT seq AS label, period_from, period_to FROM {0} "
             "WHERE contract_id = ? AND status = 'settled'"),
            (SETTLEMENT_TABLE,
             "SELECT id AS label, period_from, period_to FROM {0} "
             "WHERE contract_id = ? AND status IN ('posted', 'closed')"),
        )
        for table, template in sources:
            if not self.ds.table_exists(table):
                continue
            for row in self.ds.query(template.format(table), [contract_id]):
                period_from = _date_part(row.get('period_from'))
                period_to = _date_part(row.get('period_to'))
                if not period_from:
                    continue
                if period_to and period_from <= end and period_to >= start:
                    overlaps.append('{0}#{1}'.format(table, row.get('label')))
                elif not period_to and period_from <= end:
                    overlaps.append('{0}#{1}'.format(table, row.get('label')))
        return overlaps

    def _copy_children(self, source_id: Any, target_id: Any, actor: Optional[str]) -> None:
        now = MetaRepository.now()
        for table in (ELIGIBILITY_TABLE, CONDITION_TABLE):
            rows = self.ds.find(table, {'contract_id': source_id})
            for row in rows:
                child = dict(row)
                child.pop('id', None)
                child.pop('created_at', None)
                child.pop('updated_at', None)
                child.pop('created_by', None)
                child.pop('updated_by', None)
                child['contract_id'] = target_id
                child['created_at'] = now
                child['updated_at'] = now
                child['created_by'] = actor or 'system'
                child['updated_by'] = actor or 'system'
                self.ds.insert(table, child)