# -*- coding: utf-8 -*-
"""下游承诺闸门（Spec 2026-12-05-supplier-lifecycle-spec §6.4 / FR-P0-04~06、11）。

口径：
  · 承诺类单据（采购订单提交/确认、合同激活、寻源授标转合同）必须落在
    `party_relation.lifecycle_stage = 'qualified'` 的供应商关系上，且法人匹配
    （`party_relation.le_org_id` = 单据组织的法人）；
  · 结算类（发票、收货、付款）**豁免**，不受生命周期影响（红线 3：只卡新承诺）；
  · 灰度开关 `supplier.lifecycle.enforcement`：`warn` 只告警并写事件，
    `enforce` 直接拒绝；支持按对象覆盖 `supplier.lifecycle.enforcement.<object_type>`；
  · 黑名单是 party 级：同一对手任一法人被拉黑，任一法人下都不允许新承诺。
"""
import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

ENFORCEMENT_PARAM = 'supplier.lifecycle.enforcement'
ENFORCEMENT_OVERRIDE_PARAM = 'supplier.lifecycle.enforcement.%s'
ENFORCEMENT_WARN = 'warn'
ENFORCEMENT_ENFORCE = 'enforce'
DEFAULT_ENFORCEMENT = ENFORCEMENT_WARN

#: 临时供应商是否允许采购合同 / 授标转合同（默认禁止）
TEMPORARY_ALLOW_CONTRACT_PARAM = 'supplier.temporary.allow_contract'
#: 默认禁止临时供应商签采购合同与授标转合同的对象
TEMPORARY_CONTRACT_OBJECT_TYPES = ('purchase_contract', 'supplier_award')

#: 结算类对象：豁免，不做生命周期校验。
EXEMPT_OBJECT_TYPES = (
    'vendor_invoice',
    'customer_invoice',
    'receipt',
    'goods_receipt',
    'payment',
    'vendor_payment',
)

#: 承诺类对象允许提交的阶段（P0：合格；P2：临时在有效期内亦允许）
COMMIT_OBJECT_TYPES = ('purchase_order', 'purchase_contract', 'supplier_award')
ALLOWED_STAGES = ('qualified', 'temporary')

#: 阶段 → 错误码（§9 验收口径）
STAGE_ERROR_CODES = {
    'suspended': 'SUPPLIER_SUSPENDED',
    'blacklisted': 'SUPPLIER_BLACKLISTED',
    'exited': 'SUPPLIER_EXITED',
}
DEFAULT_STAGE_ERROR_CODE = 'SUPPLIER_NOT_QUALIFIED'
ERROR_RELATION_INVALID = 'VENDOR_ACCOUNT_RELATION_INVALID'
ERROR_EVENT_WARN = 'supplier_lifecycle_warn'
ERROR_TEMPORARY_EXPIRED = 'SUPPLIER_TEMPORARY_EXPIRED'
ERROR_TEMPORARY_CONTRACT_FORBIDDEN = 'SUPPLIER_TEMPORARY_CONTRACT_FORBIDDEN'
#: P2-04 供应商地点（site）有效状态
ERROR_SITE_NOT_FOUND = 'VENDOR_SITE_NOT_FOUND'
ERROR_SITE_NOT_EFFECTIVE = 'SUPPLIER_SITE_NOT_EFFECTIVE'

_STAGE_PRIORITY = {
    'qualified': 0,
    'temporary': 1,
    'suspended': 2,
    'prospective': 3,
    'registered': 4,
    'exited': 5,
    'blacklisted': 6,
}


def enforcement_level(ds, object_type: Optional[str] = None) -> str:
    """读取灰度级别：对象覆盖优先于全局，异常 / 非法值回默认 warn。"""
    try:
        from meta.core.control_parameter_service import ControlParameterResolver

        resolver = ControlParameterResolver(ds)
        override = None
        if object_type:
            override = resolver.resolve(
                ENFORCEMENT_OVERRIDE_PARAM % object_type, {})
        value = override or resolver.resolve(ENFORCEMENT_PARAM, {})
    except Exception as error:  # noqa: BLE001 - 参数读取失败按默认灰度
        logger.debug('[supplier_gate] 读取灰度开关失败，使用默认值: %s', error)
        value = None
    level = str(value or DEFAULT_ENFORCEMENT).strip().lower()
    return level if level in (ENFORCEMENT_WARN, ENFORCEMENT_ENFORCE) \
        else DEFAULT_ENFORCEMENT


class SupplierGateError(Exception):
    """承诺闸门拒绝（携带 error code 供上层映射）。"""

    def __init__(self, code: str, message: str, *, party_id: Any = None,
                 stage: Optional[str] = None, object_type: Optional[str] = None,
                 field_name: str = 'supplier_party_id'):
        super().__init__(message)
        self.code = code
        self.message = message
        self.party_id = party_id
        self.stage = stage
        self.object_type = object_type
        self.field_name = field_name
        self.details = [{
            'field_name': field_name,
            'rule': code,
            'message': message,
            'params': {'party_id': party_id, 'stage': stage,
                       'object_type': object_type},
        }]


class SupplierGateService:
    """按供应商生命周期阶段校验下游承诺类单据。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------
    def check_can_commit(self, *, party_id: Any = None, account_id: Any = None,
                         org_id: Any = None,
                         object_type: str = 'purchase_order',
                         document_no: Any = None) -> Dict[str, Any]:
        """校验承诺类写入；通过返回结果，拒绝抛 :class:`SupplierGateError`。

        读侧异常 fail-open（与采购守卫既有口径一致），仅生命周期拒绝为硬失败。
        """
        level = self._enforcement_level(object_type)
        if object_type in EXEMPT_OBJECT_TYPES:
            return {'allowed': True, 'exempt': True, 'level': level,
                    'stage': None, 'party_id': party_id,
                    'relation_id': None, 'le_org_id': None}

        try:
            supplier_party = party_id or self._party_of_account(account_id)
            if supplier_party in (None, ''):
                if account_id not in (None, ''):
                    # 指定了供应商账户却取不到关系：关系链损坏（FR-P0-07）
                    raise SupplierGateError(
                        ERROR_RELATION_INVALID,
                        '供应商账户未关联有效的供应商关系',
                        party_id=party_id, object_type=object_type)
                # 未提供供应商主体：不属生命周期范围，由各守卫的必填校验兜底
                return {'allowed': True, 'skipped': True, 'level': level,
                        'stage': None, 'party_id': None,
                        'relation_id': None, 'le_org_id': None}

            rows = self._vendor_rows(supplier_party)
            stage, stage_row = self._resolve_stage(rows, org_id)
            if stage in ALLOWED_STAGES and self._party_blacklisted(
                    supplier_party, org_id):
                stage = 'blacklisted'

            if stage in ALLOWED_STAGES:
                if stage == 'temporary':
                    self._guard_temporary(
                        stage_row, object_type, supplier_party, document_no)
                return {'allowed': True, 'level': level, 'stage': stage,
                        'party_id': supplier_party,
                        'relation_id': (stage_row or {}).get('id'),
                        'le_org_id': (stage_row or {}).get('le_org_id')}

            code = STAGE_ERROR_CODES.get(stage, DEFAULT_STAGE_ERROR_CODE)
            message = self._message(stage, supplier_party, document_no)
        except SupplierGateError:
            raise
        except Exception as error:  # noqa: BLE001 - 读侧 fail-open
            logger.warning('[supplier_gate] 生命周期校验读取失败，按放行处理: %s',
                           error)
            return {'allowed': True, 'fail_open': True, 'level': level,
                    'stage': None, 'party_id': party_id,
                    'relation_id': None, 'le_org_id': None}

        if level == ENFORCEMENT_ENFORCE:
            raise SupplierGateError(code, message, party_id=supplier_party,
                                    stage=stage, object_type=object_type)

        self._emit_warn(supplier_party, object_type, stage, code, message)
        return {'allowed': True, 'level': level, 'stage': stage,
                'party_id': supplier_party, 'warning': message,
                'warning_code': code,
                'relation_id': (stage_row or {}).get('id'),
                'le_org_id': (stage_row or {}).get('le_org_id')}

    def resolve_vendor_relation(self, *, party_id: Any = None,
                                account_id: Any = None,
                                org_id: Any = None) -> Optional[Dict[str, Any]]:
        """解析单据供应商对应的 ``party_relation``（与承诺闸门同一选择口径）。

        供供应商品类闸门复用，避免另写一套「供应商 → 关系」解析。
        读侧异常 / 无关系 / 黑名单 → 返回 ``None``（由调用方决定跳过或兜底）。
        """
        try:
            supplier_party = party_id or self._party_of_account(account_id)
            if supplier_party in (None, ''):
                return None
            rows = self._vendor_rows(supplier_party)
            stage, row = self._resolve_stage(rows, org_id)
            if row is None:
                return None
            return {
                'relation_id': row.get('id'),
                'party_id': supplier_party,
                'le_org_id': row.get('le_org_id'),
                'stage': stage,
                'temporary_valid_to': row.get('temporary_valid_to'),
            }
        except Exception as error:  # noqa: BLE001 - 读侧 fail-open
            logger.warning('[supplier_gate] 解析供应商关系失败，按跳过处理: %s',
                           error)
            return None

    def check_site_can_commit(self, site_id: Any, *,
                              object_type: str = 'purchase_order',
                              document_no: Any = None) -> Dict[str, Any]:
        """校验供应商地点有效状态（P2-04，Spec §4.6 AC-3）。

        仅当单据显式选择了 site 时调用；未选 site 不阻断（skipped）。
        site 不存在 = 数据完整性问题，直接硬失败；site 非 active
        （inactive/scheduled/expired）按灰度级别 warn/enforce。
        """
        level = self._enforcement_level(object_type)
        if site_id in (None, ''):
            return {'allowed': True, 'skipped': True, 'level': level,
                    'effective_status': None}

        try:
            from meta.services.vendor_site_service import VendorSiteService

            effective = VendorSiteService(self.ds).get_effective_status(site_id)
        except Exception as error:  # noqa: BLE001 - 读侧 fail-open
            logger.warning('[supplier_gate] site 校验读取失败，按放行处理: %s',
                           error)
            return {'allowed': True, 'fail_open': True, 'level': level,
                    'effective_status': None}

        if effective is None:
            raise SupplierGateError(
                ERROR_SITE_NOT_FOUND,
                '供应商地点不存在（id=%s）' % site_id,
                object_type=object_type, field_name='supplier_site_id')
        if effective == 'active':
            return {'allowed': True, 'level': level,
                    'effective_status': effective}

        prefix = '单据 %s：' % document_no if document_no else ''
        message = ('%s供应商地点 %s 当前有效状态为 %s，不允许用于新建承诺/收货'
                   % (prefix, site_id, effective))
        if level == ENFORCEMENT_ENFORCE:
            raise SupplierGateError(
                ERROR_SITE_NOT_EFFECTIVE, message, stage=effective,
                object_type=object_type, field_name='supplier_site_id')
        self._emit_warn(site_id, object_type, effective,
                        ERROR_SITE_NOT_EFFECTIVE, message)
        return {'allowed': True, 'level': level,
                'effective_status': effective, 'warning': message,
                'warning_code': ERROR_SITE_NOT_EFFECTIVE}

    # ------------------------------------------------------------------
    # 解析
    # ------------------------------------------------------------------
    def _party_of_account(self, account_id: Any) -> Optional[Any]:
        if account_id in (None, ''):
            return None
        rows = self.ds.query(
            'SELECT party2_id FROM party_relations WHERE id = ('
            '  SELECT relation_id FROM vendor_accounts WHERE id = ?) LIMIT 1',
            [account_id])
        return rows[0].get('party2_id') if rows else None

    def _vendor_rows(self, party_id: Any) -> List[Dict[str, Any]]:
        return list(self.ds.query(
            "SELECT id, party1_id, party2_id, le_org_id, lifecycle_stage, "
            "temporary_valid_to "
            "FROM party_relations "
            "WHERE role = 'vendor' AND (party1_id = ? OR party2_id = ?)",
            [party_id, party_id]) or [])

    def _resolve_stage(self, rows: List[Dict[str, Any]],
                       org_id: Any):
        """返回 (阶段, 行)；任一法人为黑名单时按 party 级黑名单处理。"""
        if any(row.get('lifecycle_stage') == 'blacklisted' for row in rows):
            return 'blacklisted', None

        legal_entity = self._legal_entity(org_id)
        candidates = rows
        if legal_entity is not None:
            candidates = [row for row in rows
                          if row.get('le_org_id') == legal_entity]
        if not candidates:
            return None, None
        candidates.sort(
            key=lambda row: _STAGE_PRIORITY.get(row.get('lifecycle_stage'), 9))
        chosen = candidates[0]
        return chosen.get('lifecycle_stage'), chosen

    def _legal_entity(self, org_id: Any) -> Optional[Any]:
        if org_id in (None, ''):
            return None
        from meta.services.transfer_order_guard_service import (
            TransferOrderGuardService)

        return TransferOrderGuardService(self.ds)._resolve_org_legal_entity(org_id)

    def _party_blacklisted(self, party_id: Any, org_id: Any) -> bool:
        """party 级黑名单校验（读失败 fail-open，不阻断承诺）。"""
        try:
            from meta.services.supplier_blacklist_service import (
                SupplierBlacklistService)

            return SupplierBlacklistService(self.ds).is_blacklisted(
                party_id, le_org_id=self._legal_entity(org_id))
        except Exception as error:  # noqa: BLE001 - 读侧 fail-open
            logger.debug('[supplier_gate] 黑名单校验失败，按放行处理: %s', error)
            return False

    def _enforcement_level(self, object_type: str) -> str:
        return enforcement_level(self.ds, object_type)

    @staticmethod
    def _parse_date(value) -> Optional[date]:
        if value in (None, ''):
            return None
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        try:
            return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
        except (TypeError, ValueError):
            return None

    def _guard_temporary(self, row, object_type: str, party_id: Any,
                         document_no: Any) -> None:
        """临时供应商：有效期硬校验 + 合同类默认禁止（spec §4.7）。

        到期 / 缺有效期属数据完整性问题，直接硬失败（不受灰度级别影响）；
        采购合同与授标转合同默认禁止，可由控制参数放开。
        """
        prefix = '单据 %s：' % document_no if document_no else ''
        valid_to = self._parse_date((row or {}).get('temporary_valid_to'))
        if valid_to is None or valid_to < date.today():
            raise SupplierGateError(
                ERROR_TEMPORARY_EXPIRED,
                '%s供应商 %s 临时资格已过期（到期日 %s），不允许新建承诺类单据'
                % (prefix, party_id,
                   valid_to.strftime('%Y-%m-%d') if valid_to else '未设置'),
                party_id=party_id, stage='temporary', object_type=object_type)
        if (object_type in TEMPORARY_CONTRACT_OBJECT_TYPES
                and not self._temporary_contract_allowed()):
            raise SupplierGateError(
                ERROR_TEMPORARY_CONTRACT_FORBIDDEN,
                '%s临时供应商 %s 不得签订采购合同或授标转合同（到期日 %s）'
                % (prefix, party_id, valid_to.strftime('%Y-%m-%d')),
                party_id=party_id, stage='temporary', object_type=object_type)

    def _temporary_contract_allowed(self) -> bool:
        """控制参数 supplier.temporary.allow_contract，默认 false（禁止）。"""
        try:
            from meta.core.control_parameter_service import (
                ControlParameterResolver)

            value = ControlParameterResolver(self.ds).resolve(
                TEMPORARY_ALLOW_CONTRACT_PARAM, {})
        except Exception as error:  # noqa: BLE001 - 参数读取失败按默认禁止
            logger.debug('[supplier_gate] 读取临时合同开关失败: %s', error)
            value = None
        return str(value if value is not None else '').strip().lower() in (
            '1', 'true', 'yes', 'on')

    # ------------------------------------------------------------------
    # 告警 / 事件
    # ------------------------------------------------------------------
    @staticmethod
    def _message(stage: Optional[str], party_id: Any,
                 document_no: Any) -> str:
        label = {
            'suspended': '已暂停',
            'blacklisted': '已列入黑名单',
            'exited': '已退出',
            'prospective': '尚为潜在供应商',
            'registered': '仅完成注册、未完成准入',
        }.get(stage, '未建立有效的供应商关系')
        prefix = '单据 %s：' % document_no if document_no else ''
        return ('%s供应商 %s %s，不允许新建承诺类单据（请先完成供应商准入）'
                % (prefix, party_id, label))

    def _emit_warn(self, party_id: Any, object_type: str, stage: Optional[str],
                   code: str, message: str) -> None:
        logger.warning('[supplier_lifecycle_warn] object=%s party=%s stage=%s '
                       'code=%s %s', object_type, party_id, stage, code, message)
        try:
            from meta.core.audit_service import write_business_audit

            write_business_audit(
                self.ds, 'party_relation', party_id, ERROR_EVENT_WARN,
                extra={'object_type': object_type, 'stage': stage,
                       'code': code, 'message': message})
        except Exception as error:  # noqa: BLE001 - 事件写入失败不阻断业务
            logger.debug('[supplier_gate] 告警事件写入失败: %s', error)