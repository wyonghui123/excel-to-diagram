# -*- coding: utf-8 -*-
"""
Feature Flags — 全局特性开关

【背景 2026-06-04】
Spec v1.3 (data-permission-unified-model) 引入运行时动态展开，
需要 Feature Flag 控制开关以支持灰度回滚。

用法：
    from meta.core.feature_flags import is_enabled

    if is_enabled('ENABLE_RUNTIME_RESOLUTION'):
        # 新逻辑
        ...
    else:
        # 老逻辑（回滚）
        ...

环境变量（设置即生效）：
    ENABLE_RUNTIME_RESOLUTION=true   # 拦截器运行时动态展开
    ENABLE_OWNER_FILTER=true         # Owner 过滤
    ENABLE_DRAFT_PATTERN=true        # Draft 模式通用化
"""
import os
from threading import Lock


_LOCK = Lock()
_CACHE = {}


def _get_env_bool(key: str, default: bool = True) -> bool:
    """读取环境变量为 bool"""
    val = os.getenv(key)
    if val is None:
        return default
    return val.lower() in ('true', '1', 'yes', 'on')


# 默认配置（按 Spec v1.3 设定）
DEFAULT_FLAGS = {
    # 拦截器运行时动态展开（替代双写）
    'ENABLE_RUNTIME_RESOLUTION': True,
    # Owner 过滤作为记录级可见性
    'ENABLE_OWNER_FILTER': True,
    # Draft 模式通用化
    'ENABLE_DRAFT_PATTERN': True,
    # 重复配置警告
    'ENABLE_DUP_CONFIG_WARNING': True,
    # [M4.5 2026-06-05] v2 路径（ListService / AssocQueryService）流量切换
    # 默认 false：所有路径仍走 v1（_do_list / _query_*）
    # 灰度打开：USE_V2_QUERY_LIST=true 切到 ListService
    # [审计 2026-12-14] 当前未接线：全仓无 is_enabled('USE_V2_QUERY_*') 消费方，
    # 打开也不生效；接线前请先在调用侧加分支并补 smoke。
    'USE_V2_QUERY_LIST': False,
    'USE_V2_QUERY_ASSOC': False,
    # [R2b 2026-11-21] 旧 `state_field_policies` 弃用告警（默认关闭，避免逐对象刷屏）。
    # 打开：FIELD_POLICY_LEGACY_WARN=true
    'FIELD_POLICY_LEGACY_WARN': False,
    # [A9/M6 2026-11-25] 作业层（WMS work execution）总开关。
    # 默认 false：未启用的仓/环境不得创建或确认 task_kind 非空任务。
    'ENABLE_WMS_WORK_EXECUTION': False,
    # [HU 加固 2026-12-01] HU 作业层单一事实源加固总开关（spec §9.5 Phase 2/3）。
    # 默认 true：启用建箱原子性/单父/冲销补齐/停写 in_transit 等修复与 v423 唯一索引约束。
    # 回滚：ENABLE_HU_SSOT_HARDENING=false 恢复到旧行为。
    'ENABLE_HU_SSOT_HARDENING': True,
    # [批次-序列-容器 2026-12-01] 三者一致性加固总开关（spec batch-serial-hu-alignment §6）。
    # 默认 false：装箱/收货/发运保持现行为；验收后按 FR 顺序灰度切 true。
    # 回滚：ENABLE_BATCH_SERIAL_HU_ALIGNMENT=false。
    'ENABLE_BATCH_SERIAL_HU_ALIGNMENT': False,
    # [平台分层·作业内核 2026-12-01] 作业内核 v2 契约（spec-platform-layering-execution-kernel §FR-008）。
    # 默认 true：建任务时校验 doc_ref_type ∈ task_kind_profile.allowed_doc_ref_types。
    # 回滚：EXECUTION_KERNEL_V2=false 恢复到不校验的旧行为。
    'EXECUTION_KERNEL_V2': True,
    # [OMS 统一架构 T13 2026-12-08] 开票计划搬迁总开关（spec §6.9 S0-S3）。
    # 默认 false：读写仍走 sales_order_schedules(schedule_kind='billing')。
    # 打开后：billing_plan_service / 发票服务 / 守卫改读 sales_order_billing_plans；
    # 关闭即回到旧表（v478 只复制不删旧行，可安全回退）。
    'oms_split_billing': False,
}


def is_enabled(flag_name: str) -> bool:
    """检查特性是否启用

    Args:
        flag_name: 特性名称

    Returns:
        bool: 是否启用（默认 True）
    """
    with _LOCK:
        if flag_name in _CACHE:
            return _CACHE[flag_name]

        # 环境变量优先
        env_val = os.getenv(flag_name)
        if env_val is not None:
            enabled = env_val.lower() in ('true', '1', 'yes', 'on')
        else:
            enabled = DEFAULT_FLAGS.get(flag_name, True)

        _CACHE[flag_name] = enabled
        return enabled


def set_flag(flag_name: str, enabled: bool) -> None:
    """手动设置特性（主要用于测试）"""
    with _LOCK:
        _CACHE[flag_name] = enabled


def clear_cache() -> None:
    """清空缓存（用于热重载环境变量）"""
    with _LOCK:
        _CACHE.clear()


def list_flags() -> dict:
    """列出所有特性当前状态（用于调试）"""
    return {name: is_enabled(name) for name in DEFAULT_FLAGS.keys()}


# ---------------------------------------------------------------------------
# AI-L8 发布列车 feature flag 运行时（复用本模块作为既有 feature flag owner）
#
# 口径:
#   · 词表唯一真源 = meta/core/release_train_contract.RELEASE_FEATURE_FLAGS；
#   · 默认关闭；未知 flag / 非法 token / 读取覆盖失败一律 fail-closed 返回 False；
#   · 覆盖值来自独立轻量配置表 feature_flag_overrides（见 v631 迁移），
#     不引入租户脚本或任意表达式求值。
# ---------------------------------------------------------------------------

def is_release_flag(flag_name: str) -> bool:
    """是否为已登记的发布列车 feature flag。"""
    from meta.core import release_train_contract as rt
    return str(flag_name or '').strip() in rt.RELEASE_FEATURE_FLAGS


def resolve_release_flag(flag_name: str, *, overrides=None, env=None) -> bool:
    """解析发布列车 feature flag（默认关闭、fail-closed）。

    优先级: 环境变量（token 合法才生效）> 覆盖表 overrides > 词表默认值。
    任何未知 flag、非法 token、异常均返回 False。
    """
    try:
        from meta.core import release_train_contract as rt
        name = str(flag_name or '').strip()
        definition = rt.RELEASE_FEATURE_FLAGS.get(name)
        if definition is None:
            return False
        if env is not None and name in env:
            parsed = rt.env_flag_token(env.get(name))
            if parsed is not None:
                return parsed
            return False
        if isinstance(overrides, dict) and name in overrides:
            raw_state = str(overrides.get(name) or '').strip().lower()
            if raw_state in ('on', 'true', '1', 'yes'):
                return True
            if raw_state in ('off', 'false', '0', 'no'):
                return False
            return False
        return bool(definition.get('default', False))
    except Exception:  # noqa: BLE001 - fail-closed
        return False


def resolve_release_flags(*, overrides=None, env=None) -> dict:
    """解析全部发布列车 feature flag（未知/异常均关闭）。"""
    from meta.core import release_train_contract as rt
    return {
        name: resolve_release_flag(name, overrides=overrides, env=env)
        for name in rt.RELEASE_FEATURE_FLAGS
    }


def load_feature_flag_overrides(data_source) -> dict:
    """读取覆盖表 flag_name→state；表缺失/查询异常一律返回空（fail-closed）。"""
    try:
        from meta.core import release_train_contract as rt
        rows = data_source.query(
            'SELECT flag_name, state FROM {0}'.format(rt.FEATURE_FLAG_TABLE))
    except Exception:  # noqa: BLE001 - fail-closed：读不到覆盖按默认关闭
        return {}
    overrides = {}
    for row in rows or ():
        try:
            mapping = dict(row)
        except Exception:  # noqa: BLE001
            continue
        name = str(mapping.get('flag_name') or '').strip()
        if name:
            overrides[name] = str(mapping.get('state') or '')
    return overrides
