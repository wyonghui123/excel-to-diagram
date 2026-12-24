# -*- coding: utf-8 -*-
"""租户分类契约声明模型（描述符）：路径键 / 证据 token / 策略版本 / 消费方登记。

[tenant-bo M0 2026-12-24] 依据 docs/specs/spec-tenant-bo-generalization-2026-12-24.md §12.3/§12.8。

本模块只做「声明」：
  · 不做 I/O、不读 YAML、不出现对象 id、不按 token 名写分支；
  · 策略真源是 meta/config/tenancy_policy.yaml（版本由策略声明，本模块只声明支持范围）；
  · token → 评估器绑定通过 register_token_evaluators 由 tenancy 注册，
    避免描述符 import 评估实现造成循环依赖。
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Tuple

#: 策略文件相对路径（仓库根为基准；policy 是分类规则的唯一真源）
POLICY_PATH = 'meta/config/tenancy_policy.yaml'

#: 租户分类相关声明路径键
PATHS: Dict[str, Tuple[str, ...]] = {
    'tenancy': ('tenancy',),
    'tenancy_reason': ('tenancy_reason',),
    'persistent': ('persistent',),
    'is_view': ('is_view',),
    'base_object': ('base_object',),
    'base_table': ('base_table',),
    'table_name': ('table_name',),
    'category': ('semantics', 'category'),
}

#: 证据 token 注册表（审视/门禁输出的最小证据单元）
EVIDENCE_TOKENS: Tuple[str, ...] = (
    'tenancy.declared',
    'tenancy.reason_present',
    'tenancy.registry_parity',
    'tenancy.object_kind',
    'tenancy.ddl_scope',
)

#: 支持的策略版本（未知版本 fail-closed，由 tenancy 载入时校验）
SUPPORTED_POLICY_VERSIONS = frozenset({1})

#: 消费方清单（模块路径；grep 门禁 allowlist 与新增消费方登记）
CONSUMERS: Tuple[str, ...] = (
    'meta.core.tenancy_meta_model',
    'meta.core.tenancy',
    'meta.core.schema_generator',
    'meta.core.masterdata_registry',
    'meta.core.identity_contract',
    'meta.core.uid_scope',
    'meta.masterdata.lint_rules.declarations',
    'meta.tools.metadata_model_lint',
    'meta.tools.sync_schema',
    'tools.gen_tenant_tables',
    'tools.gen_uid_type_codes',
)

#: token → 评估器（由 tenancy 导入期注册；键必须 ⊆ EVIDENCE_TOKENS）
TOKEN_EVALUATORS: Dict[str, Callable[..., Any]] = {}


def register_token_evaluators(mapping: Dict[str, Callable[..., Any]]) -> None:
    """绑定 token 评估器；未知 token fail-closed。"""
    unknown = sorted(set(mapping) - set(EVIDENCE_TOKENS))
    if unknown:
        raise ValueError(
            'tenancy 描述符未注册的 token: {0}'.format(','.join(unknown)))
    TOKEN_EVALUATORS.update(mapping)


def has_evaluator(token: str) -> bool:
    return token in TOKEN_EVALUATORS
