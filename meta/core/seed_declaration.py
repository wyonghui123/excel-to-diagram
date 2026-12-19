# -*- coding: utf-8 -*-
"""[FR-003 阶段 A] YAML `seeds:` 声明解析与只读比对

spec-platform-metadata-behavior-capabilities-2026-11-18 §15.2。

口径:
  1. `seeds` 段可选；缺失 = 未声明，交由 FR-002 的 registration WARN 处理，
     这里不产生任何噪音。
  2. 只对「声明了 seeds 的对象」做双向比对：
       声明有、库里没有        → ERROR
       声明与库字段不一致      → WARN（drift）
       库里有、声明没有        → 不报（避免存量对象噪音爆炸）
  3. 零写入：本模块只读。

声明结构（见 §15.1）:

    seeds:
      types:
        - {level: header, code: SQ_STD, name: 标准报价, default_type: SQL_STD}
      numbering: {code: SQ, name: 销售报价单编号, pattern: '...', date_field: quote_date}
      permissions: [sales_quotation:create]
      control_parameters:
        - {code: quote_default_validity_days, name: 报价默认有效期天数}
      doc_flow:
        - {rule_id: ..., source_bo: ..., pool: ...}
"""
from __future__ import annotations

import hashlib
import json
import os
import pickle
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meta.core import yaml_compat as yaml

from meta.core.yaml_loader import get_yaml_schema_dir


@dataclass(frozen=True)
class SeedDeclaration:
    """一个 BO 的种子声明（字段与 YAML 一一对应）。"""

    bo: str
    source: str
    types: Tuple[Dict[str, Any], ...] = ()
    numbering: Optional[Dict[str, Any]] = None
    # [TP-32 2026-11-21] 多序列声明：`seeds.numbering` 可为单条或列表；
    # `numbering` 始终指向首条，保持存量调用与断言不变。
    numberings: Tuple[Dict[str, Any], ...] = ()
    permissions: Tuple[str, ...] = ()
    control_parameters: Tuple[Dict[str, Any], ...] = ()
    doc_flow: Tuple[Dict[str, Any], ...] = ()
    menus: Tuple[Dict[str, Any], ...] = ()
    # [C2 / TP-27 2026-11-21] 审批策略声明：policy / condition / step 三表
    approval: Tuple[Dict[str, Any], ...] = ()


def _normalize_params(items: Sequence[Any]) -> Tuple[Dict[str, Any], ...]:
    """control_parameters 允许写字符串或 {code, name}，统一成 dict。"""
    out: List[Dict[str, Any]] = []
    for item in items or ():
        if isinstance(item, str):
            out.append({'code': item, 'name': item})
        elif isinstance(item, dict) and item.get('code'):
            out.append(dict(item))
    return tuple(out)


def _normalize_numberings(value: Any) -> Tuple[Dict[str, Any], ...]:
    """[TP-32] `seeds.numbering` 兼容单条 dict 与列表，统一为 tuple。"""
    if isinstance(value, dict):
        return (dict(value),) if value else ()
    if isinstance(value, list):
        return tuple(dict(item) for item in value
                     if isinstance(item, dict) and item)
    return ()


_LOAD_CACHE: Dict[Tuple[str, int, int], Dict[str, SeedDeclaration]] = {}


def _schema_stamp(directory: Path) -> Optional[Tuple[str, int, int]]:
    """(目录, 文件数, 最新 mtime_ns)：文件增删改即失效，避免读到旧声明。"""
    try:
        files = list(directory.glob('*.yaml'))
        return (str(directory.resolve()), len(files),
                max((p.stat().st_mtime_ns for p in files), default=0))
    except OSError:
        return None


# [TEST-EFF P0-1] 跨进程声明解析缓存
# 每个测试进程首次调用都要全量解析 schema 目录（460 个 YAML / 约 5.3MB），
# 解析结果与缓存键（目录 + 文件数 + 最新 mtime_ns + 本模块 mtime）落盘到
# <schema_dir>/.cache/（.gitignore 已忽略 .cache/，与 yaml_loader 目录缓存同址规则）。
# 命中后跳过全部 YAML 解析；任何读写/反序列化异常都降级为重新解析，不影响断言。
_SEED_CACHE_VERSION = 1


def _seed_cache_path(directory: Path) -> Path:
    return directory / '.cache' / 'seed_declarations_v{0}.pkl'.format(
        _SEED_CACHE_VERSION)


def _seed_cache_key(stamp: Tuple[str, int, int]) -> str:
    """缓存键含本模块 mtime：SeedDeclaration 字段变化后旧 pickle 自动失效。"""
    try:
        module_mtime = Path(__file__).stat().st_mtime_ns
    except OSError:
        module_mtime = 0
    raw = 'v{0}|{1}|{2}'.format(_SEED_CACHE_VERSION, module_mtime, stamp)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _read_seed_cache(
        directory: Path, key: str) -> Optional[Dict[str, SeedDeclaration]]:
    try:
        with _seed_cache_path(directory).open('rb') as handle:
            payload = pickle.load(handle)
    except Exception:  # noqa: BLE001 - 缓存只是加速手段，任何异常降级重解析
        return None
    if not isinstance(payload, dict):
        return None
    if (payload.get('version') != _SEED_CACHE_VERSION
            or payload.get('key') != key):
        return None
    declarations = payload.get('declarations')
    return declarations if isinstance(declarations, dict) else None


def _write_seed_cache(directory: Path, key: str,
                      declarations: Dict[str, SeedDeclaration]) -> None:
    try:
        path = _seed_cache_path(directory)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name('{0}.{1}.tmp'.format(path.name, os.getpid()))
        with tmp.open('wb') as handle:
            pickle.dump({'version': _SEED_CACHE_VERSION, 'key': key,
                         'declarations': declarations},
                        handle, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, path)  # 原子替换，避免并发进程读到半成品
    except OSError:
        # 缓存写失败不能影响断言结果（只读目录 / 并发抢占均可忽略）
        pass


def load_declarations(schema_dir: Optional[Path] = None) -> Dict[str, SeedDeclaration]:
    """扫描 schema 目录，返回 {bo: SeedDeclaration}（无 seeds 的 YAML 自动跳过）。"""
    directory = Path(schema_dir) if schema_dir else Path(get_yaml_schema_dir())
    stamp = _schema_stamp(directory)
    cache_key = None
    if stamp is not None:
        cached = _LOAD_CACHE.get(stamp)
        if cached is not None:
            return dict(cached)
        cache_key = _seed_cache_key(stamp)
        persisted = _read_seed_cache(directory, cache_key)
        if persisted is not None:
            _LOAD_CACHE[stamp] = dict(persisted)
            return dict(persisted)
    declarations: Dict[str, SeedDeclaration] = {}
    for path in sorted(directory.glob('*.yaml')):
        try:
            data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        except Exception:  # noqa: BLE001 - 非法 YAML 由 schema 加载器负责报错
            continue
        seeds = data.get('seeds')
        if not isinstance(seeds, dict):
            continue
        bo = str(seeds.get('bo') or data.get('id') or path.stem)
        numberings = _normalize_numberings(seeds.get('numbering'))
        declarations[bo] = SeedDeclaration(
            bo=bo,
            source=path.name,
            types=tuple(dict(item) for item in seeds.get('types') or () if item),
            numbering=numberings[0] if numberings else None,
            numberings=numberings,
            permissions=tuple(seeds.get('permissions') or ()),
            control_parameters=_normalize_params(seeds.get('control_parameters')),
            doc_flow=tuple(dict(item) for item in seeds.get('doc_flow') or () if item),
            menus=tuple(dict(item) for item in seeds.get('menus') or () if item),
            approval=tuple(dict(item) for item in seeds.get('approval') or () if item),
        )
    if stamp is not None:
        _LOAD_CACHE[stamp] = dict(declarations)
        if cache_key is not None:
            _write_seed_cache(directory, cache_key, declarations)
    return declarations


# ─────────────────────────────────────────────────────────────────────────────
# 只读比对
# ─────────────────────────────────────────────────────────────────────────────

def _table_exists(handle, table: str) -> bool:
    return bool(handle.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone())


def _one(handle, sql: str, params: Sequence = ()):
    row = handle.execute(sql, list(params)).fetchone()
    return row[0] if row else None


#: [C4 / TP-30 2026-11-21] 双段旧码：`bo:bo_action`，单段口径为 `bo:action`。
_DOUBLE_SEGMENT = re.compile(r'^([a-z0-9_]+):\1_(.+)$')


def _approval_values(cond: Dict[str, Any]):
    """审批条件取值三选一：text / number / json（对象序列化为文本）。"""
    if cond.get('value_text') is not None:
        return cond['value_text'], None, None
    if cond.get('value_number') is not None:
        return None, cond['value_number'], None
    value_json = cond.get('value_json')
    if value_json is not None:
        if isinstance(value_json, (dict, list)):
            value_json = json.dumps(value_json, ensure_ascii=False)
        return None, None, value_json
    return None, None, None


def check_declaration(decl: SeedDeclaration, handle) -> List[Any]:
    """声明 vs 库比对；返回 bo_completeness.Issue 列表。"""
    from meta.core.bo_completeness import ERROR, WARN, _issue
    from meta.core.tenant_sql_guard import tenant_condition

    issues: List[Any] = []
    if not _table_exists(handle, 'type_definitions'):
        return issues
    td_clause, td_params = tenant_condition('type_definitions', handle)
    td_extra = (' AND ' + td_clause) if td_clause else ''

    for item in decl.types:
        level = item.get('level') or 'header'
        code = item.get('code')
        if not code:
            continue
        status = _one(
            handle,
            'SELECT status FROM type_definitions WHERE scope_bo=? AND level=? AND code=?'
            + td_extra,
            tuple([decl.bo, level, code] + list(td_params)))
        if status is None:
            issues.append(_issue(
                ERROR, decl.bo, 'seeds.types.{0}.{1}'.format(level, code),
                'YAML 已声明但库中缺少该类型',
                "INSERT INTO type_definitions (scope_bo, level, code, status) "
                "VALUES ('{0}', '{1}', '{2}', 'active')".format(decl.bo, level, code)))
        elif item.get('status') and status != item['status']:
            issues.append(_issue(
                WARN, decl.bo, 'seeds.types.{0}.{1}'.format(level, code),
                '状态漂移：YAML={0} 库={1}'.format(item['status'], status),
                '确认以哪边为准后同步（生成器不回写 status）'))

    numberings = decl.numberings or ((decl.numbering,) if decl.numbering else ())
    sequence_codes = set()
    for numbering in numberings:
        code = numbering.get('code')
        if not code:
            issues.append(_issue(
                ERROR, decl.bo, 'seeds.numbering',
                '编号序列声明缺少 code', '补 code 字段'))
            continue
        sequence_codes.add(code)
        status = _one(handle, 'SELECT status FROM number_sequences WHERE code=?', (code,))
        if status is None:
            issues.append(_issue(
                ERROR, decl.bo, 'seeds.numbering.{0}'.format(code),
                'YAML 已声明编号序列但库中不存在',
                '补 number_sequences 种子'))
        elif status != 'active':
            issues.append(_issue(
                WARN, decl.bo, 'seeds.numbering.{0}'.format(code),
                '编号序列未启用（status={0}）'.format(status),
                "UPDATE number_sequences SET status='active' WHERE code='{0}'".format(code)))

    # [TP-32 2026-11-21] 头类型 → 序列绑定校验：声明了 numbering 的类型
    # 必须绑到该序列，避免多条序列时静默错绑。
    for item in decl.types:
        expected = item.get('numbering')
        if not expected:
            continue
        level = item.get('level') or 'header'
        item_key = 'seeds.types.{0}.{1}.numbering'.format(level, item.get('code'))
        if expected not in sequence_codes:
            issues.append(_issue(
                ERROR, decl.bo, item_key,
                '类型声明的序列 {0} 未在 seeds.numbering 中'.format(expected),
                '在 seeds.numbering 补充 {0}'.format(expected)))
            continue
        ns_clause, ns_params = tenant_condition(
            'number_sequences', handle, column_prefix='ns.')
        ns_extra = (' AND ' + ns_clause) if ns_clause else ''
        td_clause, td_params = tenant_condition(
            'type_definitions', handle, column_prefix='td.')
        td_extra = (' AND ' + td_clause) if td_clause else ''
        row = handle.execute(
            'SELECT ns.code FROM type_definitions td '
            'LEFT JOIN number_sequences ns ON ns.id = td.number_sequence_id'
            + ns_extra + td_extra +
            ' WHERE td.scope_bo=? AND td.level=? AND td.code=?',
            tuple(list(ns_params) + list(td_params)
                  + [decl.bo, level, item.get('code')])).fetchone()
        if row is None:
            continue  # 类型缺失已由上方 types 校验报 ERROR
        if row[0] != expected:
            issues.append(_issue(
                WARN, decl.bo, item_key,
                '类型当前绑定序列 {0}，声明期望 {1}'.format(row[0], expected),
                '确认后同步 type_definitions.number_sequence_id'))

    for code in decl.permissions:
        if _one(handle, 'SELECT 1 FROM permissions WHERE code=?', (code,)) is None:
            issues.append(_issue(
                ERROR, decl.bo, 'seeds.permissions.{0}'.format(code),
                'YAML 已声明权限码但库中不存在', '补 permissions 种子'))
        # [C4 / TP-30 2026-11-21] 双段旧码（bo:bo_action）提示改用单段口径。
        matched = _DOUBLE_SEGMENT.match(str(code))
        if matched:
            suggested = '{0}:{1}'.format(matched.group(1), matched.group(2))
            issues.append(_issue(
                WARN, decl.bo, 'seeds.permissions.{0}'.format(code),
                '权限码疑似双段旧码，单段口径为 {0}'.format(suggested),
                '改用 {0}'.format(suggested)))

    for item in decl.control_parameters:
        code = item.get('code')
        status = _one(handle,
                      'SELECT status FROM control_parameter_defs WHERE code=?', (code,))
        if status is None:
            issues.append(_issue(
                ERROR, decl.bo, 'seeds.control_parameters.{0}'.format(code),
                'YAML 已声明控制参数但库中不存在', '补 control_parameter_defs 种子'))
        elif status != 'active':
            issues.append(_issue(
                WARN, decl.bo, 'seeds.control_parameters.{0}'.format(code),
                '控制参数未启用（status={0}）'.format(status),
                '确认后启用该参数'))

    for rule in decl.doc_flow:
        rule_id = rule.get('rule_id')
        if not rule_id:
            continue
        if _one(handle, 'SELECT 1 FROM doc_flow_rule WHERE rule_id=?', (rule_id,)) is None:
            issues.append(_issue(
                ERROR, decl.bo, 'seeds.doc_flow.{0}'.format(rule_id),
                'YAML 已声明 doc_flow 规则但库中不存在', '补 doc_flow_rule 种子'))

    for item in decl.menus:
        code = item.get('menu_code')
        if not code:
            continue
        if not _table_exists(handle, 'menus'):
            issues.append(_issue(
                WARN, decl.bo, 'seeds.menus.{0}'.format(code),
                '菜单表不存在，跳过菜单种子校验', '确认菜单同步已执行'))
            continue
        if _one(handle, 'SELECT 1 FROM menus WHERE menu_code=?', (code,)) is None:
            issues.append(_issue(
                ERROR, decl.bo, 'seeds.menus.{0}'.format(code),
                'YAML 已声明菜单但库中不存在', '执行 MenuAutoGenerator 同步'))
            continue
        # [C3 / TP-28 2026-11-21] 菜单声明的 required_permissions 必须真实存在，
        # 否则菜单落库后按钮/入口会静默不显示。
        if _table_exists(handle, 'permissions'):
            for perm in (item.get('required_permissions') or ()):
                if _one(handle, 'SELECT 1 FROM permissions WHERE code=?', (perm,)) is None:
                    issues.append(_issue(
                        ERROR, decl.bo,
                        'seeds.menus.{0}.required_permissions.{1}'.format(code, perm),
                        '菜单要求声明的权限码在库中不存在',
                        '补 permissions 种子或改用实际权限码'))

    # [C2 / TP-27 2026-11-21] 审批策略：policy / condition / step 三段比对。
    if decl.approval:
        tables = ('approval_policies', 'approval_policy_conditions',
                  'approval_policy_steps')
        missing = [name for name in tables if not _table_exists(handle, name)]
        for item in decl.approval:
            code = item.get('code')
            if not code:
                continue
            if missing:
                issues.append(_issue(
                    WARN, decl.bo, 'seeds.approval.{0}'.format(code),
                    '审批表缺失（{0}），跳过审批种子校验'.format('、'.join(missing)),
                    '先执行审批模型迁移'))
                continue
            policy_id = _one(
                handle, 'SELECT id FROM approval_policies WHERE code=?', (code,))
            if policy_id is None:
                issues.append(_issue(
                    ERROR, decl.bo, 'seeds.approval.{0}'.format(code),
                    'YAML 已声明审批策略但库中不存在', '补 approval_policies 种子'))
                continue
            for index, cond in enumerate(item.get('conditions') or (), 1):
                group_no = int(cond.get('group_no') or 1)
                field_id = cond.get('field_id') or cond.get('field') or ''
                operator = cond.get('operator') or '='
                value_text, value_number, value_json = _approval_values(cond)
                found = _one(
                    handle,
                    'SELECT 1 FROM approval_policy_conditions WHERE policy_id=? '
                    'AND group_no=? AND field_id=? AND operator=? '
                    "AND IFNULL(value_text,'')=IFNULL(?,'') "
                    'AND IFNULL(value_number,-1)=IFNULL(?,-1) '
                    "AND IFNULL(value_json,'')=IFNULL(?,'')",
                    (policy_id, group_no, field_id, operator,
                     value_text, value_number, value_json))
                if found is None:
                    issues.append(_issue(
                        ERROR, decl.bo,
                        'seeds.approval.{0}.conditions.{1}'.format(code, index),
                        'YAML 已声明审批条件但库中不存在', '补审批条件种子'))
            for index, step in enumerate(item.get('steps') or (), 1):
                step_no = int(step.get('step_no') or index)
                stage_no = int(step.get('stage_no') or 1)
                row = handle.execute(
                    'SELECT stage_no, approver_type, approver_ref, approve_mode, '
                    'action_type, routing_json, sla_hours FROM approval_policy_steps '
                    'WHERE policy_id=? AND step_no=?', (policy_id, step_no)).fetchone()
                if row is None:
                    issues.append(_issue(
                        ERROR, decl.bo,
                        'seeds.approval.{0}.steps.{1}'.format(code, step_no),
                        'YAML 已声明审批步骤但库中不存在', '补审批步骤种子'))
                    continue
                # [EX-02 2026-12-18] 关键字段一致校验（YAML 声明 vs DB 投影）
                expected = {
                    'stage_no': stage_no,
                    'approver_type': step.get('approver_type') or 'role',
                    'approver_ref': step.get('approver_ref') or '',
                    'approve_mode': step.get('approve_mode') or 'any',
                    'action_type': step.get('action_type') or 'approve',
                }
                routing = step.get('routing_json')
                if isinstance(routing, (dict, list)):
                    routing = json.dumps(routing, ensure_ascii=False, sort_keys=True)
                if routing is not None:
                    expected['routing_json'] = str(routing)
                if step.get('sla_hours') is not None:
                    expected['sla_hours'] = int(step.get('sla_hours'))
                actual = dict(zip(
                    ('stage_no', 'approver_type', 'approver_ref', 'approve_mode',
                     'action_type', 'routing_json', 'sla_hours'), row))
                for field, want in expected.items():
                    got = actual.get(field)
                    if field in ('stage_no', 'sla_hours'):
                        try:
                            got = int(got)
                        except (TypeError, ValueError):
                            pass
                    if field == 'routing_json' and got not in (None, ''):
                        try:
                            got = json.dumps(json.loads(str(got)), ensure_ascii=False,
                                             sort_keys=True)
                        except (TypeError, ValueError):
                            pass
                    if got != want:
                        issues.append(_issue(
                            WARN, decl.bo,
                            'seeds.approval.{0}.steps.{1}.{2}'.format(
                                code, step_no, field),
                            '审批步骤字段漂移：YAML={0} 库={1}'.format(want, got),
                            '以 YAML seeds.approval 为准重新投影'))
    return issues


def declared_issues(handle, declarations=None) -> List[Any]:
    """所有声明对象的比对结果（未声明对象不参与）。"""
    items = declarations if declarations is not None else load_declarations()
    issues: List[Any] = []
    for bo in sorted(items):
        issues += check_declaration(items[bo], handle)
    return issues
