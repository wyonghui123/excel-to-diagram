# -*- coding: utf-8 -*-
"""身份契约声明模型（描述符）：路径键 / 证据 token / 策略版本 / 消费方登记。

[identity-contract W0 2026-12-24] 依据 docs/specs/spec-tenant-bo-generalization-2026-12-24.md §10.1。

本模块只做「声明」：
  · 不做 I/O、不读 YAML、不出现对象 id、不按 token 名写分支；
  · 策略真源是 meta/config/identity_policy.yaml（版本由策略声明，本模块只声明支持范围）；
  · token → 评估器绑定通过 register_token_evaluators 由 identity_contract 注册，
    避免描述符 import 评估实现造成循环依赖。
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Tuple

#: 策略文件相对路径（仓库根为基准；policy 是版本与规则的唯一真源）
POLICY_PATH = 'meta/config/identity_policy.yaml'

#: 身份声明路径键（A1 测试断言均落在 declaration_schema.KNOWN_KEYS ∪ CONSUMERS 内）
PATHS: Dict[str, Tuple[str, ...]] = {
    'canonical': ('semantics', 'business_key'),
    'legacy_field': ('fields', 'semantics', 'business_key'),
    'alternative_keys': ('alternative_keys',),
    'conflict_key': ('import_export', 'conflict_key'),
    'tenancy': ('tenancy',),
    'persistent': ('persistent',),
    'is_view': ('is_view',),
    'base_object': ('base_object',),
    'base_table': ('base_table',),
    'master_data_profile': ('master_data_profile',),
    'table_name': ('table_name',),
    'category': ('semantics', 'category'),
}

#: 证据 token 注册表（审视/门禁输出的最小证据单元）
EVIDENCE_TOKENS: Tuple[str, ...] = (
    'identity.canonical_shape',
    'identity.canonical_declared',
    'identity.alt_keys',
    'identity.field_legacy',
    'identity.conflict_excluded',
    'identity.resolver_groups',
    'identity.consistency',
    'identity.ddl_backing',
    'identity.legacy_mirror',
    'identity.tenancy',
    'identity.conflict_duplicate',
    'identity.duplicate_uniqueness',
    'identity.unique_plan',
)

#: 支持的策略版本（未知版本 fail-closed，由 identity_contract 载入时校验）
SUPPORTED_POLICY_VERSIONS = frozenset({2})

#: 消费方清单（模块路径；grep 门禁 allowlist 与新增消费方登记）
CONSUMERS: Tuple[str, ...] = (
    'meta.core.identity_meta_model',
    'meta.core.identity_contract',
    'meta.core.yaml_loader',
    'meta.core.business_key_resolver',
    'meta.masterdata.lint_rules.declarations',
    'meta.tools.tm_masterdata_lint',
    'meta.tools.rule_model_audit',
    'meta.core.customizing_package',
    'meta.services.view_config_service',
    'meta.api.audit_api',
    'meta.tools.identity_contract',
    'meta.tools.metadata_gate',
    'meta.core.tenancy',
)

#: token → 评估器（由 identity_contract 导入期注册；键必须 ⊆ EVIDENCE_TOKENS）
TOKEN_EVALUATORS: Dict[str, Callable[..., Any]] = {}


def register_token_evaluators(mapping: Dict[str, Callable[..., Any]]) -> None:
    """绑定 token 评估器；未知 token fail-closed。"""
    unknown = sorted(set(mapping) - set(EVIDENCE_TOKENS))
    if unknown:
        raise ValueError(
            'identity 描述符未注册的 token: {0}'.format(','.join(unknown)))
    TOKEN_EVALUATORS.update(mapping)


def has_evaluator(token: str) -> bool:
    return token in TOKEN_EVALUATORS
