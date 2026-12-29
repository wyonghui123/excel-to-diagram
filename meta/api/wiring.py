# -*- coding: utf-8 -*-
"""[跨层收敛 P2 2026-12-03] 组合根：上层实现向 L0 hook 注册。

L1–L4 不得通过相互 import 完成注册；统一在此导入上层模块并登记。
本模块不属于 `meta/services` 层扫描范围，也不在 `meta/core` import 棘轮范围。

约定：
  - hook 名 `<domain>.<capability>`；
  - 注册类/函数，调用方用 `get_hook(name)(...)` 延迟解析；
  - 未注册时 `get_hook` 抛 `HookNotRegistered`，不得静默降级。
"""
import weakref

from meta.core.hook_registry import register_hook

#: 已装配过域守卫的 framework（防止重复调用把拦截器链翻倍）。
_REGISTERED_FRAMEWORKS = weakref.WeakSet()


def register_inventory_ports() -> None:
    """L3 → L4 库存/分包端口（P2）。"""
    from meta.services.inventory_document_sequence import next_document_no
    from meta.services.inventory_reservation_service import (
        InventoryReservationService)
    from meta.services.stock_availability_service import (
        StockAvailabilityService)
    from meta.services.subcontract_service import SubcontractService

    register_hook('inventory.reservation', InventoryReservationService,
                  replace=True)
    register_hook('inventory.availability', StockAvailabilityService,
                  replace=True)
    register_hook('inventory.sequence', next_document_no, replace=True)
    register_hook('subcontract.service', SubcontractService, replace=True)


def register_work_asset_ports() -> None:
    """L4 → L3 工作/资产端口（P3）。"""
    from meta.services import work_order_service as work_order_module
    from meta.services.asset_lifecycle_service import AssetLifecycleService
    from meta.services.work_order_service import WorkOrderService

    register_hook('work.order_service', WorkOrderService, replace=True)
    register_hook('work.order_errors', work_order_module, replace=True)
    register_hook('asset.lifecycle', AssetLifecycleService, replace=True)


def register_orchestration_ports() -> None:
    """L0 → 领域编排端口（P6）：core 编排只经 hook 延迟解析域实现。"""
    from meta.services import reversal_primitives, sourcing_service
    from meta.services.inventory_posting_service import InventoryPostingService
    from meta.services.item_barcode_service import ItemBarcodeService
    from meta.services.vendor_invoice_match_service import VendorInvoiceMatchService

    register_hook('sourcing.service', sourcing_service, replace=True)
    register_hook('item.barcode_service', ItemBarcodeService, replace=True)
    register_hook('vendor_invoice.consumed_qty', VendorInvoiceMatchService,
                  replace=True)
    register_hook('reversal.primitives', reversal_primitives, replace=True)
    register_hook('posting.ledger', InventoryPostingService, replace=True)


def register_pdp_ports() -> None:
    """L1 → 权限维度端口（P8-B5b-2）：core 拦截器只经端口延迟解析维度引擎。"""
    from meta.services import pdp_ports_impl  # noqa: F401  模块导入即完成登记


def register_manage_ports() -> None:
    """L0 → 写入口端口（P8-B5b-4）：协同接收端只经端口延迟解析 ManageService。

    工厂内部延迟解析类，保留既有用例对
    `meta.services.manage_service.ManageService` 的 monkeypatch 语义。
    """
    from meta.core.manage_contract import MANAGE_SERVICE_HOOK

    def build_manage_service(data_source):
        from meta.services.manage_service import ManageService
        return ManageService(data_source)

    register_hook(MANAGE_SERVICE_HOOK, build_manage_service, replace=True)


def register_event_subscriptions() -> None:
    """L3 事件处理器订阅（P3）：由组合根注册，L3 不 import L4 注册表。"""
    from meta.services import asset_card_handlers
    from meta.services.commitment_handlers import register as register_event

    asset_card_handlers.register_handlers(register_event)


def register_bo_actions(registry=None) -> None:
    """BO / 履约动作注册（P4）：装配从 meta.core 收口到组合根。

    `meta/core/app_builder.py`、`meta/core/metadata_contract.py`、
    `meta/server.py` 三条入口共用，避免 core 直接 import 领域注册模块。
    """
    from meta.services.bo_action_registrations import register_all_bo_actions
    from meta.services.fulfillment_action_registrations import (
        register_fulfillment_actions,
    )

    register_all_bo_actions(registry)
    register_fulfillment_actions(registry)
    # [HCM-SELF-SERVICE 2026-12-09] 审批 approve 动作后同事务履约（仅 HR 目录项）。
    from meta.services.self_service_fulfill_interceptor import (
        wrap_service_request_approve,
    )
    if registry is None:
        from meta.core.bo_action_registry import bo_action_registry as registry
    wrap_service_request_approve(registry)


def register_domain_interceptors(bo_framework=None) -> None:
    """域守卫拦截器装配（P4）：两条启动路径共用同一份清单与顺序。

    调用方（`meta/server.py::create_app` 与
    `meta/core/app_builder.py::with_interceptors`）必须在平台技术拦截器
    （ConstraintValidation 之后）与 EnumProtection 之前调用本函数，
    以保证注册顺序与既有行为一致。缺任一启动路径都会静默失效。
    """
    if bo_framework is None:
        from meta.core.bo_framework import bo_framework as _bf
        bo_framework = _bf

    if bo_framework in _REGISTERED_FRAMEWORKS:
        return

    from meta.core.platform_modules import is_module_enabled

    # [UOM 2026-10-24] 单位换算跨对象守卫（V2/V4/V5/V7/V8）。
    from meta.services.uom_conversion_guard_interceptor import UomConversionGuardInterceptor
    bo_framework.register_interceptor(UomConversionGuardInterceptor())
    # [SOURCING 2026-10-24] 供应来源写前守卫（P43）。
    from meta.services.sourcing_guard_interceptor import SourcingGuardInterceptor
    bo_framework.register_interceptor(SourcingGuardInterceptor())
    # [S7 2026-11-21] 跨实例悬空引用写前守卫（P43）。
    from meta.core.interceptors.collab_ref_guard_interceptor import CollabRefGuardInterceptor
    bo_framework.register_interceptor(CollabRefGuardInterceptor())
    # [CURRENCY 2026-10-24] 汇率单向存储守卫（R1/R2/R3）。
    from meta.services.currency_rate_guard_interceptor import CurrencyRateGuardInterceptor
    bo_framework.register_interceptor(CurrencyRateGuardInterceptor())
    # [PAYMENT_TERM 2026-10-25] 付款条件分期守卫（G1 上限 / G3 / G4）。
    from meta.services.payment_term_guard_interceptor import PaymentTermGuardInterceptor
    bo_framework.register_interceptor(PaymentTermGuardInterceptor())
    # [SALES_CONF 2026-10-25] 销售配置守卫（P46）。
    from meta.services.sales_config_guard_interceptor import SalesConfigGuardInterceptor
    bo_framework.register_interceptor(SalesConfigGuardInterceptor())
    # [SKILLS 2026-12-17] 资源能力写入守卫（方案 A：人员/外部资源改走 person_skills）。
    from meta.services.resource_capability_guard import ResourceCapabilityGuardInterceptor
    bo_framework.register_interceptor(ResourceCapabilityGuardInterceptor())
    # [EM-P1-2 2026-12-18] 派工分配写前守卫（委托 validate_assignment，优先级 58）。
    from meta.services.resource_matching_service import (
        ResourceAssignmentGuardInterceptor,
    )
    bo_framework.register_interceptor(ResourceAssignmentGuardInterceptor())
    # [WM 主数据 MD-F2 2026-12-18] location.check_digit 派生重算（优先级 46）。
    from meta.services.location_check_digit_interceptor import (
        LocationCheckDigitInterceptor,
    )
    bo_framework.register_interceptor(LocationCheckDigitInterceptor())
    # [TYPE_DEF 2026-10-25] 类型字典守卫（P47）。
    from meta.services.type_definition_guard_interceptor import TypeDefinitionGuardInterceptor
    bo_framework.register_interceptor(TypeDefinitionGuardInterceptor())
    # [TAX 2026-10-25] 税务守卫（P46）。
    from meta.services.tax_guard_interceptor import TaxGuardInterceptor
    bo_framework.register_interceptor(TaxGuardInterceptor())
    # [ATTRIBUTE] 属性字典守卫（P45）。
    from meta.services.attribute_guard_interceptor import AttributeGuardInterceptor
    bo_framework.register_interceptor(AttributeGuardInterceptor())
    # [ITEM_STRUCTURE 2026-10-25] 物料结构守卫（P46）。
    from meta.services.item_structure_guard_interceptor import ItemStructureGuardInterceptor
    bo_framework.register_interceptor(ItemStructureGuardInterceptor())
    # [CONFIG_RULE 2026-10-25] 配置规则守卫（P47）。
    from meta.services.config_rule_guard_interceptor import ConfigRuleGuardInterceptor
    bo_framework.register_interceptor(ConfigRuleGuardInterceptor())
    # [CONFIG_RESULT 2026-10-25] 配置结果层守卫（P48）。
    from meta.services.configuration_guard_interceptor import ConfigurationGuardInterceptor
    bo_framework.register_interceptor(ConfigurationGuardInterceptor())
    # [SALES_ORDER 2026-10-25] 销售订单守卫（P49）。
    from meta.services.sales_order_guard_interceptor import SalesOrderGuardInterceptor
    bo_framework.register_interceptor(SalesOrderGuardInterceptor())
    # [CUSTOMER_CREDIT 2026-12-19] 客户信用守卫（P50）：订单提交/确认信用检查 + 档案/只读对象守卫。
    from meta.services.customer_credit_guard_interceptor import (
        CustomerCreditOrderGuardInterceptor,
        CustomerCreditProfileGuardInterceptor,
    )
    bo_framework.register_interceptor(CustomerCreditOrderGuardInterceptor())
    bo_framework.register_interceptor(CustomerCreditProfileGuardInterceptor())
    # [SALES_QUOTATION 2026-11-17] 销售报价单守卫（P47）。
    from meta.services.sales_quotation_guard_interceptor import SalesQuotationGuardInterceptor
    bo_framework.register_interceptor(SalesQuotationGuardInterceptor())
    # [SALES_CONTRACT 2026-11-15] 销售合同守卫（P48）。
    from meta.services.sales_contract_guard_interceptor import SalesContractGuardInterceptor
    bo_framework.register_interceptor(SalesContractGuardInterceptor())
    # [CPQ T3 2026-12-02] 设备守卫（P50）。
    from meta.services.equipment_guard_interceptor import EquipmentGuardInterceptor
    bo_framework.register_interceptor(EquipmentGuardInterceptor())
    # [设备装配 BOM 2026-12-20] 设备装配行单写入口守卫（DIRECT_WRITE_FORBIDDEN）。
    from meta.services.equipment_bom_guard_interceptor import (
        EquipmentBomGuardInterceptor,
    )
    bo_framework.register_interceptor(EquipmentBomGuardInterceptor())
    # [PURCHASE_CONTRACT 2026-11-16] 采购合同守卫（P48）。
    from meta.services.purchase_contract_guard_interceptor import PurchaseContractGuardInterceptor
    bo_framework.register_interceptor(PurchaseContractGuardInterceptor())
    # [SUPPLIER_SOURCING 2026-11-21] 询价单守卫（P47）。
    from meta.services.supplier_negotiation_guard_interceptor import (
        SupplierNegotiationGuardInterceptor,
    )
    bo_framework.register_interceptor(SupplierNegotiationGuardInterceptor())
    # [SCM 销售主数据 P1 2026-12-19] 供应商物料信息守卫（D11/D12）。
    from meta.services.supplier_item_info_guard_interceptor import (
        SupplierItemInfoGuardInterceptor,
    )
    bo_framework.register_interceptor(SupplierItemInfoGuardInterceptor())
    # [SHIPMENT 2026-10-30] 交货单守卫（P51）。
    from meta.services.shipment_guard_interceptor import ShipmentGuardInterceptor
    bo_framework.register_interceptor(ShipmentGuardInterceptor())
    # [BILLING S8-A 2026-11-09] 销售发票守卫（P51）。
    from meta.services.customer_invoice_guard_interceptor import CustomerInvoiceGuardInterceptor
    bo_framework.register_interceptor(CustomerInvoiceGuardInterceptor())
    # [VENDOR_INVOICE W5 2026-11-11] 采购发票守卫（P51）。
    from meta.services.vendor_invoice_guard_interceptor import VendorInvoiceGuardInterceptor
    bo_framework.register_interceptor(VendorInvoiceGuardInterceptor())
    # [INTERNAL_ISO P2-3 2026-11-20] 内部购销守卫（P50）。
    from meta.services.internal_iso_guard_interceptor import InternalIsoGuardInterceptor
    bo_framework.register_interceptor(InternalIsoGuardInterceptor())
    # [RECEIPT 2026-11-01] 收货单守卫（P52）。
    from meta.services.receipt_guard_interceptor import ReceiptGuardInterceptor
    bo_framework.register_interceptor(ReceiptGuardInterceptor())
    # [TRANSFER_ORDER 2026-11-02] 调拨单守卫（P53）。
    from meta.services.transfer_order_guard_interceptor import TransferOrderGuardInterceptor
    bo_framework.register_interceptor(TransferOrderGuardInterceptor())
    # [WO-CLOSURE 2026-11-28] 工单生命周期入口守卫（P53）。
    from meta.core.interceptors.work_order_lifecycle_guard_interceptor import (
        WorkOrderLifecycleGuardInterceptor,
    )
    bo_framework.register_interceptor(WorkOrderLifecycleGuardInterceptor())
    # [ROUTING P4b 2026-11-02] 作业定义守卫（P54）。
    from meta.services.work_definition_guard_interceptor import WorkDefinitionGuardInterceptor
    bo_framework.register_interceptor(WorkDefinitionGuardInterceptor())
    # [ROUTING P4b 2026-11-02] 过程指令守卫（P55）。
    from meta.services.process_instruction_guard_interceptor import ProcessInstructionGuardInterceptor
    bo_framework.register_interceptor(ProcessInstructionGuardInterceptor())
    # [MES PE-M3 2026-12-18] 工单工序工艺快照（P56）。
    from meta.services.production_reporting_definition_snapshot import ProductionSnapshotInterceptor
    bo_framework.register_interceptor(ProductionSnapshotInterceptor())
    # [ROUTING P4c 2026-11-03] 批次守卫（P56）。
    from meta.services.batch_guard_interceptor import BatchGuardInterceptor
    bo_framework.register_interceptor(BatchGuardInterceptor())
    # [ROUTING P5 2026-11-03] 作业定义序列守卫（P57）。
    from meta.services.work_definition_sequence_guard_interceptor import (
        WorkDefinitionSequenceGuardInterceptor,
    )
    bo_framework.register_interceptor(WorkDefinitionSequenceGuardInterceptor())
    # [ROUTING P5 2026-11-03] 批次选择策略守卫（P58）。
    from meta.services.batch_selection_policy_guard_interceptor import (
        BatchSelectionPolicyGuardInterceptor,
    )
    bo_framework.register_interceptor(BatchSelectionPolicyGuardInterceptor())
    # [SERIAL P6a 2026-11-03] 序列号守卫（P59）。
    from meta.services.serial_number_guard_interceptor import (
        SerialNumberGuardInterceptor,
    )
    bo_framework.register_interceptor(SerialNumberGuardInterceptor())
    # [SERIAL P6a 2026-11-03] 单据序列号守卫（P60）：priority=50，
    #   必须早于 shipment_guard(51) / receipt_guard(52)。
    from meta.services.serial_tracking_guard_interceptor import (
        SerialTrackingGuardInterceptor,
    )
    bo_framework.register_interceptor(SerialTrackingGuardInterceptor())
    # [INV-4 2026-11-03] 库存调整单守卫（P58）。
    from meta.services.inventory_adjustment_guard_interceptor import InventoryAdjustmentGuardInterceptor
    bo_framework.register_interceptor(InventoryAdjustmentGuardInterceptor())
    # [INV-4 2026-11-03] 库存盘点单守卫（P59）。
    from meta.services.inventory_count_guard_interceptor import InventoryCountGuardInterceptor
    bo_framework.register_interceptor(InventoryCountGuardInterceptor())
    # [INV-2 2026-11-04] 库存预留守卫（P60）。
    from meta.services.inventory_reservation_guard_interceptor import InventoryReservationGuardInterceptor
    bo_framework.register_interceptor(InventoryReservationGuardInterceptor())
    # [DEMAND_ENTRY 2026-10-31] 需求入口守卫（M1）。
    from meta.services.demand_entry_guard_interceptor import DemandEntryGuardInterceptor
    bo_framework.register_interceptor(DemandEntryGuardInterceptor())
    # [HCM-SELF-SERVICE 2026-12-09] 员工自助：审批通过后同事务履约（T4）。
    from meta.services.self_service_fulfill_interceptor import (
        SelfServiceFulfillInterceptor,
    )
    bo_framework.register_interceptor(SelfServiceFulfillInterceptor())
    # [BO-PLATFORM 2026-11-06] 行语义通用守卫（P54）。
    from meta.core.interceptors.line_guard_interceptor import LineGuardInterceptor
    bo_framework.register_interceptor(LineGuardInterceptor())
    # [PURCHASE_ORDER 2026-11-01] 采购订单守卫（P50）。
    from meta.services.purchase_order_guard_interceptor import PurchaseOrderGuardInterceptor
    bo_framework.register_interceptor(PurchaseOrderGuardInterceptor())
    # [CONSIGNMENT 2026-11-20] 供应商寄售守卫（P49，早于采购订单守卫）。
    from meta.services.consignment_guard_interceptor import ConsignmentGuardInterceptor
    bo_framework.register_interceptor(ConsignmentGuardInterceptor())
    # [C5 2026-11-21] 声明式守卫（P48，早于供应商寄售）。
    from meta.core.interceptors.declarative_guard_interceptor import DeclarativeGuardInterceptor
    bo_framework.register_interceptor(DeclarativeGuardInterceptor())
    # [G15 2026-11-04] 项目任务执行守卫（P51）。
    from meta.services.project_task_guard_interceptor import ProjectTaskGuardInterceptor
    bo_framework.register_interceptor(ProjectTaskGuardInterceptor())
    # [DOCUMENT_TYPE 2026-11-01] 单据类型守卫（T-D20，平台层）。
    from meta.core.interceptors.document_type_guard_interceptor import DocumentTypeGuardInterceptor
    bo_framework.register_interceptor(DocumentTypeGuardInterceptor())
    # [SALES_ORDER 2026-10-25] 客户销售组织守卫（P49）。
    from meta.services.customer_sales_org_guard_interceptor import CustomerSalesOrgGuardInterceptor
    bo_framework.register_interceptor(CustomerSalesOrgGuardInterceptor())
    # [TERRITORY 2026-10-25] 区域守卫（P50）。
    from meta.services.territory_guard_interceptor import TerritoryGuardInterceptor
    bo_framework.register_interceptor(TerritoryGuardInterceptor())
    # [F3 2026-10-20] 镜像行守卫（P43）+ [FR-005 2026-12-01] 客商档案守卫（P44）。
    #   [模块门控] party 轴在 BIP 应用架构管理部署下不适用。
    from meta.core.consistency_guard import ComputedFieldHandler
    if is_module_enabled('party'):
        from meta.services.party_relation_guard_interceptor import PartyRelationGuardInterceptor
        bo_framework.register_interceptor(PartyRelationGuardInterceptor())
        # [MD-IDR 2026-12-22] 账户 relation_id 守卫改由 customer_account/vendor_account
        #   YAML guards（relation_target_exists + role_constraint）声明，由
        #   DeclarativeGuardInterceptor 统一执行；不再注册对象专属拦截器 wiring。
        # [供应商生命周期 P0 2026-12-05] 阶段 / 投影写保护（P46）：
        #   lifecycle_stage + 审计字段仅动作可写；customer 恒 NULL；
        #   新建 vendor 关系不得直落 blacklisted/exited。
        from meta.services.supplier_lifecycle_guard_interceptor import SupplierLifecycleGuardInterceptor
        bo_framework.register_interceptor(SupplierLifecycleGuardInterceptor())
        # [供应商品类 2026-12-05] 品类树写保护（P46）+ path 派生：
        #   code 不可变 / status 仅动作可写 / 成环与深度校验 / 父变更重建子树。
        from meta.services.supplier_category_guard_interceptor import SupplierCategoryGuardInterceptor
        bo_framework.register_interceptor(SupplierCategoryGuardInterceptor())
        from meta.services.supplier_category_service import SupplierCategoryService
        ComputedFieldHandler.register_hook(
            'supplier_category', SupplierCategoryService.derive_path)
        # [供应商品类 W2 2026-12-05] ASL 写保护（P46）：
        #   status/有效期/审批人仅动作可写；创建走统一校验；删除限未生效态。
        from meta.services.vendor_category_guard_interceptor import VendorCategoryGuardInterceptor
        bo_framework.register_interceptor(VendorCategoryGuardInterceptor())
        # [internal_mark 派生 2026-10-22] 落 ComputedFieldHandler：
        #   覆盖 bo_api / manage_api / Excel 导入三条写路径。
        from meta.services.party_relation_guard_service import derive_internal_mark_hook
        ComputedFieldHandler.register_hook('party_relation', derive_internal_mark_hook)
    # [formatted_address 派生 2026-10-23] 地址全文拼接，同样落 ComputedFieldHandler。
    from meta.services.address_derive_service import derive_formatted_address_hook
    ComputedFieldHandler.register_hook('address', derive_formatted_address_hook)
    # [piece_rate 创建期派生 2026-12-11] 覆盖 API 创建 / Excel 导入：origin_key 幂等键
    #   与 amount 快照金额均由服务端派生，前端/模板传入的值一律忽略。
    from meta.services.piece_rate_service import derive_on_create_hook
    ComputedFieldHandler.register_create_hook(
        'piece_rate_record', derive_on_create_hook)
    # [CRM P0 2026-12-04] 客户经营守卫（P62）：主联系人唯一 / 商机阶段与终态 /
    #   商机行金额重算 / 活动关联与时间。对象级短路，非 CRM 对象零开销。
    from meta.services.crm_guard_interceptors import register_crm_guard_interceptors
    register_crm_guard_interceptors(bo_framework)
    # [REBATE 2026-12-05] 返利单据守卫（P62）：posted/closed/reversed 只读；
    #   审批状态与单据状态仅动作端点可改。
    from meta.services.rebate_guard_interceptors import register_rebate_guard_interceptors
    register_rebate_guard_interceptors(bo_framework)

    _REGISTERED_FRAMEWORKS.add(bo_framework)


def _resolve_bo_framework(bo_framework):
    if bo_framework is not None:
        return bo_framework
    from meta.core.bo_framework import bo_framework as _bf
    return _bf


def register_org_scope_interceptor(bo_framework=None) -> None:
    """[跨层收敛 B5 2026-12-03] 组织边界拦截器（P35 之后、FieldPolicy 之前）。

    启动顺序敏感：两条启动路径都必须在其原位调用本函数。
    """
    bo_framework = _resolve_bo_framework(bo_framework)
    from meta.services.org_scope_interceptor import OrgScopeInterceptor
    bo_framework.register_interceptor(OrgScopeInterceptor())


def register_org_party_mirror_interceptor(bo_framework=None) -> None:
    """org → party 镜像拦截器（Persistence 之后；`party` 模块门控）。"""
    bo_framework = _resolve_bo_framework(bo_framework)
    from meta.core.platform_modules import is_module_enabled
    if not is_module_enabled('party'):
        return
    from meta.services.org_party_mirror_interceptor import OrgPartyMirrorInterceptor
    bo_framework.register_interceptor(OrgPartyMirrorInterceptor())


def register_org_classification_guard(bo_framework=None) -> None:
    """[OD-P1] 组织分类字段直写守卫（唯一写手 OrgClassificationService）。"""
    bo_framework = _resolve_bo_framework(bo_framework)
    from meta.services.org_classification_interceptor import (
        OrgClassificationGuardInterceptor,
    )
    bo_framework.register_interceptor(OrgClassificationGuardInterceptor())


def register_org_adjustment_guard(bo_framework=None) -> None:
    """[OD-P3] 组织版本化字段直写守卫（开关 ORG_ADJUSTMENT_ENFORCED）。"""
    bo_framework = _resolve_bo_framework(bo_framework)
    from meta.services.org_adjustment_interceptor import (
        OrgAdjustmentWriteGuardInterceptor,
    )
    bo_framework.register_interceptor(OrgAdjustmentWriteGuardInterceptor())


def register_org_projection_guard(bo_framework=None) -> None:
    """[OD-P4] 岗位汇报线/组织负责人旧投影列直写守卫（开关 ORG_PROJECTION_ENFORCED）。"""
    bo_framework = _resolve_bo_framework(bo_framework)
    from meta.services.org_projection_guard_interceptor import (
        OrgProjectionGuardInterceptor,
    )
    bo_framework.register_interceptor(OrgProjectionGuardInterceptor())


def register_org_masterdata_guard(bo_framework=None) -> None:
    """[OD-P2/P4] 层级定义/角色分派通用 CRUD 写守卫（写入口仅 service）。"""
    bo_framework = _resolve_bo_framework(bo_framework)
    from meta.services.org_masterdata_write_guard_interceptor import (
        OrgMasterDataWriteGuardInterceptor,
    )
    bo_framework.register_interceptor(OrgMasterDataWriteGuardInterceptor())


def register_master_data_change_interceptor(bo_framework=None) -> None:
    """主数据关键字段变更事件拦截器（ChangeEvent 之后）。"""
    bo_framework = _resolve_bo_framework(bo_framework)
    from meta.services.master_data_change_interceptor import MasterDataChangeInterceptor
    bo_framework.register_interceptor(MasterDataChangeInterceptor())


def register_extension_ports() -> None:
    """L0 → L1/L4 扩展端口（B5 2026-12-03）：通知/组织/修订等按需延迟解析。"""
    from meta.services import (
        approval_handlers,
        change_notification_service,
        change_request_service,
        default_resolvers,  # noqa: F401 - L0 manage_service 批量默认值的来源注册
        delivery_change_service,
        notification_template_service,
        revision_service,
        state_rule_meta,
        subcontract_service,
    )
    from meta.services import message_recorder as _message_recorder
    from meta.services import quality_decision, quality_gate_service
    from meta.services.approval_task_service import ApprovalTaskService
    from meta.services.document_approval_decision import withdraw_approval
    from meta.services.document_approval_service import DocumentApprovalResolver
    from meta.services.line_type_service import get_line_type_resolver
    from meta.services.notification_task_bridge import NotificationTaskBridge
    from meta.services.org_scope_service import OrgScopeService
    from meta.services.org_service import OrgService
    from meta.services.revision_guard import RevisionGuard
    from meta.services.rule_hold_service import RuleHoldService

    register_hook('approval.handlers', approval_handlers, replace=True)
    register_hook('approval.task_service', ApprovalTaskService, replace=True)
    register_hook('change.notification_service', change_notification_service,
                  replace=True)
    register_hook(
        'computation.received_net_qty_by_operation',
        subcontract_service.SubcontractService.received_net_qty_by_operation,
        replace=True,
    )
    register_hook('notification.task_bridge', NotificationTaskBridge,
                  replace=True)
    register_hook('notification.template_service', notification_template_service,
                  replace=True)
    register_hook('message.recorder', _message_recorder, replace=True)
    register_hook('org.service', OrgService, replace=True)
    register_hook('org.scope_service', OrgScopeService, replace=True)
    register_hook('quality.decision', quality_decision, replace=True)
    register_hook('quality.gate_service', quality_gate_service, replace=True)
    register_hook('revision.service', revision_service, replace=True)
    register_hook('revision.guard', RevisionGuard, replace=True)
    register_hook('change.request_service', change_request_service,
                  replace=True)
    register_hook('delivery.change_service', delivery_change_service,
                  replace=True)
    register_hook('rule.hold_service', RuleHoldService, replace=True)
    register_hook('document_approval.service', DocumentApprovalResolver,
                  replace=True)
    register_hook('document_approval.decision', withdraw_approval, replace=True)
    register_hook('line_type.resolver', get_line_type_resolver, replace=True)
    register_hook('subcontract.module', subcontract_service, replace=True)
    register_hook('state.rule_meta', state_rule_meta, replace=True)


register_inventory_ports()
register_work_asset_ports()
register_event_subscriptions()
register_orchestration_ports()
register_pdp_ports()
register_manage_ports()
register_extension_ports()
