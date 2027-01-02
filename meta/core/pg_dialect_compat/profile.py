# -*- coding: utf-8 -*-
"""方言兼容层能力配置（profile）与调用上下文。

本模块仅依赖标准库；profile 字段即两套（生产/迁移/测试）能力开关的显式化，
规则实现不再通过判断调用方身份分支。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Tuple


@dataclass(frozen=True)
class RewriteProfile:
    """调用方能力开关集合（字段语义见 G-1 盘点文档 §8.2）。"""

    name: str
    identity_mode: str = 'identity'  # 'identity' | 'pgaic_trigger' | 'serial'
    fk_strip: bool = False
    tenant_guc_default: bool = False
    datetime_now_modifiers: bool = False
    date_empty_compare: bool = False
    nullable_text_affinity: bool = False
    bool_insert_literals: bool = False
    pragma_table_info: bool = True
    pragma_other: bool = False
    table_info_fn_rewrite: bool = False
    substr_cast_text: bool = False
    nullif_empty_rewrite: bool = False
    sqlite_master_emulation: bool = False
    raise_trigger_translation: bool = False
    noop_pragma: bool = False
    explicit_id_identity_sync: bool = False
    result_value_style: str = 'pg'  # 'pg' | 'sqlite'
    bool_compare_strict: bool = True
    param_style: str = 'production'  # 'production' | 'test' | 'migration'
    percent_escape: bool = True


@dataclass(frozen=True)
class RewriteContext:
    """一次改写调用可用的纯数据上下文（列元数据由调用方注入）。"""

    profile: RewriteProfile
    columns: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    schema_columns: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Rule:
    """RULES 注册表条目。"""

    stage: str
    handler: object
    profiles: Tuple[str, ...]
    owner: str = 'platform-core'
    removal_phase: str = 'Phase 4'


PRODUCTION = RewriteProfile(
    name='production',
    identity_mode='identity',
    bool_insert_literals=False,
    pragma_table_info=True,
    explicit_id_identity_sync=True,
    result_value_style='pg',
)

MIGRATION = RewriteProfile(
    name='migration',
    identity_mode='identity',
    bool_insert_literals=True,
    pragma_table_info=True,
    explicit_id_identity_sync=True,
    result_value_style='pg',
    param_style='migration',
)

TEST = RewriteProfile(
    name='test',
    identity_mode='identity',
    fk_strip=True,
    tenant_guc_default=True,
    datetime_now_modifiers=True,
    date_empty_compare=True,
    nullable_text_affinity=True,
    bool_insert_literals=True,
    pragma_table_info=True,
    pragma_other=True,
    table_info_fn_rewrite=True,
    substr_cast_text=True,
    nullif_empty_rewrite=True,
    sqlite_master_emulation=True,
    raise_trigger_translation=True,
    noop_pragma=True,
    explicit_id_identity_sync=True,
    result_value_style='sqlite',
    bool_compare_strict=False,
    param_style='test',
)

PROFILES = {
    'production': PRODUCTION,
    'migration': MIGRATION,
    'test': TEST,
}
