# -*- coding: utf-8 -*-
"""
[MODULE] 错误码 fix_hint 表 (v3.18 D.6/M.6)
[DESCRIPTION] 给 AI Coding Agent 直接消费的修复建议

使用:
  from meta.core.error_fix_hints import get_fix_hint

  hint = get_fix_hint('E001')  # → "检查 meta/api/auth.py:42 ..."

设计:
- 跟 ErrorCode 一一对应
- AI 自动推断 (v3.17 决策): 静态 fallback + 运行时从 stack trace 推断
- 见_also: 相关文件路径 (Agent 可用 grep 找)
"""
from typing import Optional


# [DECORATIVE] v3.18: fix_hint 表 (静态 + 文档化)
FIX_HINTS = {
    # 鉴权类
    'unauthorized': {
        'fix_hint': '检查 requests.Session() + dev-login 流程是否完成. 看 meta/api/auth.py:42 dev_login 实现.',
        'see_also': ['meta/api/auth.py', 'tests/fixtures/admin_token.py'],
    },
    'token_expired': {
        'fix_hint': 'Token 过期, 重新调 dev-login. 看 meta/services/token_service.py 寿命配置.',
        'see_also': ['meta/services/token_service.py'],
    },
    'token_blacklisted': {
        'fix_hint': 'Token 已失效 (logout/bump version). 重新 dev-login 即可.',
        'see_also': ['meta/services/token_version_service.py'],
    },
    'auth_service_error': {
        'fix_hint': '认证服务异常, 看 meta/services/auth_provider.py. 检查 DB 连接 + user 表.',
        'see_also': ['meta/services/auth_provider.py', 'meta/architecture.db'],
    },
    'forbidden': {
        'fix_hint': '权限不足. 检查 user.roles 和 permission. 看 meta/core/interceptors/permission_interceptor.py.',
        'see_also': ['meta/core/interceptors/permission_interceptor.py'],
    },
    'admin_required': {
        'fix_hint': '需要 admin 权限. 用 admin 用户登录, 或调整 action 的 role 要求.',
        'see_also': ['meta/api/bo_action_api.py'],
    },

    # Action 业务
    'action_not_found': {
        'fix_hint': 'Action 不存在. 检查 meta/services/bo_action_service.py action 注册, 或确认 action_id 拼写.',
        'see_also': ['meta/services/bo_action_service.py', 'meta/services/actions/'],
    },
    'action_validation_error': {
        'fix_hint': 'Action 参数验证失败. 看 meta/services/bo_action_service.py 的 schema. 确认输入字段类型/必填.',
        'see_also': ['meta/services/bo_action_service.py'],
    },
    'action_handler_error': {
        'fix_hint': 'Action handler 抛错. 看具体 message 和 stack trace, 找对应 handler 实现.',
        'see_also': ['meta/services/actions/'],
    },
    'action_params_missing': {
        'fix_hint': '必填参数缺失. 看 action schema (YAML/YAML service) 必填字段.',
        'see_also': ['meta/services/bo_action_service.py'],
    },
    'action_permission_denied': {
        'fix_hint': 'Action 权限拒绝. 看 permission_intersector 的 role/permission 规则.',
        'see_also': ['meta/core/interceptors/permission_interceptor.py'],
    },

    # Subflow
    'subflow_timeout': {
        'fix_hint': 'Subflow step 超时. 增加 timeout_ms 或优化 step 实现.',
        'see_also': ['meta/services/subflow_engine.py'],
    },
    'subflow_template_not_found': {
        'fix_hint': 'Subflow 模板不存在. 看 meta/api/subflow_api.py _subflow_template GET.',
        'see_also': ['meta/api/subflow_api.py'],
    },

    # DB
    'db_integrity_error': {
        'fix_hint': 'DB 完整性错误. 看具体 message, 通常是外键/唯一约束. 检查 SQL.',
        'see_also': ['meta/core/db/connection_pool.py'],
    },
    'db_locked': {
        'fix_hint': 'DB 锁. 等待或重试, 不要并发写. 看 connection_pool + WriteQueue.',
        'see_also': ['meta/core/db/connection_pool.py'],
    },
    'db_wal_too_large': {
        'fix_hint': 'WAL 文件 > 1MB. 跑 backup_db.py --check 或手动 checkpoint.',
        'see_also': ['scripts/backup_db.py', 'meta/core/db_health_monitor.py'],
    },

    # [v1.0.1] 权限 derivation 错码
    'parent_permission_denied': {
        'fix_hint': (
            '[v1.0.1 D9] 缺少父资源的 read 权限. env PARENT_READ_STRICT_MODE=true 升级触发. '
            '解决: 1) 给用户/角色授予 {parent}:read 权限, 或 2) 关闭 strict 模式. '
            '看 meta/core/interceptors/permission_interceptor.py:_check_parent_read_advisory.'
        ),
        'see_also': [
            'meta/core/interceptors/permission_interceptor.py',
            'meta/core/bo_yaml_cache.py',
            'docs/specs/spec-permission-derivation-parent-read-2026-06-08-v1.0.md',
        ],
    },
    'err_chain_read_denied': {
        'fix_hint': (
            '[v1.0.1 D10] 写子资源时链中任一 read 权限缺失 (env CHAIN_DERIVATION_STRICT_MODE=true 升级触发). '
            '解决: 1) 给 user/role 授予 chain 中任一 BO 的 read 权限, 或 2) 关闭 strict 模式. '
            '看 meta/core/interceptors/permission_interceptor.py:_check_chain_read.'
        ),
        'see_also': [
            'meta/core/interceptors/permission_interceptor.py',
            'meta/core/bo_yaml_cache.py:get_parent_chain',
            'docs/specs/spec-permission-derivation-parent-read-2026-06-08-v1.0.md#fr-003b',
        ],
    },
    'err_chain_instance_out_of_scope': {
        'fix_hint': (
            '[v1.0.1 D13] 写操作实例越权 — target 的 parent chain 中有 instance 不在 user data_scope 范围. '
            '解决: 1) 给 user 分配正确的数据权限 (覆盖 parent chain instances), '
            '或 2) 检查 target_id 是否合法, 3) 看 _resolve_parent_chain() 是否能正确解析 FK. '
            '实例级硬拒, 不是 audit-only.'
        ),
        'see_also': [
            'meta/core/interceptors/permission_interceptor.py',
            'meta/core/bo_yaml_cache.py:resolve_parent_chain',
            'docs/specs/spec-permission-derivation-parent-read-2026-06-08-v1.0.md#fr-003b2',
        ],
    },

    # 单据流工作台只读契约（spec-doc-flow-reversal-return §11.6.11 U1-05）
    'DOC_FLOW_WORKBENCH_PARAM_UNKNOWN': {
        'fix_hint': '请求包含契约未声明的参数；刷新 /rules/effective 后仅提交声明字段。',
        'see_also': ['meta/core/doc_flow_workbench_contract.py'],
    },
    'DOC_FLOW_TARGET_NOT_SAVED': {
        'fix_hint': '追加模式需先保存目标单据；请提供已保存的 target.id 后重试。',
        'see_also': ['meta/core/doc_flow_workbench_contract.py',
                     'meta/api/doc_flow_api.py'],
    },
    'DOC_FLOW_APPEND_UNSUPPORTED': {
        'fix_hint': '当前规则未声明 target_line_bo，仅支持创建模式；请改用 create 或调整规则。',
        'see_also': ['meta/core/doc_flow_workbench_contract.py'],
    },
    'DOC_FLOW_SOURCE_ALREADY_LINKED': {
        'fix_hint': '该上游行已挂到当前目标单据；请选择其他行或先解除已有挂载。',
        'see_also': ['meta/core/doc_flow_workbench_contract.py',
                     'meta/services/doc_flow_service.py'],
    },
    'DOC_FLOW_GROUP_OVERRIDE_INVALID': {
        'fix_hint': '分组覆盖非法：仅允许 group_overrides[{group_key, head, exclude}] 且 head 字段必须可编辑。',
        'see_also': ['meta/core/doc_flow_workbench_contract.py'],
    },
    'DOC_FLOW_HEAD_CONTEXT_MISMATCH': {
        'fix_hint': '目标头上下文的目标/来源类型与规则声明不一致；请核对规则类型映射。',
        'see_also': ['meta/core/doc_flow_workbench_contract.py'],
    },
    'DOC_FLOW_QTY_EXCEEDED': {
        'fix_hint': '本次数量超过上游未结量；调低数量或释放其他占用后重试。',
        'see_also': ['meta/core/doc_flow_conversion.py'],
    },
    'DOC_FLOW_SELECTION_INVALID': {
        'fix_hint': '选单模式仅允许 push/select/append，且 selection_conditions 仅允许 select/append 键。',
        'see_also': ['meta/core/doc_flow_workbench_contract.py'],
    },
    'DOC_FLOW_TARGET_BO_MISMATCH': {
        'fix_hint': '请求的目标对象与规则 target_bo 不一致；请使用规则声明的目标对象。',
        'see_also': ['meta/core/doc_flow_workbench_contract.py'],
    },
    'DOC_FLOW_TARGET_MODE_INVALID': {
        'fix_hint': '目标模式仅允许 create/append；请使用 /rules/effective 下发的 target_modes。',
        'see_also': ['meta/core/doc_flow_workbench_contract.py'],
    },
    'DOC_FLOW_FORBIDDEN': {
        'fix_hint': '当前用户缺少对象读/写权限；请授予源读、目标创建/更新权限后重试。',
        'see_also': ['meta/api/doc_flow_api.py'],
    },
    # [L25 S9-2/S9-3] 逆向/红字/退货/调整
    'DOC_FLOW_REVERSAL_OVER_QTY': {
        'fix_hint': '本次冲销数量超过原边可冲量；请调低数量或核对已红字/已冲销量。',
        'see_also': ['meta/core/doc_flow_reversal.py'],
    },
    'DOC_FLOW_REVERSAL_ANCHOR_MISSING': {
        'fix_hint': '无法唯一解析原边或冲销锚非法；请使用 reversal_anchor=explicit 提供原边 ID。',
        'see_also': ['meta/core/doc_flow_derive_engine.py'],
    },
    'DOC_FLOW_REVERSAL_DOWNSTREAM_BLOCKED': {
        'fix_hint': '原边目标已有下游 active 边；请先处理下游，或显式填写强冲原因（force+reason）。',
        'see_also': ['meta/core/doc_flow_derive_engine.py'],
    },
    'DOC_FLOW_REVERSAL_EDGE_REVERSED': {
        'fix_hint': '原边已非 active；请刷新追溯并选择仍生效的原边。',
        'see_also': ['meta/core/doc_flow_reversal.py'],
    },
    'DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED': {
        'fix_hint': '目标 BO 未声明 doc_effect.reversal 元数据（to_state/from_states/faces 或 create_document）；请先补齐 BO 元数据。',
        'see_also': ['meta/core/doc_flow_rule_validation.py'],
    },
    'DOC_FLOW_RED_DOC_REQUIRED': {
        'fix_hint': '目标 BO 缺少红字/贷项语义；请在 doc_effect.reversal 声明 create_document/ref_field 或维护 type_definitions.reversal_type_id。',
        'see_also': ['meta/core/doc_flow_rule_validation.py'],
    },
    'DOC_FLOW_RETURN_ORIGIN_REQUIRED': {
        'fix_hint': '退货正向派生必须填写原单/原行引用（origin_doc_type/origin_doc_id/origin_line_id）。',
        'see_also': ['meta/core/doc_flow_derive_engine.py'],
    },
    'DOC_FLOW_RETURN_SOURCE_INVALID': {
        'fix_hint': '退货来源引用或可退基准不可解析；请检查原单行是否存在及 return_base_field 声明。',
        'see_also': ['meta/core/doc_flow_derive_engine.py'],
    },
    'DOC_FLOW_RETURN_QTY_EXCEEDED': {
        'fix_hint': '本次退货数量超过可退量（原单基准 − 已退）；请调低数量或核对已退明细。',
        'see_also': ['meta/core/doc_flow_derive_engine.py'],
    },
    'DOC_FLOW_RULE_META_INCOMPLETE': {
        'fix_hint': '规则字段未完成 schema/存储/校验/消费者/UI 元数据闭环；请补齐后发布。',
        'see_also': ['meta/core/doc_flow_rule_fields.py'],
    },
    'DOC_FLOW_RULE_CONFLICT': {
        'fix_hint': '相同 source/target/pool 已存在语义冲突规则；请更换 pool 或登记显式组合例外。',
        'see_also': ['meta/core/doc_flow_rule_validation.py'],
    },
    'DOC_FLOW_SINGLE_FACT_IDENTITY_UNSUPPORTED': {
        'fix_hint': '边表缺少结构化身份列（biz_ref_type/biz_ref_id 等）；请先执行 v677 迁移。',
        'see_also': ['meta/core/doc_flow_identity.py'],
    },
    'DOC_FLOW_METRIC_BASIS_UNRESOLVED': {
        'fix_hint': '指标基准/原单引用不可解析（fail-closed）；请补齐原单行引用与基准量后重试。',
        'see_also': ['meta/core/doc_flow_metrics.py'],
    },
    'DOC_FLOW_METRIC_OVER_BASIS': {
        'fix_hint': '用量超过基准量；请检查已消耗/已退数量，勿超基准提交。',
        'see_also': ['meta/core/doc_flow_metrics.py'],
    },
    'DOC_FLOW_REVERSAL_WRITE_FAILED': {
        'fix_hint': '逆向事实追加失败且事务已回滚；请检查原边状态/身份列/数量守恒后重试。',
        'see_also': ['meta/core/doc_flow_reversal.py'],
    },
    'DOC_FLOW_REVERSAL_BATCH_UNSUPPORTED': {
        'fix_hint': '红字/部分冲销规则不支持批量 /derive；请使用 /api/v2/doc-flow/adjust/apply 按原边逐条追加。',
        'see_also': ['meta/core/doc_flow_batch_engine.py'],
    },
    'DOC_FLOW_ADJUST_ACTION_INVALID': {
        'fix_hint': '调整动作仅支持 increase（normal 规则）或 decrease（red_ink/counter 规则）；请核对规则 edge_kind。',
        'see_also': ['meta/services/doc_flow_service.py'],
    },
    'DOC_FLOW_ADJUST_REASON_REQUIRED': {
        'fix_hint': '强冲（force=true）必须填写 reason 说明，并记录审计。',
        'see_also': ['meta/services/doc_flow_service.py'],
    },
    'DOC_FLOW_EXTERNAL_EDGE_NOT_ADJUSTABLE': {
        'fix_hint': '外部/非数量事实边（如 collab 或未声明 edge_kind）仅作参考，不可调整；请仅对本侧数量事实边发起红字/部分冲销。',
        'see_also': ['meta/core/doc_flow_preview.py', 'meta/services/doc_flow_service.py'],
    },
    # [B1 2026-12-23] 主数据单一事实修复
    'MERGE_OBJECT_UNSUPPORTED': {
        'fix_hint': '当前仅支持已声明合并能力的业务伙伴（party/person）合并；对象需在 schema master_data_profile.merge 声明 enabled: true。',
        'see_also': ['meta/core/master_data_merge.py', 'meta/schemas/party.yaml'],
    },
    'MERGE_TENANT_UNRESOLVED': {
        'fix_hint': '记录租户归属为空（tenant_id 为 NULL），先补齐记录租户归属再合并。',
        'see_also': ['meta/core/master_data_merge.py'],
    },
    'DUPLICATE_CHECK_UNAVAILABLE': {
        'fix_hint': '查重服务暂不可用（数据源缺失或查询异常），稍后重试或联系管理员检查数据库。',
        'see_also': ['meta/core/master_data.py', 'meta/api/bo/actions.py'],
    },
    'MASTER_DATA_GUARD_UNAVAILABLE': {
        'fix_hint': '税率/汇率/单位主数据校验查询失败，已阻断写入；检查数据库连接后重试。',
        'see_also': ['meta/services/tax_guard_service.py', 'meta/services/currency_rate_guard_service.py', 'meta/services/uom_conversion_guard_service.py'],
    },
}


def get_fix_hint(error_code: str) -> Optional[dict]:
    """[DECORATIVE] D.6: 查 fix_hint"""
    return FIX_HINTS.get(error_code)


def get_all_codes() -> list:
    """[DECORATIVE] M.6: 列出所有错误码 (用于 /_error_codes 端点)"""
    return list(FIX_HINTS.keys())


def get_codes_count() -> int:
    return len(FIX_HINTS)
