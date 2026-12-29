# -*- coding: utf-8 -*-
"""元数据治理门禁（SASS B0，2026-12-29）。

依据: docs/specs/spec-supplier-crm-app-ssot-2026-12-29.md §3.1 / §4-B0 / §5

覆盖 4 道声明门禁（B0 落规则 + 过渡白名单，B4/B6 清空）：
  1. schema-declared-menu-in-init-script：YAML `ui_view_config.menu.code` 必须登记在
     `init_menu_permissions.py` 的 system_menus；
  2. evaluation-action-runtime-bound：带 `transitions` 的 evaluation_* 对象必须由
     `action_runtime` 覆盖全部 action，或显式 `action_runtime_disabled: true`；
  3. operator-readonly-projection-guard：`generic_api_mode: read_only` 对象必须登记
     生产写方模块（可导入且含对目标表的写操作），否则不得新增/读取；
  4. migration-version-unique：迁移版本号重复即失败（历史基线由
     `meta.core.migration_policy.KNOWN_DUPLICATE_VERSION_COUNTS` 冻结）。
"""
import functools
import importlib
import inspect
import os
import re

import pytest

from meta.core import migration_policy
from meta.core import yaml_compat as yaml

pytestmark = pytest.mark.unit

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
SCHEMA_DIR = os.path.join(REPO_ROOT, 'meta', 'schemas')
MIGRATIONS_DIR = os.path.join(REPO_ROOT, 'meta', 'migrations')
INIT_MENU_SCRIPT = os.path.join(
    REPO_ROOT, 'meta', 'scripts', 'init_menu_permissions.py')

#: [B4 已清空] 3 条评估菜单已登记到 system_menus
MENU_DECLARATION_ALLOWLIST = frozenset()

#: 本期需接线的 6 个带 transitions 的评估对象（SS-05 / D-SS-4）
EVALUATION_ACTION_OBJECTS = (
    'evaluation_template',
    'evaluation_plan',
    'evaluation_plan_subject',
    'evaluation_result',
    'evaluation_adjustment',
    'evaluation_action',
)

#: [B4 已清空] 6 个评估对象已由 action_runtime 覆盖全部 transitions 动作
EVALUATION_ACTION_RUNTIME_ALLOWLIST = frozenset()

#: read_only 投影的声明写方：对象 id -> 模块路径 或 'PENDING'（仅过渡期允许）
READONLY_DECLARED_WRITERS = {
    'supplier_qualification': 'meta.services.supplier_qualification_service',
}

#: [存量基线 B0] 2026-12-29 前已存在的 read_only 投影（只减不增，新增必须登记写方）
READONLY_LEGACY_ALLOWLIST = frozenset({
    'recruiting_requisition',
    'payslip',
    'payroll_result_batch',
    'offer',
    'interview',
    'case',
    'case_line',
    'org_hierarchy_def',
    'offer_revisions',
    'case_action',
    'org_role_assignment',
    'task_run',
    'kb_article',
    'customer_credit_release_request',
    'customer_credit_check_log',
    'cs_case_view',
    'job_application',
    'case_link',
    'case_evidence',
    'payroll_result_line',
    'kb_article_feedback',
    'interview_participants',
    'case_message',
    'import_staging_rows',
    'print_run',
})

#: [过渡白名单 B0] 迁移重号过渡（B6 已重编号 v698→v713，白名单清空）
MIGRATION_DUPLICATE_TRANSITIONAL_ALLOWLIST = frozenset()


@functools.lru_cache(maxsize=1)
def _load_schemas():
    """按文件名解析 meta/schemas/*.yaml 一次（3 个用例共享，避免重复解析 213 个文件）。"""
    entries = []
    for filename in sorted(os.listdir(SCHEMA_DIR)):
        if not filename.endswith('.yaml'):
            continue
        path = os.path.join(SCHEMA_DIR, filename)
        with open(path, 'rb') as handle:
            data = yaml.safe_load(handle.read()) or {}
        if not isinstance(data, dict):
            continue
        object_id = str(data.get('id') or filename[:-5])
        entries.append((object_id, filename, data))
    return tuple(entries)


def _iter_schemas():
    """按文件名遍历 meta/schemas/*.yaml，产出 (对象 id, 文件名, 解析结果)。"""
    return iter(_load_schemas())


def _init_menu_codes():
    """从 init_menu_permissions.py 抽取 system_menus 声明的 menu_code 集合。"""
    with open(INIT_MENU_SCRIPT, encoding='utf-8') as handle:
        text = handle.read()
    return set(re.findall(r"'menu_code'\s*:\s*'([^']+)'", text))


def _normalize_action(object_id, action):
    """动作名归一：剥离 `{object}_` 前缀。"""
    action = str(action or '').strip()
    prefix = object_id + '_'
    if action.startswith(prefix):
        return action[len(prefix):]
    return action


def _declared_runtime_actions(object_id, data):
    """解析 action_runtime 覆盖的 action 名集合。"""
    declared = set()
    runtime = data.get('action_runtime') or []
    if isinstance(runtime, dict):
        runtime = runtime.get('actions') or []
    for entry in runtime:
        if not isinstance(entry, dict):
            continue
        ref = str(entry.get('action_ref') or '')
        if '.' in ref:
            ref = ref.rsplit('.', 1)[-1]
        elif entry.get('action'):
            ref = str(entry.get('action'))
        if ref:
            declared.add(_normalize_action(object_id, ref))
    return declared


# ── 1. schema-declared-menu-in-init-script ──

def test_schema_declared_menu_in_init_script():
    init_codes = _init_menu_codes()
    missing = []
    stale_allowlist = []
    for object_id, filename, data in _iter_schemas():
        menu = ((data.get('ui_view_config') or {}).get('menu') or {})
        code = menu.get('code')
        if not code:
            continue
        if code in init_codes:
            if code in MENU_DECLARATION_ALLOWLIST:
                stale_allowlist.append(code)
            continue
        if code in MENU_DECLARATION_ALLOWLIST:
            continue
        missing.append('%s: %s' % (filename, code))
    assert not missing, (
        'YAML 声明了菜单但 init_menu_permissions.py system_menus 无对应条目: '
        + ', '.join(missing))
    assert not stale_allowlist, (
        '菜单已登记到 system_menus，请从 MENU_DECLARATION_ALLOWLIST 移除: '
        + ', '.join(sorted(stale_allowlist)))


# ── 2. evaluation-action-runtime-bound ──

def test_evaluation_action_runtime_bound():
    schemas = {object_id: (filename, data)
               for object_id, filename, data in _iter_schemas()}
    problems = []
    stale_allowlist = []
    for object_id in EVALUATION_ACTION_OBJECTS:
        filename, data = schemas[object_id]
        if data.get('action_runtime_disabled') is True:
            if object_id in EVALUATION_ACTION_RUNTIME_ALLOWLIST:
                stale_allowlist.append(object_id)
            continue
        transitions = data.get('transitions') or []
        required = {
            _normalize_action(object_id, item.get('action'))
            for item in transitions if isinstance(item, dict) and item.get('action')
        }
        declared = _declared_runtime_actions(object_id, data)
        uncovered = sorted(required - declared)
        if not uncovered:
            if object_id in EVALUATION_ACTION_RUNTIME_ALLOWLIST:
                stale_allowlist.append(object_id)
            continue
        if object_id in EVALUATION_ACTION_RUNTIME_ALLOWLIST:
            continue
        problems.append('%s(%s): 未绑定 action_runtime 的动作 %s'
                        % (object_id, filename, ','.join(uncovered)))
    assert not problems, '; '.join(problems)
    assert not stale_allowlist, (
        '评估对象已绑定 action_runtime，请从 EVALUATION_ACTION_RUNTIME_ALLOWLIST 移除: '
        + ', '.join(sorted(stale_allowlist)))


# ── 3. operator-readonly-projection-guard ──

def _has_write_against(source, table):
    sql_pattern = re.compile(
        r'(INSERT\s+INTO|UPDATE)\s+["\'`]?%s\b' % re.escape(table), re.I)
    if sql_pattern.search(source):
        return True
    ds_pattern = re.compile(
        r'\.(insert|update)\(\s*["\']%s["\']' % re.escape(table))
    return bool(ds_pattern.search(source))


def test_operator_readonly_projection_declared_writer():
    read_only = {}
    for object_id, filename, data in _iter_schemas():
        if str(data.get('generic_api_mode') or '').strip() == 'read_only':
            read_only[object_id] = (filename, data)

    # 登记表与基线必须仍指向真实 read_only 对象
    unknown = sorted((set(READONLY_DECLARED_WRITERS) | READONLY_LEGACY_ALLOWLIST)
                     - set(read_only))
    assert not unknown, '登记了非 read_only 对象: ' + ', '.join(unknown)

    problems = []
    for object_id, (filename, data) in sorted(read_only.items()):
        if object_id in READONLY_DECLARED_WRITERS:
            writer = READONLY_DECLARED_WRITERS[object_id]
            if writer == 'PENDING':
                continue
            module = importlib.import_module(writer)
            source = inspect.getsource(module)
            table = str(data.get('table_name') or object_id)
            if not _has_write_against(source, table):
                problems.append(
                    '%s(%s): 声明写方 %s 未发现对 %s 的写操作'
                    % (object_id, filename, writer, table))
            continue
        if object_id in READONLY_LEGACY_ALLOWLIST:
            continue
        problems.append(
            '%s(%s): read_only 投影未在 READONLY_DECLARED_WRITERS 登记写方'
            % (object_id, filename))
    assert not problems, '; '.join(problems)


# ── 4. deprecated-object-no-menu（SASS B5）──

DEPRECATED_SUPPLIER_OBJECTS = (
    'supplier_lifecycle_process',
    'supplier_process_participant',
    'supplier_form_template',
    'supplier_form_template_version',
    'supplier_form_response',
    'supplier_form_answer',
)


def test_deprecated_supplier_objects_have_no_menu_entry():
    schemas = {object_id: (filename, data)
               for object_id, filename, data in _iter_schemas()}
    with open(INIT_MENU_SCRIPT, encoding='utf-8') as handle:
        init_source = handle.read()
    problems = []
    for object_id in DEPRECATED_SUPPLIER_OBJECTS:
        filename, data = schemas[object_id]
        ui_config = data.get('ui_view_config') or {}
        if ui_config.get('menu'):
            problems.append('%s(%s): 废弃对象仍有 ui_view_config.menu'
                            % (object_id, filename))
        if ui_config.get('skip_auto_menu') is not True:
            problems.append('%s(%s): 废弃对象须 skip_auto_menu: true'
                            % (object_id, filename))
        if re.search(r"['\"]%s['\"]" % re.escape(object_id), init_source):
            problems.append('%s: system_menus 仍有条目' % object_id)
    assert not problems, '; '.join(problems)


# ── 5. migration-version-unique ──

def test_migration_version_unique():
    report = migration_policy.duplicate_version_report(MIGRATIONS_DIR)
    violations = [
        item for item in report['violations']
        if item['version'] not in MIGRATION_DUPLICATE_TRANSITIONAL_ALLOWLIST
    ]
    assert not violations, (
        '迁移版本号重复: ' + '; '.join(item['message'] for item in violations))
    duplicate_versions = {item['version'] for item in report['duplicates']}
    stale = sorted(
        version for version in MIGRATION_DUPLICATE_TRANSITIONAL_ALLOWLIST
        if version not in duplicate_versions)
    assert not stale, (
        '迁移重号已修复，请从 MIGRATION_DUPLICATE_TRANSITIONAL_ALLOWLIST 移除: '
        + ', '.join('v%d' % version for version in stale))
