# -*- coding: utf-8 -*-
import os
import logging

from flask import Flask
from meta.core.datasource import get_data_source
from meta.core.models import registry
from meta.core.table_name_validator import invalidate_cache as invalidate_table_cache
from meta.core.startup_checks import run_startup_checks
from meta.core.db_path import get_meta_db_path

logger = logging.getLogger(__name__)


class ApplicationBuilder:
    """
    Application builder for ArchWorkspace.

    Provides a fluent API to construct the Flask application step by step,
    replacing the monolithic create_app() function.

    Usage:
        app = ApplicationBuilder()
            .with_data_source(db_path)
            .with_yaml_schemas()
            .with_services()
            .with_interceptors()
            .with_blueprints()
            .build()
    """

    def __init__(self, db_path=None):
        self._db_path = db_path or _default_db_path()
        self._data_source = None
        self._app = None
        # [FR-5.3-5.7] 显式启用标志（默认关闭，需通过 with_* 启用）
        self._enable_preflight = False
        self._enable_telemetry = False
        self._enable_auth_init = False
        self._enable_menu_init = False

    def with_data_source(self, db_path=None) -> 'ApplicationBuilder':
        path = db_path or self._db_path
        self._data_source = get_data_source("sqlite", database=path)
        logger.info("[AppBuilder] Data source initialized")
        return self

    def with_yaml_schemas(self, schema_dir=None) -> 'ApplicationBuilder':
        from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
        from meta.services.view_config_service import view_config_service

        sdir = schema_dir or get_yaml_schema_dir()
        register_from_directory(sdir)
        view_config_service.invalidate_cache()
        invalidate_table_cache()
        logger.info(f"[AppBuilder] YAML schemas loaded from: {sdir}")
        return self

    def with_auto_schema(self, data_source=None) -> 'ApplicationBuilder':
        """[M7.4 2026-06-05] 自动从 DB 扫描表结构 → 生成 BODefinition dict（仅 introspect，不注册）。

        提取自 server.py 启动流程，封装在 AppBuilder 中。

        用法：
            builder.with_auto_schema()  # 默认用 bo_framework._data_source
            builder.with_auto_schema(my_data_source)
        """
        from meta.core.schema_introspector import (
            get_schema_introspector, SchemaIntrospector,
        )
        from meta.services.view_config_service import view_config_service

        introspector = get_schema_introspector() if data_source is None else SchemaIntrospector(data_source)
        tables = introspector.list_tables()
        introspected = 0
        failed = 0
        for table in tables:
            try:
                bd = introspector.introspect(table)
                introspected += 1
                logger.debug(
                    f"[AppBuilder.M7.4] introspect {table}: "
                    f"{len(bd.get('fields', []))} fields, {len(bd.get('associations', []))} FKs"
                )
            except Exception as e:
                failed += 1
                logger.warning(f"[AppBuilder.M7.4] introspect {table} failed: {e}")
        view_config_service.invalidate_cache()
        logger.info(f"[AppBuilder.M7.4] introspected {introspected}/{len(tables)} tables ({failed} failed)")
        return self

    # ==================== [FR-5.3-FR-5.7] AppBuilder 补全方法 ====================

    def with_preflight_checks(self) -> 'ApplicationBuilder':
        """[FR-5.3] 启动前数据库健康检查（DB integrity + size）

        实际执行在 build() 链中。当前仅记录 enable 标志。
        """
        self._enable_preflight = True
        logger.info("[AppBuilder] Preflight checks enabled")
        return self

    def with_telemetry(self) -> 'ApplicationBuilder':
        """[FR-5.4 / M14 v1.0.0] 安装遥测追踪器到所有拦截器

        实际执行在 build() 链中。当前仅记录 enable 标志。
        """
        self._enable_telemetry = True
        logger.info("[AppBuilder] Telemetry tracer enabled")
        return self

    def with_auth_init(self) -> 'ApplicationBuilder':
        """[FR-5.5] 初始化认证系统（创建表 + 种子数据 + 系统管理员迁移）

        实际执行在 build() 链中。当前仅记录 enable 标志。
        """
        self._enable_auth_init = True
        logger.info("[AppBuilder] Auth init enabled")
        return self

    def with_menu_init(self) -> 'ApplicationBuilder':
        """[FR-5.6] 初始化菜单权限（创建表 + 种子数据）

        实际执行在 build() 链中。当前仅记录 enable 标志。
        """
        self._enable_menu_init = True
        logger.info("[AppBuilder] Menu init enabled")
        return self

    def with_bo_actions(self) -> 'ApplicationBuilder':
        """[FR-5.7] 注册所有 19 个 BO Action handler

        提取自 server.py L679-1067，避免 server.py 过于庞大。
        立即执行（不延迟到 build），因为 Action 注册是模块级操作。
        """
        from meta.services.bo_action_registrations import register_all_bo_actions
        from meta.services.fulfillment_action_registrations import (
            register_fulfillment_actions,
        )
        from meta.core.bo_action_registry import bo_action_registry
        register_all_bo_actions(bo_action_registry)
        register_fulfillment_actions(bo_action_registry)
        logger.info(f"[AppBuilder] BO actions registered: {len(bo_action_registry.list_ids())}")
        return self

    def with_m8(self) -> 'ApplicationBuilder':
        """[M8 2026-06-06] 启用消费侧 6 个 P0 能力。

        包含：
        - VP-1 ValueHelp
        - VP-2 Nested DSL
        - VP-3 Aggregate
        - VP-4 Reverse Expand
        - VP-5 ETag middleware
        - VP-6 Custom Order (parse_ordering in m8_utils)

        用法：
            builder.with_m8()
        """
        from meta.api.m8_api import register_m8_blueprints
        from meta.core.etag_middleware import init_etag_middleware

        if self._app is None:
            self._app = self._create_app()
        # 注册 blueprint
        register_m8_blueprints(self._app)
        # 注册 ETag middleware
        init_etag_middleware(self._app)
        logger.info('[AppBuilder.M8] M8 consumer-side capabilities enabled')
        return self

    def with_services(self) -> 'ApplicationBuilder':
        ds = self._data_source
        db_path = self._db_path

        _init_service(ds, 'manage', 'init_manage_services')
        _init_service(ds, 'auth', 'init_auth_services')
        _init_service(ds, 'user', 'init_user_services')
        # [Spec16 Plan D 2026-09-02] 'role' + 'user_group' 旧 service 初始化已废弃 (PermissionSet/Org 服务覆盖)
        _init_service(ds, 'data_perm', 'init_data_perm_services')
        _init_service(ds, 'enum', 'init_enum_services', db_path)
        _init_service(ds, 'identity', 'init_identity_services')
        _init_service(ds, 'association', 'init_association_services')
        from meta.core.standard_action_loader import StandardActionLoader
        schemas_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'schemas')
        actions = StandardActionLoader.load(schemas_dir)
        logger.info(f"[AppBuilder] 标准动作已加载: {len(actions)} 个")
        _init_service(ds, 'change_notification', 'init_change_notification_tables')

        _init_database_service(ds)
        _init_audit_service(ds, db_path)

        logger.info("[AppBuilder] All services initialized")
        return self

    def with_interceptors(self) -> 'ApplicationBuilder':
        ds = self._data_source

        from meta.core.bo_framework import bo_framework
        from meta.core.interceptors.context_interceptor import ContextInterceptor
        from meta.core.interceptors.persistence_interceptor import PersistenceInterceptor
        from meta.core.interceptors.audit_interceptor import AuditInterceptor
        from meta.core.interceptors.lock_interceptor import LockInterceptor
        from meta.core.interceptors.cascade_interceptor import CascadeInterceptor
        from meta.core.interceptors.query_interceptor import QueryInterceptor
        from meta.core.interceptors.data_permission_interceptor import DataPermissionInterceptor
        from meta.core.interceptors.tenant_isolation_interceptor import TenantIsolationInterceptor
        from meta.core.interceptors.permission_interceptor import PermissionInterceptor
        from meta.core.interceptors.owner_permission_interceptor import OwnerAutoPermissionInterceptor
        from meta.core.interceptors.owner_chain_interceptor import OwnerChainInterceptor
        from meta.core.interceptors.write_scope_interceptor import WriteScopeInterceptor
        from meta.core.interceptors.hierarchy_validation_interceptor import HierarchyValidationInterceptor
        from meta.core.interceptors.enum_protection_interceptor import EnumProtectionInterceptor
        from meta.core.interceptors.field_policy_interceptor import FieldPolicyInterceptor
        from meta.core.interceptors.version_context_interceptor import VersionContextInterceptor
        from meta.core.interceptors.key_template_interceptor import KeyTemplateInterceptor
        from meta.core.interceptors.association_interceptor import AssociationInterceptor
        from meta.core.interceptors.business_log_interceptor import BusinessLogInterceptor
        from meta.core.interceptors.security_log_interceptor import SecurityLogInterceptor
        from meta.core.interceptors.operation_log_interceptor import OperationLogInterceptor
        from meta.core.key_template_engine import KeyTemplateEngine

        bo_framework._data_source = ds
        bo_framework.register_interceptor(ContextInterceptor())
        # [租户模型 P2] P10：查询硬租户谓词 / 写入强制归属，早于 DataPermission(P30)
        bo_framework.register_interceptor(TenantIsolationInterceptor())
        bo_framework.register_interceptor(VersionContextInterceptor())
        # [V1.1.8] OwnerChainInterceptor (P25) 在 PermissionInterceptor (P30) 之前
        #   owner chain 命中 -> 跳过 functional perm 检查
        bo_framework.register_interceptor(OwnerChainInterceptor())
        # [PermissionInterceptor 注册补齐 2026-06-07]
        # PermissionInterceptor(P30) 与 server.py 对齐：先功能权限校验，再数据权限过滤
        bo_framework.register_interceptor(PermissionInterceptor())
        # [Spec 22 FR-004 2026-09-13] state_transition action_ref 校验拦截器
        # priority=31，在 PermissionInterceptor 之后立即执行
        from meta.core.interceptors.action_permission_interceptor import ActionPermissionInterceptor
        bo_framework.register_interceptor(ActionPermissionInterceptor())
        # [V1.1.8] WriteScopeInterceptor (P35) 在 PermissionInterceptor 之后
        bo_framework.register_interceptor(WriteScopeInterceptor())
        bo_framework.register_interceptor(DataPermissionInterceptor())
        # [Spec 24 T3/T4 2026-11-06] 业务对象组织边界（读过滤 + 写校验，三态开关默认 off）
        from meta.core.interceptors.org_scope_interceptor import OrgScopeInterceptor
        bo_framework.register_interceptor(OrgScopeInterceptor())
        bo_framework.register_interceptor(FieldPolicyInterceptor())
        from meta.core.interceptors.constraint_validation_interceptor import ConstraintValidationInterceptor
        bo_framework.register_interceptor(ConstraintValidationInterceptor())
        # [UOM 2026-10-24] 单位换算跨对象守卫（V2/V4/V5/V7/V8）：
        #   换算行写入、物料改基本单位、单位停用三处入口共用一套判定。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.uom_conversion_guard_interceptor import UomConversionGuardInterceptor
        bo_framework.register_interceptor(UomConversionGuardInterceptor())
        # [SOURCING 2026-10-24] 供应来源写前守卫（P43）：来源行类型—引用 / 职能 /
        #   rank 分摊合计、分配作用域与 specificity_rank、策略启用态唯一、规则启用须有行。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.sourcing_guard_interceptor import SourcingGuardInterceptor
        bo_framework.register_interceptor(SourcingGuardInterceptor())
        # [S7 2026-11-21] 跨实例悬空引用写前守卫（P43）：对象声明
        #   doc_flow.require_resolved_refs 且动作为 transitions[].action 时，
        #   source_doc_no 指向的 uid 必须能在本实例解析。与 server.py 同位登记。
        from meta.core.interceptors.collab_ref_guard_interceptor import CollabRefGuardInterceptor
        bo_framework.register_interceptor(CollabRefGuardInterceptor())
        # [CURRENCY 2026-10-24] 汇率单向存储守卫（R1/R2/R3）：自反、同日镜像行、双币种启用。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.currency_rate_guard_interceptor import CurrencyRateGuardInterceptor
        bo_framework.register_interceptor(CurrencyRateGuardInterceptor())
        # [PAYMENT_TERM 2026-10-25] 付款条件分期守卫（G1 上限 / G3 / G4）：折扣成对、
        #   折扣早于到期、占比合计不超 100。与 server.py create_app() 同位登记 ——
        #   两条启动路径缺一会静默失效。
        from meta.core.interceptors.payment_term_guard_interceptor import PaymentTermGuardInterceptor
        bo_framework.register_interceptor(PaymentTermGuardInterceptor())
        # [SALES_CONF 2026-10-25] 销售配置守卫（P46）：控制参数定义/取值、行类型确定
        #   的一致性与唯一性；删除时扫描 ref 型参数的悬空引用。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.sales_config_guard_interceptor import SalesConfigGuardInterceptor
        bo_framework.register_interceptor(SalesConfigGuardInterceptor())
        # [TYPE_DEF 2026-10-25] 类型字典守卫（P47）：header/line 层级与字段适用（I1–I3）、
        #   默认行类型同归属且 level=line（I4）、归属对象/层级不可变（I6）。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.type_definition_guard_interceptor import TypeDefinitionGuardInterceptor
        bo_framework.register_interceptor(TypeDefinitionGuardInterceptor())
        # [TAX 2026-10-25] 税务守卫（P46）：税码 C1/C2、税率区间 G1–G4、税号 G5/G6。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.tax_guard_interceptor import TaxGuardInterceptor
        bo_framework.register_interceptor(TaxGuardInterceptor())
        # [ATTRIBUTE] 属性字典守卫（P45）：扩展准入的五道否决项与租户命名空间。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.attribute_guard_interceptor import AttributeGuardInterceptor
        bo_framework.register_interceptor(AttributeGuardInterceptor())
        # [ITEM_STRUCTURE 2026-10-25] 物料结构守卫（P46）：生效版本唯一性（S1）、
        #   结构行自引用/成环（R1）、用量互斥（R3）、可选数量区间（R5）、默认选中（R6）、
        #   角色矩阵（R7）、替代组锚点（R8）。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.item_structure_guard_interceptor import ItemStructureGuardInterceptor
        bo_framework.register_interceptor(ItemStructureGuardInterceptor())
        # [CONFIG_RULE 2026-10-25] 配置规则守卫（P47）：模型专属（R9）、目标列互斥（R8）、
        #   规则作用域（R16）与六种规则形状。
        from meta.core.interceptors.config_rule_guard_interceptor import ConfigRuleGuardInterceptor
        bo_framework.register_interceptor(ConfigRuleGuardInterceptor())
        # [CONFIG_RESULT 2026-10-25] 配置结果层守卫（P48）：实例状态锁（R10）、
        #   hash 不可改（R11）、明细只在 draft 可编辑、组件键形态与父键存在性。
        from meta.core.interceptors.configuration_guard_interceptor import ConfigurationGuardInterceptor
        bo_framework.register_interceptor(ConfigurationGuardInterceptor())
        # [SALES_ORDER 2026-10-25] 销售订单守卫（P49）：抬头/行的 W0-R1~R10 写前校验，
        #   以及行写入后的金额重算与抬头汇总回写（W0-R7/R11/R12）。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.sales_order_guard_interceptor import SalesOrderGuardInterceptor
        bo_framework.register_interceptor(SalesOrderGuardInterceptor())
        # [SALES_QUOTATION 2026-11-17] 销售报价单守卫（P47）：报价头 R-SQ-1/3/4/7/8/12/
        #   13/15/17、报价行 R-SQ-6/12、有效期惰性过期、提交审批与取价金额回写。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.sales_quotation_guard_interceptor import SalesQuotationGuardInterceptor
        bo_framework.register_interceptor(SalesQuotationGuardInterceptor())
        # [SALES_CONTRACT 2026-11-15] 销售合同守卫（P48）：合同头 C-R2/R3/R5/R6 与
        #   合同行 C-R7 / 非 draft 头禁改行、G-8 非 draft 拒删。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.sales_contract_guard_interceptor import SalesContractGuardInterceptor
        bo_framework.register_interceptor(SalesContractGuardInterceptor())
        # [CPQ T3 2026-12-02] 设备守卫（P50）：service_end 必须晚于 service_start。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.equipment_guard_interceptor import EquipmentGuardInterceptor
        bo_framework.register_interceptor(EquipmentGuardInterceptor())
        # [PURCHASE_CONTRACT 2026-11-16] 采购合同守卫（P48）：合同头 C-PC-*、合同行
        #   C-PC-7~15、订单侧 G-PC-1~14 合同释放；after 补建审批待办与释放边。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.purchase_contract_guard_interceptor import PurchaseContractGuardInterceptor
        bo_framework.register_interceptor(PurchaseContractGuardInterceptor())
        # [SUPPLIER_SOURCING 2026-11-21] 询价单守卫（P47）：禁止通用创建；仅 draft
        #   可改头/行/供应商；状态、编号、授标字段不可直改。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.supplier_negotiation_guard_interceptor import (
            SupplierNegotiationGuardInterceptor,
        )
        bo_framework.register_interceptor(SupplierNegotiationGuardInterceptor())
        # [SHIPMENT 2026-10-30] 交货单守卫（P51）：抬头状态迁移委托服务（计划行
        #   delivered_qty 回写 / 行级联）、行冗余列校验回填、删除保护；after 派生履约状态。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.shipment_guard_interceptor import ShipmentGuardInterceptor
        bo_framework.register_interceptor(ShipmentGuardInterceptor())
        # [BILLING S8-A 2026-11-09] 销售发票守卫（P51）：抬头创建取号、submit/post/
        #   cancel/reverse 迁移委托 customer_invoice_service（期次 / billed 回写 /
        #   doc_flow / billing_status 派生）、行来源与金额校验、期次严格只读（R-INV-22）。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.customer_invoice_guard_interceptor import CustomerInvoiceGuardInterceptor
        bo_framework.register_interceptor(CustomerInvoiceGuardInterceptor())
        # [VENDOR_INVOICE W5 2026-11-11] 采购发票守卫（P51）：抬头创建/删除与状态迁移
        #   接线（submit/post/cancel 委托 vendor_invoice_match_service，写 doc_flow 边
        #   与匹配结果）、行写入仅限草稿父单；红冲链未实现时显式拒绝。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.vendor_invoice_guard_interceptor import VendorInvoiceGuardInterceptor
        bo_framework.register_interceptor(VendorInvoiceGuardInterceptor())
        # [INTERNAL_ISO P2-3 2026-11-20] 内部购销守卫（P50）：发票行直发锚点
        #   （shipment_line_id）必须与同一行其他锚点落在同一 pair，跨 pair 拒绝。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.internal_iso_guard_interceptor import InternalIsoGuardInterceptor
        bo_framework.register_interceptor(InternalIsoGuardInterceptor())
        # [RECEIPT 2026-11-01] 收货单守卫（P52）：抬头创建归一化与取号、状态迁移委托
        #   receipt_service（计划行 received_qty / rejected_qty 回写、分配拆分、履约派生）、
        #   行冗余列校验回填、posted 后冻结（R-RC-0~R-RC-18）。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.receipt_guard_interceptor import ReceiptGuardInterceptor
        bo_framework.register_interceptor(ReceiptGuardInterceptor())
        # [TRANSFER_ORDER 2026-11-02] 调拨单守卫（P53）：抬头组织/法人/类型校验与
        #   派生字段回填、行类型/物料/单位/数量区间校验、终态保护（R-TO-0~R-TO-13）。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.transfer_order_guard_interceptor import TransferOrderGuardInterceptor
        bo_framework.register_interceptor(TransferOrderGuardInterceptor())
        # [WO-CLOSURE 2026-11-28] 工单生命周期入口守卫（P53）：通用更新禁止裸写
        #   Closed/Cancelled，必须走 /close 或 /cancel 领域命令。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.work_order_lifecycle_guard_interceptor import (
            WorkOrderLifecycleGuardInterceptor,
        )
        bo_framework.register_interceptor(WorkOrderLifecycleGuardInterceptor())
        # [ROUTING P4b 2026-11-02] 作业定义守卫（P54）：配方基准量 / 工序产出 /
        #   替代资源组写前校验，生效时逐工序校验替代包数量。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.work_definition_guard_interceptor import WorkDefinitionGuardInterceptor
        bo_framework.register_interceptor(WorkDefinitionGuardInterceptor())
        # [ROUTING P4b 2026-11-02] 过程指令守卫（P55）：text / parameter 双形态
        #   字段矩阵、numeric 区间与绑定资源类型。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.process_instruction_guard_interceptor import ProcessInstructionGuardInterceptor
        bo_framework.register_interceptor(ProcessInstructionGuardInterceptor())
        # [ROUTING P4c 2026-11-03] 批次守卫（P56）：身份 / 数量单位组 / 枚举 /
        #   冻结不可关闭 / 日期与效价 / 父批次无环 / 必填批次特性。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.batch_guard_interceptor import BatchGuardInterceptor
        bo_framework.register_interceptor(BatchGuardInterceptor())
        # [ROUTING P5 2026-11-03] 作业定义序列守卫（P57）：branch/return/parallel 图校验
        #   （G1–G11）与工序边界改号保护。与 server.py create_app() 同位登记。
        from meta.core.interceptors.work_definition_sequence_guard_interceptor import (
            WorkDefinitionSequenceGuardInterceptor,
        )
        bo_framework.register_interceptor(WorkDefinitionSequenceGuardInterceptor())
        # [ROUTING P5 2026-11-03] 批次选择策略守卫（P58）：rule_json v1 白名单、
        #   范围存在性与 active priority 唯一。与 server.py create_app() 同位登记。
        from meta.core.interceptors.batch_selection_policy_guard_interceptor import (
            BatchSelectionPolicyGuardInterceptor,
        )
        bo_framework.register_interceptor(BatchSelectionPolicyGuardInterceptor())
        # [SERIAL P6a 2026-11-03] 序列号守卫（P59）：主档唯一键 / 初始与流转状态 /
        #   scrapped 终态；物料序列号三开关一致性。与 server.py 同位登记。
        from meta.core.interceptors.serial_number_guard_interceptor import (
            SerialNumberGuardInterceptor,
        )
        bo_framework.register_interceptor(SerialNumberGuardInterceptor())
        # [SERIAL P6a 2026-11-03] 单据序列号守卫（P60）：收货 / 发运过账录号
        #   前置校验。priority=50，必须早于 shipment_guard(51) / receipt_guard(52)。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.serial_tracking_guard_interceptor import (
            SerialTrackingGuardInterceptor,
        )
        bo_framework.register_interceptor(SerialTrackingGuardInterceptor())
        # [INV-4 2026-11-03] 库存调整单守卫（P58）：创建取号/类型白名单、状态迁移委托服务、终态锁定、行仅草稿可编辑。
        from meta.core.interceptors.inventory_adjustment_guard_interceptor import InventoryAdjustmentGuardInterceptor
        bo_framework.register_interceptor(InventoryAdjustmentGuardInterceptor())
        # [INV-4 2026-11-03] 库存盘点单守卫（P59）：快照生成、实盘录入、容差提交、差异过账、冻结解除。
        from meta.core.interceptors.inventory_count_guard_interceptor import InventoryCountGuardInterceptor
        bo_framework.register_interceptor(InventoryCountGuardInterceptor())
        # [INV-2 2026-11-04] 库存预留守卫（P60）：创建委托服务取号/段解析/投影，
        #   更新只允许 status=cancelled 触发释放，段与数量列不可变。
        from meta.core.interceptors.inventory_reservation_guard_interceptor import InventoryReservationGuardInterceptor
        bo_framework.register_interceptor(InventoryReservationGuardInterceptor())
        # [DEMAND_ENTRY 2026-10-31] 需求入口守卫（M1）：提交取号、免审批直落、
        #   服务请求行 / 请购行的行级必填。与 server.py create_app() 同位登记 ——
        #   两条启动路径缺一会静默失效。
        from meta.core.interceptors.demand_entry_guard_interceptor import DemandEntryGuardInterceptor
        bo_framework.register_interceptor(DemandEntryGuardInterceptor())
        # [BO-PLATFORM 2026-11-06] 行语义通用守卫（P54）：同一单据行号唯一、
        #   实物行数量 > 0。白名单试点 service_request_line，其余对象零开销。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.line_guard_interceptor import LineGuardInterceptor
        bo_framework.register_interceptor(LineGuardInterceptor())
        # [PURCHASE_ORDER 2026-11-01] 采购订单守卫（P50）：抬头 / 行 / 计划行 / 需求分配的
        #   写前校验（R-PO-0~R-PO-18），以及行写入后的金额重算、采购取价、取消冲销。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.purchase_order_guard_interceptor import PurchaseOrderGuardInterceptor
        bo_framework.register_interceptor(PurchaseOrderGuardInterceptor())
        # [CONSIGNMENT 2026-11-20] 供应商寄售守卫（P49，早于采购订单守卫）：
        #   寄售头供应商 / 行物料白名单 / 消耗 Owner 一致性 / 发票结算锚点。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.consignment_guard_interceptor import ConsignmentGuardInterceptor
        bo_framework.register_interceptor(ConsignmentGuardInterceptor())
        # [C5 2026-11-21] 声明式守卫（P48，早于供应商寄售）：读取对象 YAML 的
        #   guards / states[*].guards 执行注册表实现（客户寄售 R2/R6/R8 已声明化）。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.declarative_guard_interceptor import DeclarativeGuardInterceptor
        bo_framework.register_interceptor(DeclarativeGuardInterceptor())
        # [G15 2026-11-04] 项目任务执行守卫（P51）：工单 G1-G5 项目归属与发布后锁定，
        #   项目任务删除 / 取消的 G9 引用检查。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.project_task_guard_interceptor import ProjectTaskGuardInterceptor
        bo_framework.register_interceptor(ProjectTaskGuardInterceptor())
        # [DOCUMENT_TYPE 2026-11-01] 单据类型守卫（T-D20，平台层）：对所有声明
        #   document_type_id 的业务单据头生效，新增单据只需引用 document_type_aspect。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.document_type_guard_interceptor import DocumentTypeGuardInterceptor
        bo_framework.register_interceptor(DocumentTypeGuardInterceptor())
        # [SALES_ORDER 2026-10-25] 客户销售组织守卫（P49）：W1-R11 销售职能校验。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.customer_sales_org_guard_interceptor import CustomerSalesOrgGuardInterceptor
        bo_framework.register_interceptor(CustomerSalesOrgGuardInterceptor())
        # [TERRITORY 2026-10-25] 区域守卫（P50）：区域树成环（R-TER-1）与
        #   销售员区域分配的区域启用态（R-TER-3）/ 有效期。
        #   与 server.py create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.territory_guard_interceptor import TerritoryGuardInterceptor
        bo_framework.register_interceptor(TerritoryGuardInterceptor())
        # [F3 2026-10-20] 镜像行守卫（P43）：party_relation 无序去重，紧随约束校验之后
        #   [模块门控] party 轴依赖 org 的 BU/LE 职能，BIP 应用架构管理部署设
        #   DISABLED_PLATFORM_MODULES=party 时不注册（与 server.py create_app 同步）。
        from meta.core.platform_modules import is_module_enabled
        if is_module_enabled('party'):
            from meta.core.interceptors.party_relation_guard_interceptor import PartyRelationGuardInterceptor
            bo_framework.register_interceptor(PartyRelationGuardInterceptor())
            # [FR-005 2026-12-01] 客商档案 relation_id 存在性 / 角色守卫（P44）：
            #   customer_account / vendor_account 写入前校验目标 party_relation。
            from meta.core.interceptors.party_account_guard_interceptor import PartyAccountGuardInterceptor
            bo_framework.register_interceptor(PartyAccountGuardInterceptor())
            # [internal_mark 派生 2026-10-22] 按对手侧 party 来源派生内外标记。
            #   落 ComputedFieldHandler（_do_create/_do_update 的写前钩子）而非拦截器：
            #   拦截器链只覆盖 bo_api 路径，manage_api 与 Excel 导入绕过拦截器链，
            #   但三条路径都汇聚到 ActionExecutor ⇒ 钩子才能一次覆盖且先于 required 校验。
            from meta.core.consistency_guard import ComputedFieldHandler
            from meta.services.party_relation_guard_service import derive_internal_mark_hook
            ComputedFieldHandler.register_hook('party_relation', derive_internal_mark_hook)
        # [formatted_address 派生 2026-10-23] 地址全文由 省/市/区/街道/门牌/邮编 拼接。
        #   与 internal_mark 同理落 ComputedFieldHandler：先于 required 校验，
        #   故派生值可满足必填；且覆盖 bo_api / manage_api / Excel 导入三条写路径。
        from meta.core.consistency_guard import ComputedFieldHandler
        from meta.services.address_derive_service import derive_formatted_address_hook
        ComputedFieldHandler.register_hook('address', derive_formatted_address_hook)
        bo_framework.register_interceptor(EnumProtectionInterceptor())
        bo_framework.register_interceptor(AssociationInterceptor())

        # [注册顺序修复 2026-06-07]
        # HierarchyValidationInterceptor(P45) 必须先于 KeyTemplateInterceptor(P45) 执行：
        # 先校验父级存在性 → 再生成 code，避免生成孤儿 code。
        bo_framework.register_interceptor(LockInterceptor())
        bo_framework.register_interceptor(HierarchyValidationInterceptor())

        _kt_engine = KeyTemplateEngine(ds)
        _kt_interceptor = KeyTemplateInterceptor(engine=_kt_engine)
        bo_framework.register_interceptor(_kt_interceptor)
        set_kt_engine(_kt_engine)
        bo_framework.register_interceptor(CascadeInterceptor())
        bo_framework.register_interceptor(QueryInterceptor())
        bo_framework.register_interceptor(AuditInterceptor())
        bo_framework.register_interceptor(BusinessLogInterceptor())
        bo_framework.register_interceptor(PersistenceInterceptor())
        # [2026-10-20] org → party 内部表示镜像（P94）：排队在 PersistenceInterceptor(P95)
        #   之后执行（after 钩子按 priority 降序），覆盖 org 更名 / 状态变更。
        #   与 server.py 的 create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        #   [模块门控] 同 P43。
        if is_module_enabled('party'):
            from meta.core.interceptors.org_party_mirror_interceptor import OrgPartyMirrorInterceptor
            bo_framework.register_interceptor(OrgPartyMirrorInterceptor())
        bo_framework.register_interceptor(SecurityLogInterceptor())
        bo_framework.register_interceptor(OwnerAutoPermissionInterceptor())
        # [消息平台 2026-11-14] 变更事件：CRUD 成功后写 change_events（fail-open）。
        #   priority 92 → after 钩子在 Persistence(95) 之后执行，保证数据已落盘。
        #   与 server.py 的 create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.change_event_interceptor import ChangeEventInterceptor
        bo_framework.register_interceptor(ChangeEventInterceptor())
        # [FR-006 2026-12-01] 主数据关键字段变更 → masterdata.changed.v1（P91）。
        from meta.core.interceptors.master_data_change_interceptor import MasterDataChangeInterceptor
        bo_framework.register_interceptor(MasterDataChangeInterceptor())
        bo_framework.register_interceptor(OperationLogInterceptor())

        logger.info("[AppBuilder] All interceptors registered")
        return self

    def with_menu_auto_gen(self) -> 'ApplicationBuilder':
        from meta.core.menu_auto_generator import menu_auto_generator
        menu_auto_generator.persist_to_db(self._data_source)
        logger.info("[AppBuilder] Menu auto-generation complete")
        return self

    def with_blueprints(self) -> 'ApplicationBuilder':
        app = self._app
        if app is None:
            raise RuntimeError("Flask app not created yet. Call _create_flask_app() first.")

        from meta.api.query_api import query_bp
        from meta.api.manage_api import manage_bp
        from meta.api.meta_api import meta_bp
        from meta.api.agent_api import agent_bp
        from meta.api.export_import_api import export_import_bp
        from meta.api.consignment_settlement_api import consignment_settlement_bp
        from meta.api.customer_consignment_api import customer_consignment_bp
        # [QUALITY 2026-11-22] 质量检验 P0：/api/v1/quality/inspections/*
        from meta.api.quality_inspection_api import quality_inspection_bp
        from meta.api.stats_api import stats_bp
        from meta.api.schema_api import schema_bp
        from meta.api.auth_api import auth_bp, session_bp
        from meta.api.user_api import user_bp
        # [Spec16 Plan D 2026-09-02] role_bp / role_dim_bp / user_group_bp 三个旧 Blueprint 模块已 GONE (dead import)
        # 这里删除 import 以避免引用不存在模块的 ImportError 风险
        from meta.api.data_permission_api import data_perm_bp
        from meta.api.permission_set_menu_api import permission_set_menu_bp
        from meta.api.permission_dimension_api import permission_dimension_bp, roles_bp, meta_bp as mgmt_meta_bp, ps_matrix_bp
        from meta.api.enum_api import enum_bp
        from meta.api.meta_enum_api import meta_enum_bp
        from meta.api.menu_permission_api import menu_permission_bp
        from meta.api.permission_bundle_api import permission_bundle_bp
        from meta.api.permission_audit_api import permission_audit_bp
        from meta.api.permission_sync_api import permission_sync_bp
        from meta.api.owner_transfer_api import owner_transfer_bp
        from meta.api.permission_rule_api import permission_rule_bp
        from meta.api.audit_api import audit_bp
        from meta.api.notification_api import notification_bp, init_notification_api
        from meta.api.database_api import database_bp
        from meta.api.filter_variant_api import filter_variant_bp
        from meta.api.identity_api import identity_bp
        from meta.api.association_api import association_bp
        from meta.api.bo_api import bo_bp, meta_v2_bp, role_v2_bp, permission_rule_v2_bp, permission_set_v2_bp
        from meta.api.value_help_api import value_help_bp
        from meta.api.special_routes_api import special_bp
        from meta.api.annotation_routes_api import annotation_bp
        # [附件平台 v269 2026-11-13] 平台级附件（内容 + 多态链接）。
        from meta.api.attachment_api import attachment_bp
        # [文档抽取 v430 2026-12-02] /api/v1/attachments/*/extractions + /api/v1/extractions/*。
        from meta.api.extraction_api import extraction_bp
        # [电子签署 v437 2026-12-03] /api/v1/signature_requests/* + /api/v1/signature_callbacks/*。
        from meta.api.signature_api import signature_bp
        # [打印平台 M4 2026-11-15] /api/print/*（与 server.py 同址）。
        from meta.api.print_api import print_bp
        from meta.api.audit_management_api import audit_mgmt_bp
        from meta.api.meta_utility_routes_api import meta_util_bp
        from meta.api.key_template_api import key_template_bp, set_engine as set_kt_engine
        from meta.api.test_api import test_bp
        from meta.api.overlap_api import overlap_bp
        from meta.api.permission_api import permission_bp
        from meta.api.intent_api import intent_bp
        from meta.api.bo_action_api import bo_action_bp
        from meta.api.db_admin_api import db_admin_bp
        from meta.api.task_api import task_api_bp
        from meta.api.pricing_api import pricing_bp
        from meta.api.configuration_api import configuration_bp
        from meta.api.allocation_api import allocation_bp
        from meta.api.sourcing_api import sourcing_bp
        from meta.api.supplier_sourcing_api import (
            requisition_sourcing_bp,
            supplier_sourcing_bp,
        )
        from meta.api.sales_order_expand_api import sales_order_expand_bp
        from meta.api.sales_order_pricing_api import sales_order_pricing_bp
        from meta.api.project_overview_api import project_overview_bp
        from meta.api.labor_api import labor_bp
        from meta.api.work_order_api import work_order_bp
        # [P6a-2 v218 2026-11-05] 包装容器作业台（扫码预检 / 封箱 / 批量封箱）。
        from meta.api.handling_unit_api import handling_unit_bp
        from meta.api.doc_flow_api import doc_flow_bp
        from meta.api.integration_api import integration_bp
        from meta.api.integration_module_api import (
            integration_module_bp, init_integration_module_api)
        # [MDM-P1 2026-11-22] 主数据治理只读端点（分发水位 / 导出）。
        from meta.api.master_data_api import master_data_bp
        from meta.api.engineering_change_api import engineering_change_bp
        from meta.api.inventory_aging_api import inventory_aging_bp
        # [待开票台账 M1 2026-11-29] 供应商待开票台账只读取数 + 模式漂移诊断。
        from meta.api.supplier_uninvoiced_api import supplier_uninvoiced_bp
        # [待开票台账 M5 2026-11-30] GR/IR 期间暂估批次只读 + 勾稽。
        from meta.api.grir_accrual_api import grir_accrual_bp
        # [返利域 W4 2026-12-02] 返利三张报表只读（业务量/应计/结算回放）。
        from meta.api.rebate_api import rebate_bp
        # [设备运行时 P1 2026-11-30] 只读看板 / KPI（停机台账聚合）。
        from meta.api.equipment_runtime_api import equipment_runtime_bp
        # [设备集成 P2 2026-11-30] 设备事件入站（连接级 HMAC + 幂等回执）。
        from meta.api.device_ingest_api import device_ingest_bp
        from meta.api.rule_center_api import rule_center_bp, rule_trace_bp
        from meta.api.approval_policy_api import approval_policy_bp
        from meta.api.amount_trace_api import amount_trace_bp
        from meta.api.rule_hold_api import rule_hold_bp
        from meta.api.schema_api import schema_dashboard_bp
        from meta.graphql import graphql_bp
        from telemetry import telemetry_bp

        app.register_blueprint(query_bp)
        app.register_blueprint(manage_bp)
        app.register_blueprint(meta_bp)
        app.register_blueprint(agent_bp)
        app.register_blueprint(export_import_bp)
        app.register_blueprint(consignment_settlement_bp)
        app.register_blueprint(customer_consignment_bp)
        app.register_blueprint(quality_inspection_bp)
        app.register_blueprint(stats_bp)
        app.register_blueprint(schema_bp)
        app.register_blueprint(auth_bp)
        app.register_blueprint(session_bp)
        app.register_blueprint(user_bp)
        # [Spec16 Plan D 2026-09-02] 删除 role_bp / role_dim_bp / user_group_bp 三个 dead register
        app.register_blueprint(data_perm_bp)
        app.register_blueprint(permission_set_menu_bp)
        app.register_blueprint(permission_dimension_bp)
        app.register_blueprint(roles_bp)  # /api/v1/roles/<id>/permission-rules (permission_dimension_api)
        app.register_blueprint(ps_matrix_bp)  # /api/v1/permission-sets/<id>/resource-action-matrix (GET+PUT)
        app.register_blueprint(mgmt_meta_bp)  # /api/v1/meta/*
        app.register_blueprint(enum_bp)
        app.register_blueprint(meta_enum_bp)  # /api/v2/meta/*（B2-1 统一枚举/矩阵 schema）
        app.register_blueprint(menu_permission_bp)
        app.register_blueprint(permission_bundle_bp)
        app.register_blueprint(permission_audit_bp)
        app.register_blueprint(permission_sync_bp)
        app.register_blueprint(owner_transfer_bp)
        app.register_blueprint(permission_rule_bp)
        app.register_blueprint(audit_bp, url_prefix='/api/v1/audit')
        app.register_blueprint(notification_bp)
        # [Spec 20 P1-b] 与 meta/server.py 同位补齐：通知模块需要数据源
        init_notification_api(self._data_source)
        app.register_blueprint(database_bp)
        app.register_blueprint(filter_variant_bp)
        app.register_blueprint(identity_bp)
        app.register_blueprint(association_bp)
        app.register_blueprint(bo_bp)
        app.register_blueprint(meta_v2_bp)
        app.register_blueprint(role_v2_bp)
        app.register_blueprint(permission_rule_v2_bp)
        app.register_blueprint(permission_set_v2_bp)  # [P13-T4] Permission Set API
        # [Phase 3 P3.1-P3.7 2026-07-25] 统一权限管理 API
        from meta.api.unified_permission_api import unified_permission_bp
        app.register_blueprint(unified_permission_bp)
        app.register_blueprint(value_help_bp)
        app.register_blueprint(special_bp)
        app.register_blueprint(annotation_bp)
        # [附件平台 v269 2026-11-13] /api/v1/attachments/* + /api/v1/attachment-links/*
        app.register_blueprint(attachment_bp)
        app.register_blueprint(extraction_bp)
        app.register_blueprint(signature_bp)
        # [打印平台 M4 2026-11-15] /api/print/*
        app.register_blueprint(print_bp)
        app.register_blueprint(audit_mgmt_bp)
        app.register_blueprint(meta_util_bp)
        app.register_blueprint(key_template_bp)
        app.register_blueprint(test_bp)
        app.register_blueprint(overlap_bp)
        app.register_blueprint(permission_bp)
        app.register_blueprint(intent_bp)
        app.register_blueprint(bo_action_bp)
        app.register_blueprint(db_admin_bp)
        app.register_blueprint(task_api_bp)
        app.register_blueprint(pricing_bp)
        # [配置域 P4 2026-10-25] 配置出价 / 复用 / 求解串接。
        app.register_blueprint(configuration_bp)
        # [分摊 IF-004 2026-10-07] 分摊是平台级能力（算法零业务耦合、
        #   留痕已拆出 allocation_results 独立表），故独立蓝图。
        app.register_blueprint(allocation_bp)
        # [SOURCING 2026-10-24] 供应来源求值 / 规则校验独立蓝图。
        app.register_blueprint(sourcing_bp)
        # [供应商寻源 2026-11-21] 谈判 / 报价 / 比价 / 授标命令端点。
        app.register_blueprint(supplier_sourcing_bp)
        # [请购转寻源 2026-11-21] 薄适配端点（/api/v2/requisitions/<id>/to-sourcing）。
        app.register_blueprint(requisition_sourcing_bp)
        # [销售订单 P1 2026-10-25] 行结构展开端点。
        app.register_blueprint(sales_order_expand_bp)
        # [销售订单 W1-A 2026-10-25] 重新取价端点。
        app.register_blueprint(sales_order_pricing_bp)
        # [项目 P1 2026-11-01] 项目 360 只读聚合端点。
        app.register_blueprint(project_overview_bp)
        # [项目 G14 2026-11-01] 工时回聚只读聚合端点（正式前缀 /api/v1/labor，
        #   同时保留 spec 中的 /api/labor 无版本别名）。
        app.register_blueprint(labor_bp)
        app.register_blueprint(labor_bp, url_prefix='/api/labor',
                               name='labor_compat')
        # [项目 G13 2026-11-02] 工单开始作业（New → In Progress + 执行 tasks 桥接）。
        app.register_blueprint(work_order_bp)
        # [P6a-2 v218 2026-11-05] 包装容器作业台。
        app.register_blueprint(handling_unit_bp)
        # [项目 G4 2026-11-03] 工程变更单（diff 预览 / 提交 / 批准 / 应用 / 影响预览）。
        app.register_blueprint(engineering_change_bp)
        # [P8 2026-11-06] 库存库龄只读报表/明细（薄路由，不新增 View BO）。
        app.register_blueprint(inventory_aging_bp)
        # [待开票台账 M1 2026-11-29] /api/supplier_uninvoiced/*（只读，视图为唯一算术真源）。
        app.register_blueprint(supplier_uninvoiced_bp)
        # [待开票台账 M5 2026-11-30] /api/v2/grir-accrual/*（批次只读 + 视图勾稽）。
        app.register_blueprint(grir_accrual_bp)
        # [返利域 W4 2026-12-02] /api/v2/rebate/*（三张报表只读 + 结算回放）。
        app.register_blueprint(rebate_bp)
        # [设备运行时 P1 2026-11-30] /api/v2/equipment-runtime/*（只读看板 + KPI）。
        app.register_blueprint(equipment_runtime_bp)
        # [设备集成 P2 2026-11-30] /api/v2/device/events（入站事件）。
        app.register_blueprint(device_ingest_bp)
        # [单据流 Phase 3 2026-11-08] 通用服务 API（规则/上游/派生/追溯）。
        app.register_blueprint(doc_flow_bp)
        # [P0-1 2026-11-13] 三方集成凭证收口：密钥只留后端，前端走代理。
        app.register_blueprint(integration_bp)
        # [集成模块 M2 2026-11-15] 连接管理 + 投递运行面（与 meta/server.py 同址）。
        app.register_blueprint(integration_module_bp)
        # [MDM-P1 2026-11-22] /api/v2/master-data/*（水位查询 + CSV 导出）。
        app.register_blueprint(master_data_bp)
        # [S5 2026-11-21] 入站业务落库：按 uid 幂等，字段白名单来自对象元数据。
        from meta.core.collab_receiver import ServiceInboundReceiver
        init_integration_module_api(
            self._data_source,
            collab_receiver=ServiceInboundReceiver(self._data_source),
        )
        # [FR-009/010/012] 运维可观测端点（与生产入口一致）。
        from meta.api.ops_api import ops_bp
        app.register_blueprint(ops_bp)
        # [规则收敛 v1.6 2026-11-07] 规则中心目录 + 单据规则推导（只读）。
        app.register_blueprint(rule_center_bp)
        app.register_blueprint(rule_trace_bp)
        # [审批 M3 2026-11-15] 审批策略配置（CRUD + 命中试算，规则中心页签数据源）。
        app.register_blueprint(approval_policy_bp)
        # [金额回溯 2026-11-13] 四类单据统一只读金额回溯。
        app.register_blueprint(amount_trace_bp)
        app.register_blueprint(rule_hold_bp)
        app.register_blueprint(schema_dashboard_bp)
        app.register_blueprint(graphql_bp)
        # [多产品平台 §11 Q5 S2 / 2026-09-24] 原 mcp_bp 注册已移除（/mcp 三路由无鉴权，
        # 实测未登录可枚举 20 个 tools）。Agent 面待 Phase 2 从统一鉴权入口重开。
        app.register_blueprint(telemetry_bp)

        # v3.18: diagnostics + metrics 端点
        from meta.api.diagnostics_api import register_diagnostics_route
        register_diagnostics_route(app)
        from meta.api.metrics_api import register_metrics_route
        register_metrics_route(app)

        logger.info("[AppBuilder] All blueprints registered")
        return self

    def with_websocket(self) -> 'ApplicationBuilder':
        from meta.server import init_socketio
        init_socketio(self._app)
        logger.info("[AppBuilder] WebSocket initialized")
        return self

    def build(self) -> Flask:
        # [FR-1.2 / FR-5.3-5.7] 完整启动链
        # 阶段 1: 可选启动前初始化（FR-5.3-5.6）
        if self._enable_preflight:
            self._run_preflight_checks()
        if self._enable_telemetry:
            self._install_telemetry_tracer()
        if self._enable_auth_init:
            self._run_auth_init()
        if self._enable_menu_init:
            self._run_menu_init()

        # 阶段 2: Flask app 创建
        self._create_flask_app()
        run_startup_checks(self._app)

        # 阶段 3: 中间件 + 错误处理
        self._register_middleware()
        self._register_error_handlers()
        # [FR-009/010/012] 与生产入口一致的观测接线（失败不阻断启动）。
        try:
            from meta.core.structured_logger import setup_json_logging
            setup_json_logging()
            from meta.core.alert_service import start_alert_flusher
            start_alert_flusher()
            from meta.core.monitor_runner import start_monitor_runner
            start_monitor_runner()
        except Exception as exc:  # pragma: no cover
            logger.warning('[AppBuilder] observability setup failed: %s', exc)

        # 阶段 4: 启动后健康记录
        if self._enable_telemetry:
            try:
                from meta.core.db_health_monitor import init_monitor
                init_monitor(self._db_path)
                logger.info("[AppBuilder] DBHealthMonitor initialized")
            except Exception as e:
                logger.warning(f"[AppBuilder] DBHealthMonitor init failed: {e}")

        # 阶段 5: [FR-010] 启动 audit retry worker (后台 thread, 扫 AUDIT_WRITE_FAILED 重试)
        try:
            from meta.services.audit_retry_worker import init_audit_retry_worker
            logger.info(f"[AppBuilder] Initializing AuditRetryWorker with data_source: {self._data_source}")
            init_audit_retry_worker(self._data_source)
            logger.info("[AppBuilder] AuditRetryWorker started successfully")
        except Exception as e:
            import traceback
            logger.error(f"[AppBuilder] AuditRetryWorker init failed: {e}")
            logger.error(traceback.format_exc())

        return self._app

    # ==================== [FR-5.3-FR-5.7] 内部执行方法 ====================

    def _run_preflight_checks(self) -> 'ApplicationBuilder':
        """[FR-5.3] 数据库预检：DB integrity + size"""
        import os
        import sqlite3
        db_path = self._db_path
        if not os.path.exists(db_path):
            return self
        try:
            file_size = os.path.getsize(db_path)
        except OSError as e:
            logger.warning(f"[AppBuilder] Preflight: cannot stat DB: {e}")
            return self
        if file_size < 1024:
            return self

        # [L0 视图依赖守卫] 依赖表缺失的视图从注册表摘除（正常部署零动作）。
        #   放在空库判断之后：临时空库不触发，避免误摘共享单例里的对象。
        if self._data_source is not None:
            try:
                from meta.core.view_dependency_guard import prune_unusable_views
                pruned = prune_unusable_views(self._data_source)
                if pruned:
                    logger.warning(f"[AppBuilder] Unusable views pruned: {pruned}")
            except Exception as e:
                logger.error(f"[AppBuilder] view dependency guard failed (non-fatal): {e}")

        try:
            conn = sqlite3.connect(db_path, timeout=5)
            result = conn.execute("PRAGMA integrity_check").fetchone()[0]
            conn.close()
            if result == "ok":
                logger.info(f"[AppBuilder] Preflight DB check: OK ({file_size} bytes)")
            else:
                # [2026-08-18] FAIL-FAST: DB 损坏时中止启动, 避免带伤运行几小时后才暴露
                #   (v20260817 事故: 03:00 已 malformed 仍运行到 12:40 写入才失败).
                #   中止前提示恢复方案 (用最近 quick_check=ok 的备份替换 + 重启).
                raise RuntimeError(
                    f"[AppBuilder] Preflight DB integrity_check FAILED: {result}. "
                    f"DB 已损坏, 中止启动. 请用最近可用备份恢复 {db_path} 后重启. "
                    f"(备份候选: *.bak.20260715_* / *.pre_v20260712_* / *.predeploy_*)"
                )
        except sqlite3.DatabaseError:
            raise RuntimeError(
                f"[AppBuilder] Preflight DB is corrupt: {db_path}. "
                f"中止启动, 请先恢复 DB."
            )
        except Exception as e:
            logger.error(f"[AppBuilder] Preflight DB error: {e}")
        return self

    def _install_telemetry_tracer(self) -> 'ApplicationBuilder':
        """[FR-5.4 / M14 v1.0.0] 安装遥测追踪器到所有拦截器"""
        try:
            from telemetry.integration import install_global_tracer
            from meta.core.bo_framework import bo_framework
            interceptor_count = len(bo_framework.interceptors)
            install_global_tracer(bo_framework.interceptors)
            logger.info(f"[AppBuilder] Telemetry tracer installed on {interceptor_count} interceptors")
        except Exception as e:
            logger.warning(f"[AppBuilder] Telemetry tracer install failed: {e}")
        return self

    def _run_auth_init(self) -> 'ApplicationBuilder':
        """[FR-5.5] 初始化认证系统 + 迁移系统管理员"""
        try:
            from meta.scripts.init_auth import init_auth_system
            init_auth_system()
            logger.info("[AppBuilder] Auth system initialized")
        except Exception as e:
            logger.error(f"[AppBuilder] init_auth_system failed: {e}")

        try:
            from meta.scripts.migrate_system_admin import run_migration
            run_migration()
            logger.info("[AppBuilder] System admin migration done")
        except Exception as e:
            logger.error(f"[AppBuilder] run_migration failed: {e}")
        return self

    def _run_menu_init(self) -> 'ApplicationBuilder':
        """[FR-5.6] 初始化菜单权限"""
        try:
            from meta.scripts.init_menu_permissions import init_menu_permissions
            init_menu_permissions(self._db_path)
            logger.info("[AppBuilder] Menu permissions initialized")
        except Exception as e:
            logger.error(f"[AppBuilder] init_menu_permissions failed: {e}")
        return self

    def _create_flask_app(self):
        self._app = Flask(__name__)
        # [附件平台 v269 2026-11-13] 请求体上限 = 单文件上限 + 1MB 表单余量
        from meta.services.attachment_storage import max_file_bytes
        self._app.config['MAX_CONTENT_LENGTH'] = max_file_bytes() + 1024 * 1024
        return self._app

    def _register_middleware(self):
        import secrets
        from meta.server import TRACE_ID_HEADER, get_trace_id, get_or_create_trace_id
        from flask import g, request

        app = self._app

        @app.before_request
        def setup_trace():
            g.trace_id = get_or_create_trace_id()
            g.transaction_id = str(secrets.token_hex(16))
            g.agent_id = request.headers.get('X-Agent-Id')
            g.agent_session_id = request.headers.get('X-Agent-Session-Id')
            g.tool_call_id = request.headers.get('X-Tool-Call-Id')
            g.agent_reasoning = request.headers.get('X-Agent-Reasoning')

        @app.after_request
        def add_trace_header(response):
            trace_id = get_trace_id()
            if trace_id:
                response.headers[TRACE_ID_HEADER] = trace_id
            return response

        @app.after_request
        def add_cors_headers(response):
            allowed_origins_str = os.environ.get('CORS_ALLOWED_ORIGINS', '')
            allowed_origins = [o.strip() for o in allowed_origins_str.split(',') if o.strip()]
            request_origin = request.headers.get('Origin', '')
            is_debug = os.environ.get('FLASK_DEBUG', 'false').lower() == 'true'

            if allowed_origins and request_origin in allowed_origins:
                response.headers['Access-Control-Allow-Origin'] = request_origin
            elif not allowed_origins and is_debug:
                response.headers['Access-Control-Allow-Origin'] = request_origin or '*'
            response.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, OPTIONS'
            # [FR-024] 扩展 Allow-Headers 包含项目自定义头
            response.headers['Access-Control-Allow-Headers'] = (
                'Content-Type, Authorization, X-CSRF, X-Trace-Id, X-Agent-Reasoning'
            )
            response.headers['Access-Control-Allow-Credentials'] = 'true'
            # [FR-024] Max-Age: 浏览器缓存 preflight 结果 24h, 减少 OPTIONS 请求
            response.headers['Access-Control-Max-Age'] = '86400'
            return response

        # [FR-024] 显式处理 OPTIONS preflight 请求
        # 避免 Flask 路由到视图函数返回 405
        @app.before_request
        def handle_options_preflight():
            if request.method == 'OPTIONS':
                # after_request 会添加 CORS 头, 这里只需返回 204
                return '', 204

        # v1.4 P8 Sunset (2026-06-05): 已 Sunset
        # V1_SPECIAL_PREFIXES 保留**必要的** v1 路径（包括 v1/user-groups, v1/roles）
        # 这些路径下：
        #   - 业务关系路由（members, roles, overlaps, intents）继续工作
        #   - 主表 CRUD 路由（GET/POST/PUT/DELETE /user-groups, /roles）已由 endpoint 层移除
        V1_SPECIAL_PREFIXES = {
            'relationships', 'business_object', 'annotations', 'audit', 'meta',
            'analytics', 'enums', 'enum-types', 'enum-values', 'auth', 'menu-permission',
            'notifications', 'import', 'export', 'import-export',
            'permission-rules', 'management-dimensions', 'roles', 'user-groups',
            'permission-bundles', 'role-menus', 'role-dimension-scopes',
            'filter-variants', 'permission-audit', 'bo', 'users',
            'data-permissions', 'associations', 'identity', 'meta-actions',
            'query', 'agent', 'schema', 'system', 'stats', 'manage', 'test',
            # v1.4 P2 修复：保留这些 v1 路径
            'permissions',  # /api/v1/permissions/* (FR-012 explain/check/check_intent)
            'roles',        # /api/v1/roles/*/intents (FR-017)
            'bos',          # /api/v1/bos (FR-017 BO list)
            'overlaps',     # /api/v1/roles/*/overlaps (FR-005)
            'telemetry',    # M14: /api/v1/telemetry/* (stats/traces/configure)
            # [Spec 16 2026-08-29] 见 meta/server.py 的 V1_SPECIAL_PREFIXES (本文件不被实际调用)
        }

        @app.before_request
        def deprecate_v1_crud():
            """v1.4 P8 Sunset: v1 CRUD 路径直接 410

            V1_SPECIAL_PREFIXES 中的路径由 endpoint 层处理：
            - 业务关系路由继续工作
            - 主表 CRUD 路由（GET/POST/PUT/DELETE /user-groups, /roles）已移除

            注意: 实际生效的版本在 meta/server.py (有 V1_CRUD_MIGRATION 精细化逻辑)
            本文件版本仅作历史存档保留, 当前不被 server.py 调用.
            """
            if request.path.startswith('/api/v1/'):
                path_parts = request.path[len('/api/v1/'):].split('/')
                if path_parts and path_parts[0]:
                    first_segment = path_parts[0]
                    if first_segment not in V1_SPECIAL_PREFIXES:
                        from flask import jsonify
                        return jsonify({
                            'error': 'API Moved',
                            'message': f'{request.method} {request.path} has moved to /api/v2/bo/{first_segment}',
                            'migrated_at': '2026-05-14',
                            'sunset_at': '2026-06-05'
                        }), 410

        @app.route('/health')
        def health():
            from flask import jsonify
            return jsonify({'status': 'ok', 'service': 'arch-data-manage-api'})

    def _register_error_handlers(self):
        # [统一错误出口 2026-11-14] 与 meta/server.py 共用同一实现（FR-001），
        # 禁止在此另起 JSON/HTML 双轨处理器。
        from meta.core.error_handlers import register_error_handlers
        register_error_handlers(self._app)


def _default_db_path():
    return get_meta_db_path()


def _init_service(ds, name, fn_name, *extra_args):
    try:
        mod = __import__(f'meta.services.{name}_service', fromlist=[fn_name])
        fn = getattr(mod, fn_name)
        fn(ds, *extra_args)
        logger.debug(f"[AppBuilder] Service initialized: {name}")
    except Exception as e:
        logger.warning(f"[AppBuilder] Service init failed [{name}]: {e}")


def _init_database_service(ds):
    try:
        from meta.services.database_service import init_database_services
        init_database_services(data_source=ds)
        logger.debug("[AppBuilder] Database service initialized")
    except Exception as e:
        logger.warning(f"[AppBuilder] Database service init failed: {e}")


def _init_audit_service(ds, db_path):
    try:
        from meta.services.audit_service import init_audit_services
        init_audit_services(data_source=ds)

        from meta.migrations.enhance_audit_log_v2 import enhance_audit_log
        enhance_audit_log(db_path)

        # [FR-008/009] 性能索引 v3: relationships + audit_logs 覆盖索引
        import sqlite3
        conn = sqlite3.connect(db_path)
        try:
            from meta.migrations.add_performance_indexes_v3 import create_indexes as create_v3_indexes
            create_v3_indexes(conn)
        finally:
            conn.close()

        from meta.services.async_audit_writer import async_audit_writer
        async_audit_writer.set_data_source(ds)

        logger.debug("[AppBuilder] Audit service initialized")
    except Exception as e:
        logger.warning(f"[AppBuilder] Audit service init failed: {e}")
