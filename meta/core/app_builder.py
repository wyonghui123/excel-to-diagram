# -*- coding: utf-8 -*-
import os
import logging

from flask import Flask
from meta.core.datasource import create_runtime_data_source
from meta.core.db_backends import BACKEND_PG, BACKEND_SQLITE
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
        self._backend = BACKEND_SQLITE
        self._data_source = None
        self._app = None
        # [FR-5.3-5.7] 显式启用标志（默认关闭，需通过 with_* 启用）
        self._enable_preflight = False
        self._enable_telemetry = False
        self._enable_auth_init = False
        self._enable_menu_init = False

    def with_data_source(self, db_path=None) -> 'ApplicationBuilder':
        # [Phase 1.5 §3.13] 统一运行时入口：按 DB_BACKEND 分派 SQLite / PG
        from meta.core.db_backends import resolve_runtime_backend
        backend = resolve_runtime_backend()
        self._backend = backend
        if backend == BACKEND_PG:
            self._db_path = db_path
            self._data_source = create_runtime_data_source()
            logger.info("[AppBuilder] Data source initialized (backend=pg)")
            return self
        path = db_path or self._db_path
        self._db_path = path
        self._data_source = create_runtime_data_source(path)
        logger.info("[AppBuilder] Data source initialized (backend=sqlite)")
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
        from meta.api.wiring import register_bo_actions
        from meta.core.bo_action_registry import bo_action_registry
        register_bo_actions(bo_action_registry)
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
        db_path = None if self._backend == BACKEND_PG else self._db_path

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

        # [HCM P1 T13 2026-12-12] 证明模板默认种子：首装写 system scope（幂等，不覆盖租户改动）。
        # 失败不阻断装配——履约侧缺模板会 fail-closed 报 SELF_CERT_TEMPLATE_MISSING。
        try:
            from meta.services.certificate_templates import ensure_default_templates
            seeded = ensure_default_templates(ds)
            if seeded:
                logger.info(f"[AppBuilder] 证明模板默认种子已写入: {seeded} 条")
        except Exception as exc:  # noqa: BLE001 启动种子失败不阻断
            logger.warning(f"[AppBuilder] 证明模板默认种子失败: {exc}")

        # [B6/T6 2026-12-13] 工资条标准打印模板种子：首装写 system 模板 + 默认绑定（幂等）。
        # 失败不阻断装配——员工侧 PDF 会退回平台默认版式（或模板不可用错误）。
        try:
            from meta.services.payslip_templates import ensure_default_template
            seeded = ensure_default_template(ds)
            if seeded:
                logger.info(f"[AppBuilder] 工资条打印模板种子已写入: {seeded} 条")
        except Exception as exc:  # noqa: BLE001 启动种子失败不阻断
            logger.warning(f"[AppBuilder] 工资条打印模板种子失败: {exc}")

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
        #   [跨层收敛 B5] 拦截器实现迁 meta/services，装配经组合根。
        from meta.api.wiring import register_org_scope_interceptor
        register_org_scope_interceptor(bo_framework)
        bo_framework.register_interceptor(FieldPolicyInterceptor())
        from meta.core.interceptors.constraint_validation_interceptor import ConstraintValidationInterceptor
        bo_framework.register_interceptor(ConstraintValidationInterceptor())
        # [跨层收敛 P4 2026-12-03] 域守卫拦截器清单收口到组合根
        #   `meta/api/wiring.py`，与 server.create_app() 共用同一份注册顺序。
        from meta.api.wiring import register_domain_interceptors
        register_domain_interceptors(bo_framework)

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
            from meta.api.wiring import register_org_party_mirror_interceptor
            register_org_party_mirror_interceptor(bo_framework)
        # [OD-P1 2026-12-18] 组织分类字段直写守卫（与 server.py 同位登记）
        from meta.api.wiring import register_org_classification_guard
        register_org_classification_guard(bo_framework)
        # [OD-P3 2026-12-18] 组织版本化字段直写守卫（开关 ORG_ADJUSTMENT_ENFORCED）
        from meta.api.wiring import register_org_adjustment_guard
        register_org_adjustment_guard(bo_framework)
        # [OD-P4 2026-12-18] 旧汇报线/负责人投影列直写守卫（开关 ORG_PROJECTION_ENFORCED）
        from meta.api.wiring import register_org_projection_guard
        register_org_projection_guard(bo_framework)
        # [OD-P2/P4 2026-12-18] 层级定义/角色分派通用 CRUD 写守卫（与 server.py 同位登记）
        from meta.api.wiring import register_org_masterdata_guard
        register_org_masterdata_guard(bo_framework)
        bo_framework.register_interceptor(SecurityLogInterceptor())
        bo_framework.register_interceptor(OwnerAutoPermissionInterceptor())
        # [消息平台 2026-11-14] 变更事件：CRUD 成功后写 change_events（fail-open）。
        #   priority 92 → after 钩子在 Persistence(95) 之后执行，保证数据已落盘。
        #   与 server.py 的 create_app() 同位登记 —— 两条启动路径缺一会静默失效。
        from meta.core.interceptors.change_event_interceptor import ChangeEventInterceptor
        bo_framework.register_interceptor(ChangeEventInterceptor())
        # [FR-006 2026-12-01] 主数据关键字段变更 → masterdata.changed.v1（P91）。
        from meta.api.wiring import register_master_data_change_interceptor
        register_master_data_change_interceptor(bo_framework)
        bo_framework.register_interceptor(OperationLogInterceptor())

        logger.info("[AppBuilder] All interceptors registered")
        return self

    def with_menu_auto_gen(self) -> 'ApplicationBuilder':
        from meta.core.menu_auto_generator import menu_auto_generator
        if self._backend == BACKEND_PG:
            logger.info("[AppBuilder] Menu auto-generation skipped on pg (run via meta_migrator)")
            return self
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
        # [履约编排 M1 2026-12-12] 履约单编排 run 只读 / 重试端点。
        from meta.api.fulfillment_orchestration_api import fulfillment_orchestration_bp
        # [P6a-2 v218 2026-11-05] 包装容器作业台（扫码预检 / 封箱 / 批量封箱）。
        from meta.api.handling_unit_api import handling_unit_bp
        # [T12 2026-12-13] 条码解析统一入口（POS / WMS / 导入共用）。
        from meta.api.item_barcode_api import item_barcode_bp
        # [T15 2026-12-13] 款式聚合只读查询（style_code 等值分组，不建父行）。
        from meta.api.item_style_api import item_style_bp
        from meta.api.doc_flow_api import doc_flow_bp
        from meta.api.integration_api import integration_bp
        from meta.api.integration_module_api import (
            integration_module_bp, init_integration_module_api)
        # [MDM-P1 2026-11-22] 主数据治理只读端点（分发水位 / 导出）。
        from meta.api.master_data_api import master_data_bp
        from meta.api.engineering_change_api import engineering_change_bp
        from meta.api.item_structure_effectivity_api import (
            item_structure_effectivity_bp,
        )
        from meta.api.inventory_aging_api import inventory_aging_bp
        # [P2-B 2026-12-13] ATP 只读端点（薄路由，公式来自既有端口）。
        from meta.api.inventory_atp_api import inventory_atp_bp
        # [待开票台账 M1 2026-11-29] 供应商待开票台账只读取数 + 模式漂移诊断。
        from meta.api.supplier_uninvoiced_api import supplier_uninvoiced_bp
        # [待开票台账 M5 2026-11-30] GR/IR 期间暂估批次只读 + 勾稽。
        from meta.api.grir_accrual_api import grir_accrual_bp
        # [返利域 W4 2026-12-02] 返利三张报表只读（业务量/应计/结算回放）。
        from meta.api.rebate_api import rebate_bp
        # [设备运行时 P1 2026-11-30] 只读看板 / KPI（停机台账聚合）。
        from meta.api.equipment_runtime_api import equipment_runtime_bp
        # [设备在保 P2-16 2026-12-20] 只读在保判定 / 工单与报修提示 / 概览。
        from meta.api.equipment_warranty_api import equipment_warranty_bp
        # [设备装配 BOM 2026-12-20] 只读装配行时点视图 / 设计 BOM 差异对账。
        from meta.api.equipment_bom_api import equipment_bom_bp
        # [设备集成 P2 2026-11-30] 设备事件入站（连接级 HMAC + 幂等回执）。
        from meta.api.device_ingest_api import device_ingest_bp
        # [RF 手持 M2/T10 2026-12-04] /api/v1/rf/telemetry（批量埋点，登录态）。
        from meta.api.rf_telemetry_api import rf_telemetry_bp
        # [PII P0 2026-12-07] /api/v2/person/pii/reveal（单次揭示 + 访问审计）。
        from meta.api.pii_reveal_api import init_pii_reveal_api, pii_reveal_bp
        # [PII P1-b 2026-12-07] /api/v2/security/access-audit（审计查询）。
        from meta.api.access_audit_api import (
            access_audit_bp, init_access_audit_api,
        )
        # [PII P1-d 2026-12-07] /api/v2/person/pii/export（L3 导出闸门）。
        from meta.api.pii_export_api import (
            init_pii_export_api, pii_export_bp,
        )
        # [HCM 自助门户 P0 2026-12-09] /api/v1/self/*（仅登录态；档案/申请/证明）。
        from meta.api.self_service_api import (
            self_service_bp, init_self_service_api,
        )
        # [B6-T6 2026-12-15] 服务台代理侧消息接口（与 /self/help 分域）。
        from meta.api.helpdesk_api import (
            helpdesk_bp, init_helpdesk_api,
        )
        # [T7 2026-12-17] 客服工作台只读投影（cs_case_view / cs_workbench）。
        from meta.api.cs_workbench_api import (
            cs_workbench_bp, init_cs_workbench_api,
        )
        # [B3-T8 2026-12-15] HCM 绩效与目标自定义接口（/api/v1/performance/*）。
        from meta.api.performance_api import (
            performance_bp, init_performance_api,
        )
        # [Skills 2026-12-17] HCM 技能与能力接口（/api/v1/skills/*）。
        from meta.api.skill_api import skill_bp, init_skill_api
        # [Finance Expense Control P0 2026-12-18] 财务费控接口
        # （/api/v1/expenses/* + /api/v1/self/expenses/*）。
        from meta.api.expense_api import (
            expense_bp, self_expense_bp, init_expense_api,
        )
        # [HCM 自助门户 P1 2026-12-10] 公开核验（零 PII）。
        from meta.api.public_verify_api import (
            public_verify_bp, init_public_verify_api,
        )
        # [OM-UI-P0 2026-12-19] 组织管理页多视图只读查询 facade（/api/v1/org-structure/*）。
        from meta.api.org_structure_api import org_structure_bp
        from meta.api.rule_center_api import rule_center_bp, rule_trace_bp
        from meta.api.approval_policy_api import approval_policy_bp
        from meta.api.amount_trace_api import amount_trace_bp
        from meta.api.rule_hold_api import rule_hold_bp
        from meta.api.schema_api import schema_dashboard_bp
        from meta.graphql import graphql_bp
        from telemetry import telemetry_bp

        app.register_blueprint(query_bp)
        app.register_blueprint(org_structure_bp)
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
        # [PII P0 2026-12-07] PII 单次揭示（L3 解密权限 + 访问审计；L4 授权在 P1）。
        init_pii_reveal_api(self._data_source)
        app.register_blueprint(pii_reveal_bp)
        init_pii_export_api(self._data_source)
        app.register_blueprint(pii_export_bp)
        # [PII P1-b 2026-12-07] 访问审计查询（access_audit:read）。
        init_access_audit_api(self._data_source)
        app.register_blueprint(access_audit_bp)
        # [HCM 自助门户 P0 2026-12-09] 员工自助端点（身份一次解析后下传）。
        init_self_service_api(self._data_source)
        app.register_blueprint(self_service_bp)
        init_helpdesk_api(self._data_source)
        app.register_blueprint(helpdesk_bp)
        init_cs_workbench_api(self._data_source)
        app.register_blueprint(cs_workbench_bp)
        init_performance_api(self._data_source)
        app.register_blueprint(performance_bp)
        init_skill_api(self._data_source)
        app.register_blueprint(skill_bp)
        init_expense_api(self._data_source)
        app.register_blueprint(expense_bp)
        app.register_blueprint(self_expense_bp)
        init_public_verify_api(self._data_source)
        app.register_blueprint(public_verify_bp)
        app.register_blueprint(meta_util_bp)
        app.register_blueprint(key_template_bp)
        app.register_blueprint(test_bp)
        app.register_blueprint(overlap_bp)
        app.register_blueprint(permission_bp)
        app.register_blueprint(intent_bp)
        app.register_blueprint(bo_action_bp)
        # [零售 D11 R1.5 2026-12-14] 门店可营业状态只读（POS 开单前置，D-7）。
        #   与 meta/server.py 同址登记；数据源注入用本 builder 的实例。
        from meta.api.retail_api import (
            init_services as init_retail_services, retail_bp,
        )
        init_retail_services(self._data_source)
        app.register_blueprint(retail_bp)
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
        # [履约编排 M1 2026-12-12] /api/v1/fulfillment-orders/<id>/orchestration（只读 + 重试）。
        app.register_blueprint(fulfillment_orchestration_bp)
        # [P6a-2 v218 2026-11-05] 包装容器作业台。
        app.register_blueprint(handling_unit_bp)
        # [T12 2026-12-13] 条码解析统一入口。
        app.register_blueprint(item_barcode_bp)
        # [T15 2026-12-13] 款式聚合只读查询。
        app.register_blueprint(item_style_bp)
        # [项目 G4 2026-11-03] 工程变更单（diff 预览 / 提交 / 批准 / 应用 / 影响预览）。
        app.register_blueprint(engineering_change_bp)
        # [PLM D5 2026-12-29] 物料结构 effectivity 只读解析视图。
        app.register_blueprint(item_structure_effectivity_bp)
        # [P8 2026-11-06] 库存库龄只读报表/明细（薄路由，不新增 View BO）。
        app.register_blueprint(inventory_aging_bp)
        # [P2-B 2026-12-13] /api/v1/inventory/atp（只读，零计算）。
        app.register_blueprint(inventory_atp_bp)
        # [待开票台账 M1 2026-11-29] /api/supplier_uninvoiced/*（只读，视图为唯一算术真源）。
        app.register_blueprint(supplier_uninvoiced_bp)
        # [待开票台账 M5 2026-11-30] /api/v2/grir-accrual/*（批次只读 + 视图勾稽）。
        app.register_blueprint(grir_accrual_bp)
        # [返利域 W4 2026-12-02] /api/v2/rebate/*（三张报表只读 + 结算回放）。
        app.register_blueprint(rebate_bp)
        # [设备运行时 P1 2026-11-30] /api/v2/equipment-runtime/*（只读看板 + KPI）。
        app.register_blueprint(equipment_runtime_bp)
        # [设备在保 P2-16 2026-12-20] /api/v2/equipment-warranty/*（只读提示）。
        app.register_blueprint(equipment_warranty_bp)
        # [设备装配 BOM 2026-12-20] /api/v1/equipment-bom/*（只读查询/差异对账）。
        app.register_blueprint(equipment_bom_bp)
        # [设备集成 P2 2026-11-30] /api/v2/device/events（入站事件）。
        app.register_blueprint(device_ingest_bp)
        # [RF 手持 M2/T10 2026-12-04] /api/v1/rf/telemetry（批量埋点，登录态）。
        app.register_blueprint(rf_telemetry_bp)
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
                init_monitor(self._db_path, data_source=self._data_source)
                logger.info("[AppBuilder] DB health monitor initialized")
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

        # 阶段 5b: [P2-2] 启动异常队列有界重试 worker (handler 注册表为空时仅统计)
        try:
            from meta.core.exception_queue import init_hu_exception_retry_worker
            init_hu_exception_retry_worker(self._data_source)
            logger.info("[AppBuilder] HuExceptionRetryWorker started successfully")
        except Exception as e:
            import traceback
            logger.error(f"[AppBuilder] HuExceptionRetryWorker init failed: {e}")
            logger.error(traceback.format_exc())

        return self._app

    # ==================== [FR-5.3-FR-5.7] 内部执行方法 ====================

    def _run_preflight_checks(self) -> 'ApplicationBuilder':
        """[FR-5.3] 数据库预检：SQLite integrity + size；PG 基线/RLS 前置检查。"""
        if self._backend == BACKEND_PG:
            from meta.core.migration_runner import preflight_pg_runtime
            from meta.core.db_health_monitor import PGHealthMonitor
            report = preflight_pg_runtime(self._data_source)
            logger.info(
                "[AppBuilder] PG preflight: baseline=%s rls=%s pending=%s",
                report.get("baseline_installed"), report.get("rls_status"),
                len(report.get("pending_migrations") or []),
            )
            snap = PGHealthMonitor(self._data_source).collect_snapshot()
            if snap.warnings:
                logger.warning("[AppBuilder] PG health warnings: %s", "; ".join(snap.warnings))
            return self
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
        """[FR-5.5] 初始化认证系统 + 迁移系统管理员（PG 由 migrator 负责，运行时不做隐式 DDL）"""
        if self._backend == BACKEND_PG:
            logger.info("[AppBuilder] Auth init skipped on pg (run via meta_migrator)")
            return self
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
        """[FR-5.6] 初始化菜单权限（PG 由 migrator 负责，跳过 SQLite 直连脚本）"""
        if self._backend == BACKEND_PG:
            logger.info("[AppBuilder] Menu init skipped on pg (run via meta_migrator)")
            return self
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
            'org-structure',  # [OM-UI-P0 2026-12-19] 组织管理多视图 facade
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
        from meta.core.audit_service import init_audit_services
        init_audit_services(data_source=ds)

        dialect = str(getattr(ds, 'dialect', '') or '').lower()
        if dialect not in ('sqlite', 'sqlite3'):
            # PG：跳过 SQLite 直连脚本（enhance_audit_log / 文件级索引），仅接线异步审计
            from meta.core.async_audit_writer import async_audit_writer
            async_audit_writer.set_data_source(ds)
            logger.debug("[AppBuilder] Audit service initialized (pg; sqlite-only scripts skipped)")
            return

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

        from meta.core.async_audit_writer import async_audit_writer
        async_audit_writer.set_data_source(ds)

        logger.debug("[AppBuilder] Audit service initialized")
    except Exception as e:
        logger.warning(f"[AppBuilder] Audit service init failed: {e}")
