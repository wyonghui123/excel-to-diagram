# -*- coding: utf-8 -*-
"""BO Action 注册模块（组合根）。

[DTBO-13 2026-12-26] 原 server.py L663-1067 的 26 个 Python `bo_action_registry.register`
注册块已全部声明化：
- 18 个平台级动作 → meta/config/platform_actions.yaml（批 A–D）
- 8 个 auth/profile/crud 动作 → meta/config/platform_actions.yaml（续批 6A–6C）

本文件只保留：
1. `register_all_bo_actions(registry)` 入口：先按声明注册（platform_actions.yaml →
   meta/schemas/*.yaml 的 action_runtime），再注入动作可用性 provider 与契约校验；
2. 供 server.py create_app() 与 ApplicationBuilder.with_bo_actions() 复用。

[B1 2026-10-02] 注册尾部执行「注册契约机器校验」（见 meta/core/bo_action_contract.py）：
  idempotent / 前置条件 preconditions / 参数 schema / 返回契约四要件的固化与校验。
"""
import logging

logger = logging.getLogger(__name__)


def _register_declared(registry):
    """[P2-M1 2026-11-22] 按声明注册动作。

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

    # 声明注册：platform_actions.yaml → meta/schemas/*.yaml 的 action_runtime
    _register_declared(registry)

    # [K10a 2026-11-20] 详情动作可用性 provider（Case 领域状态规则）
    try:
        from meta.services.case_action_policy import register_case_availability
        register_case_availability()
    except Exception as e:  # noqa: BLE001 - 可用性注册失败不阻断动作注册
        logger.warning("[BO Action] Case 动作可用性注册失败: %s", str(e))

    # [B6-T8 2026-12-15] 知识文章动作可用性 provider（生命周期状态约束）
    try:
        from meta.services.kb_article_service import (
            register_kb_article_availability,
        )
        register_kb_article_availability()
    except Exception as e:  # noqa: BLE001
        logger.warning("[BO Action] KB Article 动作可用性注册失败: %s", str(e))

    # [CUSTOMER_CONSIGNMENT 2026-11-21] 客户寄售消耗动作（create/confirm/reverse/
    #   generate_invoice）；动作在 YAML ui_view_config 中声明，元数据契约要求
    #   registry 可解析，故随 register_all_bo_actions 一并注册。
    from meta.services.customer_consignment_actions import (
        register_customer_consignment_actions,
    )
    register_customer_consignment_actions(registry)

    logger.info(f"[BO Action] Registered {len(registry.list_ids())} business action(s)")

    # [B1 2026-10-02] 注册契约机器校验（idempotent / 前置条件 / 参数 schema / 返回契约）
    # 固化形状 → 跨应用同一注册形状；warn-only，不阻断启动（与 schema sync 同容错口径）
    try:
        from meta.core.bo_action_contract import report_registry_contracts
        report_registry_contracts(registry)
    except Exception as e:  # noqa: BLE001
        logger.warning("[BO Action] 契约校验跳过: %s", str(e))
