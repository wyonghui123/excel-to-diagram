# -*- coding: utf-8 -*-
"""[T11 2026-11-25] MES 主数据 Schema Lint（LINT-1–LINT-9）。

依据: docs/specs/spec-mes-masterdata-2026-11-24.md §22
分工: MD-G 在服务层校验业务规则；本模块在 schema 层静态扫描 YAML。

  LINT-1 投影/派生字段必须显式选择写入通道（readonly_always 或 M2 三件套）
  LINT-2 带 enum_values 的字段必须有已注册的 value_help.source（type=enum）
  LINT-3 全库 schema 不存在 work_center_id
  LINT-4 不存在 changeover_matrix / operation_dependency 表
  LINT-5 reason_codes 无 org_scope 且不在租户表清单
  LINT-6 新增布尔字段以 is_ 开头（存量字段进 baseline 豁免）
  LINT-7 指向 reason_code 的关系不得声明为 reference
  LINT-8 baseline 死豁免（命中数 0）：默认告警，--fail-on-stale 计违规
  LINT-9 单库裸表名约束（L18 18.2）：可生成物理表的对象全局唯一 table_name，
         视图/写锚/运行期托管表不生成 DDL 跳过
  LINT-10 对象继承约束（L18 18.8）：复用仅允许 aspects；禁止未评估的 extends/inherits 声明
  LINT-11 枚举↔UD 一致性（MGI MG-02）：字段 enum_values 代码集合须等于迁移 UD 真源
          （ENUM_TYPES/ENUMS 导出）；allow_subset=true 时允许子集；引用的 enum_type_id
          必须在 UD/迁移中存在。MG-02 由此规则独占，masterdata_meta_gate 仅聚合展示。

用法:
  python -m meta.tools.schema_lint            # 文本报告；有违规 exit 1
  python -m meta.tools.schema_lint --json     # JSON 输出
  python -m meta.tools.schema_lint --emit-baseline   # 打印当前违规作为 baseline 候选
  python -m meta.tools.schema_lint --fail-on-stale   # 死豁免也算违规（exit 1）

baseline 只记录存量豁免（meta/tools/schema_lint_baseline.json），只减不增。
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

# [TEST-EFF 2026-12-11] C 实现 libyaml：全库 schema 静态扫描。
from meta.core import yaml_compat as yaml

_SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'
_BASELINE_PATH = Path(__file__).resolve().parent / 'schema_lint_baseline.json'

#: P3 之前禁止出现的表（LINT-4）
FORBIDDEN_TABLES = frozenset({'changeover_matrix', 'operation_dependency'})

#: 本轮新枚举要求完全相等的类型（LINT-2）
_STRICT_ENUM_TYPES = frozenset({
    'supply_type', 'reason_code_scope', 'reason_category',
    'definition_kind', 'resource_group_kind',
})


#: 本轮新增字段：绝不允许进入 baseline（出现即说明新写法违规）
PROTECTED_KEYS = frozenset({
    'work_definition_operation.is_referenced',
    'work_definition_operation.is_count_point',
    'work_definition_operation.is_auto_transact',
    'work_definition_operation.is_outside_processing',
    'work_definition_item_requirement.is_adhoc',
    'work_definition_item_requirement.supply_type',
    'resource_capacity.is_available_24h',
    'reason_code.scope',
    'reason_code.category',
})


def _iter_schemas(directory: Path = _SCHEMA_DIR,
                  paths: Optional[Iterable[Path]] = None) -> Iterable[Dict[str, Any]]:
    """遍历 schema YAML；paths 非空时只扫描显式文件（如 git 索引内文件）。"""
    candidates = list(paths) if paths is not None else sorted(directory.glob('*.yaml'))
    for path in candidates:
        if path.suffix not in ('.yaml', '.yml'):
            continue
        try:
            with path.open('r', encoding='utf-8') as handle:
                data = yaml.safe_load(handle) or {}
        except Exception:  # noqa: BLE001 - 损坏文件由 yaml_loader 报错
            continue
        if not isinstance(data, dict):
            continue
        data.setdefault('id', path.stem)
        data.setdefault('table_name', path.stem)
        yield data


def _field_key(object_id: str, field_id: str) -> str:
    return '{0}.{1}'.format(object_id, field_id)


_BASELINE_KEYS = ('lint1', 'lint2', 'lint6', 'lint11')


def _load_baseline(path: Path = _BASELINE_PATH) -> Dict[str, set]:
    if not path.exists():
        return {key: set() for key in _BASELINE_KEYS}
    with path.open('r', encoding='utf-8') as handle:
        raw = json.load(handle) or {}
    return {key: set(raw.get(key) or ()) for key in _BASELINE_KEYS}


def _violation(rule: str, object_id: str, field: str, message: str) -> Dict[str, str]:
    return {'rule': rule, 'object': object_id, 'field': field,
            'message': message}


def _lint_field_channels(schema: Dict[str, Any]) -> List[Dict[str, str]]:
    """LINT-1：ui.editable=false 必须有后端写入通道保护。"""
    issues: List[Dict[str, str]] = []
    object_id = str(schema.get('id'))
    for field in schema.get('fields') or ():
        ui = field.get('ui') or {}
        semantics = field.get('semantics') or {}
        if ui.get('editable') is not False:
            continue
        dedicated = bool(semantics.get('readonly_always'))
        computed = (semantics.get('import_visible') is False
                    and ui.get('readonly') is True)
        if dedicated or computed:
            continue
        issues.append(_violation(
            'LINT-1', object_id, str(field.get('id')),
            '只读字段缺少写入通道：需 semantics.readonly_always 或'
            ' import_visible=false + ui.readonly=true'))
    return issues


def _lint_enum_binding(schema: Dict[str, Any]) -> List[Dict[str, str]]:
    """LINT-2：enum_values 必须配 value_help.source.type=enum。"""
    issues: List[Dict[str, str]] = []
    object_id = str(schema.get('id'))
    for field in schema.get('fields') or ():
        if not field.get('enum_values'):
            continue
        source = (field.get('value_help') or {}).get('source') or {}
        if source.get('type') != 'enum' or not source.get('enum_type_id'):
            issues.append(_violation(
                'LINT-2', object_id, str(field.get('id')),
                '枚举字段缺少 value_help.source（type=enum + enum_type_id）'))
    return issues


_ENUM_TRUTH_CACHE: Dict[str, Dict[str, Any]] = {}


def _literal_eval(node: ast.AST) -> Any:
    try:
        return ast.literal_eval(node)
    except Exception:  # noqa: BLE001 - 非纯字面量导出由其他校验负责
        return None


def _safe_ast_parse(text: str):
    try:
        return ast.parse(text.lstrip('\ufeff'))
    except SyntaxError:
        return None


def _extract_enum_codes(raw_values) -> set:
    codes = set()
    for raw in raw_values or ():
        if isinstance(raw, (list, tuple)) and raw:
            codes.add(str(raw[0]))
        elif isinstance(raw, dict):
            code = raw.get('code') or raw.get('value')
            if code is not None:
                codes.add(str(code))
        elif isinstance(raw, str):
            codes.add(raw)
    return codes


def _snake_case(name: str) -> str:
    step = re.sub(r'(.)([A-Z][a-z]+)', r'\1_\2', name)
    return re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', step).lower()


def build_enum_truth(migrations_dir: Path) -> Dict[str, Any]:
    """构建 UD 真源（MG-02②/③静态可判定部分）。

    来源：
      1) 迁移模块 ENUM* 字面量导出（ENUM_TYPES/ENUMS/ENUM_SEEDS/...）；
      2) 迁移中 enum 相关赋值字符串常量与 enum 插入调用参数（只提供 id）；
      3) meta/core 下枚举模块（*enum*.py / models_enums.py / enums/*.py）的
         ENUMS 导出、类定义（camel→snake）与成员值。
    """
    key = str(migrations_dir)
    if key in _ENUM_TRUTH_CACHE:
        return _ENUM_TRUTH_CACHE[key]
    types: Dict[str, set] = {}
    retired: Dict[str, set] = {}
    ids: set = set()
    mentioned: set = set()
    id_re = re.compile(r'^[a-z][a-z0-9_]*$')

    files = []
    if migrations_dir.exists():
        files.extend(sorted(migrations_dir.glob('v*.py')))
    core = migrations_dir.parent / 'core'
    if core.exists():
        files.extend(sorted(core.glob('*enum*.py')))
        if (core / 'models_enums.py').exists():
            files.append(core / 'models_enums.py')
        if (core / 'enums').exists():
            files.extend(sorted((core / 'enums').glob('*.py')))

    for path in files:
        text = path.read_text(encoding='utf-8', errors='replace')
        if path.parent == migrations_dir:
            mentioned.update(re.findall(r"['\"]([a-z][a-z0-9_]*)['\"]", text))
        tree = _safe_ast_parse(text)
        if tree is None:
            continue
        is_core = path.parent != migrations_dir
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                if isinstance(node, ast.Assign):
                    names = [t.id for t in node.targets if isinstance(t, ast.Name)]
                else:
                    names = [node.target.id] if isinstance(node.target, ast.Name) else []
                upper_names = [name.upper() for name in names]
                is_enum = any('ENUM' in name for name in upper_names)
                is_task_kind = any('TASK_KIND' in name for name in upper_names)
                is_alert_type = any(
                    name.strip('_') == 'ALERT_TYPE_SEEDS'
                    for name in upper_names)
                if not is_enum and not is_task_kind and not is_alert_type:
                    continue
                data = _literal_eval(node.value)
                if isinstance(data, str):
                    if is_enum and id_re.match(data):
                        ids.add(data)
                    continue
                if data is None:
                    continue
                items = data if isinstance(data, (list, tuple)) else [data]
                if (is_task_kind or is_alert_type) and not is_enum:
                    # 任务类型种子/全集常量（如 NEW_TASK_KINDS / TASK_KIND_SEED_VALUES /
                    # ALL_TASK_KINDS）以运行期 SQL 追加到 enum_values(task_kind)，
                    # 静态真源必须一并纳入（M2 T2-11 truth gap 收口）。
                    # RETIRED_TASK_KIND*：已退役值（S5 告警类 24 值）从累积真源中扣除。
                    # ALERT_TYPE_SEEDS：告警类型种子（v694），真源类型 alert_type。
                    codes = set()
                    for item in items:
                        if isinstance(item, str) and item.strip():
                            codes.add(item.strip())
                        elif isinstance(item, (list, tuple)) and item \
                                and isinstance(item[0], str) and item[0].strip():
                            codes.add(item[0].strip())
                    if codes:
                        if is_task_kind:
                            if any('RETIRED' in name for name in upper_names):
                                retired.setdefault('task_kind', set()).update(codes)
                            else:
                                ids.add('task_kind')
                                types.setdefault('task_kind', set()).update(codes)
                        else:
                            ids.add('alert_type')
                            types.setdefault('alert_type', set()).update(codes)
                    continue
                if not is_enum:
                    continue
                for item in items:
                    if isinstance(item, dict):
                        type_id = item.get('id') or item.get('enum_type_id')
                        if isinstance(type_id, str) and id_re.match(type_id):
                            ids.add(type_id)
                            codes = _extract_enum_codes(
                                item.get('values') or item.get('codes') or ())
                            if codes:
                                types.setdefault(type_id, set()).update(codes)
                    elif isinstance(item, (list, tuple)) and len(item) >= 2 \
                            and isinstance(item[0], str) and id_re.match(item[0]):
                        type_id = item[0]
                        ids.add(type_id)
                        values = None
                        for candidate in item[1:]:
                            if isinstance(candidate, (list, tuple)):
                                values = candidate
                                break
                        codes = _extract_enum_codes(values or ())
                        if codes:
                            types.setdefault(type_id, set()).update(codes)
            elif isinstance(node, ast.Call):
                func = node.func
                fname = func.attr if isinstance(func, ast.Attribute) else (
                    func.id if isinstance(func, ast.Name) else '')
                if 'enum' in fname.lower():
                    for arg in node.args[:3]:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str) \
                                and id_re.match(arg.value):
                            ids.add(arg.value)
            elif is_core and isinstance(node, ast.ClassDef):
                type_id = _snake_case(node.name)
                if id_re.match(type_id):
                    ids.add(type_id)
                    codes = set()
                    for stmt in node.body:
                        if isinstance(stmt, ast.Assign) and isinstance(
                                stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                            codes.add(stmt.value.value)
                    if codes:
                        types.setdefault(type_id, codes)
    for type_id, codes in retired.items():
        types.setdefault(type_id, set()).difference_update(codes)
    result = {'types': types, 'retired': retired, 'ids': ids, 'mentioned': mentioned}
    _ENUM_TRUTH_CACHE[key] = result
    return result


def _lint_enum_consistency(schema: Dict[str, Any], truth: Dict[str, Any]) -> List[Dict[str, str]]:
    """LINT-11：enum_values 代码集合与 UD 真源一致 + 主数据 BO 枚举类型必须存在（MG-02）。"""
    issues: List[Dict[str, str]] = []
    object_id = str(schema.get('id'))
    types = truth.get('types') or {}
    ids = truth.get('ids') or set()
    mentioned = truth.get('mentioned') or set()
    is_masterdata = bool(schema.get('master_data_profile'))
    for field in schema.get('fields') or ():
        if not isinstance(field, dict):
            continue
        source = (field.get('value_help') or {}).get('source') or {}
        if source.get('type') != 'enum':
            continue
        enum_type_id = str(source.get('enum_type_id') or '')
        if not enum_type_id:
            continue  # LINT-2 独占缺绑定判定
        field_id = str(field.get('id') or '')
        field_codes = set()
        for item in field.get('enum_values') or ():
            if isinstance(item, str):
                field_codes.add(item)
            elif isinstance(item, dict):
                value = item.get('value')
                if value is None:
                    value = item.get('code')
                if value is not None:
                    field_codes.add(str(value))
        if not field_codes:
            # 字段未声明 enum_values（运行时由 UD 提供值域）→ 不做集合相等断言
            continue
        if enum_type_id not in types:
            # 主数据 BO 强制：引用的 enum_type_id 必须在 UD/迁移导出/枚举类中存在；
            # 非主数据 BO 的存量缺失不在此强制（§1.4 首批边界，避免误报）。
            if is_masterdata and enum_type_id not in ids and enum_type_id not in mentioned:
                issues.append(_violation(
                    'LINT-11', object_id, field_id,
                    'value_help.source.enum_type_id=%s 不在 UD 真源（迁移导出/枚举类/枚举常量）中'
                    % enum_type_id))
            continue
        ud_codes = set(types[enum_type_id])
        allow_subset = bool(source.get('allow_subset'))
        if allow_subset:
            if not field_codes <= ud_codes:
                issues.append(_violation(
                    'LINT-11', object_id, field_id,
                    'allow_subset=true 但字段枚举 %s 不是 UD %s 的子集（多出 %s）'
                    % (sorted(field_codes), enum_type_id, sorted(field_codes - ud_codes))))
        elif field_codes != ud_codes:
            issues.append(_violation(
                'LINT-11', object_id, field_id,
                '字段 enum_values 与 UD %s 代码集合不一致（缺 %s / 多 %s）'
                % (enum_type_id, sorted(ud_codes - field_codes), sorted(field_codes - ud_codes))))
    return issues


def _lint_work_center_id(schema: Dict[str, Any]) -> List[Dict[str, str]]:
    """LINT-3：禁止 work_center_id（改用 resource_group_id）。"""
    issues: List[Dict[str, str]] = []
    object_id = str(schema.get('id'))
    for field in schema.get('fields') or ():
        names = {str(field.get('id') or ''), str(field.get('db_column') or '')}
        if 'work_center_id' in names:
            issues.append(_violation(
                'LINT-3', object_id, str(field.get('id')),
                '禁止 work_center_id，统一使用 resource_group_id'))
    return issues


def _lint_forbidden_tables(schema: Dict[str, Any]) -> List[Dict[str, str]]:
    """LINT-4：P3 前不得出现换线矩阵 / 流程网络表。"""
    issues: List[Dict[str, str]] = []
    object_id = str(schema.get('id'))
    table_name = str(schema.get('table_name') or '')
    for name in (object_id, table_name):
        if name in FORBIDDEN_TABLES:
            issues.append(_violation(
                'LINT-4', object_id, '',
                'P3 前禁止实现 {0}'.format(name)))
            break
    return issues


def _tenant_tables() -> set:
    try:
        from meta.core.tenant_tables_generated import SCHEMA_TENANT_TABLES
    except Exception:  # noqa: BLE001 - 生成物缺失时不阻断
        return set()
    return set(SCHEMA_TENANT_TABLES)


def _lint_reason_code(schema: Dict[str, Any]) -> List[Dict[str, str]]:
    """LINT-5：reason_codes 为全局字典，无 org_scope / org_id。"""
    issues: List[Dict[str, str]] = []
    object_id = str(schema.get('id'))
    table_name = str(schema.get('table_name') or '')
    if object_id != 'reason_code' and table_name != 'reason_codes':
        return issues
    if schema.get('org_scope'):
        issues.append(_violation(
            'LINT-5', object_id, '', 'reason_code 不得声明 org_scope'))
    for field in schema.get('fields') or ():
        if str(field.get('id') or '') == 'org_id':
            issues.append(_violation(
                'LINT-5', object_id, 'org_id', 'reason_code 不得有 org_id'))
    if 'reason_codes' in _tenant_tables():
        issues.append(_violation(
            'LINT-5', object_id, '',
            'reason_codes 不得出现在租户表清单'))
    return issues


def _lint_boolean_naming(schema: Dict[str, Any]) -> List[Dict[str, str]]:
    """LINT-6：布尔字段统一 is_ 前缀。"""
    issues: List[Dict[str, str]] = []
    object_id = str(schema.get('id'))
    for field in schema.get('fields') or ():
        if str(field.get('type') or '') != 'boolean':
            continue
        field_id = str(field.get('id') or '')
        if field_id.startswith('is_'):
            continue
        issues.append(_violation(
            'LINT-6', object_id, field_id,
            '布尔字段必须以 is_ 开头'))
    return issues


def _lint_reason_relations(schema: Dict[str, Any]) -> List[Dict[str, str]]:
    """LINT-7：指向 reason_code 的关系不得建真外键。"""
    issues: List[Dict[str, str]] = []
    object_id = str(schema.get('id'))
    for relation in schema.get('relations') or ():
        if str(relation.get('target') or '') != 'reason_code':
            continue
        if str(relation.get('type') or '') == 'reference':
            issues.append(_violation(
                'LINT-7', object_id, str(relation.get('id') or ''),
                'reason_code 使用 code 快照弱引用，禁止 relations.type=reference'))
    return issues


def _is_runtime_managed_table(table: str) -> bool:
    from meta.core.schema_generator import RUNTIME_MANAGED_TABLES
    return table in RUNTIME_MANAGED_TABLES


def _lint_single_db_bare_table_names(
        schemas: Sequence[Dict[str, Any]]) -> List[Dict[str, str]]:
    """LINT-9：单库裸表名约束（L18 18.2）。

    多应用同落单库且未启用 table_prefix 命名空间时，所有可生成物理表的
    对象必须共享全局唯一的裸表名；视图/写锚/运行期托管表不生成 DDL，跳过。
    """
    issues: List[Dict[str, str]] = []
    owner_by_table: Dict[str, str] = {}
    for schema in schemas:
        table = str(schema.get('table_name') or schema.get('id') or '').strip()
        if not table:
            continue
        if schema.get('is_view'):
            continue
        object_type = str(schema.get('object_type') or '').strip().lower()
        if object_type in ('view', 'virtual'):
            continue
        category = str((schema.get('semantics') or {}).get('category') or '')
        if category.strip().endswith('_anchor'):
            continue
        if _is_runtime_managed_table(table):
            continue
        object_id = str(schema.get('id'))
        previous = owner_by_table.get(table)
        if previous and previous != object_id:
            issues.append(_violation(
                'LINT-9', object_id, table,
                '单库裸表名冲突：{0} 已被对象 {1} 占用（table_prefix 未启用，禁止撞表）'
                .format(table, previous)))
        else:
            owner_by_table[table] = object_id
    return issues


def _lint_extends_inherits(schema: Dict[str, Any]) -> List[Dict[str, str]]:
    """LINT-10：对象继承/组合仅允许 aspects，禁止未评估的 extends/inherits。"""
    issues: List[Dict[str, str]] = []
    object_id = str(schema.get('id'))
    for key in ('extends', 'inherits'):
        if schema.get(key):
            issues.append(_violation(
                'LINT-10', object_id, key,
                '对象复用仅允许 aspects；{0} 继承尚未评估落地，禁止声明'.format(key)))
    return issues


_CHECKERS = (
    _lint_field_channels,
    _lint_enum_binding,
    _lint_work_center_id,
    _lint_forbidden_tables,
    _lint_reason_code,
    _lint_boolean_naming,
    _lint_reason_relations,
    _lint_extends_inherits,
)


def _current_keys(directory: Path = _SCHEMA_DIR) -> Dict[str, set]:
    """当前全部违规按规则分组（不套 baseline）。"""
    current: Dict[str, set] = {'lint1': set(), 'lint2': set(), 'lint6': set()}
    for schema in _iter_schemas(directory):
        for checker in _CHECKERS:
            for issue in checker(schema):
                key = issue['rule'].lower().replace('-', '')
                if key in current:
                    current[key].add(
                        _field_key(issue['object'], issue['field']))
    return current


def stale_baseline(directory: Path = _SCHEMA_DIR,
                   baseline_path: Path = _BASELINE_PATH
                   ) -> List[Dict[str, str]]:
    """LINT-8：baseline 中存在但当前无一命中的豁免（死豁免）。"""
    baseline = _load_baseline(baseline_path)
    current = _current_keys(directory)
    issues: List[Dict[str, str]] = []
    for rule in ('lint1', 'lint2', 'lint6'):
        for key in sorted(baseline.get(rule) or ()):
            if key in current.get(rule, set()):
                continue
            object_id, _, field_id = key.partition('.')
            issues.append(_violation(
                'LINT-8', object_id, field_id,
                'baseline 死豁免（当前无该违规），请从 {0} 删除'.format(rule)))
    return issues


def run_all(directory: Path = _SCHEMA_DIR,
            baseline_path: Path = _BASELINE_PATH,
            use_baseline: bool = True,
            paths: Optional[Iterable[Path]] = None) -> List[Dict[str, str]]:
    """返回未豁免的违规列表；空列表表示全绿。paths 非空时只扫描显式文件。"""
    baseline = _load_baseline(baseline_path) if use_baseline else {
        key: set() for key in _BASELINE_KEYS}
    issues: List[Dict[str, str]] = []
    schemas = list(_iter_schemas(directory, paths=paths))
    truth = build_enum_truth(directory.parent / 'migrations')
    for schema in schemas:
        for checker in _CHECKERS:
            issues.extend(checker(schema))
        issues.extend(_lint_enum_consistency(schema, truth))
    issues.extend(_lint_single_db_bare_table_names(schemas))
    if not use_baseline:
        return issues

    filtered: List[Dict[str, str]] = []
    for issue in issues:
        key = issue['rule'].lower().replace('-', '')
        allowed = baseline.get(key)
        if allowed and _field_key(issue['object'], issue['field']) in allowed:
            continue
        filtered.append(issue)
    return filtered


def format_report(issues: Sequence[Dict[str, str]]) -> str:
    if not issues:
        return 'OK: Schema Lint LINT-1–LINT-10 全绿'
    lines = ['FAIL: Schema Lint 违规 {0} 处'.format(len(issues))]
    for issue in issues:
        target = issue['object']
        if issue['field']:
            target += '.' + issue['field']
        lines.append('  - [{0}] {1}: {2}'.format(
            issue['rule'], target, issue['message']))
    return '\n'.join(lines)


def print_violations(issues: Sequence[Dict[str, str]]) -> int:
    print(format_report(issues))
    return len(issues)


def write_baseline(path: Path = _BASELINE_PATH) -> int:
    """把当前 lint1/lint2/lint6 违规冻结为 baseline（只允许存量字段）。"""
    issues = run_all(use_baseline=False)
    grouped: Dict[str, List[str]] = {'lint1': [], 'lint2': [], 'lint6': []}
    protected_hits: List[str] = []
    for issue in issues:
        key = issue['rule'].lower().replace('-', '')
        if key not in grouped:
            continue  # LINT-3/4/5/7 不允许豁免
        field_key = _field_key(issue['object'], issue['field'])
        if field_key in PROTECTED_KEYS:
            protected_hits.append('{0} [{1}]'.format(field_key, issue['rule']))
            continue
        grouped[key].append(field_key)
    if protected_hits:
        print('FAIL: 本轮新增字段不得进入 baseline：')
        for hit in sorted(protected_hits):
            print('  - ' + hit)
        return 1
    payload = {key: sorted(set(values)) for key, values in grouped.items()}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n',
                    encoding='utf-8')
    total = sum(len(values) for values in payload.values())
    print('OK: baseline 已写入 {0}（{1} 条存量豁免）'.format(path, total))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='MES Schema Lint（LINT-1–7）')
    parser.add_argument('--json', action='store_true', help='JSON 输出')
    parser.add_argument('--no-baseline', action='store_true',
                        help='忽略 baseline，报告全部违规')
    parser.add_argument('--emit-baseline', action='store_true',
                        help='打印当前违规作为 baseline 候选（含存量）')
    parser.add_argument('--write-baseline', action='store_true',
                        help='把当前存量违规写入 baseline 文件（拒绝新字段）')
    parser.add_argument('--fail-on-stale', action='store_true',
                        help='LINT-8 死豁免计为违规（默认仅告警）')
    args = parser.parse_args(argv)

    if args.write_baseline:
        return write_baseline()

    issues = run_all(use_baseline=not (args.no_baseline or args.emit_baseline))
    stale = stale_baseline()
    if stale and args.fail_on_stale:
        issues = list(issues) + stale
    if args.json:
        print(json.dumps(issues, ensure_ascii=False, indent=2))
    elif args.emit_baseline:
        grouped: Dict[str, List[str]] = {}
        for issue in issues:
            key = issue['rule'].lower().replace('-', '')
            if key not in ('lint1', 'lint2', 'lint6'):
                continue
            grouped.setdefault(key, []).append(
                _field_key(issue['object'], issue['field']))
        print(json.dumps({k: sorted(v) for k, v in grouped.items()},
                         ensure_ascii=False, indent=2))
    else:
        print_violations(issues)
        if stale:
            print('WARN: LINT-8 baseline 死豁免 {0} 处（加 --fail-on-stale 计违规）'
                  .format(len(stale)))
            for issue in stale:
                print('  - {0}.{1}: {2}'.format(
                    issue['object'], issue['field'], issue['message']))
    return 1 if issues else 0


if __name__ == '__main__':
    sys.exit(main())
