# -*- coding: utf-8 -*-
"""[P0-2] 新业务对象种子完备性自检

spec-platform-metadata-completeness-2026-11-17 §4。

背景：新增一个 BO 时，结构/CRUD/UI/审计由平台「声明即得」，但
类型行、编号序列、权限码、doc_flow 规则、控制参数、审批策略这些**种子**
仍要靠人写迁移；漏写不报错，只在业务跑到时才暴露。

本模块用「显式声明 + 核对真实库」把它们变成可失败的检查。声明唯一来源是
``meta/config/bo_seed_requirements.yaml``，本模块只负责加载与判定：

    python -m meta.core.bo_completeness --check
    python -m meta.core.bo_completeness --check --bo purchase_contract

- ERROR：缺类型 / 编号序列未挂接 / 默认行类型不可解析 / 缺权限码 /
  缺 doc_flow 规则 / 池未注册 / 缺控制参数 / org_scope 字段不存在。
- WARN：缺审批策略；BO 有类型种子但没登记完备性要求（防漏登记）。

只在测试/CI 与人工命令中执行，不在服务启动时跑（启动依赖种子表存在）。
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import yaml

from meta.core.db_path import get_meta_db_path
from meta.core.doc_flow_registry import get_pools
from meta.core.tenant_sql_guard import tenant_condition

ERROR = 'ERROR'
WARN = 'WARN'

# ─────────────────────────────────────────────────────────────────────────────
# 种子要求声明（唯一来源：meta/config/bo_seed_requirements.yaml）
# ─────────────────────────────────────────────────────────────────────────────

#: 配置路径（与 bo_capabilities.yaml / effects.yaml 同目录）
CONFIG_PATH = Path(__file__).resolve().parents[1] / 'config' / 'bo_seed_requirements.yaml'

#: requirements.<bo> 允许键；新增键必须同时实现检查逻辑，否则加载期记 ERROR
_REQUIREMENT_KEYS = frozenset({
    'types', 'numbering', 'permissions', 'doc_flow_rules',
    'doc_flow_source_bo', 'control_parameters', 'approval_policy',
})

#: exemptions.<bo> 必须字段（顺序即兼容元组顺序）
_EXEMPTION_KEYS = (
    'reason', 'owner', 'justification', 'approved_by', 'expire_date',
)

_ALLOWED_LEVELS = ('header', 'line')


def _derive_numbering(bo: str) -> Optional[str]:
    """numbering 省略时从 BO 声明派生（与取号同一真源）。

    BO YAML 顶层 `numbering` 若声明 `code`（seeds 口径）或
    `fallback_sequence_code`（取号回落口径），用其作为编号序列 code；
    未声明取号的对象返回 None（视为「不适用」）。
    """
    try:
        from meta import get_meta_object
        meta_object = get_meta_object(bo)
    except Exception:  # noqa: BLE001 - registry 未就绪时按未声明处理
        meta_object = None
    numbering = getattr(meta_object, 'numbering', None)
    if not isinstance(numbering, dict):
        return None
    value = numbering.get('code') or numbering.get('fallback_sequence_code')
    return str(value) if value else None


def _normalize_type(where: str, value: Any) -> Tuple[str, str]:
    if isinstance(value, dict):
        value = [value.get('level'), value.get('code')]
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise RuntimeError('{0}: types 项应为 [level, code]'.format(where))
    level, code = str(value[0] or '').strip(), str(value[1] or '').strip()
    if level not in _ALLOWED_LEVELS or not code:
        raise RuntimeError('{0}: types 项非法 {1!r}'.format(where, value))
    return level, code


def _load_requirements(path: Optional[Path] = None):
    """加载种子要求配置 → (requirements, exemptions, config_issues)。

    文件缺失 / 顶层键非法 / 结构非法 → RuntimeError（禁止静默空表）；
    requirements 出现未知键 → 记入 config_issues（由 check_all 报 ERROR）。
    """
    target = Path(path) if path else CONFIG_PATH
    try:
        data = yaml.safe_load(target.read_text(encoding='utf-8')) or {}
    except OSError as exc:
        raise RuntimeError('种子要求配置不可读 {0}: {1}'.format(target, exc))
    if not isinstance(data, dict):
        raise RuntimeError('种子要求配置必须是映射: {0}'.format(target))
    unknown_top = set(data) - {'requirements', 'exemptions'}
    if unknown_top:
        raise RuntimeError('{0}: 未知顶层键 {1}'.format(
            target, ', '.join(sorted(unknown_top))))

    raw_requirements = data.get('requirements') or {}
    if not isinstance(raw_requirements, dict):
        raise RuntimeError('{0}: requirements 必须是映射'.format(target))

    requirements: Dict[str, Dict[str, Any]] = {}
    config_issues: List[Tuple[str, str]] = []
    for bo, item in raw_requirements.items():
        bo = str(bo)
        where = 'requirements.{0}'.format(bo)
        if not isinstance(item, dict):
            raise RuntimeError('{0}: 项必须是映射'.format(where))
        config_issues.extend(
            (bo, str(key)) for key in sorted(set(item) - _REQUIREMENT_KEYS))

        req: Dict[str, Any] = {}
        if 'types' in item:
            req['types'] = [_normalize_type(where, value)
                            for value in (item.get('types') or [])]
        for key in ('permissions', 'doc_flow_rules', 'doc_flow_source_bo',
                    'control_parameters'):
            if key in item:
                req[key] = [str(value) for value in (item.get(key) or [])]
        if 'numbering' not in item:
            req['numbering'] = _derive_numbering(bo)
        elif item.get('numbering') is None:
            req['numbering'] = None
        else:
            req['numbering'] = str(item['numbering'])
        if item.get('approval_policy') is not None:
            req['approval_policy'] = str(item['approval_policy'])
        requirements[bo] = req

    raw_exemptions = data.get('exemptions') or {}
    if not isinstance(raw_exemptions, dict):
        raise RuntimeError('{0}: exemptions 必须是映射'.format(target))
    exemptions: Dict[str, Tuple[str, str, str, str, str]] = {}
    for bo, item in raw_exemptions.items():
        bo = str(bo)
        where = 'exemptions.{0}'.format(bo)
        if not isinstance(item, dict):
            raise RuntimeError('{0}: 项必须是映射'.format(where))
        unknown = set(item) - set(_EXEMPTION_KEYS)
        if unknown:
            raise RuntimeError('{0}: 未知键 {1}'.format(
                where, ', '.join(sorted(unknown))))
        missing = [key for key in _EXEMPTION_KEYS if key not in item]
        if missing:
            raise RuntimeError('{0}: 缺少字段 {1}'.format(
                where, ', '.join(missing)))
        exemptions[bo] = tuple(
            str(item.get(key) or '').strip() for key in _EXEMPTION_KEYS)  # type: ignore[misc]
    return requirements, exemptions, config_issues


#: 每个 BO 必须具备的种子（结构见配置文件头注释）。
BO_SEED_REQUIREMENTS, EXEMPTIONS, CONFIG_ISSUES = _load_requirements()


@dataclass(frozen=True)
class Issue:
    level: str
    bo: str
    item: str
    message: str
    fix_hint: str = ''


def _issue(level: str, bo: str, item: str, message: str, fix_hint: str = '') -> Issue:
    return Issue(level=level, bo=bo, item=item, message=message, fix_hint=fix_hint)


# ─────────────────────────────────────────────────────────────────────────────
# 数据库访问
# ─────────────────────────────────────────────────────────────────────────────

def _open(ds=None):
    """返回 (handle, should_close)。ds 为 DataSource 时直接复用。"""
    if ds is not None:
        return ds, False
    db_path = Path(get_meta_db_path())
    if not db_path.exists():
        raise FileNotFoundError('平台库不存在: {0}'.format(db_path))
    return sqlite3.connect(str(db_path), timeout=10), True


def _rows(handle, sql: str, params: Sequence = ()) -> List[tuple]:
    return list(handle.execute(sql, list(params)).fetchall())


def _table_exists(handle, table: str) -> bool:
    row = _rows(
        handle, "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table,))
    return bool(row)


# ─────────────────────────────────────────────────────────────────────────────
# 单项检查
# ─────────────────────────────────────────────────────────────────────────────

def _check_types(handle, bo: str, req: Dict[str, Any]) -> List[Issue]:
    issues: List[Issue] = []
    if not _table_exists(handle, 'type_definitions'):
        return [_issue(ERROR, bo, 'types', '表 type_definitions 不存在',
                       '先执行迁移补齐平台基础表')]
    t_clause, t_params = tenant_condition('type_definitions', handle)
    t_extra = (' AND ' + t_clause) if t_clause else ''
    for level, code in req.get('types') or []:
        row = _rows(
            handle,
            'SELECT status FROM type_definitions '
            'WHERE scope_bo=? AND level=? AND code=?' + t_extra,
            tuple([bo, level, code] + list(t_params)))
        if not row:
            issues.append(_issue(
                ERROR, bo, 'types.{0}.{1}'.format(level, code),
                '缺少{0}类型行'.format('头' if level == 'header' else '行'),
                "INSERT INTO type_definitions (code, name, scope_bo, level, status) "
                "VALUES ('{0}', '...', '{1}', '{2}', 'active')".format(code, bo, level)))
        elif (row[0][0] or '') != 'active':
            issues.append(_issue(
                ERROR, bo, 'types.{0}.{1}'.format(level, code),
                '类型行未启用（status={0}）'.format(row[0][0]),
                "UPDATE type_definitions SET status='active' WHERE scope_bo='{0}' "
                "AND level='{1}' AND code='{2}'".format(bo, level, code)))
    return issues


def _header_type_id(handle, bo: str, code: str):
    t_clause, t_params = tenant_condition('type_definitions', handle)
    t_extra = (' AND ' + t_clause) if t_clause else ''
    row = _rows(
        handle,
        'SELECT id FROM type_definitions '
        'WHERE scope_bo=? AND level=? AND code=?' + t_extra,
        tuple([bo, 'header', code] + list(t_params)))
    return row[0][0] if row else None


def _check_numbering(handle, bo: str, req: Dict[str, Any]) -> List[Issue]:
    if 'numbering' not in req:
        return [_issue(
            WARN, bo, 'numbering.undeclared',
            'numbering 未声明：无法区分「不适用」与「漏配」',
            "显式写 numbering: None（不适用），或写序列 code（必检）")]
    code = req.get('numbering')
    if not code:
        return []
    if not _table_exists(handle, 'number_sequences'):
        return [_issue(ERROR, bo, 'numbering', '表 number_sequences 不存在',
                       '先执行迁移补齐平台基础表')]
    n_clause, n_params = tenant_condition(
        'number_sequences', handle, column_prefix='n.')
    n_extra = (' AND ' + n_clause) if n_clause else ''
    t_clause, t_params = tenant_condition(
        'type_definitions', handle, column_prefix='t.')
    t_extra = (' AND ' + t_clause) if t_clause else ''
    row = _rows(
        handle,
        'SELECT n.code, n.status FROM type_definitions t '
        'LEFT JOIN number_sequences n ON n.id = t.number_sequence_id'
        + n_extra + t_extra +
        " WHERE t.scope_bo=? AND t.level='header' AND t.code=?",
        list(n_params) + list(t_params) + [bo, code])
    if row:
        seq_code, seq_status = row[0]
        if not seq_code:
            return [_issue(
                ERROR, bo, 'numbering',
                '头类型 {0} 未挂接编号序列'.format(code),
                "UPDATE type_definitions SET number_sequence_id="
                "(SELECT id FROM number_sequences WHERE code='{0}') WHERE scope_bo='{1}' "
                "AND level='header' AND code='{0}'".format(code, bo))]
        if (seq_status or '') != 'active':
            return [_issue(
                ERROR, bo, 'numbering',
                '编号序列 {0} 未启用（status={1}）'.format(seq_code, seq_status),
                "UPDATE number_sequences SET status='active' WHERE code='{0}'".format(
                    seq_code))]
        return []

    # 元数据派生口径：声明值是编号序列 code（BO YAML numbering.code /
    # fallback_sequence_code），要求本 BO 至少一个头类型绑定该序列。
    seq = _rows(
        handle, 'SELECT status FROM number_sequences WHERE code=?', (code,))
    if not seq:
        return [_issue(
            ERROR, bo, 'numbering',
            '头类型或编号序列 {0} 均不存在，无法校验挂接'.format(code),
            '先补头类型种子（见 types 项）或编号序列种子')]
    bound = _rows(
        handle,
        'SELECT t.code FROM type_definitions t '
        'JOIN number_sequences n ON n.id = t.number_sequence_id '
        "WHERE t.scope_bo=? AND t.level='header' AND n.code=?"
        + n_extra + t_extra,
        [bo, code] + list(n_params) + list(t_params))
    if not bound:
        return [_issue(
            ERROR, bo, 'numbering',
            '编号序列 {0} 未挂接到任何头类型'.format(code),
            "UPDATE type_definitions SET number_sequence_id="
            "(SELECT id FROM number_sequences WHERE code='{0}') WHERE scope_bo='{1}' "
            "AND level='header'".format(code, bo))]
    if (seq[0][0] or '') != 'active':
        return [_issue(
            ERROR, bo, 'numbering',
            '编号序列 {0} 未启用（status={1}）'.format(code, seq[0][0]),
            "UPDATE number_sequences SET status='active' WHERE code='{0}'".format(
                code))]
    return []


def _check_default_type(handle, bo: str, req: Dict[str, Any]) -> List[Issue]:
    """头类型的 default_type_id 必须指向本 BO 存在的行类型。"""
    if not any(level == 'line' for level, _ in req.get('types') or []):
        # 仅头类型对象（project / shipment / receipt 等）没有行类型，
        # 默认行类型语义不适用，不校验。
        return []
    headers = [code for level, code in req.get('types') or []
               if level == 'header']
    numbering = req.get('numbering')
    # 主单类型 = 挂编号序列的头类型；无编号时退回首个头类型。
    header = (numbering if isinstance(numbering, str) and numbering in headers
              else (headers[0] if headers else None))
    if not header or not _table_exists(handle, 'type_definitions'):
        return []
    header_id = _header_type_id(handle, bo, header)
    if header_id is None:
        return []
    t_clause, t_params = tenant_condition('type_definitions', handle)
    t_extra = (' AND ' + t_clause) if t_clause else ''
    row = _rows(handle,
                'SELECT default_type_id FROM type_definitions WHERE id=?' + t_extra,
                tuple([header_id] + list(t_params)))
    default_id = row[0][0] if row else None
    if not default_id:
        return [_issue(
            ERROR, bo, 'default_type',
            '头类型 {0} 未设置默认行类型'.format(header),
            "UPDATE type_definitions SET default_type_id="
            "(SELECT id FROM type_definitions WHERE scope_bo='{0}' AND level='line' "
            "ORDER BY id LIMIT 1) WHERE id={1}".format(bo, header_id))]
    resolved = _rows(
        handle, 'SELECT scope_bo, level FROM type_definitions WHERE id=?' + t_extra,
        tuple([default_id] + list(t_params)))
    if not resolved or resolved[0][0] != bo or resolved[0][1] != 'line':
        return [_issue(
            ERROR, bo, 'default_type',
            '头类型 {0} 的默认行类型 id={1} 不是本 BO 的有效行类型'.format(
                header, default_id),
            '把 default_type_id 指回本 BO 的 line 类型（参考同 BO 的 types 声明）')]
    return []


def _check_permissions(handle, bo: str, req: Dict[str, Any]) -> List[Issue]:
    codes = req.get('permissions') or []
    if not codes:
        return []
    if not _table_exists(handle, 'permissions'):
        return [_issue(ERROR, bo, 'permissions', '表 permissions 不存在',
                       '先执行迁移补齐平台基础表')]
    issues = []
    for code in codes:
        if not _rows(handle, 'SELECT 1 FROM permissions WHERE code=?', (code,)):
            issues.append(_issue(
                ERROR, bo, 'permissions.{0}'.format(code), '缺少权限码',
                "INSERT INTO permissions (code, name, resource_type, action) "
                "VALUES ('{0}', '...', '{1}', '{2}')".format(
                    code, bo, code.split(':')[-1])))
    return issues


def _check_doc_flow(handle, bo: str, req: Dict[str, Any]) -> List[Issue]:
    rule_ids = req.get('doc_flow_rules') or []
    if not rule_ids:
        return []
    if not _table_exists(handle, 'doc_flow_rule'):
        return [_issue(ERROR, bo, 'doc_flow', '表 doc_flow_rule 不存在',
                       '先执行迁移补齐单据流边表')]
    allowed_sources = set(req.get('doc_flow_source_bo') or [])
    issues = []
    for rule_id in rule_ids:
        rows = _rows(
            handle,
            'SELECT source_bo, pool, status FROM doc_flow_rule WHERE rule_id=?',
            (rule_id,))
        if not rows:
            issues.append(_issue(
                ERROR, bo, 'doc_flow.{0}'.format(rule_id), '缺少 doc_flow 规则',
                '补一条 doc_flow_rule（参考 v289 / v279 迁移）'))
            continue
        source_bo, pool, status = rows[0]
        if allowed_sources and source_bo not in allowed_sources:
            issues.append(_issue(
                ERROR, bo, 'doc_flow.{0}'.format(rule_id),
                'source_bo={0} 不在声明集合 {1}'.format(
                    source_bo, sorted(allowed_sources)),
                '核对规则 source_bo 或更新 meta/config/bo_seed_requirements.yaml'))
        if (status or '') != 'active':
            issues.append(_issue(
                ERROR, bo, 'doc_flow.{0}'.format(rule_id),
                '规则未启用（status={0}）'.format(status),
                "UPDATE doc_flow_rule SET status='active' WHERE rule_id='{0}'".format(
                    rule_id)))
        if pool not in get_pools(source_bo):
            issues.append(_issue(
                ERROR, bo, 'doc_flow.pool',
                '规则 {0} 的池 {1!r} 未登记到 source_bo {2!r}'.format(
                    rule_id, pool, source_bo),
                '在源 BO YAML 的 doc_flow.pools 登记该池'
                '（或确认 doc_flow_registry 的默认回落表）'))
    return issues


def _check_control_parameters(handle, bo: str, req: Dict[str, Any]) -> List[Issue]:
    codes = req.get('control_parameters') or []
    if not codes:
        return []
    if not _table_exists(handle, 'control_parameter_defs'):
        return [_issue(ERROR, bo, 'control_parameters',
                       '表 control_parameter_defs 不存在',
                       '先执行迁移补齐控制参数表')]
    issues = []
    for code in codes:
        rows = _rows(
            handle,
            'SELECT status FROM control_parameter_defs WHERE code=?', (code,))
        if not rows:
            issues.append(_issue(
                ERROR, bo, 'control_parameters.{0}'.format(code), '缺少控制参数定义',
                "INSERT INTO control_parameter_defs (code, name, domain, value_type, "
                "target_bo, default_value, status) VALUES ('{0}', '...', '...', "
                "'decimal', '{1}', '0', 'active')".format(code, bo)))
        elif (rows[0][0] or '') != 'active':
            issues.append(_issue(
                ERROR, bo, 'control_parameters.{0}'.format(code),
                '控制参数未启用（status={0}）'.format(rows[0][0]),
                "UPDATE control_parameter_defs SET status='active' WHERE code='{0}'"
                .format(code)))
    return issues


def _check_approval_policy(handle, bo: str, req: Dict[str, Any]) -> List[Issue]:
    code = req.get('approval_policy')
    if not code:
        return []
    if not _table_exists(handle, 'approval_policies'):
        return [_issue(WARN, bo, 'approval_policy', '表 approval_policies 不存在',
                       '先执行迁移补齐审批表')]
    rows = _rows(
        handle,
        'SELECT status FROM approval_policies WHERE code=?', (code,))
    if not rows:
        return [_issue(
            WARN, bo, 'approval_policy.{0}'.format(code), '缺少审批策略',
            '补 approval_policies + 条件/步骤（参考 v290 / v285 迁移）')]
    if (rows[0][0] or '') != 'active':
        return [_issue(
            WARN, bo, 'approval_policy.{0}'.format(code),
            '审批策略未启用（status={0}）'.format(rows[0][0]),
            "UPDATE approval_policies SET status='active' WHERE code='{0}'".format(code))]
    return []


def _check_org_scope(bo: str) -> List[Issue]:
    """纯 YAML 自检：org_scope.field 必须真实存在于该 BO。"""
    try:
        from meta import get_meta_object
        obj = get_meta_object(bo)
    except Exception:
        obj = None
    if obj is None:
        return []
    decl = getattr(obj, 'org_scope', None) or {}
    field = decl.get('field') if isinstance(decl, dict) else None
    if not field:
        return []
    target_obj = obj
    if isinstance(decl, dict) and decl.get('mode') == 'chain':
        host = decl.get('host')
        if host:
            try:
                target_obj = get_meta_object(host)
            except Exception:
                target_obj = None
            if target_obj is None:
                return []
    columns = {f.db_column for f in target_obj.fields if f.db_column}
    columns |= {f.id for f in target_obj.fields}
    if field in columns:
        return []
    return [_issue(
        ERROR, bo, 'org_scope',
        'org_scope.field={0!r} 不在对象字段中'.format(field),
        '修正 YAML 的 org_scope.field，或补上对应字段')]


# ─────────────────────────────────────────────────────────────────────────────
# 豁免
# ─────────────────────────────────────────────────────────────────────────────

def _exemption_state(bo: str) -> Tuple[bool, Optional[str]]:
    """返回 (是否仍生效, 说明)。说明含 reason / owner / justification / approved_by / expire。"""
    entry = EXEMPTIONS.get(bo)
    if not entry:
        return False, None
    try:
        reason, owner, justification, approved_by, expire = entry
    except (TypeError, ValueError):
        return False, 'EXEMPTIONS[{0}] 结构非法（应为 (reason, owner, justification, approved_by, expire)）'.format(bo)
    if not owner:
        return False, 'EXEMPTIONS[{0}] 缺少 owner'.format(bo)
    # [PLAT-01 2026-11-22] 豁免必须留痕：无 justification / approved_by 一律不生效
    if not (justification or '').strip():
        return False, 'EXEMPTIONS[{0}] 缺少 justification'.format(bo)
    if not (approved_by or '').strip():
        return False, 'EXEMPTIONS[{0}] 缺少 approved_by'.format(bo)
    try:
        expired = date.fromisoformat(str(expire)) < date.today()
    except ValueError:
        return False, 'EXEMPTIONS[{0}] expire 不是 ISO 日期: {1!r}'.format(bo, expire)
    if expired:
        return False, 'EXEMPTIONS[{0}] 已于 {1} 过期（owner={2}, approved_by={3}）'.format(
            bo, expire, owner, approved_by)
    return True, '豁免生效至 {0}（owner={1}, approved_by={2}）：{3}'.format(
        expire, owner, approved_by, reason)


def _apply_exemption(bo: str, issues: List[Issue]) -> List[Issue]:
    active, note = _exemption_state(bo)
    if not note:
        return issues
    if active:
        return [
            Issue(level=WARN, bo=i.bo, item=i.item,
                  message='[豁免] {0}'.format(i.message), fix_hint=i.fix_hint)
            for i in issues
        ]
    # 过期或非法豁免：原问题保持原级别，并追加一条说明
    return issues + [_issue(
        ERROR, bo, 'exemption', note,
        '更新 EXEMPTIONS 的 expire，或补齐种子后删除豁免')]


# ─────────────────────────────────────────────────────────────────────────────
# 对外接口
# ─────────────────────────────────────────────────────────────────────────────

def _unregistered_level() -> str:
    """未登记 BO 的级别：默认 WARN；META_COMPLETENESS_UNREGISTERED=error 时升 ERROR。"""
    value = (os.environ.get('META_COMPLETENESS_UNREGISTERED') or '').strip().lower()
    return ERROR if value == 'error' else WARN


def check(bo: str, ds=None, unregistered_level: Optional[str] = None) -> List[Issue]:
    """检查单个 BO 的种子完备性；未登记时按级别返回。"""
    if bo not in BO_SEED_REQUIREMENTS:
        return [_issue(
            unregistered_level or _unregistered_level(), bo, 'registration',
            '未登记完备性要求（meta/config/bo_seed_requirements.yaml 无此项）',
            '在 meta/config/bo_seed_requirements.yaml 的 requirements 登记种子清单')]

    handle, should_close = _open(ds)
    try:
        return _check_with_handle(bo, handle)
    finally:
        if should_close:
            handle.close()


def _unregistered_with_seeds(handle, level: str = WARN) -> List[Issue]:
    """已有类型种子但未登记要求的 BO（防漏登记）。

    [P0-2 单一事实] 已写 YAML ``seeds:`` 的 BO 由 ``seed_declaration.declared_issues``
    直接对库校验（types / numbering / permissions / doc_flow / menus 全覆盖），
    不再要求登记进冻结的 Python 字典，避免同一事实两处声明。
    """
    if not _table_exists(handle, 'type_definitions'):
        return []
    registered = set(BO_SEED_REQUIREMENTS) | set(EXEMPTIONS)
    try:
        from meta.core.seed_declaration import load_declarations
        registered |= set(load_declarations())
    except Exception:  # noqa: BLE001 - 声明不可读时保持原行为，不阻断检查
        pass
    t_clause, t_params = tenant_condition('type_definitions', handle)
    t_extra = (' WHERE ' + t_clause) if t_clause else ''
    scopes = {row[0] for row in _rows(
        handle, 'SELECT DISTINCT scope_bo FROM type_definitions' + t_extra,
        tuple(t_params)) if row[0]}
    return [
        _issue(level, scope, 'registration',
               '已有类型种子但未登记完备性要求',
               '在 BO YAML 写 `seeds:`，或登记到 meta/config/bo_seed_requirements.yaml')
        for scope in sorted(scopes - registered)
    ]


def _exemption_issues() -> List[Issue]:
    """把豁免状态本身纳入检查：生效 → WARN（可见），过期/非法 → ERROR。"""
    issues: List[Issue] = []
    for bo in sorted(EXEMPTIONS):
        if bo in BO_SEED_REQUIREMENTS:
            continue
        active, note = _exemption_state(bo)
        if not note:
            continue
        if active:
            issues.append(_issue(
                WARN, bo, 'exemption', note, '补齐种子后移除豁免'))
        else:
            issues.append(_issue(
                ERROR, bo, 'exemption', note,
                '更新 EXEMPTIONS 的 expire，或补齐种子后删除豁免'))
    return issues


def check_all(ds=None, unregistered_level: Optional[str] = None,
              include_seeds: bool = True) -> List[Issue]:
    """检查所有已登记 BO + 未登记但已有种子的 BO + 豁免状态 + YAML seeds 声明。"""
    level = unregistered_level or _unregistered_level()
    handle, should_close = _open(ds)
    try:
        issues: List[Issue] = []
        issues += [
            _issue(ERROR, bo, 'requirements.{0}'.format(key),
                   '配置出现未知键（已忽略，对应检查未生效）',
                   '删除该键，或在 bo_completeness 实现对应检查')
            for bo, key in CONFIG_ISSUES
        ]
        for bo in BO_SEED_REQUIREMENTS:
            issues += _check_with_handle(bo, handle)
        issues += _unregistered_with_seeds(handle, level=level)
        issues += _exemption_issues()
        if include_seeds:
            from meta.core.seed_declaration import declared_issues
            issues += declared_issues(handle)
    finally:
        if should_close:
            handle.close()
    return issues


def _check_with_handle(bo: str, handle) -> List[Issue]:
    """check(bo) 的句柄复用版本（避免 check_all 为每个 BO 重开连接）。"""
    req = BO_SEED_REQUIREMENTS.get(bo)
    if req is None:
        return [_issue(
            WARN, bo, 'registration',
            '未登记完备性要求（meta/config/bo_seed_requirements.yaml 无此项）',
            '在 bo_seed_requirements.yaml 的 requirements 登记种子清单')]
    issues: List[Issue] = []
    issues += _check_types(handle, bo, req)
    issues += _check_numbering(handle, bo, req)
    issues += _check_default_type(handle, bo, req)
    issues += _check_permissions(handle, bo, req)
    issues += _check_doc_flow(handle, bo, req)
    issues += _check_control_parameters(handle, bo, req)
    issues += _check_approval_policy(handle, bo, req)
    issues += _check_org_scope(bo)
    return _apply_exemption(bo, issues)


def format_issues(issues: Iterable[Issue]) -> str:
    lines = []
    for issue in issues:
        line = '[{0}] {1}.{2}: {3}'.format(
            issue.level, issue.bo, issue.item, issue.message)
        if issue.fix_hint:
            line += ' → {0}'.format(issue.fix_hint)
        lines.append(line)
    return '\n'.join(lines)


def _registration_snapshot() -> Dict[str, List[str]]:
    """registered / unregistered / exempted 三类清单（供 --json 消费）。"""
    registered = sorted(BO_SEED_REQUIREMENTS)
    exempted = sorted(EXEMPTIONS)
    unregistered: List[str] = []
    try:
        handle, should_close = _open()
        try:
            if _table_exists(handle, 'type_definitions'):
                t_clause, t_params = tenant_condition('type_definitions', handle)
                t_extra = (' WHERE ' + t_clause) if t_clause else ''
                scopes = {row[0] for row in _rows(
                    handle, 'SELECT DISTINCT scope_bo FROM type_definitions' + t_extra,
                    tuple(t_params)) if row[0]}
                unregistered = sorted(
                    scopes - (set(registered) | set(exempted)))
        finally:
            if should_close:
                handle.close()
    except FileNotFoundError:
        pass
    return {
        'registered': registered,
        'unregistered': unregistered,
        'exempted': exempted,
    }


def check_equivalence_dbs(ds_paths: Dict[str, str]) -> Dict[str, Any]:
    """[B15] 对若干 SQLite 库文件各跑一次完整种子完备性检查（0 ERROR 门禁）。"""
    report: Dict[str, Any] = {}
    for label, db_path in ds_paths.items():
        conn = sqlite3.connect(str(db_path))
        try:
            issues = check_all(ds=conn)
        finally:
            conn.close()
        errs = [i for i in issues if i.level == ERROR]
        report[label] = {
            'error_count': len(errs),
            'warn_count': len([i for i in issues if i.level == WARN]),
            'errors': [
                {'bo': i.bo, 'item': i.item, 'message': i.message}
                for i in errs
            ],
        }
    return report


def run_upgrade_equivalence_check() -> Dict[str, Any]:
    """[B15] 升级等价门禁：基线快照+待执行迁移 vs 全新初始化（YAML→全量迁移→视图）。"""
    from meta.tools.migration_equivalence import (
        compare_databases, equivalence_workspace,
    )
    with equivalence_workspace(use_cache=True, tracked_only=True) as (fresh, upgrade):
        result = compare_databases(fresh, upgrade)
        completeness = check_equivalence_dbs({'fresh': fresh, 'upgrade': upgrade})
    result['completeness'] = completeness
    errors_total = sum(v['error_count'] for v in completeness.values())
    result['completeness_errors'] = errors_total
    result['ok'] = bool(result.get('ok')) and errors_total == 0
    return result


def _cli_main() -> int:
    parser = argparse.ArgumentParser(description='BO 种子完备性自检')
    parser.add_argument('--check', action='store_true', help='执行检查')
    parser.add_argument('--bo', default=None, help='只检查指定 BO')
    parser.add_argument('--strict', action='store_true',
                        help='未登记 BO 视为 ERROR（CI 用，覆盖环境变量）')
    parser.add_argument('--skip-equivalence', action='store_true',
                        help='[B15] 跳过升级/全新库等价验证（仅应急逃生口）')
    parser.add_argument('--json', action='store_true', help='JSON 输出')
    args = parser.parse_args()

    if not args.check:
        parser.print_help()
        return 0

    level = ERROR if args.strict else None
    try:
        issues = (check(args.bo, unregistered_level=level) if args.bo
                  else check_all(unregistered_level=level))
    except FileNotFoundError as exc:
        print('! {0}'.format(exc))
        return 2

    errors = [i for i in issues if i.level == ERROR]
    warnings = [i for i in issues if i.level == WARN]

    equivalence = None
    equivalence_failed = False
    if not args.skip_equivalence and not args.bo:
        try:
            equivalence = run_upgrade_equivalence_check()
            equivalence_failed = not equivalence.get('ok')
        except Exception as exc:  # noqa: BLE001 - CLI 兜底为可失败门禁
            equivalence_failed = True
            equivalence = {'ok': False, 'error': str(exc)}

    if args.json:
        print(json.dumps({
            'summary': {'error': len(errors), 'warn': len(warnings)},
            'issues': [
                {'level': i.level, 'bo': i.bo, 'item': i.item,
                 'message': i.message, 'fix_hint': i.fix_hint}
                for i in issues
            ],
            'registration': _registration_snapshot(),
            'equivalence': equivalence,
        }, ensure_ascii=False, indent=2))
    else:
        if issues:
            print(format_issues(issues))
            print()
        print('=== 汇总 ===')
        print('  ERROR: {0}'.format(len(errors)))
        print('  WARN:  {0}'.format(len(warnings)))
        if equivalence is not None:
            print('=== 升级等价 ===')
            if equivalence.get('error'):
                print('  ERROR: {0}'.format(equivalence['error']))
            else:
                counts = equivalence.get('counts') or {}
                comp = equivalence.get('completeness') or {}
                print('  差异: schema={0} seed={1} config={2} migrations={3}'.format(
                    counts.get('schema', 0), counts.get('seed', 0),
                    counts.get('config', 0), counts.get('migrations', 0)))
                for label in ('fresh', 'upgrade'):
                    print('  {0} ERROR: {1}'.format(
                        label, (comp.get(label) or {}).get('error_count', 0)))
                for d in (equivalence.get('diffs') or [])[:20]:
                    print('  - [{0}] {1}: {2}'.format(
                        d.get('kind'), d.get('target'), d.get('detail')))
                print('  结论: {0}'.format('OK' if equivalence.get('ok') else 'FAILED'))
    return 1 if (errors or equivalence_failed) else 0


if __name__ == '__main__':
    sys.exit(_cli_main())
