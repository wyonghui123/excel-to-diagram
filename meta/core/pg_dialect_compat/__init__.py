# -*- coding: utf-8 -*-
"""PostgreSQL 方言翻译共享纯函数库（G-1 M1 骨架）。

设计约束（文档 §8.1）：
- 仅使用标准库；不导入 ``meta.*``（除包内相对导入）；
- 全部为纯函数，不接收/不访问 adapter、connection、DB 会话；
- 不凭调用方身份分支，能力由 ``RewriteProfile`` 显式开关门控；
- ``RULES`` 为差异规则注册表，与 ``backend_contracts.DIALECT_DIFFS`` 对齐。
"""
from __future__ import annotations

from . import ddl, dml, functions, params, pipeline, pragma, profile, types
from .pipeline import PIPELINE_STAGES
from .profile import (
    MIGRATION,
    PRODUCTION,
    PROFILES,
    TEST,
    RewriteContext,
    RewriteProfile,
    Rule,
)

STAGES = ('ddl', 'function', 'dml', 'pragma', 'coerce', 'value', 'emulate')

_ALL_PROFILES = ('production', 'migration', 'test')

# DIALECT_DIFFS 中 16 条非 boundary 规则 → (stage, handler)
_DIFF_RULE_HANDLERS = {
    'placeholder_qmark': ('function', functions.normalize_sql),
    'placeholder_percent_escape': ('function', functions.finalize_sql),
    'ifnull_coalesce': ('function', functions.rewrite_now_ifnull),
    'datetime_now': ('function', functions.rewrite_now_ifnull),
    'insert_or_ignore': ('dml', dml.rewrite_insert_or_ignore),
    'insert_or_replace': ('dml', dml.rewrite_insert_or),
    'on_conflict_do_update_columns': ('dml', dml.qualify_on_conflict),
    'pragma_table_info': ('pragma', pragma.parse_pragma),
    'rowid_to_id': ('dml', functions.rewrite_rowid),
    'group_concat_to_string_agg': ('function', functions.rewrite_group_concat),
    'scalar_min_max_to_least_greatest': ('function', functions.rewrite_minmax),
    'julianday_to_epoch': ('function', functions.rewrite_julianday),
    'autoincrement_to_pk_trigger': ('ddl', ddl.rewrite_ddl),
    'insert_returning_id_lastrowid': ('dml', dml.rewrite_returning_id),
    'datetime_value_normalization': ('value', params.normalize_value),
    'savepoint_error_isolation': ('emulate', pipeline.savepoint_statements),
}

# 仅测试侧（及迁移 shim）存在、永不进生产运行时的差异登记
TEST_ONLY_DIFFS = (
    {'id': 'sqlite_master_emulation', 'stage': 'emulate',
     'summary': 'sqlite_master 查询翻译（测试专属）'},
    {'id': 'raise_trigger_translation', 'stage': 'emulate',
     'summary': 'RAISE(ABORT, msg) 触发器翻译（测试专属）'},
    {'id': 'pragma_other', 'stage': 'pragma',
     'summary': 'PRAGMA index_list/index_info/foreign_key_list（测试专属）'},
    {'id': 'noop_pragma', 'stage': 'emulate',
     'summary': '连接级 PRAGMA 吞掉（测试专属）'},
    {'id': 'fk_strip', 'stage': 'ddl',
     'summary': 'DDL 剥离表级 FOREIGN KEY（测试夹具宽容）'},
    {'id': 'tenant_guc_default', 'stage': 'ddl',
     'summary': "current_setting('app.tenant_id')::int → 1（测试无 RLS GUC）"},
    {'id': 'ddl_view_if_not_exists', 'stage': 'ddl',
     'summary': 'CREATE VIEW IF NOT EXISTS → CREATE OR REPLACE VIEW'},
    {'id': 'ddl_type_translation', 'stage': 'ddl',
     'summary': 'DATETIME/TEXT(n)/REAL 类型翻译（迁移 shim + 测试）'},
    {'id': 'table_info_fn_rewrite', 'stage': 'function',
     'summary': 'pragma_table_info() 表值函数改写（测试专属）'},
    {'id': 'last_insert_rowid_mapping', 'stage': 'dml',
     'summary': 'SELECT last_insert_rowid() → lastval()（测试专属）'},
    {'id': 'datetime_now_modifiers', 'stage': 'function',
     'summary': "time/date/datetime('now', mods)/date(x)/datetime(x) 翻译"},
    {'id': 'substr_cast_text', 'stage': 'function',
     'summary': 'substr(timestamp) 首参 CAST AS TEXT（测试专属）'},
    {'id': 'nullif_empty_rewrite', 'stage': 'dml',
     'summary': "NULLIF(col, '') → CASE WHEN CAST(...) = ''（测试专属）"},
    {'id': 'date_empty_compare', 'stage': 'dml',
     'summary': "日期列 = ''/<> '' → IS NULL/IS NOT NULL（测试专属）"},
    {'id': 'nullable_text_affinity', 'stage': 'dml',
     'summary': '文本列与数字字面量比较改字符串（SQLite 亲和性，测试专属）'},
    {'id': 'bool_insert_literals', 'stage': 'dml',
     'summary': '无参数 INSERT 布尔列字面量 0/1 → FALSE/TRUE'},
    {'id': 'explicit_id_identity_sync', 'stage': 'emulate',
     'summary': '显式 id 插入后 setval 同步 identity 序列（测试专属）'},
    {'id': 'sqlite_value_style', 'stage': 'value',
     'summary': 'sqlite3 展示口径值归一（午夜 datetime→date 等）'},
    {'id': 'test_param_coercion', 'stage': 'coerce',
     'summary': '测试兼容层参数类型归一（覆盖更宽）'},
)

_TEST_ONLY_HANDLERS = {
    'sqlite_master_emulation': dml.is_sqlite_master_query,
    'raise_trigger_translation': dml.match_raise_trigger,
    'pragma_other': pragma.parse_pragma,
    'noop_pragma': pragma.noop_pragma_sql,
    'fk_strip': ddl.strip_fk_clauses,
    'tenant_guc_default': ddl.apply_tenant_guc_default,
    'ddl_view_if_not_exists': ddl.rewrite_view_sql,
    'ddl_type_translation': ddl.rewrite_ddl_types,
    'table_info_fn_rewrite': functions.rewrite_table_info_fn,
    'last_insert_rowid_mapping': dml.map_last_insert_rowid,
    'datetime_now_modifiers': functions.rewrite_sqlite_fns,
    'substr_cast_text': functions.rewrite_substr,
    'nullif_empty_rewrite': dml.rewrite_nullif_empty,
    'date_empty_compare': dml.rewrite_date_empty,
    'nullable_text_affinity': dml.rewrite_text_affinity,
    'bool_insert_literals': dml.rewrite_bool_insert_literals,
    'explicit_id_identity_sync': params.identity_sync_statements,
    'sqlite_value_style': params.normalize_sqlite_value,
    'test_param_coercion': params.coerce_params,
}

# 迁移/测试共享（不在生产运行时启用）的 test-only 规则
_TEST_ONLY_PROFILES = {
    'ddl_type_translation': ('migration', 'test'),
    'bool_insert_literals': ('migration', 'test'),
}

RULES = {}
for _rule_id, (_stage, _handler) in _DIFF_RULE_HANDLERS.items():
    RULES[_rule_id] = Rule(
        stage=_stage, handler=_handler, profiles=_ALL_PROFILES)
for _entry in TEST_ONLY_DIFFS:
    _rid = _entry['id']
    RULES[_rid] = Rule(
        stage=_entry['stage'],
        handler=_TEST_ONLY_HANDLERS[_rid],
        profiles=_TEST_ONLY_PROFILES.get(_rid, ('test',)),
    )


def get_rule(rule_id: str) -> Rule:
    """按规则 id 取注册表条目（未知抛 KeyError）。"""
    return RULES[rule_id]


def has_rule(rule_id: str) -> bool:
    return rule_id in RULES


__all__ = [
    'MIGRATION',
    'PIPELINE_STAGES',
    'PRODUCTION',
    'PROFILES',
    'RULES',
    'RewriteContext',
    'RewriteProfile',
    'Rule',
    'STAGES',
    'TEST',
    'TEST_ONLY_DIFFS',
    'ddl',
    'dml',
    'functions',
    'get_rule',
    'has_rule',
    'params',
    'pipeline',
    'pragma',
    'profile',
    'types',
]
