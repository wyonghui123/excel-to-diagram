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
    # [L25 S6] 销售履约试点：发运估算 → 运费单行 走声明式规则 + map_hook（统一规则运行）。
    # 默认 false：走 FreightOrderService 旧字段构造（回滚即置 false）。
    'DOC_FLOW_PILOT_FREIGHT_FROM_DELIVERY': False,
    # [L25 S9-3] 销售退货正向试点（方案 A：交货单类别 return → 退货收货/检验链路）。
    # 默认 false：启用前须先冻结试点规则 id/池名并补齐域 BO 的 origin_ref_fields/
    # return_base_field 元数据；关闭即回退旧路径，不写逆向边/不改原正向池。
    'DOC_FLOW_PILOT_SALES_RETURN': False,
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


# ---------------------------------------------------------------------------
# [PR-1.3 2026-12-20] 定向 feature flag 运行时（spec §7.4 / D-05）
#
# 优先级: 环境变量合法 token > feature_flag_overrides（环境级）>
#         feature_flag_targeting_rules（按 priority 升序）> 词表默认（off）。
# 未知 flag / 非法值 / 覆盖表不可读一律 fail-closed 返回 False。
# 百分比分桶: sha256(f"{flag_name}:{targeting_key}:{salt}") % 10000 < pct。
# ---------------------------------------------------------------------------
TARGETING_SALT = 'v1'
TARGETING_ALGORITHM_VERSION = 'sha256-mod-10000-v1'
TARGETING_TABLE = 'feature_flag_targeting_rules'
_TARGETING_OPS = ('eq', 'ne', 'in')

#: flag 消费方元数据（统一视图/文档只读引用；不定义默认值/词表）
FLAG_CONSUMERS = {
    'ENABLE_CHANGE_CONTROL_PLANE': (
        'meta/api/governance_api.py',
        'meta/services/governance_authorization.py',
        'meta/services/change_control_service.py',
    ),
    'ENABLE_FLEET_ROLLOUT': (
        'meta/api/governance_api.py',
        'meta/services/fleet_rollout_service.py',
    ),
    'ENABLE_PACKAGE_REGISTRY': (
        'meta/api/governance_api.py',
        'meta/services/rule_package_delivery_service.py',
    ),
    'ENABLE_AGENT_GOVERNANCE': (
        'meta/api/governance_api.py',
        'meta/services/agent_governance_service.py',
    ),
    'ENABLE_LEGACY_EXECUTION_PAYLOAD': (
        'meta/services/change_control_service.py',
    ),
    'ENABLE_EXTENSION_PACKAGE_INSTALL_RUNTIME': (
        'meta/services/effect_adapters.py',
    ),
    'ENABLE_SEED_RUNTIME_TRACK': (
        'meta/services/effect_adapters.py',
    ),
    'ENABLE_RELEASE_TRAIN_GATES': (),
    'ENABLE_WMS_WORK_EXECUTION': (
        'meta/services/work_execution_service.py',
    ),
    'ENABLE_HU_SSOT_HARDENING': (
        'meta/services/handling_unit_service.py',
    ),
    'ENABLE_BATCH_SERIAL_HU_ALIGNMENT': (
        'meta/services/handling_unit_service.py',
        'meta/services/batch_selection_service.py',
    ),
    'EXECUTION_KERNEL_V2': (
        'meta/services/execution_kernel_service.py',
    ),
    'oms_split_billing': (
        'meta/services/billing_plan_service.py',
    ),
}


def targeting_bucket(flag_name: str, targeting_key, *,
                     salt: str = TARGETING_SALT) -> int:
    """确定性万分比分桶（0–9999）；salt/算法变更等于重新分桶。"""
    import hashlib
    payload = '%s:%s:%s' % (str(flag_name), '' if targeting_key is None
                            else str(targeting_key), str(salt or ''))
    digest = hashlib.sha256(payload.encode('utf-8')).hexdigest()
    return int(digest, 16) % 10000


def _targeting_clause_matches(clause, context: dict) -> bool:
    if not isinstance(clause, dict):
        raise ValueError('clause 必须为对象')
    field = str(clause.get('field') or '').strip()
    op = str(clause.get('op') or '').strip().lower()
    if not field or op not in _TARGETING_OPS:
        raise ValueError('clause 非法 field/op')
    actual = context.get(field)
    if op == 'in':
        values = clause.get('values')
        if not isinstance(values, (list, tuple)) or not values:
            raise ValueError('clause.in 需非空 values')
        return actual in values
    value = clause.get('value', clause.get('values'))
    if isinstance(value, (list, tuple)):
        if len(value) != 1:
            raise ValueError('clause eq/ne 需单值')
        value = value[0]
    return actual == value if op == 'eq' else actual != value


def _targeting_rule_hit(rule, context: dict) -> bool:
    clauses = rule.get('clauses')
    if isinstance(clauses, str):
        import json
        clauses = json.loads(clauses or '[]')
    if clauses is None:
        clauses = []
    if not isinstance(clauses, list):
        raise ValueError('clauses 必须为数组')
    for clause in clauses:
        if not _targeting_clause_matches(clause, context):
            return False
    return True


# ---------------------------------------------------------------------------
# [L23 D 23.13 2026-12-21] 单一 decision 契约（owner = 本模块）
#
# 优先级沿用既有实现：env 合法 token > override(env 覆盖表)
#   > targeting(priority 升序) > 词表默认；未知/非法/异常 fail-closed。
# 返回字段：value/source/reason_code/config_version/bucket/evaluated_at。
# API/服务/消费方只引用本决策，不另写优先级或分桶。
# ---------------------------------------------------------------------------
FLAG_DECISION_SOURCES = ('env', 'override', 'targeting', 'default')
FLAG_DECISION_FIELDS = (
    'flag_name', 'value', 'source', 'reason_code', 'config_version',
    'bucket', 'evaluated_at', 'targeting_rule_priority',
    'tenant_id', 'ring_code',
)
FLAG_REASON_DEFAULT = 'FLAG_DEFAULT'
FLAG_REASON_ENV_OVERRIDE = 'FLAG_ENV_OVERRIDE'
FLAG_REASON_ENV_INVALID = 'FLAG_ENV_INVALID'
FLAG_REASON_OVERRIDE = 'FLAG_OVERRIDE'
FLAG_REASON_OVERRIDE_INVALID = 'FLAG_OVERRIDE_INVALID'
FLAG_REASON_TARGETING_MATCH = 'FLAG_TARGETING_MATCH'
FLAG_REASON_TARGETING_INVALID = 'FLAG_TARGETING_INVALID'
FLAG_REASON_TARGETING_UNRESOLVED = 'FLAG_TARGETING_UNRESOLVED'
FLAG_REASON_UNKNOWN = 'FLAG_UNKNOWN'
FLAG_REASON_EVALUATION_ERROR = 'FLAG_EVALUATION_ERROR'
FLAG_REASON_CODES = (
    FLAG_REASON_DEFAULT,
    FLAG_REASON_ENV_OVERRIDE,
    FLAG_REASON_ENV_INVALID,
    FLAG_REASON_OVERRIDE,
    FLAG_REASON_OVERRIDE_INVALID,
    FLAG_REASON_TARGETING_MATCH,
    FLAG_REASON_TARGETING_INVALID,
    FLAG_REASON_TARGETING_UNRESOLVED,
    FLAG_REASON_UNKNOWN,
    FLAG_REASON_EVALUATION_ERROR,
)


def _decision_evaluated_at(now=None) -> str:
    if now is not None:
        if hasattr(now, 'isoformat'):
            return now.isoformat(timespec='seconds')
        return str(now)
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def flag_config_version(flag_name: str, definition, overrides=None,
                        rules=None) -> str:
    """flag 决策配置版本（词表定义 + 覆盖 + 定向规则摘要；确定性）。"""
    import hashlib
    import json
    basis = {
        'flag_name': str(flag_name or ''),
        'definition': definition or {},
        'overrides': overrides if isinstance(overrides, dict) else {},
        'rules': [
            {key: item.get(key) for key in (
                'priority', 'clauses', 'rollout_percentage', 'enabled')}
            for item in (rules or ()) if isinstance(item, dict)
        ],
    }
    digest = hashlib.sha256(
        json.dumps(basis, sort_keys=True, ensure_ascii=False,
                   default=str).encode('utf-8')).hexdigest()[:16]
    return 'fv1:%s' % digest


def resolve_release_flag_decision_for(
    flag_name: str,
    *,
    tenant_id=None,
    ring_code=None,
    context=None,
    overrides=None,
    rules=None,
    env=None,
    data_source=None,
    subject_key=None,
    config_version=None,
    now=None,
) -> dict:
    """按上下文解析 feature flag 并返回机器可读 decision（fail-closed）。

    ``overrides``/``rules`` 可直接传入（纯函数测试）；否则从 data_source 严格读取，
    读取异常/非法 JSON 一律返回关闭决策与稳定 reason_code。
    """
    name = str(flag_name or '').strip()
    evaluated_at = _decision_evaluated_at(now)

    def _make(value, source, reason, *, cfg=None, bucket=None,
              priority=None) -> dict:
        return {
            'flag_name': name,
            'value': bool(value),
            'source': source,
            'reason_code': reason,
            'config_version': cfg,
            'bucket': bucket,
            'evaluated_at': evaluated_at,
            'targeting_rule_priority': priority,
            'tenant_id': tenant_id,
            'ring_code': ring_code,
        }

    try:
        from meta.core import release_train_contract as rt
        import json
        definition = rt.RELEASE_FEATURE_FLAGS.get(name)
        if definition is None:
            return _make(False, 'default', FLAG_REASON_UNKNOWN,
                         cfg=config_version)
        # 1) 环境变量合法 token 最优先；非法 token fail-closed false
        if env is not None and name in env:
            parsed = rt.env_flag_token(env.get(name))
            if parsed is None:
                return _make(False, 'env', FLAG_REASON_ENV_INVALID,
                             cfg=config_version)
            return _make(bool(parsed), 'env', FLAG_REASON_ENV_OVERRIDE,
                         cfg=config_version)
        # 2) 环境级覆盖表
        if overrides is None and data_source is not None:
            rows = data_source.query(
                'SELECT flag_name, state FROM feature_flag_overrides')
            overrides = {
                str(dict(row).get('flag_name') or '').strip():
                    str(dict(row).get('state') or '')
                for row in rows or ()
                if str(dict(row).get('flag_name') or '').strip()
            }
        overrides = overrides if isinstance(overrides, dict) else {}
        if name in overrides:
            cfg = config_version or flag_config_version(
                name, definition, overrides, None)
            raw_state = str(overrides.get(name) or '').strip().lower()
            if raw_state in ('on', 'true', '1', 'yes'):
                return _make(True, 'override', FLAG_REASON_OVERRIDE, cfg=cfg)
            if raw_state in ('off', 'false', '0', 'no'):
                return _make(False, 'override', FLAG_REASON_OVERRIDE, cfg=cfg)
            return _make(False, 'override', FLAG_REASON_OVERRIDE_INVALID,
                         cfg=cfg)
        # 3) 定向规则（priority 升序）——只支持白名单声明式条件，无脚本求值
        if rules is None and data_source is not None:
            rows = data_source.query(
                'SELECT * FROM {0} WHERE flag_name = ? AND enabled = 1 '
                'ORDER BY priority ASC, id ASC'.format(TARGETING_TABLE),
                (name,))
            rules = []
            for row in rows or ():
                item = dict(row)
                rules.append({
                    'priority': int(item.get('priority') or 0),
                    'clauses': item.get('clauses_json') or '[]',
                    'segment_code': item.get('segment_code'),
                    'variant': item.get('variant'),
                    'rollout_percentage': int(
                        item.get('rollout_percentage') or 0),
                    'enabled': int(item.get('enabled') or 0),
                    'id': item.get('id'),
                })
        elif isinstance(rules, list):
            normalized = []
            for item in rules:
                if not isinstance(item, dict):
                    return _make(False, 'default', FLAG_REASON_TARGETING_INVALID,
                                 cfg=config_version)
                if not int(item.get('enabled', 1) or 0):
                    continue
                normalized.append(item)
            rules = sorted(
                normalized,
                key=lambda item: (int(item.get('priority') or 0),
                                  int(item.get('id') or 0)))
        else:
            rules = []
        cfg = config_version or flag_config_version(
            name, definition, overrides, rules)
        ctx = dict(context or {})
        if tenant_id is not None:
            ctx.setdefault('tenant_id', tenant_id)
        if ring_code is not None:
            ctx.setdefault('ring_code', ring_code)
        targeting_key = (subject_key if subject_key is not None else (
            tenant_id if tenant_id is not None else ring_code))
        for rule in rules:
            try:
                if not _targeting_rule_hit(rule, ctx):
                    continue
            except Exception:  # noqa: BLE001 - 非法规则/条件 fail-closed
                return _make(False, 'targeting', FLAG_REASON_TARGETING_INVALID,
                             cfg=cfg)
            try:
                pct = int(rule.get('rollout_percentage') if
                          rule.get('rollout_percentage') is not None else 10000)
                priority = int(rule.get('priority') or 0)
            except (TypeError, ValueError):
                return _make(False, 'targeting', FLAG_REASON_TARGETING_INVALID,
                             cfg=cfg)
            if pct < 0 or pct > 10000:
                return _make(False, 'targeting', FLAG_REASON_TARGETING_INVALID,
                             cfg=cfg)
            if pct >= 10000:
                return _make(True, 'targeting', FLAG_REASON_TARGETING_MATCH,
                             cfg=cfg, priority=priority)
            if pct <= 0:
                continue
            if targeting_key is None:
                return _make(False, 'targeting',
                             FLAG_REASON_TARGETING_UNRESOLVED,
                             cfg=cfg, priority=priority)
            bucket = targeting_bucket(name, targeting_key)
            if bucket < pct:
                return _make(True, 'targeting', FLAG_REASON_TARGETING_MATCH,
                             cfg=cfg, bucket=bucket, priority=priority)
        return _make(bool(definition.get('default', False)), 'default',
                     FLAG_REASON_DEFAULT, cfg=cfg)
    except Exception:  # noqa: BLE001 - fail-closed
        return _make(False, 'default', FLAG_REASON_EVALUATION_ERROR,
                     cfg=config_version)


def resolve_release_flag_for(
    flag_name: str,
    *,
    tenant_id=None,
    ring_code=None,
    context=None,
    overrides=None,
    rules=None,
    env=None,
    data_source=None,
    subject_key=None,
) -> bool:
    """按上下文解析 feature flag（兼容包装；决策由单一 decision 实现）。"""
    return bool(resolve_release_flag_decision_for(
        flag_name, tenant_id=tenant_id, ring_code=ring_code,
        context=context, overrides=overrides, rules=rules, env=env,
        data_source=data_source, subject_key=subject_key)['value'])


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
