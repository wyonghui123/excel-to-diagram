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
