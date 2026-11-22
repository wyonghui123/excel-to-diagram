"""
BO Action 注册模块

提取自 server.py L663-1067（19 个 bo_action_registry.register 调用），
避免 server.py 过于庞大，同时让 ApplicationBuilder 也能复用。

提供 register_all_bo_actions(registry) 函数供：
1. server.py create_app() 调用（向后兼容）
2. ApplicationBuilder.with_bo_actions() 调用（新入口）

21 个 Action 分类:
- 5 个 auth (user.*)
- 1 个 profile (user.update_profile)
- 2 个 crud (batch_save, batch_delete)
- 1 个 business (version.clear_other_current)
- 2 个 ops (audit.*)
- 1 个 notification (subscription.create)
- 4 个 v3.4 function (function.value_help.resolve, function.aggregate.*, function.subscription.list)
- 3 个 v3.5 enum_type CRUD
- 2 个 v2.0 allocation (allocation.apply, allocation.split)
- 1 个 sales_order (sales_order.recalc_header_discount)
- 3 个 M3 change_request (change_request.approve / .reject / .apply)

[B1 2026-10-02] 注册尾部执行「注册契约机器校验」（见 meta/core/bo_action_contract.py）：
  idempotent / 前置条件 preconditions / 参数 schema / 返回契约四要件的固化与校验。
"""
import logging

logger = logging.getLogger(__name__)


def _register_declared(registry):
    """[P2-M1 2026-11-22] 按 BO YAML 的 `action_runtime:` 声明注册动作。

    声明优先：同 action_ref 若仍有 Python 注册块，后注册会覆盖声明并告警；
    因此迁移完成的动作必须从本文件删除对应注册块（棘轮测试守住）。
    """
    from meta.core.action_runtime_loader import register_declared_actions
    return register_declared_actions(registry)


def register_all_bo_actions(registry=None):
    """注册所有 BO Action handler

    Args:
        registry: BoActionRegistry 实例，None 时使用全局单例

    Note:
        重复调用是幂等的（register 内部会覆盖）
    """
    if registry is None:
        from meta.core.bo_action_registry import bo_action_registry
        registry = bo_action_registry

    # 声明优先：先按 YAML `action_runtime:` 注册，再由下方 Python 块补齐存量动作
    _register_declared(registry)

    # ==================== Imports（懒加载以避免循环依赖） ====================
    from meta.services.user_authenticate import user_authenticate_handler
    from meta.services.user_logout import user_logout_handler
    from meta.services.user_get_current import user_get_current_handler
    from meta.services.user_change_password import user_change_password_handler
    from meta.services.user_update_profile import user_update_profile_handler
    from meta.services.draft_batch_save import batch_save_handler
    from meta.services.user_reset_password import user_reset_password_handler
    from meta.services.audit_retry import audit_retry_handler
    from meta.services.audit_export import audit_export_handler
    from meta.services.batch_delete import batch_delete_handler
    from meta.services.subscription_create import subscription_create_handler

    # v3.2: action_handlers
    from meta.services.action_handlers import clear_other_current_versions_handler

    # v3.4: Function
    from meta.services.function_value_help_resolve import function_value_help_resolve_handler
    from meta.services.function_aggregate import (
        function_aggregate_query_handler,
        function_aggregate_refresh_handler,
    )
    from meta.services.function_subscription_list import function_subscription_list_handler

    # v3.5: enum_type CRUD
    from meta.services.enum_type_crud import (
        enum_type_create_handler,
        enum_type_update_handler,
        enum_type_delete_handler,
    )

    # 规则模型二期 P7/M7: 拆分 / 分摊
    from meta.services.allocation_apply import (
        allocation_apply_handler,
        allocation_split_handler,
    )

    # 通用金额重算（四类单据共用，草稿态）
    from meta.services.amount_recalc_service import amount_recalc_handler

    # M3 变更申请: 审批决策 + 生效（docs/superpowers/specs/2026-10-29-m3-change-request §5.3/§6.3）
    from meta.services.change_request_decision import (
        change_request_approve_handler,
        change_request_reject_handler,
        change_request_apply_handler,
    )

    # M1 需求入口: 审批决策（service_request / requisition 复用 tasks(type=approval)）
    from meta.services.demand_entry_decision import (
        service_request_approve_handler,
        service_request_reject_handler,
        requisition_approve_handler,
        requisition_reject_handler,
    )

    # 销售合同审批决策 / 采购合同审批决策·取价·期次开票 / 供应商寻源建单
    # / 销售报价转化与状态推进：已迁至对应 BO YAML 的 action_runtime 声明（P2-M2-B1）

    # 销售退货订单建单 / 可退行清单：已迁至 sales_order.yaml 的 action_runtime 声明（P2-M2-B2）
    # 供应商寄售消耗: 建单 / 确认 / 红冲（spec-supplier-consignment-2026-11-20 §5）
    from meta.services.consignment_consumption_actions import (
        create_handler as consignment_consumption_create_handler,
        confirm_handler as consignment_consumption_confirm_handler,
        reverse_handler as consignment_consumption_reverse_handler,
    )
    # 供应商寄售结算: 生成 / 发布 / 红冲 / 关闭 / 供应商确认（spec §5）
    from meta.services.consignment_settlement_actions import (
        generate_handler as consignment_settlement_generate_handler,
        issue_handler as consignment_settlement_issue_handler,
        reverse_handler as consignment_settlement_reverse_handler,
        close_handler as consignment_settlement_close_handler,
        confirm_supplier_handler as consignment_settlement_confirm_supplier_handler,
    )

    # MDM-P1 FR-7: 主数据整单合并审批决策（spec-master-data-governance §14）
    from meta.services.master_data_merge_actions import (
        master_data_merge_approve_handler,
        master_data_merge_reject_handler,
    )



    # S8 Wave A: 销售发票由发货单生成（spec-s8-customer-invoice-wave-a §13）
    from meta.services.customer_invoice_actions import (
        create_from_shipment_handler as customer_invoice_from_shipment_handler,
        create_from_schedule_handler as customer_invoice_from_schedule_handler,
        create_from_service_confirmation_handler as
        customer_invoice_from_service_handler,
        create_credit_from_invoice_handler as customer_invoice_credit_handler,
        create_credit_from_return_shipment_handler as
        customer_invoice_return_credit_handler,
        create_credit_on_account_handler as
        customer_invoice_on_account_handler,
        create_debit_memo_handler as customer_invoice_debit_memo_handler,
        list_due_schedules_handler as customer_invoice_due_list_handler,
        submit_handler as customer_invoice_submit_handler,
        post_handler as customer_invoice_post_handler,
        reverse_handler as customer_invoice_reverse_handler,
    )

    # W5 采购发票三单匹配（spec-vendor-invoice-object-model §12 / §13）
    from meta.services.vendor_invoice_actions import (
        match_handler as vendor_invoice_match_handler,
        override_match_handler as vendor_invoice_override_match_handler,
        override_duplicate_handler as vendor_invoice_override_duplicate_handler,
        submit_handler as vendor_invoice_submit_handler,
        post_handler as vendor_invoice_post_handler,
        cancel_handler as vendor_invoice_cancel_handler,
        reverse_handler as vendor_invoice_reverse_handler,
        create_adjustment_handler as vendor_invoice_create_adjustment_handler,
    )

    # M4 调拨单 / 调拨发货单动作：已迁至 transfer_order.yaml / transfer_shipment.yaml
    # 的 action_runtime 声明（P2-M2-B2）

    # W14 R-VI-60: 已过账盘点的定向更正（反向调整单 + 差异回写链）
    from meta.services.inventory_count_actions import (
        correct_handler as inventory_count_correct_handler,
    )

    # G15 ETO P2-2: 项目结构基线漂移检查 / 刷新
    from meta.services.project_structure_baseline_service import (
        check_drift_handler as project_structure_baseline_check_drift_handler,
        refresh_handler as project_structure_baseline_refresh_handler,
    )

    # S1/S3 接缝: 单据流建单 / E6 三档冲销（spec 2026-11-09 §9.3.13）
    from meta.services.doc_flow_action import (
        doc_flow_derive_handler,
        doc_flow_reverse_handler,
    )

    # ==================== 1-5: 用户认证 (auth) ====================
    registry.register(
        'user.authenticate',
        user_authenticate_handler,
        governance='none',
        description='用户登录认证',
        object_type='user',
        category='auth',
        input_schema={
            'type': 'object',
            'required': ['username', 'password'],
            'properties': {
                'username': {'type': 'string', 'minLength': 1},
                'password': {'type': 'string', 'minLength': 1},
            }
        },
        output_schema={
            'type': 'object',
            'properties': {
                'token': {'type': 'string'},
                'user': {'type': 'object'},
            }
        },
        requires_auth=False,
        idempotent=True,
    )
    registry.register(
        'user.logout',
        user_logout_handler,
        governance='none',
        description='用户登出（token 加入黑名单）',
        object_type='user',
        category='auth',
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'user.get_current',
        user_get_current_handler,
        governance='none',
        description='获取当前登录用户信息',
        object_type='user',
        category='auth',
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'user.change_password',
        user_change_password_handler,
        governance='audit',
        description='修改当前用户密码',
        object_type='user',
        category='auth',
        input_schema={
            'type': 'object',
            'required': ['old_password', 'new_password'],
            'properties': {
                'old_password': {'type': 'string'},
                'new_password': {'type': 'string', 'minLength': 6},
            }
        },
        requires_auth=True,
        idempotent=False,
    )
    registry.register(
        'user.update_profile',
        user_update_profile_handler,
        governance='audit',
        description='更新当前用户个人信息（display_name/email/locale/timezone 等）',
        object_type='user',
        category='profile',
        input_schema={
            'type': 'object',
            'properties': {
                'display_name': {'type': 'string'},
                'email': {'type': 'string', 'format': 'email'},
                'locale': {'type': 'string'},
                'timezone': {'type': 'string'},
                'date_style': {'type': 'string'},
                'time_style': {'type': 'string'},
                'hour_cycle': {'type': 'string'},
            }
        },
        requires_auth=True,
        idempotent=True,
    )

    # ==================== 6-7: CRUD 批量 ====================
    registry.register(
        'batch_save',  # 命名建议: 后续可改为 'draft.batch_save' (v3.2)
        batch_save_handler,
        governance='audit',
        description='草稿批量保存（支持 is_new/create+update）',
        object_type='*',
        category='crud',
        input_schema={
            'type': 'object',
            'required': ['object_type', 'drafts'],
            'properties': {
                'object_type': {'type': 'string'},
                'drafts': {
                    'type': 'array',
                    'items': {
                        'type': 'object',
                        'properties': {
                            'row_id': {'type': ['string', 'integer']},
                            'is_new': {'type': 'boolean'},
                            'fields': {'type': 'object'},
                        }
                    }
                },
            }
        },
        requires_auth=True,
        idempotent=False,
    )
    registry.register(
        'batch_delete',
        batch_delete_handler,
        governance='audit',
        description='批量删除（任意 object_type, 与 batch_save 对称）',
        object_type='*',
        category='crud',
        input_schema={
            'type': 'object',
            'required': ['object_type', 'ids'],
            'properties': {
                'object_type': {'type': 'string'},
                'ids': {'type': 'array', 'items': {'type': 'integer'}},
                'force': {'type': 'boolean', 'default': False},
            }
        },
        requires_auth=True,
        idempotent=False,
    )

    # ==================== 8-9: 审计 (ops, admin) ====================
    registry.register(
        'user.reset_password',
        user_reset_password_handler,
        governance='audit',
        description='管理员重置指定用户密码（强制 must_change_password=1）',
        object_type='user',
        category='auth',
        input_schema={
            'type': 'object',
            'required': ['user_id', 'new_password'],
            'properties': {
                'user_id': {'type': 'integer'},
                'new_password': {'type': 'string', 'minLength': 6},
            }
        },
        output_schema={
            'type': 'object',
            'properties': {
                'user_id': {'type': 'integer'},
                'must_change_password': {'type': 'boolean'},
            }
        },
        requires_auth=True,
        requires_admin=True,
        idempotent=True,
        visibility='important',
    )
    registry.register(
        'audit.retry',
        audit_retry_handler,
        governance='none',
        description='重试失败的审计日志记录（管理员）',
        object_type='audit_log',
        category='ops',
        input_schema={
            'type': 'object',
            'required': ['record_id'],
            'properties': {
                'record_id': {'type': 'integer'},
            }
        },
        requires_auth=True,
        requires_admin=True,
        idempotent=False,
    )
    registry.register(
        'audit.export',
        audit_export_handler,
        governance='none',
        description='导出审计日志为 xlsx/csv 文件（管理员, [DECORATIVE] v3.1 文件流）',
        object_type='audit_log',
        category='ops',
        input_schema={
            'type': 'object',
            'properties': {
                'action': {'type': 'string'},
                'object_type': {'type': 'string'},
                'user_name': {'type': 'string'},
                'start_date': {'type': 'string', 'format': 'date'},
                'end_date': {'type': 'string', 'format': 'date'},
                'format': {'type': 'string', 'enum': ['xlsx', 'csv'], 'default': 'xlsx'},
            }
        },
        requires_auth=True,
        requires_admin=True,
        idempotent=True,
    )

    # ==================== 10: 订阅 ====================
    registry.register(
        'subscription.create',
        subscription_create_handler,
        governance='audit',
        description='创建对象变更通知订阅（websocket/webhook）',
        object_type='change_subscription',
        category='notification',
        input_schema={
            'type': 'object',
            'required': ['object_type'],
            'properties': {
                'object_type': {'type': 'string'},
                'event_types': {
                    'type': 'array',
                    'items': {'type': 'string', 'enum': ['created', 'updated', 'deleted']},
                },
                'channel': {'type': 'string', 'enum': ['websocket', 'webhook'], 'default': 'websocket'},
                'webhook_url': {'type': 'string'},
                'webhook_secret': {'type': 'string'},
                'filter_condition': {'type': 'object'},
            }
        },
        requires_auth=True,
        idempotent=False,
    )

    # ==================== 11: 业务 (version internal trigger) ====================
    registry.register(
        'version.clear_other_current',
        clear_other_current_versions_handler,
        governance='audit',
        description='清除同产品下其他版本的 is_current 标志 (set_current action 的 trigger)',
        object_type='version',
        category='business',
        requires_auth=True,
        idempotent=True,
        visibility='internal',  # 内部 trigger, 不暴露给前端
    )

    # ==================== 12-15: v3.4 Function (4 个读操作) ====================
    registry.register(
        'function.value_help.resolve',
        function_value_help_resolve_handler,
        governance='none',
        description='[Function] 解析 value_help 值的显示信息 (display/code)',
        object_type='*',
        category='value_help',
        input_schema={
            'type': 'object',
            'required': ['source_type', 'source_id', 'value'],
            'properties': {
                'source_type': {'type': 'string', 'enum': ['enum', 'bo', 'custom']},
                'source_id': {'type': 'string'},
                'value': {},
                'value_field': {'type': 'string', 'default': 'id'},
                'display_field': {'type': 'string', 'default': 'name'},
                'code_field': {'type': 'string', 'default': 'code'},
            }
        },
        requires_auth=True,
        idempotent=True,
        operation_type='function',
        cacheable=True,
        cache_ttl=60,
    )
    registry.register(
        'function.aggregate.query',
        function_aggregate_query_handler,
        governance='none',
        description='[Function] 查询聚合表数据',
        object_type='aggregate',
        category='stats',
        input_schema={
            'type': 'object',
            'required': ['aggregate_id'],
            'properties': {
                'aggregate_id': {'type': 'string'},
                'filters': {'type': 'object'},
                'order_by': {'type': 'string'},
                'limit': {'type': 'integer', 'default': 1000, 'maximum': 10000},
            }
        },
        requires_auth=True,
        idempotent=True,
        operation_type='function',
        cacheable=True,
        cache_ttl=30,
    )
    registry.register(
        'function.aggregate.refresh',
        function_aggregate_refresh_handler,
        governance='audit',
        description='[Function] 刷新聚合表 (admin 限定, 注意: 实际是写操作, 标为 function 仅因 aggregate 域)',
        object_type='aggregate',
        category='stats',
        input_schema={
            'type': 'object',
            'required': ['aggregate_id'],
            'properties': {
                'aggregate_id': {'type': 'string'},
                'force': {'type': 'boolean', 'default': True},
            }
        },
        requires_auth=True,
        requires_admin=True,
        idempotent=False,
        operation_type='function',
        cacheable=False,
    )
    registry.register(
        'function.subscription.list',
        function_subscription_list_handler,
        governance='none',
        description='[Function] 列出当前用户的订阅 (可选 object_type 过滤)',
        object_type='change_subscription',
        category='notification',
        input_schema={
            'type': 'object',
            'properties': {
                'object_type': {'type': 'string'},
            }
        },
        requires_auth=True,
        idempotent=True,
        operation_type='function',
        cacheable=False,
    )

    # ==================== 16-18: v3.5 enum_type CRUD (admin 限定) ====================
    registry.register(
        'enum_type.create',
        enum_type_create_handler,
        governance='audit',
        description='创建业务枚举类型 (admin 限定, 不允许 system 类别)',
        object_type='enum_type',
        category='metadata',
        input_schema={
            'type': 'object',
            'required': ['id', 'name'],
            'properties': {
                'id': {'type': 'string', 'minLength': 1},
                'name': {'type': 'string', 'minLength': 1},
                'category': {'type': 'string', 'enum': ['business'], 'default': 'business'},
                'mutability': {'type': 'string', 'enum': ['extensible', 'frozen'], 'default': 'extensible'},
                'dimension_schema': {'type': 'object'},
                'description': {'type': 'string'},
            }
        },
        requires_auth=True,
        requires_admin=True,
        idempotent=False,
    )
    registry.register(
        'enum_type.update',
        enum_type_update_handler,
        governance='audit',
        description='更新业务枚举类型 (admin 限定, system 不可改)',
        object_type='enum_type',
        category='metadata',
        input_schema={
            'type': 'object',
            'required': ['id'],
            'properties': {
                'id': {'type': 'string'},
                'name': {'type': 'string'},
                'mutability': {'type': 'string', 'enum': ['extensible', 'frozen']},
                'dimension_schema': {'type': 'object'},
                'description': {'type': 'string'},
            }
        },
        requires_auth=True,
        requires_admin=True,
        idempotent=True,
    )
    registry.register(
        'enum_type.delete',
        enum_type_delete_handler,
        governance='audit',
        description='删除业务枚举类型 (admin 限定, 仅当无 enum_values 时)',
        object_type='enum_type',
        category='metadata',
        input_schema={
            'type': 'object',
            'required': ['id'],
            'properties': {
                'id': {'type': 'string'},
            }
        },
        requires_auth=True,
        requires_admin=True,
        idempotent=False,
    )

    # ==================== 20-21: 拆分 / 分摊 (规则模型二期 P7/M7) ====================
    registry.register(
        'allocation.apply',
        allocation_apply_handler,
        governance='audit',
        description='把父行的量按权重守恒地分摊到已有 N 个子行 (Σ子行=父行)',
        object_type='*',
        category='allocation',
        # 两种口径：带 allocation_rule_id = 规则驱动（含留痕），
        # 不带 = 显式 weights 直调。故 required 不锁 weights ——
        # 规则驱动时权重由 rule.basis / basis_field 推导。
        input_schema={
            'type': 'object',
            'required': ['parent_id', 'target_object', 'target_field'],
            'properties': {
                'parent_id': {'type': 'integer'},
                'target_object': {'type': 'string'},
                'target_field': {'type': 'string'},
                'source_field': {'type': 'string'},
                'fk_field': {'type': 'string'},
                'parent_object': {'type': 'string'},
                'scale': {'type': 'integer'},
                'weights': {'type': 'array'},
                # ---- 规则驱动口径（allocate_by_rule）----
                'allocation_rule_id': {'type': 'integer'},
                'basis_field': {'type': 'string'},
                'group_by': {'type': 'string'},
                'rounding': {'type': 'string'},
                'floor': {'type': 'number'},
                'persist_result': {'type': 'boolean'},
                'document_type': {'type': 'string'},
                'charge_source': {'type': 'string'},
                'source_document_type': {'type': 'string'},
                'source_document_id': {'type': 'integer'},
                'target': {'type': 'string'},
                'currency': {'type': 'string'},
            }
        },
        requires_auth=True,
        requires_admin=True,
        idempotent=False,
    )
    registry.register(
        'allocation.split',
        allocation_split_handler,
        governance='audit',
        description='把父行的量守恒地拆分成 N 个新建子行 (Σ新行=父行)',
        object_type='*',
        category='allocation',
        input_schema={
            'type': 'object',
            'required': ['parent_id', 'target_object', 'target_field'],
            'properties': {
                'parent_id': {'type': 'integer'},
                'target_object': {'type': 'string'},
                'target_field': {'type': 'string'},
                'source_field': {'type': 'string'},
                'fk_field': {'type': 'string'},
                'parent_object': {'type': 'string'},
                'scale': {'type': 'integer'},
                'weights': {'type': 'array'},
                'split_count': {'type': 'integer'},
                'template': {'type': 'object'},
            }
        },
        requires_auth=True,
        requires_admin=True,
        idempotent=False,
    )

    # ==================== 22 / 22a: 抬头折扣重算 + 退货建单 / 可退行 ====================
    # 已迁至 sales_order.yaml 的 action_runtime 声明（P2-M2-B2）。

    # ==================== 22c: 通用金额重算（四类单据共用） ====================
    # 与 `amount-trace`（GET /api/v2/bo/<obj>/<id>/amount-trace）共用同一内核口径：
    # 展示的 recomputed 值 = 本 Action 落库后的值。仅草稿（CI 含 submitted）。
    registry.register(
        'amount.recalc',
        amount_recalc_handler,
        governance='audit',
        description='按当前数据重算单据金额并落库（销售订单 / 采购订单 / 采购发票 / 销售发票）',
        object_type='*',
        category='amount',
        input_schema={
            'type': 'object',
            'required': ['object_type', 'id'],
            'properties': {
                'object_type': {'type': 'string',
                                'enum': ['sales_order', 'purchase_order',
                                         'vendor_invoice', 'customer_invoice']},
                'id': {'type': 'integer'},
            }
        },
        output_schema={
            'type': 'object',
            'properties': {
                'success': {'type': 'boolean'},
                'data': {'type': 'object'},
                'message': {'type': 'string'},
            }
        },
        requires_auth=True,
        idempotent=True,
    )

    # ==================== 22b: 开票计划补跑 ====================
    # 已迁至 sales_order.yaml 的 action_runtime 声明（P2-M2-B2）。

    # ==================== 23-25: 变更申请（M3 T5） ====================
    # 决策-生效协议（decision_effect）按 executor_config.decision_actions 调 approve/reject；
    # apply 由 POST /bo/change_request/{id}/actions/change_request.apply 触发。
    _cr_output_schema = {
        'type': 'object',
        'properties': {
            'success': {'type': 'boolean'},
            'data': {'type': 'object'},
            'message': {'type': 'string'},
        }
    }
    registry.register(
        'change_request.approve',
        change_request_approve_handler,
        governance='audit',
        description='变更申请审批通过（submitted → approved，回执 new_status=approved）',
        object_type='change_request',
        category='business',
        permission_required='change_request:approve',
        input_schema={
            'type': 'object',
            'properties': {
                'change_request_id': {'type': 'integer'},
                'id': {'type': 'integer'},
                'comment': {'type': 'string'},
            }
        },
        output_schema=_cr_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'change_request.reject',
        change_request_reject_handler,
        governance='audit',
        description='变更申请审批驳回（submitted → rejected，回执 new_status=rejected）',
        object_type='change_request',
        category='business',
        permission_required='change_request:reject',
        input_schema={
            'type': 'object',
            'properties': {
                'change_request_id': {'type': 'integer'},
                'id': {'type': 'integer'},
                'comment': {'type': 'string'},
            }
        },
        output_schema=_cr_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'change_request.apply',
        change_request_apply_handler,
        governance='audit',
        description='变更申请生效（approved → applied，经唯一写漏斗写目标单据）',
        object_type='change_request',
        category='business',
        permission_required='change_request:apply',
        input_schema={
            'type': 'object',
            'properties': {
                'change_request_id': {'type': 'integer'},
                'id': {'type': 'integer'},
            }
        },
        output_schema=_cr_output_schema,
        requires_auth=True,
        idempotent=True,
    )

    # ==================== 26-29: 需求入口审批（M1） ====================
    # 提交时按目录项审批策略落 tasks(type=approval)，decision_effect 按
    # executor_config.decision_actions 调 approve / reject，回执 new_status 为归位依据。
    _demand_output_schema = {
        'type': 'object',
        'properties': {
            'success': {'type': 'boolean'},
            'data': {'type': 'object'},
            'message': {'type': 'string'},
        }
    }
    _demand_decision_actions = (
        ('service_request', 'service_request_approve_handler', 'service_request_reject_handler'),
        ('requisition', 'requisition_approve_handler', 'requisition_reject_handler'),
    )
    _demand_handlers = {
        'service_request_approve_handler': service_request_approve_handler,
        'service_request_reject_handler': service_request_reject_handler,
        'requisition_approve_handler': requisition_approve_handler,
        'requisition_reject_handler': requisition_reject_handler,
    }
    for object_type, approve_name, reject_name in _demand_decision_actions:
        label = '服务请求' if object_type == 'service_request' else '采购申请'
        id_key = '{0}_id'.format(object_type)
        registry.register(
            '{0}.approve'.format(object_type),
            _demand_handlers[approve_name],
            governance='audit',
            description='{0}审批通过（submitted → approved，回执 new_status=approved）'.format(label),
            object_type=object_type,
            category='business',
            permission_required='{0}:approve'.format(object_type),
            input_schema={
                'type': 'object',
                'properties': {id_key: {'type': 'integer'}, 'id': {'type': 'integer'}}
            },
            output_schema=_demand_output_schema,
            requires_auth=True,
            idempotent=True,
        )
        registry.register(
            '{0}.reject'.format(object_type),
            _demand_handlers[reject_name],
            governance='audit',
            description='{0}驳回（submitted → rejected，回执 new_status=rejected）'.format(label),
            object_type=object_type,
            category='business',
            permission_required='{0}:reject'.format(object_type),
            input_schema={
                'type': 'object',
                'properties': {id_key: {'type': 'integer'}, 'id': {'type': 'integer'}}
            },
            output_schema=_demand_output_schema,
            requires_auth=True,
            idempotent=True,
        )

    # 采购订单审批 / 需求转单 / 内部派发已迁至 purchase_order.yaml 的 action_runtime 声明

    # ==================== 商务域审批 / 取价 / 寻源 / 期次开票 ====================
    # 销售合同审批、采购合同审批·行取价·期次开票、供应商寻源建单
    # 已迁至 sales_contract.yaml / purchase_contract.yaml / supplier_negotiation.yaml
    # 的 action_runtime 声明（P2-M2-B1）。

    # ==================== 32: 采购订单需求转单（M3） ====================
    # 已迁至 purchase_order.yaml 的 action_runtime 声明

    # ==================== 33-37: 收货单（M3） ====================
    # 5 个动作已迁至 receipt.yaml 的 action_runtime 声明

    # ==================== 37-45: 调拨单 / 调拨发货单（M4） ====================
    # 11 个调拨单动作 + 3 个发货单动作已迁至 transfer_order.yaml /
    # transfer_shipment.yaml 的 action_runtime 声明（P2-M2-B2）。

    # ==================== 37-38: 项目结构基线（G15 ETO P2-2） ====================
    _project_structure_baseline_output_schema = {
        'type': 'object',
        'properties': {
            'baseline_id': {'type': 'integer'},
            'status': {'type': 'string'},
            'structure_id': {'type': 'integer'},
            'baseline_structure_id': {'type': 'integer'},
            'baseline_hash': {'type': 'string'},
            'current_hash': {'type': 'string'},
            'captured_at': {'type': 'string'},
        },
    }
    registry.register(
        'project_structure_baseline.check_drift',
        project_structure_baseline_check_drift_handler,
        governance='none',
        description='项目结构基线漂移检查（OK / DRIFT / STRUCTURE_MISSING）',
        object_type='project_structure_baseline',
        category='business',
        permission_required='project_structure_baseline:check_drift',
        input_schema={
            'type': 'object',
            'required': ['baseline_id'],
            'properties': {
                'baseline_id': {'type': 'integer'},
                'id': {'type': 'integer'},
            },
        },
        output_schema=_project_structure_baseline_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'project_structure_baseline.refresh',
        project_structure_baseline_refresh_handler,
        governance='audit',
        description='项目结构基线刷新（按当前结构重算哈希，幂等）',
        object_type='project_structure_baseline',
        category='business',
        permission_required='project_structure_baseline:refresh',
        input_schema={
            'type': 'object',
            'required': ['baseline_id'],
            'properties': {
                'baseline_id': {'type': 'integer'},
                'id': {'type': 'integer'},
                'note': {'type': 'string'},
            },
        },
        output_schema=_project_structure_baseline_output_schema,
        requires_auth=True,
        idempotent=True,
    )

    # ==================== 39: 销售发票（S8 Wave A / B2） ====================
    _customer_invoice_output_schema = {
        'type': 'object',
        'properties': {
            'id': {'type': 'integer'},
            'invoice_no': {'type': 'string'},
            'status': {'type': 'string'},
            'shipment_id': {'type': 'integer'},
            'line_ids': {'type': 'array', 'items': {'type': 'integer'}},
            'amounts': {'type': 'object'},
        },
    }
    registry.register(
        'customer_invoice.create_from_shipment',
        customer_invoice_from_shipment_handler,
        governance='audit',
        description='由已发运/已签收发货单生成草稿销售发票（可按行部分开票）',
        object_type='customer_invoice',
        category='business',
        permission_required='customer_invoice:create',
        input_schema={
            'type': 'object',
            'properties': {
                'shipment_id': {'type': 'integer'},
                'source_doc_id': {'type': 'integer'},
                'invoice_date': {'type': 'string'},
                'posting_date': {'type': 'string'},
                'document_type_id': {'type': 'integer'},
                'payment_term_id': {'type': 'integer'},
                'incoterm_code': {'type': 'string'},
                'remark': {'type': 'string'},
                'lines': {'type': 'array', 'items': {'type': 'object'}},
            },
        },
        output_schema=_customer_invoice_output_schema,
        requires_auth=True,
        idempotent=False,
    )
    registry.register(
        'customer_invoice.create_from_schedule',
        customer_invoice_from_schedule_handler,
        governance='audit',
        description='按开票计划期次生成草稿销售发票（支持一期分次 / 多期合并）',
        object_type='customer_invoice',
        category='business',
        permission_required='customer_invoice:create',
        input_schema={
            'type': 'object',
            'properties': {
                'schedule_ids': {'type': 'array',
                                 'items': {'type': 'integer'}},
                'source_doc_id': {'type': 'integer'},
                'lines': {'type': 'array', 'items': {'type': 'object'}},
                'invoice_date': {'type': 'string'},
                'posting_date': {'type': 'string'},
                'document_type_id': {'type': 'integer'},
                'payment_term_id': {'type': 'integer'},
                'incoterm_code': {'type': 'string'},
                'remark': {'type': 'string'},
            },
        },
        output_schema=_customer_invoice_output_schema,
        requires_auth=True,
        idempotent=False,
    )
    registry.register(
        'customer_invoice.create_from_service_confirmation',
        customer_invoice_from_service_handler,
        governance='audit',
        description='按已兑现服务计划期次生成草稿销售发票（服务确认）',
        object_type='customer_invoice',
        category='business',
        permission_required='customer_invoice:create',
        input_schema={
            'type': 'object',
            'properties': {
                'schedule_ids': {'type': 'array',
                                 'items': {'type': 'integer'}},
                'source_doc_id': {'type': 'integer'},
                'lines': {'type': 'array', 'items': {'type': 'object'}},
                'invoice_date': {'type': 'string'},
                'posting_date': {'type': 'string'},
                'document_type_id': {'type': 'integer'},
                'payment_term_id': {'type': 'integer'},
                'incoterm_code': {'type': 'string'},
                'remark': {'type': 'string'},
            },
        },
        output_schema=_customer_invoice_output_schema,
        requires_auth=True,
        idempotent=False,
    )
    registry.register(
        'customer_invoice.list_due_schedules',
        customer_invoice_due_list_handler,
        governance='none',
        description='查询到期开票计划期次（只读，不产生写操作）',
        object_type='customer_invoice',
        category='query',
        permission_required='customer_invoice:read',
        input_schema={
            'type': 'object',
            'properties': {
                'as_of': {'type': 'string'},
                'order_id': {'type': 'integer'},
                'page': {'type': 'integer'},
                'page_size': {'type': 'integer'},
            },
        },
        output_schema={
            'type': 'object',
            'properties': {
                'items': {'type': 'array', 'items': {'type': 'object'}},
                'total': {'type': 'integer'},
                'page': {'type': 'integer'},
                'page_size': {'type': 'integer'},
                'as_of': {'type': 'string'},
            },
        },
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'customer_invoice.create_credit_from_invoice',
        customer_invoice_credit_handler,
        governance='audit',
        description='按已过账发票生成独立贷项草稿（引用原单，可按行/数量/金额部分冲销）',
        object_type='customer_invoice',
        category='business',
        permission_required='customer_invoice:credit_memo',
        input_schema={
            'type': 'object',
            'properties': {
                'source_invoice_id': {'type': 'integer'},
                'source_doc_id': {'type': 'integer'},
                'invoice_date': {'type': 'string'},
                'reason': {'type': 'string'},
                'remark': {'type': 'string'},
                'line_ids': {'type': 'array', 'items': {'type': 'integer'}},
                'lines': {'type': 'array', 'items': {'type': 'object'}},
            },
        },
        output_schema=_customer_invoice_output_schema,
        requires_auth=True,
        idempotent=False,
    )
    # S8 Wave C C4: on-account 贷项（spec-s8-customer-invoice-wave-c §6.4.2）
    registry.register(
        'customer_invoice.create_credit_on_account',
        customer_invoice_on_account_handler,
        governance='audit_scope',
        org_scope={'param_field': 'org_id'},
        description='生成不引用来源单据的 on-account 贷项草稿（负数行）',
        object_type='customer_invoice',
        category='business',
        permission_required='customer_invoice:credit_memo',
        input_schema={
            'type': 'object',
            'properties': {
                'customer_id': {'type': 'integer'},
                'customer_account_id': {'type': 'integer'},
                'currency_id': {'type': 'integer'},
                'org_id': {'type': 'integer'},
                'invoice_date': {'type': 'string'},
                'reason': {'type': 'string'},
                'remark': {'type': 'string'},
                'lines': {'type': 'array', 'items': {'type': 'object'}},
            },
            'required': ['lines'],
        },
        output_schema=_customer_invoice_output_schema,
        requires_auth=True,
        idempotent=False,
    )
    # S8 Wave D D2: 手工借项通知单（spec-s8-customer-invoice-wave-d §6.2）
    registry.register(
        'customer_invoice.create_debit_memo',
        customer_invoice_debit_memo_handler,
        governance='audit_scope',
        org_scope={'param_field': 'org_id'},
        description='生成手工借项通知单草稿（正数行，订单行只读引用）',
        object_type='customer_invoice',
        category='business',
        permission_required='customer_invoice:debit_memo',
        input_schema={
            'type': 'object',
            'properties': {
                'customer_id': {'type': 'integer'},
                'customer_account_id': {'type': 'integer'},
                'currency_id': {'type': 'integer'},
                'org_id': {'type': 'integer'},
                'invoice_date': {'type': 'string'},
                'reason': {'type': 'string'},
                'remark': {'type': 'string'},
                'source_invoice_id': {'type': 'integer'},
                'lines': {'type': 'array', 'items': {'type': 'object'}},
            },
            'required': ['lines'],
        },
        output_schema=_customer_invoice_output_schema,
        requires_auth=True,
        idempotent=False,
    )
    # S8 Wave C C3: 退货发货单 → 贷项通知单（spec-s8-customer-invoice-wave-c §6.3）
    registry.register(
        'customer_invoice.create_credit_from_return_shipment',
        customer_invoice_return_credit_handler,
        governance='audit',
        description='退货发货单追溯原发票行生成贷项草稿（FIFO 分配，负数行）',
        object_type='customer_invoice',
        category='business',
        permission_required='customer_invoice:credit_memo',
        input_schema={
            'type': 'object',
            'properties': {
                'shipment_id': {'type': 'integer'},
                'return_shipment_id': {'type': 'integer'},
                'source_doc_id': {'type': 'integer'},
                'invoice_date': {'type': 'string'},
                'reason': {'type': 'string'},
                'remark': {'type': 'string'},
                'return_line_ids': {'type': 'array',
                                     'items': {'type': 'integer'}},
                'source_invoice_id': {'type': 'integer'},
                'invoice_line_ids': {'type': 'array',
                                     'items': {'type': 'integer'}},
                'auto_allocate': {'type': 'string'},
            },
        },
        output_schema=_customer_invoice_output_schema,
        requires_auth=True,
        idempotent=False,
    )
    registry.register(
        'customer_invoice.submit',
        customer_invoice_submit_handler,
        governance='audit',
        description='提交销售发票（draft → submitted；幂等）',
        object_type='customer_invoice',
        category='business',
        permission_required='customer_invoice:submit',
        input_schema={
            'type': 'object',
            'properties': {
                'invoice_id': {'type': 'integer'},
                'source_doc_id': {'type': 'integer'},
            },
        },
        output_schema=_customer_invoice_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'customer_invoice.post',
        customer_invoice_post_handler,
        governance='audit',
        description='过账销售发票（submitted → posted；幂等）',
        object_type='customer_invoice',
        category='business',
        permission_required='customer_invoice:post',
        input_schema={
            'type': 'object',
            'properties': {
                'invoice_id': {'type': 'integer'},
                'source_doc_id': {'type': 'integer'},
                'posting_date': {'type': 'string'},
            },
        },
        output_schema=_customer_invoice_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'customer_invoice.reverse',
        customer_invoice_reverse_handler,
        governance='audit',
        description='红冲已过账销售发票（posted → 红字 posted；幂等）',
        object_type='customer_invoice',
        category='business',
        permission_required='customer_invoice:reverse',
        input_schema={
            'type': 'object',
            'required': ['reason'],
            'properties': {
                'invoice_id': {'type': 'integer'},
                'source_doc_id': {'type': 'integer'},
                'reason': {'type': 'string'},
                'reversal_date': {'type': 'string'},
            },
        },
        output_schema=_customer_invoice_output_schema,
        requires_auth=True,
        idempotent=True,
    )

    # ==================== 40: 采购发票三单匹配（W5） ====================
    _vendor_invoice_output_schema = {
        'type': 'object',
        'properties': {
            'id': {'type': 'integer'},
            'invoice_no': {'type': 'string'},
            'status': {'type': 'string'},
            'match_status': {'type': 'string'},
            'match_mode': {'type': 'string'},
            'duplicate_of': {'type': 'integer'},
            'lines': {'type': 'array', 'items': {'type': 'object'}},
            'amounts': {'type': 'object'},
        },
    }
    registry.register(
        'vendor_invoice.match',
        vendor_invoice_match_handler,
        governance='audit',
        description='执行采购发票三单匹配（PO 计划行 / 收货行 → 发票行，只算不落库）',
        object_type='vendor_invoice',
        category='business',
        permission_required='vendor_invoice:match',
        input_schema={
            'type': 'object',
            'properties': {
                'invoice_id': {'type': 'integer'},
                'id': {'type': 'integer'},
                'persist': {'type': 'boolean'},
            },
        },
        output_schema=_vendor_invoice_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'vendor_invoice.override_match',
        vendor_invoice_override_match_handler,
        governance='audit',
        description='匹配差异例外放行（须填写原因，留痕后再提交/过账）',
        object_type='vendor_invoice',
        category='business',
        permission_required='vendor_invoice:override_match',
        input_schema={
            'type': 'object',
            'required': ['reason'],
            'properties': {
                'invoice_id': {'type': 'integer'},
                'id': {'type': 'integer'},
                'reason': {'type': 'string'},
                'override_reason': {'type': 'string'},
                'line_ids': {'type': 'array', 'items': {'type': 'integer'}},
            },
        },
        output_schema=_vendor_invoice_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'vendor_invoice.override_duplicate',
        vendor_invoice_override_duplicate_handler,
        governance='audit',
        description='重复发票例外放行（同一供应商发票号重复，须填写原因并留痕）',
        object_type='vendor_invoice',
        category='business',
        permission_required='vendor_invoice:override_duplicate',
        input_schema={
            'type': 'object',
            'required': ['reason'],
            'properties': {
                'invoice_id': {'type': 'integer'},
                'id': {'type': 'integer'},
                'reason': {'type': 'string'},
                'override_reason': {'type': 'string'},
                'duplicate_override_reason': {'type': 'string'},
            },
        },
        output_schema=_vendor_invoice_output_schema,
        requires_auth=True,
        idempotent=False,
    )
    registry.register(
        'vendor_invoice.submit',
        vendor_invoice_submit_handler,
        governance='audit',
        description='提交采购发票（草稿 → 已提交；匹配必须无 exception）',
        object_type='vendor_invoice',
        category='business',
        permission_required='vendor_invoice:submit',
        input_schema={
            'type': 'object',
            'properties': {
                'invoice_id': {'type': 'integer'},
                'id': {'type': 'integer'},
            },
        },
        output_schema=_vendor_invoice_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'vendor_invoice.post',
        vendor_invoice_post_handler,
        governance='audit',
        description='过账采购发票（已提交 → 已过账；写 billing / ap_match 单据流边）',
        object_type='vendor_invoice',
        category='business',
        permission_required='vendor_invoice:post',
        input_schema={
            'type': 'object',
            'properties': {
                'invoice_id': {'type': 'integer'},
                'id': {'type': 'integer'},
                'posting_date': {'type': 'string'},
            },
        },
        output_schema=_vendor_invoice_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'vendor_invoice.cancel',
        vendor_invoice_cancel_handler,
        governance='audit',
        description='取消采购发票（草稿/已提交 → 已取消；已过账须走冲销）',
        object_type='vendor_invoice',
        category='business',
        permission_required='vendor_invoice:cancel',
        input_schema={
            'type': 'object',
            'required': ['reason'],
            'properties': {
                'invoice_id': {'type': 'integer'},
                'id': {'type': 'integer'},
                'reason': {'type': 'string'},
            },
        },
        output_schema=_vendor_invoice_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'vendor_invoice.reverse',
        vendor_invoice_reverse_handler,
        governance='audit',
        description='红冲已过账采购发票（posted → reversed；生成红字采购贷项凭证并写红字单据流边）',
        object_type='vendor_invoice',
        category='business',
        permission_required='vendor_invoice:reverse',
        input_schema={
            'type': 'object',
            'properties': {
                'invoice_id': {'type': 'integer'},
                'id': {'type': 'integer'},
                'reason': {'type': 'string'},
                'reversal_reason': {'type': 'string'},
                'invoice_date': {'type': 'string'},
            },
        },
        output_schema=_vendor_invoice_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'vendor_invoice.create_adjustment',
        vendor_invoice_create_adjustment_handler,
        governance='audit',
        description='基于已过账采购发票创建正向调整单（increase 追加 / decrease 冲减；原票保持 posted）',
        object_type='vendor_invoice',
        category='business',
        permission_required='vendor_invoice:create',
        input_schema={
            'type': 'object',
            'required': ['direction'],
            'properties': {
                'invoice_id': {'type': 'integer'},
                'id': {'type': 'integer'},
                'direction': {'type': 'string', 'enum': ['increase', 'decrease']},
                'adjustment_direction': {'type': 'string', 'enum': ['increase', 'decrease']},
                'reason': {'type': 'string'},
                'adjustment_reason': {'type': 'string'},
                'invoice_date': {'type': 'string'},
                'lines': {
                    'type': 'array',
                    'description': '可选；为空表示整单全额调整。元素: invoice_line_id / qty / unit_price / net_amount / tax_amount',
                },
            },
        },
        output_schema=_vendor_invoice_output_schema,
        requires_auth=True,
        idempotent=False,
    )

    # ==================== 单据流 derive / reverse（§9.3.13 S1/S3） ====================
    registry.register(
        'doc_flow.derive',
        doc_flow_derive_handler,
        governance='audit',
        description='按单据流规则批量派生下游单据（幂等：重复执行返回 replayed）',
        object_type='*',
        category='doc_flow',
        permission_required=None,
        input_schema={
            'type': 'object',
            'required': ['rule_id', 'sources'],
            'properties': {
                'rule_id': {'type': 'string'},
                'sources': {'type': 'array', 'description': '源单 id 列表或 {source_id, source_item, quantity} 列表'},
                'target': {'type': 'object', 'description': 'mode=create|append；append 时 data 为抬头覆写'},
                'head_overrides': {'type': 'object'},
            },
        },
        output_schema={
            'type': 'object',
            'properties': {
                'created': {'type': 'array'},
                'replayed': {'type': 'array'},
                'target_ids': {'type': 'array'},
                'edge_ids': {'type': 'array'},
                'totals': {'type': 'object'},
            },
        },
        requires_auth=False,
        idempotent=True,
        operation_type='action',
    )
    registry.register(
        'doc_flow.reverse',
        doc_flow_reverse_handler,
        governance='audit',
        description='补偿任务执行 E6 三档冲销 / 追加补偿（cancel|partial|update|compensate）',
        object_type='*',
        category='doc_flow',
        permission_required=None,
        input_schema={
            'type': 'object',
            'required': ['mode'],
            'properties': {
                'mode': {'type': 'string',
                         'enum': ['cancel', 'partial', 'update', 'compensate', 'none']},
                'edge_ids': {'type': 'array'},
                'ref_id': {'type': 'string'},
                'quantity': {'type': 'number'},
                'return_rule_id': {'type': 'string'},
                'target_data': {'type': 'object'},
            },
        },
        output_schema={
            'type': 'object',
            'properties': {
                'mode': {'type': 'string'},
                'reversed_edge_ids': {'type': 'array'},
                'created_edge_ids': {'type': 'array'},
                'edge_ids': {'type': 'array'},
                'replayed': {'type': 'array'},
                'replay': {'type': 'boolean'},
            },
        },
        requires_auth=False,
        idempotent=True,
        operation_type='action',
    )

    # ==================== W14: 盘点更正（R-VI-60） ====================
    # 盘点单保持 posted 不可逆；更正 = 红冲 post 生成的差异调整单（差异回写链闭合）
    _inventory_count_output_schema = {
        'type': 'object',
        'properties': {
            'count_id': {'type': 'integer'},
            'count_no': {'type': 'string'},
            'status': {'type': 'string'},
            'adjustment_id': {'type': 'integer'},
            'adjustment_no': {'type': 'string'},
            'reversal_adjustment_id': {'type': 'integer'},
            'reversal_adjustment_no': {'type': 'string'},
            'reversal_status': {'type': 'string'},
            'created': {'type': 'integer'},
            'correction_reason': {'type': 'string'},
        },
    }
    registry.register(
        'inventory_count.correct',
        inventory_count_correct_handler,
        governance='audit',
        description='已过账盘点更正（红冲差异调整单，盘点单保持 posted 不可逆）',
        object_type='inventory_count',
        category='business',
        permission_required='inventory_count:correct',
        input_schema={
            'type': 'object',
            'required': ['reason'],
            'properties': {
                'count_id': {'type': 'integer'},
                'inventory_count_id': {'type': 'integer'},
                'id': {'type': 'integer'},
                'reason': {'type': 'string'},
                'correction_reason': {'type': 'string'},
            },
        },
        output_schema=_inventory_count_output_schema,
        requires_auth=True,
        idempotent=False,
    )

    # ==================== 41-45: 销售报价转化 / 状态推进 / 审批 / 行拒绝 ====================
    # convert / revise / renew / copy / submit / accept / withdraw / cancel / reject /
    # approve / approval_reject / expire_stale / margin_preview / 行拒绝
    # 已迁至 sales_quotation.yaml 与 sales_quotation_line.yaml 的 action_runtime 声明（P2-M2-B1）。

    # ==================== 平台级 Case（K4） ====================
    from meta.services.case_service import (
        case_open_handler,
        case_change_stage_handler,
        case_propose_action_handler,
        case_add_line_handler,
        case_add_link_handler,
        case_remove_link_handler,
        case_approve_action_handler,
        case_reject_action_handler,
        case_execute_action_handler,
        case_cancel_action_handler,
        case_resolve_handler,
        case_verify_effectiveness_handler,
        case_close_handler,
        case_reopen_handler,
        case_cancel_handler,
    )

    _case_output_schema = {
        'type': 'object',
        'properties': {
            'success': {'type': 'boolean'},
            'data': {'type': 'object'},
            'message': {'type': 'string'},
        },
    }
    _case_id_props = {
        'case_id': {'type': 'integer'},
        'id': {'type': 'integer'},
    }
    _case_action_id_props = {
        'case_action_id': {'type': 'integer'},
        'action_id': {'type': 'integer'},
        'id': {'type': 'integer'},
    }

    registry.register(
        'case.open',
        case_open_handler,
        governance='audit',
        description='开案（取号、写行/链接、发 case.opened）',
        object_type='case',
        category='business',
        permission_required='case:create',
        input_schema={
            'type': 'object',
            'properties': {
                'case_type_id': {'type': 'integer'},
                'case_type_code': {'type': 'string'},
                'source_object_type': {'type': 'string'},
                'source_object_id': {'type': 'string'},
                'source_doc_no': {'type': 'string'},
                'title': {'type': 'string'},
                'description': {'type': 'string'},
                'reason_code': {'type': 'string'},
                'reason_text': {'type': 'string'},
                'severity': {'type': 'string'},
                'detected_at': {'type': 'string'},
                'due_at': {'type': 'string'},
                'case_no': {'type': 'string'},
                'currency': {'type': 'string'},
                'liability_party_type': {'type': 'string'},
                'org_id': {'type': 'integer'},
                'lines': {'type': 'array'},
                'links': {'type': 'array'},
            },
        },
        output_schema=_case_output_schema,
        requires_auth=True,
        idempotent=False,
    )

    registry.register(
        'case.change_stage',
        case_change_stage_handler,
        governance='audit',
        description='推进案件阶段（只能前进，阶段须在类型配置内）',
        object_type='case',
        category='business',
        permission_required='case:update',
        input_schema={
            'type': 'object',
            'required': ['stage'],
            'properties': dict(_case_id_props, stage={'type': 'string'}),
        },
        output_schema=_case_output_schema,
        requires_auth=True,
        idempotent=True,
    )

    registry.register(
        'case.propose_action',
        case_propose_action_handler,
        governance='audit',
        description='提出处置/措施动作（数量守恒、责任方、审批判定）',
        object_type='case',
        category='business',
        permission_required='case:propose_action',
        input_schema={
            'type': 'object',
            'required': ['action_code'],
            'properties': {
                **_case_id_props,
                'action_code': {'type': 'string'},
                'case_line_id': {'type': 'integer'},
                'qty': {'type': 'number'},
                'amount': {'type': 'number'},
                'reason_code': {'type': 'string'},
                'batch_key': {'type': 'string'},
                'liability_party_type': {'type': 'string'},
                'external_ref': {'type': 'string'},
                'remark': {'type': 'string'},
            },
        },
        output_schema=_case_output_schema,
        requires_auth=True,
        idempotent=False,
    )

    registry.register(
        'case.add_line',
        case_add_line_handler,
        governance='audit',
        description='新增案例受影响行（仅未终态案件）',
        object_type='case',
        category='business',
        permission_required='case:update',
        input_schema={
            'type': 'object',
            'required': ['qty_affected'],
            'properties': {
                **_case_id_props,
                'source_line_type': {'type': 'string'},
                'source_line_id': {'type': 'string'},
                'item_id': {'type': 'integer'},
                'qty_affected': {'type': 'number'},
                'batch_key': {'type': 'string'},
                'remark': {'type': 'string'},
            },
        },
        output_schema=_case_output_schema,
        requires_auth=True,
        idempotent=False,
    )

    registry.register(
        'case.add_link',
        case_add_link_handler,
        governance='audit',
        description='新增案例关联（多态对象引用）',
        object_type='case',
        category='business',
        permission_required='case:update',
        input_schema={
            'type': 'object',
            'required': ['relation', 'object_type', 'object_id'],
            'properties': {
                **_case_id_props,
                'relation': {'type': 'string'},
                'object_type': {'type': 'string'},
                'object_id': {'type': 'string'},
                'direction': {'type': 'string'},
                'remark': {'type': 'string'},
            },
        },
        output_schema=_case_output_schema,
        requires_auth=True,
        idempotent=False,
    )

    registry.register(
        'case.remove_link',
        case_remove_link_handler,
        governance='audit',
        description='移除案例关联（按 case_id 限定）',
        object_type='case',
        category='business',
        permission_required='case:update',
        input_schema={
            'type': 'object',
            'required': ['link_id'],
            'properties': {**_case_id_props, 'link_id': {'type': 'integer'}},
        },
        output_schema=_case_output_schema,
        requires_auth=True,
        idempotent=True,
    )

    registry.register(
        'case.approve_action',
        case_approve_action_handler,
        governance='audit',
        description='审批通过动作（K5 接线审批任务）',
        object_type='case',
        category='business',
        permission_required='case:approve_action',
        input_schema={
            'type': 'object',
            'properties': dict(_case_action_id_props, comment={'type': 'string'}),
        },
        output_schema=_case_output_schema,
        requires_auth=True,
        idempotent=True,
    )

    registry.register(
        'case.reject_action',
        case_reject_action_handler,
        governance='audit',
        description='审批驳回动作（K5 接线审批任务）',
        object_type='case',
        category='business',
        permission_required='case:approve_action',
        input_schema={
            'type': 'object',
            'properties': dict(_case_action_id_props, comment={'type': 'string'}),
        },
        output_schema=_case_output_schema,
        requires_auth=True,
        idempotent=True,
    )

    registry.register(
        'case.execute_action',
        case_execute_action_handler,
        governance='audit',
        description='执行已批准动作（CAS 幂等，落 result/外部引用）',
        object_type='case',
        category='business',
        permission_required='case:execute_action',
        input_schema={
            'type': 'object',
            'properties': dict(_case_action_id_props),
        },
        output_schema=_case_output_schema,
        requires_auth=True,
        idempotent=True,
    )

    registry.register(
        'case.cancel_action',
        case_cancel_action_handler,
        governance='audit',
        description='取消未执行动作',
        object_type='case',
        category='business',
        permission_required='case:cancel_action',
        input_schema={
            'type': 'object',
            'properties': dict(_case_action_id_props, reason={'type': 'string'}),
        },
        output_schema=_case_output_schema,
        requires_auth=True,
        idempotent=True,
    )

    registry.register(
        'case.resolve',
        case_resolve_handler,
        governance='audit',
        description='标记解决（处置动作须已终结）',
        object_type='case',
        category='business',
        permission_required='case:resolve',
        input_schema={
            'type': 'object',
            'properties': dict(
                _case_id_props,
                close_code={'type': 'string'},
                note={'type': 'string'},
            ),
        },
        output_schema=_case_output_schema,
        requires_auth=True,
        idempotent=True,
    )

    registry.register(
        'case.verify_effectiveness',
        case_verify_effectiveness_handler,
        governance='audit',
        description='效果验证（建并执行 effectiveness_verify 动作）',
        object_type='case',
        category='business',
        permission_required='case:resolve',
        input_schema={
            'type': 'object',
            'properties': dict(
                _case_id_props,
                evidence_ref={'type': 'string'},
                effective={'type': 'boolean'},
            ),
        },
        output_schema=_case_output_schema,
        requires_auth=True,
        idempotent=True,
    )

    registry.register(
        'case.close',
        case_close_handler,
        governance='audit',
        description='关闭案件（校验验证/证据要求）',
        object_type='case',
        category='business',
        permission_required='case:close',
        input_schema={
            'type': 'object',
            'properties': dict(_case_id_props, evidence_ref={'type': 'string'}),
        },
        output_schema=_case_output_schema,
        requires_auth=True,
        idempotent=True,
    )

    registry.register(
        'case.reopen',
        case_reopen_handler,
        governance='audit',
        description='重开已关闭案件（原因必填，reopen_count+1）',
        object_type='case',
        category='business',
        permission_required='case:reopen',
        input_schema={
            'type': 'object',
            'required': ['reason'],
            'properties': dict(_case_id_props, reason={'type': 'string'}),
        },
        output_schema=_case_output_schema,
        requires_auth=True,
        idempotent=True,
    )

    registry.register(
        'case.cancel',
        case_cancel_handler,
        governance='audit',
        description='取消案件（非终态；释放 critical 挂起）',
        object_type='case',
        category='business',
        permission_required='case:cancel',
        input_schema={
            'type': 'object',
            'properties': dict(_case_id_props, reason={'type': 'string'}),
        },
        output_schema=_case_output_schema,
        requires_auth=True,
        idempotent=True,
    )

    # [K10a 2026-11-20] 详情动作可用性 provider（Case 领域状态规则）
    try:
        from meta.services.case_action_policy import register_case_availability
        register_case_availability()
    except Exception as e:  # noqa: BLE001 - 可用性注册失败不阻断动作注册
        logger.warning("[BO Action] Case 动作可用性注册失败: %s", str(e))

    # ==================== 41-43: 供应商寄售消耗（spec §5 / §13 P0-2） ====================
    _consignment_consumption_output_schema = {
        'type': 'object',
        'properties': {
            'id': {'type': 'integer'},
            'consumption_no': {'type': 'string'},
            'status': {'type': 'string'},
            'idempotent': {'type': 'boolean'},
            'line_count': {'type': 'integer'},
            'lines': {'type': 'array', 'items': {'type': 'object'}},
        },
    }
    registry.register(
        'consignment_consumption.create',
        consignment_consumption_create_handler,
        governance='audit_scope',
        org_scope={'param_field': 'org_id'},
        description='创建寄售消耗草稿（幂等键唯一；行做寄售白名单与目标校验）',
        object_type='consignment_consumption',
        category='business',
        permission_required='consignment_consumption:create',
        input_schema={
            'type': 'object',
            'required': ['org_id', 'supplier_party_id', 'lines'],
            'properties': {
                'org_id': {'type': 'integer'},
                'supplier_party_id': {'type': 'integer'},
                'consumption_date': {'type': 'string'},
                'source_doc_type': {'type': 'string'},
                'source_doc_id': {'type': 'integer'},
                'idempotency_key': {'type': 'string'},
                'remark': {'type': 'string'},
                'lines': {'type': 'array', 'items': {'type': 'object'}},
            },
        },
        output_schema=_consignment_consumption_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'consignment_consumption.confirm',
        consignment_consumption_confirm_handler,
        governance='audit',
        description='确认寄售消耗（draft → confirmed：写库存 + 价格快照）',
        object_type='consignment_consumption',
        category='business',
        permission_required='consignment_consumption:confirm',
        input_schema={
            'type': 'object',
            'properties': {
                'consumption_id': {'type': 'integer'},
                'consignment_id': {'type': 'integer'},
                'consumption_no': {'type': 'string'},
                'id': {'type': 'integer'},
                'transaction_date': {'type': 'string'},
            },
        },
        output_schema=_consignment_consumption_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'consignment_consumption.reverse',
        consignment_consumption_reverse_handler,
        governance='audit',
        description='红冲寄售消耗（confirmed → reversed；已结算行拒绝）',
        object_type='consignment_consumption',
        category='business',
        permission_required='consignment_consumption:reverse',
        input_schema={
            'type': 'object',
            'properties': {
                'consumption_id': {'type': 'integer'},
                'consignment_id': {'type': 'integer'},
                'consumption_no': {'type': 'string'},
                'id': {'type': 'integer'},
                'reason': {'type': 'string'},
                'transaction_date': {'type': 'string'},
            },
        },
        output_schema=_consignment_consumption_output_schema,
        requires_auth=True,
        idempotent=True,
    )

    # ==================== 44-48: 供应商寄售结算（spec §5 / §13 P0-3） ====================
    _consignment_settlement_output_schema = {
        'type': 'object',
        'properties': {
            'id': {'type': 'integer'},
            'settlement_no': {'type': 'string'},
            'status': {'type': 'string'},
            'total_qty': {'type': 'number'},
            'total_amount': {'type': 'number'},
            'idempotent': {'type': 'boolean'},
            'line_count': {'type': 'integer'},
            'lines': {'type': 'array', 'items': {'type': 'object'}},
        },
    }
    registry.register(
        'consignment_settlement.generate',
        consignment_settlement_generate_handler,
        governance='audit_scope',
        org_scope={'param_field': 'org_id'},
        description='按供应商 + 期间生成寄售结算草稿（同一期间幂等）',
        object_type='consignment_settlement',
        category='business',
        permission_required='consignment_settlement:generate',
        input_schema={
            'type': 'object',
            'required': ['org_id', 'supplier_party_id',
                         'period_start', 'period_end'],
            'properties': {
                'org_id': {'type': 'integer'},
                'supplier_party_id': {'type': 'integer'},
                'currency_id': {'type': 'integer'},
                'period_start': {'type': 'string'},
                'period_end': {'type': 'string'},
            },
        },
        output_schema=_consignment_settlement_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'consignment_settlement.issue',
        consignment_settlement_issue_handler,
        governance='audit',
        description='发布寄售结算单（draft → issued：合计冻结）',
        object_type='consignment_settlement',
        category='business',
        permission_required='consignment_settlement:issue',
        input_schema={
            'type': 'object',
            'properties': {
                'settlement_id': {'type': 'integer'},
                'settlement_no': {'type': 'string'},
                'id': {'type': 'integer'},
            },
        },
        output_schema=_consignment_settlement_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'consignment_settlement.reverse',
        consignment_settlement_reverse_handler,
        governance='audit',
        description='红冲寄售结算单（draft/issued → reversed；有匹配边拒绝）',
        object_type='consignment_settlement',
        category='business',
        permission_required='consignment_settlement:reverse',
        input_schema={
            'type': 'object',
            'properties': {
                'settlement_id': {'type': 'integer'},
                'settlement_no': {'type': 'string'},
                'id': {'type': 'integer'},
                'reason': {'type': 'string'},
            },
        },
        output_schema=_consignment_settlement_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'consignment_settlement.close',
        consignment_settlement_close_handler,
        governance='audit',
        description='关闭寄售结算单（issued → closed）',
        object_type='consignment_settlement',
        category='business',
        permission_required='consignment_settlement:close',
        input_schema={
            'type': 'object',
            'properties': {
                'settlement_id': {'type': 'integer'},
                'settlement_no': {'type': 'string'},
                'id': {'type': 'integer'},
            },
        },
        output_schema=_consignment_settlement_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'consignment_settlement.confirm_supplier',
        consignment_settlement_confirm_supplier_handler,
        governance='audit',
        description='登记供应商对结算单的确认时间',
        object_type='consignment_settlement',
        category='business',
        permission_required='consignment_settlement:confirm_supplier',
        input_schema={
            'type': 'object',
            'properties': {
                'settlement_id': {'type': 'integer'},
                'settlement_no': {'type': 'string'},
                'id': {'type': 'integer'},
            },
        },
        output_schema=_consignment_settlement_output_schema,
        requires_auth=True,
        idempotent=True,
    )

    # [CUSTOMER_CONSIGNMENT 2026-11-21] 客户寄售消耗动作（create/confirm/reverse/
    #   generate_invoice）；动作在 YAML ui_view_config 中声明，元数据契约要求
    #   registry 可解析，故随 register_all_bo_actions 一并注册。
    from meta.services.customer_consignment_actions import (
        register_customer_consignment_actions,
    )
    register_customer_consignment_actions(registry)

    # ==================== MDM-P1: 主数据整单合并审批（FR-7） ====================
    _merge_output_schema = {
        'type': 'object',
        'properties': {
            'success': {'type': 'boolean'},
            'data': {'type': 'object'},
            'message': {'type': 'string'},
        },
    }
    _merge_input_schema = {
        'type': 'object',
        'properties': {
            'object_type': {'type': 'string'},
            'source_id': {'type': ['integer', 'string']},
            'target_id': {'type': ['integer', 'string']},
            'source_uid': {'type': 'string'},
            'target_uid': {'type': 'string'},
            'comment': {'type': 'string'},
        },
    }
    # 权限码必须写成字面量：门禁 R1 的声明位 D 只静态识别
    # ``permission_required='...'``，拼接写法会让 R2 漏检。
    registry.register(
        'master_data.merge.approve',
        master_data_merge_approve_handler,
        governance='audit',
        description='主数据整单合并审批通过（回执 new_status）',
        object_type='party',
        category='business',
        permission_required='master_data:merge_approve',
        input_schema=_merge_input_schema,
        output_schema=_merge_output_schema,
        requires_auth=True,
        idempotent=True,
    )
    registry.register(
        'master_data.merge.reject',
        master_data_merge_reject_handler,
        governance='audit',
        description='主数据整单合并审批驳回（回执 new_status）',
        object_type='party',
        category='business',
        permission_required='master_data:merge_reject',
        input_schema=_merge_input_schema,
        output_schema=_merge_output_schema,
        requires_auth=True,
        idempotent=True,
    )

    logger.info(f"[BO Action] Registered {len(registry.list_ids())} business action(s)")

    # [B1 2026-10-02] 注册契约机器校验（idempotent / 前置条件 / 参数 schema / 返回契约）
    # 固化形状 → 跨应用同一注册形状；warn-only，不阻断启动（与 schema sync 同容错口径）
    try:
        from meta.core.bo_action_contract import report_registry_contracts
        report_registry_contracts(registry)
    except Exception as e:  # noqa: BLE001
        logger.warning("[BO Action] 契约校验跳过: %s", str(e))
