# -*- coding: utf-8 -*-
"""MG-01..MG-07 主数据专项元数据契约门禁（MGI spec §4）。

职责边界（§5.3 所有权矩阵）：
  MG-01 委托 sync_schema --check --against snapshot（sqlite + pg）
  MG-02 委托 schema_lint（LINT-2/LINT-11 独占，本工具仅聚合展示）
  MG-03 委托 masterdata_seed_gate
  MG-04 委托 masterdata_permission_menu_gate
  MG-05 服务列/快照契约（本模块 + masterdata_service_bindings.yaml）
  MG-06 UI 引用委托 validate_ui_view_config + 只读字段入表单检查
  MG-07 委托 masterdata_hardcode_scan
  MG-08 不在此实现（由 masterdata_confirmations 独占）

用法：
  python -m meta.tools.masterdata_meta_gate [--root .] [--changed-only]
      [--json out.json] [--check MG-01,MG-05] [--strict]
退出码：0 通过；1 存在 ERROR 或未知检查；2 配置/运行异常。
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from meta.tools import masterdata_common as common

ALL_CHECKS = ('MG-01', 'MG-02', 'MG-03', 'MG-04', 'MG-05', 'MG-06', 'MG-07',
              'MG-08')
_SPEC = 'docs/specs/spec-masterdata-governance-infra-2026-12-21.md §4.2'
_SEGMENT_BY_CHECK = {
    'MG-03': 'seed', 'MG-06': 'gate', 'MG-05': 'gate',
    'MG-04': 'gate', 'MG-07': 'hardcode', 'MG-08': 'masterdata_target',
}


def _schema_index(root: Path) -> Dict[str, Dict[str, Any]]:
    index: Dict[str, Dict[str, Any]] = {}
    schema_dir = root / 'meta' / 'schemas'
    if not schema_dir.exists():
        return index
    for path in sorted(schema_dir.glob('*.yaml')):
        if path.name.startswith('_'):
            continue
        try:
            data = common.load_yaml_file(path)
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(data, dict):
            continue
        label = 'meta/schemas/%s' % path.name
        object_id = str(data.get('id') or path.stem)
        table = str(data.get('table_name') or object_id)
        fields = data.get('fields') or ()
        field_ids = {str(f.get('id')) for f in fields if isinstance(f, dict) and f.get('id')}
        db_cols = {str(f.get('db_column')) for f in fields
                   if isinstance(f, dict) and f.get('db_column')}
        record = {
            'label': label, 'raw': data, 'object_id': object_id, 'table': table,
            'fields': field_ids, 'db_columns': db_cols, 'all_columns': field_ids | db_cols,
            'field_map': {str(f.get('id')): f for f in fields if isinstance(f, dict)},
        }
        index[object_id] = record
        if table != object_id:
            index.setdefault(table, record)
    return index


# --------------------------------------------------------------------------- MG-01
def _check_mg01(root: Path, runner: Callable[[Sequence[str]], Dict[str, Any]]) -> Dict[str, Any]:
    issues: List[Dict[str, Any]] = []
    for label, argv in (
        ('sqlite', common.py_argv('-m', 'meta.tools.sync_schema', '--check',
                                  '--against', 'snapshot')),
        ('pg', common.py_argv('-m', 'meta.tools.sync_schema', '--check',
                              '--against', 'snapshot', '--source', 'postgresql')),
    ):
        outcome = runner(argv)
        rc = int(outcome.get('returncode', 2))
        if rc != 0:
            tail = ((outcome.get('stderr') or '') + (outcome.get('stdout') or '')).strip()
            tail = tail.splitlines()[-1] if tail else '无输出'
            if rc == 1:
                issues.append(common.make_issue(
                    'MG-01', '%s YAML↔DDL 快照漂移：%s' % (label, tail[:400]),
                    check_id='MG-01', file='meta/schemas',
                    fix_hint='python -m meta.tools.sync_schema --generate --write-version'
                             '（PG 加 --source postgresql），或修正 schema/迁移使快照一致',
                    spec_ref=_SPEC, baseline_key='MG-01|snapshot|%s|drift' % label))
            else:
                issues.append(common.make_issue(
                    'MG-01', '%s sync_schema 执行失败（rc=%s，非快照漂移）：%s' % (
                        label, rc, tail[:400]),
                    check_id='MG-01', file='meta/tools/sync_schema.py',
                    fix_hint='检查 sync_schema 依赖/数据库环境后重跑，禁止用 --generate 掩盖执行异常',
                    spec_ref=_SPEC, baseline_key='MG-01|snapshot|%s|exec' % label))
    return common.fail_check('MG-01', issues) if issues else common.pass_check('MG-01')


# --------------------------------------------------------------------------- MG-02
def _check_mg02(root: Path, runner: Callable[[Sequence[str]], Dict[str, Any]]) -> Dict[str, Any]:
    outcome = runner(common.py_argv('-m', 'meta.tools.schema_lint', '--json'))
    issues: List[Dict[str, Any]] = []
    if outcome.get('returncode', 2) not in (0, 1):
        tail = (outcome.get('stderr') or outcome.get('stdout') or '').strip()
        issues.append(common.make_issue(
            'MG-02', 'schema_lint 执行失败（rc=%s）：%s'
            % (outcome.get('returncode'), tail.splitlines()[-1][:300] if tail else ''),
            check_id='MG-02', file='meta/tools/schema_lint.py',
            fix_hint='python -m meta.tools.schema_lint --json 查看失败原因',
            spec_ref=_SPEC, baseline_key='MG-02|schema_lint|exec|'))
        return common.fail_check('MG-02', issues, reason='schema_lint exec failed')
    try:
        raw_issues = json.loads(outcome.get('stdout') or '[]')
    except (TypeError, ValueError):
        issues.append(common.make_issue(
            'MG-02', 'schema_lint --json 输出无法解析', check_id='MG-02',
            file='meta/tools/schema_lint.py',
            fix_hint='修正 schema_lint 使其输出合法 JSON 数组',
            spec_ref=_SPEC, baseline_key='MG-02|schema_lint|json|'))
        return common.fail_check('MG-02', issues, reason='invalid schema_lint json')
    for item in raw_issues or []:
        if not isinstance(item, dict):
            continue
        rule = str(item.get('rule') or '')
        if rule not in ('LINT-2', 'LINT-11'):
            continue  # 其余 LINT 规则由 schema_lint 步骤本身负责
        obj = str(item.get('object') or '')
        field = str(item.get('field') or '')
        file_rel = 'meta/schemas/%s.yaml' % obj
        if rule == 'LINT-2':
            hint = '为该字段补 value_help.source（type=enum + enum_type_id）'
        else:
            hint = '使字段 enum_values 与 UD 真源（迁移 ENUM_TYPES/ENUMS）一致；' \
                   '允许子集时声明 value_help.source.allow_subset: true 并说明理由'
        issues.append(common.make_issue(
            'MG-02', '%s: %s' % (rule, item.get('message') or ''), check_id='MG-02',
            file=file_rel, object=obj, field=field, fix_hint=hint, spec_ref=_SPEC,
            delegated_from='schema_lint', baseline_key='MG-02|%s|%s|%s' % (file_rel, obj, field)))
    return common.fail_check('MG-02', issues) if issues else common.pass_check('MG-02')


# --------------------------------------------------------------------------- MG-03
def _check_mg03(root: Path) -> Dict[str, Any]:
    from meta.tools import masterdata_seed_gate
    report = masterdata_seed_gate.run_seed_gate(root)
    for check in report.get('checks') or []:
        if check.get('id') == 'MG-03':
            return check
    return common.skipped_check('MG-03', 'masterdata_seed_gate 未返回 MG-03 结果')


# --------------------------------------------------------------------------- MG-04
def _check_mg04(root: Path) -> Dict[str, Any]:
    from meta.tools import masterdata_permission_menu_gate
    report = masterdata_permission_menu_gate.run_permission_menu_gate(root)
    for check in report.get('checks') or []:
        if check.get('id') == 'MG-04':
            return check
    return common.skipped_check('MG-04', 'masterdata_permission_menu_gate 未返回 MG-04 结果')


# --------------------------------------------------------------------------- MG-05
def _extract_columns(value: Any) -> Optional[List[str]]:
    if isinstance(value, str):
        return [part.strip() for part in value.split(',') if part.strip()]
    if isinstance(value, (list, tuple, set, frozenset)):
        return [str(item) for item in value if isinstance(item, str)]
    return None


def _resolve_dotted(module: Any, dotted: str) -> bool:
    current = module
    for part in dotted.split('.'):
        if not part or not hasattr(current, part):
            return False
        current = getattr(current, part)
    return True


def _check_mg05(root: Path) -> Dict[str, Any]:
    issues: List[Dict[str, Any]] = []
    registry = root / 'meta' / 'config' / 'masterdata_service_bindings.yaml'
    if not registry.exists():
        issues.append(common.make_issue(
            'MG-05', '缺少服务列/快照契约注册表 meta/config/masterdata_service_bindings.yaml',
            check_id='MG-05', file='meta/config/masterdata_service_bindings.yaml',
            fix_hint='创建 meta/config/masterdata_service_bindings.yaml 并登记首批 '
                     'binding（id/schema/module/constants/snapshot）',
            spec_ref=_SPEC, baseline_key='MG-05|registry|missing|'))
        return common.fail_check('MG-05', issues)
    try:
        data = common.load_yaml_file(registry)
    except Exception as exc:  # noqa: BLE001
        issues.append(common.make_issue(
            'MG-05', '注册表解析失败：%s' % exc, check_id='MG-05',
            file='meta/config/masterdata_service_bindings.yaml',
            fix_hint='修正 YAML 语法', spec_ref=_SPEC,
            baseline_key='MG-05|registry|parse|'))
        return common.fail_check('MG-05', issues)
    bindings = data.get('bindings') if isinstance(data, dict) else None
    if not isinstance(bindings, list) or not bindings:
        issues.append(common.make_issue(
            'MG-05', '注册表 bindings 为空或非列表', check_id='MG-05',
            file='meta/config/masterdata_service_bindings.yaml',
            fix_hint='至少登记一个 binding 或修复 bindings 结构', spec_ref=_SPEC,
            baseline_key='MG-05|registry|empty|'))
        return common.fail_check('MG-05', issues)
    schemas = _schema_index(root)
    reg_rel = 'meta/config/masterdata_service_bindings.yaml'
    for binding in bindings:
        if not isinstance(binding, dict):
            continue
        bid = str(binding.get('id') or '<unnamed>')
        schema_id = str(binding.get('schema') or '')
        schema = schemas.get(schema_id)
        if schema is None:
            issues.append(common.make_issue(
                'MG-05', 'binding %s 引用的 schema=%s 不存在' % (bid, schema_id),
                check_id='MG-05', file=reg_rel, object=bid, field='schema',
                fix_hint='修正 schema 为 meta/schemas 中对象 id', spec_ref=_SPEC,
                baseline_key='MG-05|%s|%s|schema' % (reg_rel, bid)))
        module_name = str(binding.get('module') or '')
        module = None
        try:
            module = importlib.import_module(module_name)
        except Exception as exc:  # noqa: BLE001
            issues.append(common.make_issue(
                'MG-05', 'binding %s 引用的服务模块 %s 无法导入：%s' % (bid, module_name, exc),
                check_id='MG-05', file=reg_rel, object=bid, field='module',
                fix_hint='修正 module 为可导入的 meta.services 模块', spec_ref=_SPEC,
                baseline_key='MG-05|%s|%s|module' % (reg_rel, bid)))
        allow_computed = set(binding.get('allow_computed') or ())
        constants = binding.get('constants') or {}
        if module is not None:
            if not isinstance(constants, dict):
                issues.append(common.make_issue(
                    'MG-05', 'binding %s constants 必须是 mapping' % bid, check_id='MG-05',
                    file=reg_rel, object=bid, field='constants',
                    fix_hint='改为 {columns: CONST_NAME} 形式', spec_ref=_SPEC,
                    baseline_key='MG-05|%s|%s|constants' % (reg_rel, bid)))
            else:
                for const_key, const_name in constants.items():
                    if not hasattr(module, str(const_name)):
                        issues.append(common.make_issue(
                            'MG-05', 'binding %s 常量 %s 不存在于 %s' % (
                                bid, const_name, module_name), check_id='MG-05',
                            file=reg_rel, object=bid, field=str(const_key),
                            fix_hint='修正常量名或删除失效 binding', spec_ref=_SPEC,
                            baseline_key='MG-05|%s|%s|%s' % (reg_rel, bid, const_name)))
                        continue
                    columns = _extract_columns(getattr(module, str(const_name)))
                    if columns is None:
                        issues.append(common.make_issue(
                            'MG-05', 'binding %s 常量 %s 不是可解析的列清单（tuple/list/str）'
                            % (bid, const_name), check_id='MG-05', file=reg_rel,
                            object=bid, field=str(const_key),
                            fix_hint='将列常量声明为 tuple/list[str]', spec_ref=_SPEC,
                            baseline_key='MG-05|%s|%s|%s-type' % (reg_rel, bid, const_name)))
                        continue
                    if schema is not None:
                        for col in columns:
                            if col in schema['all_columns'] or col in allow_computed:
                                continue
                            issues.append(common.make_issue(
                                'MG-05', 'binding %s 服务列 %s 不在 schema %s 字段中' % (
                                    bid, col, schema_id), check_id='MG-05', file=reg_rel,
                                object=bid, field=col,
                                fix_hint='修正 schema/服务列常量一致，或在 allow_computed 声明计算别名',
                                spec_ref=_SPEC,
                                baseline_key='MG-05|%s|%s|%s' % (reg_rel, bid, col)))
        snapshot = binding.get('snapshot')
        if snapshot is not None:
            if not isinstance(snapshot, dict):
                issues.append(common.make_issue(
                    'MG-05', 'binding %s snapshot 必须是 mapping' % bid, check_id='MG-05',
                    file=reg_rel, object=bid, field='snapshot',
                    fix_hint='按 snapshot:{schema,source_object,fields,write_point} 声明',
                    spec_ref=_SPEC, baseline_key='MG-05|%s|%s|snapshot' % (reg_rel, bid)))
                continue
            snap_schema_id = str(snapshot.get('schema') or schema_id)
            snap_schema = schemas.get(snap_schema_id)
            if snap_schema is None:
                issues.append(common.make_issue(
                    'MG-05', 'binding %s snapshot schema=%s 不存在' % (bid, snap_schema_id),
                    check_id='MG-05', file=reg_rel, object=bid, field='snapshot.schema',
                    fix_hint='修正 snapshot.schema 为已存在 schema id', spec_ref=_SPEC,
                    baseline_key='MG-05|%s|%s|snapshot-schema' % (reg_rel, bid)))
            source_object = str(snapshot.get('source_object') or '')
            if source_object and source_object not in schemas:
                issues.append(common.make_issue(
                    'MG-05', 'binding %s snapshot.source_object=%s 不存在' % (
                        bid, source_object), check_id='MG-05', file=reg_rel,
                    object=bid, field='snapshot.source_object',
                    fix_hint='修正 source_object 为 schema 对象 id', spec_ref=_SPEC,
                    baseline_key='MG-05|%s|%s|snapshot-source' % (reg_rel, bid)))
            snap_fields = snapshot.get('fields') or []
            if snapshot.get('readonly_always') and not snap_fields:
                issues.append(common.make_issue(
                    'MG-05', 'binding %s snapshot 声明 readonly_always 但未给出 fields 断言清单'
                    % bid, check_id='MG-05', file=reg_rel, object=bid,
                    field='snapshot.fields',
                    fix_hint='补 fields 断言清单（只读快照字段），或去掉 readonly_always 声明',
                    spec_ref=_SPEC,
                    baseline_key='MG-05|%s|%s|snapshot-fields' % (reg_rel, bid)))
            if snap_schema is not None:
                for field in snap_fields:
                    field_id = str(field)
                    if field_id not in snap_schema['field_map']:
                        issues.append(common.make_issue(
                            'MG-05', 'binding %s snapshot 字段 %s 不在 schema %s 中' % (
                                bid, field_id, snap_schema_id), check_id='MG-05',
                            file=reg_rel, object=bid, field='snapshot.%s' % field_id,
                            fix_hint='修正快照字段清单或 schema 字段', spec_ref=_SPEC,
                            baseline_key='MG-05|%s|%s|snap-field-%s' % (reg_rel, bid, field_id)))
                        continue
                    raw_field = snap_schema['field_map'][field_id]
                    semantics = raw_field.get('semantics') or {}
                    ui = raw_field.get('ui') or {}
                    if semantics.get('readonly_always') is not True \
                            and ui.get('editable') is not False:
                        issues.append(common.make_issue(
                            'MG-05', 'binding %s 快照字段 %s 未声明 readonly_always/不可编辑' % (
                                bid, field_id), check_id='MG-05', file=snap_schema['label'],
                            object=snap_schema['object_id'], field=field_id,
                            fix_hint='在 schema 字段 semantics.readonly_always: true 声明快照只读',
                            spec_ref=_SPEC,
                            baseline_key='MG-05|%s|%s|readonly-%s' % (reg_rel, bid, field_id)))
            write_point = str(snapshot.get('write_point') or '')
            if not write_point:
                issues.append(common.make_issue(
                    'MG-05', 'binding %s snapshot 缺 write_point 唯一写入点' % bid,
                    check_id='MG-05', file=reg_rel, object=bid, field='snapshot.write_point',
                    fix_hint='声明 write_point: "ClassName.method"/"function_name"',
                    spec_ref=_SPEC,
                    baseline_key='MG-05|%s|%s|write-point' % (reg_rel, bid)))
            elif module is not None and not _resolve_dotted(module, write_point):
                issues.append(common.make_issue(
                    'MG-05', 'binding %s write_point=%s 在模块 %s 中不存在' % (
                        bid, write_point, module_name), check_id='MG-05', file=reg_rel,
                    object=bid, field='snapshot.write_point',
                    fix_hint='修正 write_point 为真实写入函数/方法', spec_ref=_SPEC,
                    baseline_key='MG-05|%s|%s|write-point-missing' % (reg_rel, bid)))
    return common.fail_check('MG-05', issues) if issues else common.pass_check('MG-05')


# --------------------------------------------------------------------------- MG-06
def _check_mg06(root: Path, runner: Callable[[Sequence[str]], Dict[str, Any]]) -> Dict[str, Any]:
    issues: List[Dict[str, Any]] = []
    docs = []
    schema_dir = root / 'meta' / 'schemas'
    if schema_dir.exists():
        for path in sorted(schema_dir.glob('*.yaml')):
            if path.name.startswith('_'):
                continue
            try:
                docs.append((path.name, common.load_yaml_file(path)))
            except Exception:  # noqa: BLE001
                continue
    try:
        from meta.tools import validate_ui_view_config as ui_validator
        for label, where, message in ui_validator.validate_readonly_forms(docs=docs):
            issues.append(common.make_issue(
                'MG-06', message, check_id='MG-06', file='meta/schemas/%s' % label,
                object=label, field=where,
                fix_hint='从可编辑表单移除只读字段，或在表单列显式声明 readonly: true',
                spec_ref=_SPEC,
                baseline_key='MG-06|meta/schemas/%s|%s|%s' % (label, label, where)))
    except Exception as exc:  # noqa: BLE001
        issues.append(common.make_issue(
            'MG-06', 'validate_ui_view_config.readonly 检查失败：%s' % exc, check_id='MG-06',
            file='meta/tools/validate_ui_view_config.py',
            fix_hint='修复 validate_ui_view_config 导入/执行错误', spec_ref=_SPEC,
            baseline_key='MG-06|validator|readonly|'))
    validator_script = root / 'meta' / 'tools' / 'validate_ui_view_config.py'
    if not validator_script.exists():
        validator_script = common.default_root() / 'meta' / 'tools' / 'validate_ui_view_config.py'
    outcome = runner(common.py_argv(str(validator_script)))
    if outcome.get('returncode', 2) != 0:
        tail = ((outcome.get('stdout') or '') + (outcome.get('stderr') or '')).strip()
        lines = [ln for ln in tail.splitlines() if 'errors' in ln or 'FAIL' in ln or 'violation' in ln]
        detail = '; '.join(lines[:4]) if lines else (tail.splitlines()[-1][:300] if tail else '')
        issues.append(common.make_issue(
            'MG-06', 'UI 引用/视图校验失败：%s' % detail, check_id='MG-06',
            file='meta/schemas', fix_hint='python meta/tools/validate_ui_view_config.py 查看并修正',
            spec_ref=_SPEC, baseline_key='MG-06|validate_ui_view_config|fail|'))
    return common.fail_check('MG-06', issues) if issues else common.pass_check('MG-06')


# --------------------------------------------------------------------------- MG-07
def _check_mg07(root: Path,
                changed: Optional[Sequence[str]]) -> Dict[str, Any]:
    from meta.tools import masterdata_hardcode_scan
    report = masterdata_hardcode_scan.scan_hardcode(root, changed_files=changed)
    for check in report.get('checks') or []:
        if check.get('id') == 'MG-07':
            return check
    return common.skipped_check('MG-07', 'hardcode scan 未返回 MG-07 结果')


# --------------------------------------------------------------------------- MG-08
def _check_mg08(root: Path) -> Dict[str, Any]:
    """MG-08 仅聚合 masterdata_target pack 输出（规则实现单一真源）。"""
    from meta.core import masterdata_target_contract as mtd
    result = mtd.check_pack(root)
    issues: List[Dict[str, Any]] = []
    for item in result.get('issues') or ():
        entry = dict(item)
        entry.setdefault('check_id', 'MG-08')
        entry.setdefault('rule_id', entry.get('rule') or 'MD-TARGET')
        entry.setdefault('status',
                         'fail' if entry.get('severity') == 'ERROR' else 'warn')
        issues.append(entry)
    ok = bool(result.get('ok'))
    return {'id': 'MG-08', 'status': 'pass' if ok else 'fail', 'ok': ok,
            'reason': '', 'issues': issues}


def run_meta_gate(
        root: Optional[Path] = None,
        *,
        checks: Optional[Sequence[str]] = None,
        changed_only: bool = False,
        runner: Optional[Callable[[Sequence[str]], Dict[str, Any]]] = None,
        changed_files: Optional[Sequence[str]] = None,
        strict: bool = False,
        base: str = 'HEAD',
) -> Dict[str, Any]:
    root = Path(root or common.default_root())
    selected = list(checks) if checks else list(ALL_CHECKS)
    unknown = [c for c in selected if c not in ALL_CHECKS]
    if unknown:
        issue = common.make_issue(
            'MGI-CHECK', '未知检查 ID: %s（合法值：%s）' % (unknown, ','.join(ALL_CHECKS)),
            check_id='CONFIG', file='', fix_hint='--check 仅允许 MG-01..MG-08',
            spec_ref=_SPEC, baseline_key='CONFIG|unknown|%s|' % ','.join(unknown))
        return common.build_report(
            'masterdata_meta_gate', root, [], extra_issues=[issue],
            changed_only=changed_only, strict=strict)

    if runner is None:
        def runner(argv: Sequence[str]) -> Dict[str, Any]:
            return common.run_command(argv, root)
    changed = None
    if changed_only:
        changed = list(changed_files) if changed_files is not None \
            else common.changed_files(root)

    baselines = common.load_baselines(root)
    gate_entries = baselines.get('gate') or []
    results: List[Dict[str, Any]] = []
    for check_id in selected:
        if check_id == 'MG-01':
            check = _check_mg01(root, runner)
        elif check_id == 'MG-02':
            check = _check_mg02(root, runner)
            flagged, _matched = common.apply_baseline(check.get('issues') or [], gate_entries)
            has_error = any(i.get('severity') == 'ERROR' and not i.get('baseline_hit')
                            for i in flagged)
            check = {'id': 'MG-02', 'status': 'fail' if has_error else 'pass',
                     'ok': not has_error, 'reason': check.get('reason') or '',
                     'issues': flagged}
        elif check_id == 'MG-03':
            check = _check_mg03(root)
        elif check_id == 'MG-04':
            check = _check_mg04(root)
        elif check_id == 'MG-05':
            check = _check_mg05(root)
            # gate 基线只作用于 MG-05/MG-06（MG-01 无基线；MG-02 归 schema_lint）
            flagged, _matched = common.apply_baseline(check.get('issues') or [], gate_entries)
            check = {'id': 'MG-05',
                     'status': 'fail' if any(
                         i.get('severity') == 'ERROR' and not i.get('baseline_hit')
                         for i in flagged) else 'pass',
                     'ok': not any(
                         i.get('severity') == 'ERROR' and not i.get('baseline_hit')
                         for i in flagged),
                     'reason': check.get('reason') or '', 'issues': flagged}
        elif check_id == 'MG-06':
            check = _check_mg06(root, runner)
            flagged, _matched = common.apply_baseline(check.get('issues') or [], gate_entries)
            check = {'id': 'MG-06',
                     'status': 'fail' if any(
                         i.get('severity') == 'ERROR' and not i.get('baseline_hit')
                         for i in flagged) else 'pass',
                     'ok': not any(
                         i.get('severity') == 'ERROR' and not i.get('baseline_hit')
                         for i in flagged),
                     'reason': check.get('reason') or '', 'issues': flagged}
        elif check_id == 'MG-07':
            check = _check_mg07(root, changed)
        elif check_id == 'MG-08':
            check = _check_mg08(root)
        else:  # pragma: no cover - unknown 已前置拦截
            check = common.skipped_check(check_id, 'unhandled')
        results.append(check)

    # 统一基线自身校验 + 死豁免（按 issue 来源分段）
    matched_by_segment: Dict[str, set] = {seg: set() for seg in common.BASELINE_SEGMENTS}
    for check in results:
        segment = _SEGMENT_BY_CHECK.get(check['id'], 'gate')
        for issue in check.get('issues') or []:
            if issue.get('baseline_hit') and issue.get('baseline_key'):
                matched_by_segment[segment].add(str(issue['baseline_key']))
    extra_issues = common.baseline_meta_issues(baselines)
    growth_issues, growth_status = common.growth_issues(root, base, baselines)
    extra_issues.extend(growth_issues)
    for segment in common.BASELINE_SEGMENTS:
        # masterdata_target 段的 stale 校验由 pack 内部完成（check_pack），
        # 未选中 MG-08 时也不得误判整段为 stale。
        if segment == 'masterdata_target':
            continue
        extra_issues.extend(common.stale_baseline_issues(
            baselines.get(segment) or [], matched_by_segment[segment],
            segment=segment, strict=strict))

    evaluation_scope = {
        'mode': 'changed_filter_only' if changed_only else 'full',
        'changed_only': bool(changed_only),
        'base': base,
        'changed_files': sorted(str(x) for x in (changed or [])),
        'base_check': growth_status.get('status'),
    }
    report = common.build_report(
        'masterdata_meta_gate', root, results, extra_issues=extra_issues,
        changed_only=changed_only, strict=strict, evaluation_scope=evaluation_scope,
        summary_extra={
            'changed_files': len(changed) if changed is not None else -1,
            'base_check': growth_status.get('status'),
        })
    report['baseline_check'] = growth_status
    return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='MG-01..MG-08 主数据专项元数据契约门禁')
    parser.add_argument('--root', default='')
    parser.add_argument('--changed-only', action='store_true')
    parser.add_argument('--base', default='HEAD')
    parser.add_argument('--json', nargs='?', const='-', default='')
    parser.add_argument('--check', default='', help='逗号分隔：MG-01..MG-08')
    parser.add_argument('--strict', action='store_true')
    args = parser.parse_args(argv)
    try:
        root = Path(args.root).resolve() if args.root else common.default_root()
        checks = [c.strip() for c in args.check.split(',') if c.strip()] or None
        changed = common.changed_files(root, args.base) if args.changed_only else None
        report = run_meta_gate(
            root, checks=checks, changed_only=args.changed_only,
            changed_files=changed, strict=args.strict, base=args.base)
    except Exception as exc:  # noqa: BLE001
        print('ERROR: masterdata_meta_gate 运行异常: %s' % exc, file=sys.stderr)
        return 2
    if any(issue.get('rule_id') == 'MGI-CHECK' for issue in report.get('issues') or []):
        common.print_report_lines(report)
        common.emit_report(report, args.json)
        return 1
    common.emit_report(report, args.json)
    if args.json != '-':
        common.print_report_lines(report)
    return common.report_exit_code(report)


if __name__ == '__main__':
    sys.exit(main())
