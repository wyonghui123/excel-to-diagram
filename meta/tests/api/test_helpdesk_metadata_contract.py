# -*- coding: utf-8 -*-
"""[B6-T1] HR 工单元数据单一事实契约（A-18 / A-17 静态部分）。

依据: docs/specs/spec-hcm-hr-helpdesk-b6-2026-12-14.md §7.1（声明位置矩阵）/
      §8 A-18（元数据单一事实）/ A-17（AI 就绪静态约束）

断言口径（不连库）:
  1. 字段/枚举/权限/动作声明只出现在 BO YAML；迁移只镜像「列 + 权限落库」，
     YAML 新增字段与迁移 CASE_COLUMNS 一一对应；
  2. 权限码只由 BO YAML seeds.permissions 声明，迁移 PERMISSION_SEED 是镜像，
     两边集合与归属文件必须一致；
  3. 业务种子（4 个 HR case_type、控制参数）只在迁移；KB 编号由 kb_article.yaml
     seeds.numbering 声明，迁移 SEQUENCES 镜像且 pattern 必须一致（[D14-14]）；
  4. case_type.config 结构合法：键白名单 / close_codes ⊆ case.close_code 枚举 /
     kb_category ∈ kb_article 分类枚举 / stages 顺序 / 动作 ⊆ YAML 声明；
  5. 知识库 AI 就绪字段存在，但不引入向量/图谱/agent 事实。
"""
import os

import pytest

from meta.core import yaml_compat as yaml
from meta.migrations import v569__hcm_hr_helpdesk_metadata as v569

pytestmark = pytest.mark.unit

_SCHEMA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    'schemas')

_NEW_CASE_FIELDS = {
    'channel', 'confidential', 'first_response_due_at', 'first_responded_at',
    'csat_score', 'csat_comment', 'csat_submitted_at',
}

#: 服务台通用动作码（域无关；HR 只是 case_type.domain 的一个 profile）
HELPDESK_ACTIONS = {'claim', 'assign', 'escalate', 'helpdesk_resolve',
                    'helpdesk_close', 'helpdesk_reopen'}


def _yaml(bo_id):
    path = os.path.join(_SCHEMA_DIR, '%s.yaml' % bo_id)
    with open(path, 'rb') as handle:
        return yaml.safe_load(handle) or {}


def _fields(raw):
    return {field['id']: field for field in raw.get('fields') or ()}


def _enum_values(field):
    return [item['value'] for item in field.get('enum_values') or ()]


def _declared_actions(raw):
    return {item['action_ref'].split('.', 1)[-1]: item
            for item in raw.get('action_runtime') or ()}


# ─────────────────────────────────────────────────────────────────────────────
# 1. 字段只在 YAML，列只在迁移
# ─────────────────────────────────────────────────────────────────────────────

def test_case_new_fields_declared_once_and_mapped_to_migration_columns():
    fields = _fields(_yaml('case'))
    assert _NEW_CASE_FIELDS <= set(fields), sorted(_NEW_CASE_FIELDS - set(fields))
    assert set(fields['channel']['enum_values'][0]) == {'value', 'label'}
    assert set(_enum_values(fields['channel'])) == {'PORTAL', 'AGENT', 'IMPORT', 'API'}
    # 新 BO 布尔用 integer 0/1 承载（平台 LINT-6：新增 boolean 必须 is_ 前缀）
    assert fields['confidential']['type'] == 'integer'
    assert fields['confidential'].get('default') == 0
    assert fields['csat_score']['type'] == 'integer'

    # 迁移加列与 YAML 新字段一一对应（同一事实不在两处各写一份）
    assert {name for name, _ddl in v569.CASE_COLUMNS} == _NEW_CASE_FIELDS


def test_case_type_domain_enum_matches_kernel_whitelist():
    domain_field = _fields(_yaml('case_type'))['domain']
    assert 'hr' in _enum_values(domain_field)
    from meta.core.case_kernel.config import DOMAIN_WHITELIST
    assert set(_enum_values(domain_field)) == set(DOMAIN_WHITELIST)


def test_case_link_relation_enum_matches_migration_check():
    relation_field = _fields(_yaml('case_link'))['relation']
    assert 'knowledge_article' in _enum_values(relation_field)
    assert set(_enum_values(relation_field)) == set(v569.RELATION_VALUES)


# ─────────────────────────────────────────────────────────────────────────────
# 2. 权限：YAML 声明，迁移镜像
# ─────────────────────────────────────────────────────────────────────────────

def test_permissions_declared_only_in_bo_yaml_and_mirrored_by_migration():
    declared = {}
    for bo_id in ('case', 'case_message', 'kb_article'):
        raw = _yaml(bo_id)
        seeds = raw.get('seeds') or {}
        declared['%s.yaml' % bo_id] = set(seeds.get('permissions') or ())

    mirrored = {(source, code) for code, _name, source in v569.PERMISSION_SEED}
    assert mirrored == {(source, code) for source, codes in declared.items()
                        for code in codes}

    # case_type / case_link 等未声明 HR 权限，不得出现第四方声明
    for bo_id in ('case_type', 'case_link', 'kb_article_feedback'):
        seeds = _yaml(bo_id).get('seeds') or {}
        assert not (seeds.get('permissions') or ()), bo_id


def test_hr_permission_codes_attached_to_real_objects():
    for code, _name, _source in v569.PERMISSION_SEED:
        resource_type = code.split(':', 1)[0]
        assert resource_type in {'case', 'kb_article', 'case_message'}
        assert not code.startswith('hr_case:')
        # 域无关：不出现 HR 品牌，复用平台既有 case:resolve/close/reopen
        assert '_hr' not in code and 'hr_' not in code
    codes = {code for code, *_rest in v569.PERMISSION_SEED}
    assert not ({'case:resolve', 'case:close', 'case:reopen'} & codes)


# ─────────────────────────────────────────────────────────────────────────────
# 3. 业务种子只在迁移；动作只在 YAML
# ─────────────────────────────────────────────────────────────────────────────

def test_business_seed_rows_only_in_migration():
    schema_text = ''
    for bo_id in ('case', 'case_type', 'case_link', 'case_message',
                  'kb_article', 'kb_article_feedback'):
        with open(os.path.join(_SCHEMA_DIR, '%s.yaml' % bo_id),
                  encoding='utf-8') as handle:
            schema_text += handle.read()
    for spec in v569.CASE_TYPES:
        # 注释里提名字不算声明；只禁止「声明形态」（code: XXX）出现在 YAML
        assert 'code: %s' % spec['code'] not in schema_text, spec['code']


def test_helpdesk_actions_are_domain_neutral_and_used_by_every_type():
    raw = _yaml('case')
    actions = _declared_actions(raw)
    assert HELPDESK_ACTIONS <= set(actions)
    for name in HELPDESK_ACTIONS:
        entry = actions[name]
        # 域无关内核：不允许 HR 专用服务/权限命名
        assert entry.get('service', '').endswith(':HelpdeskService')
        assert entry.get('permission', '').startswith('case:')
        assert '_hr' not in entry['permission']

    detail_actions = {(item.get('action') or '').split('.', 1)[-1]
                      for item in (raw['ui_view_config']['detail'].get('actions') or ())}
    assert HELPDESK_ACTIONS <= detail_actions

    for spec in v569.CASE_TYPES:
        # 服务台动作白名单在 config.allowed_actions，allowed_action_codes 仅承载
        # case_action 执行器码（服务台没有处置动作 → 必须为空，lint L12）
        assert spec['allowed_action_codes'] == []
        assert set(spec['config']['allowed_actions']) == HELPDESK_ACTIONS


# ─────────────────────────────────────────────────────────────────────────────
# 4. case_type.config 契约（A-18）
# ─────────────────────────────────────────────────────────────────────────────

def test_case_type_config_keys_and_values_are_lintable():
    case_field = _fields(_yaml('case'))
    close_codes = set(_enum_values(case_field['close_code']))
    kb_categories = set(_enum_values(_fields(_yaml('kb_article'))['category_code']))

    for spec in v569.CASE_TYPES:
        config = spec['config']
        assert set(config) <= v569.CONFIG_KEYS, sorted(set(config) - v569.CONFIG_KEYS)
        assert isinstance(config['first_response_hours'], int)
        assert config['first_response_hours'] > 0
        assert isinstance(config['close_after_days'], int)
        assert isinstance(config['reopen_days'], int)
        assert isinstance(config['csat_enabled'], bool)
        assert config['work_calendar'] == 'MON_FRI_9_18'
        assert set(config['close_codes']) <= close_codes, spec['code']
        assert config['kb_category'] in kb_categories, spec['code']
        assert list(spec['stages']) == list(v569.HR_STAGES)
        assert spec['domain'] == 'hr'


def test_global_parameters_are_not_sla_defaults():
    codes = {code for code, *_rest in v569.PARAMS}
    assert codes == {'HR_SLA_SCAN_MINUTES', 'HR_CSAT_ENABLED'}


# ─────────────────────────────────────────────────────────────────────────────
# 5. 知识库 AI 就绪（A-17 静态部分）+ 消息分域
# ─────────────────────────────────────────────────────────────────────────────

def test_kb_article_ai_ready_fields_without_vector_facts():
    raw = _yaml('kb_article')
    fields = _fields(raw)
    for field_id in ('sensitivity', 'content_hash', 'reviewed_by',
                     'last_reviewed_at', 'ai_generated', 'summary', 'version'):
        assert field_id in fields, field_id
    assert fields['summary'].get('required') is True
    assert set(_enum_values(fields['sensitivity'])) == {
        'PUBLIC', 'INTERNAL', 'HR_ONLY', 'CONFIDENTIAL'}
    assert fields['ai_generated'].get('default') == 0

    text = open(os.path.join(_SCHEMA_DIR, 'kb_article.yaml'),
                encoding='utf-8').read().lower()
    for banned in ('embedding', 'vector', 'graphrag', 'agent_runtime'):
        assert banned not in text, banned


def test_kb_numbering_declared_in_both_yaml_and_migration():
    raw = _yaml('kb_article')
    assert (raw.get('numbering') or {}).get('fallback_sequence_code') == 'KB'
    seeds_numbering = (raw.get('seeds') or {}).get('numbering') or {}
    assert seeds_numbering.get('code') == 'KB'
    migration_codes = {code for code, *_rest in v569.SEQUENCES}
    assert migration_codes == {'KB'}
    # [D14-14] 镜像必须逐字段一致，宽度 4 还是 6 曾经两处漂移
    migration_pattern = {code: pattern for code, _name, pattern, *_rest
                         in v569.SEQUENCES}
    assert migration_pattern['KB'] == seeds_numbering.get('pattern')


def test_case_message_visibility_domain_is_split():
    fields = _fields(_yaml('case_message'))
    assert set(_enum_values(fields['visibility'])) == {'PUBLIC', 'INTERNAL'}
    assert fields['visibility'].get('default') == 'PUBLIC'
    assert fields['body'].get('required') is True
    # 消息不承载工单状态：不允许在消息表声明 status/stage 字段
    assert 'status' not in fields and 'stage' not in fields
