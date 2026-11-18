# -*- coding: utf-8 -*-
"""[P0-2] 新业务对象种子完备性自检

spec-platform-metadata-completeness-2026-11-17 §4。

背景：新增一个 BO 时，结构/CRUD/UI/审计由平台「声明即得」，但
类型行、编号序列、权限码、doc_flow 规则、控制参数、审批策略这些**种子**
仍要靠人写迁移；漏写不报错，只在业务跑到时才暴露。

本模块用「显式声明 + 核对真实库」把它们变成可失败的检查：

    BO_SEED_REQUIREMENTS = {'purchase_contract': {...}, ...}

    python -m meta.core.bo_completeness --check
    python -m meta.core.bo_completeness --check --bo purchase_contract

- ERROR：缺类型 / 编号序列未挂接 / 默认行类型不可解析 / 缺权限码 /
  缺 doc_flow 规则 / 池未注册 / 缺控制参数 / org_scope 字段不存在。
- WARN：缺审批策略；BO 有类型种子但没登记完备性要求（防漏登记）。

只在测试/CI 与人工命令中执行，不在服务启动时跑（启动依赖种子表存在）。
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from meta.core.db_path import get_meta_db_path
from meta.core.doc_flow_schema import POOLS_BY_SOURCE_BO

ERROR = 'ERROR'
WARN = 'WARN'

#: 每个 BO 必须具备的种子。结构照 spec §4.2：
#:   types              [(level, code)]，level ∈ header / line
#:   numbering          头类型必须挂接的编号序列 code
#:   permissions        必须存在于 permissions.code
#:   doc_flow_rules     必须存在于 doc_flow_rule.rule_id
#:   doc_flow_source_bo 规则行 source_bo 必须命中的集合
#:   control_parameters 必须存在于 control_parameter_defs.code 且 active
#:   approval_policy    审批策略 code（WARN 级）
BO_SEED_REQUIREMENTS: Dict[str, Dict[str, Any]] = {
    'purchase_contract': {
        'types': [('header', 'PC'), ('line', 'PCL_STD'), ('line', 'PCL_SVC')],
        'numbering': 'PC',
        'permissions': [
            'purchase_contract:approve',
            'purchase_contract:reject',
        ],
        'doc_flow_rules': ['purchase_contract_line_release'],
        'doc_flow_source_bo': ['purchase_contract_line'],
        'control_parameters': ['pc_approval_threshold', 'pc_over_release_mode'],
        'approval_policy': 'PC_APPROVAL_DEFAULT',
    },
    'sales_contract': {
        'types': [('header', 'CT'), ('line', 'CTL_STD'), ('line', 'CTL_SVC')],
        'numbering': 'CT',
        'permissions': [
            'sales_contract:approve',
            'sales_contract:reject',
        ],
        'doc_flow_rules': ['contract_line_release'],
        'doc_flow_source_bo': ['sales_contract_line'],
        'control_parameters': ['sc_approval_threshold', 'sc_over_release_mode'],
        'approval_policy': 'SC_APPROVAL_DEFAULT',
    },
    # [SALES_QUOTATION 2026-11-17] 报价是独立对象：不注册 doc_flow（空集），
    # 上下游靠转化记录 + 回链（P1）；审批策略默认免审批，故不声明 approval_policy。
    'sales_quotation': {
        'types': [
            ('header', 'SQ_STD'),
            ('header', 'SQ_SVC'),
            ('line', 'SQL_STD'),
            ('line', 'SQL_SVC'),
            ('line', 'SQL_TXT'),
            ('line', 'SQL_ALT'),
        ],
        'numbering': 'SQ_STD',
        'permissions': [
            'sales_quotation:{0}'.format(action)
            for action in ('create', 'read', 'update', 'delete')
        ],
        'doc_flow_rules': [],
        'doc_flow_source_bo': [],
        'control_parameters': [
            'quote_default_validity_days',
            'quote_allow_multiple_conversion',
            'quote_conversion_qty_tolerance',
        ],
    },
    'purchase_order': {
        'types': [
            ('header', 'PO_STD'),
            ('line', 'PO_GOODS'),
            ('line', 'PO_SUBCONTRACT'),
            ('line', 'PO_ASSET'),
            ('line', 'PO_SERVICE'),
            ('line', 'PO_EXPENSE'),
            ('line', 'PO_TEXT'),
        ],
        'numbering': 'PO_STD',
        'permissions': [
            'purchase_order:{0}'.format(action)
            for action in ('create', 'read', 'update', 'delete', 'list',
                           'approve', 'reject')
        ],
        'doc_flow_rules': [],
        'doc_flow_source_bo': [],
        'control_parameters': [],
    },
}

#: 豁免：{bo: (reason, owner, expire_date)}；expire 过期即恢复 ERROR。
#: 禁止无 owner 的豁免（check 会直接报 ERROR）。
EXEMPTIONS: Dict[str, Tuple[str, str, str]] = {}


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
    for level, code in req.get('types') or []:
        row = _rows(
            handle,
            'SELECT status FROM type_definitions '
            'WHERE scope_bo=? AND level=? AND code=?',
            (bo, level, code))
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
    row = _rows(
        handle,
        'SELECT id FROM type_definitions '
        'WHERE scope_bo=? AND level=? AND code=?',
        (bo, 'header', code))
    return row[0][0] if row else None


def _check_numbering(handle, bo: str, req: Dict[str, Any]) -> List[Issue]:
    code = req.get('numbering')
    if not code:
        return []
    if not _table_exists(handle, 'number_sequences'):
        return [_issue(ERROR, bo, 'numbering', '表 number_sequences 不存在',
                       '先执行迁移补齐平台基础表')]
    row = _rows(
        handle,
        'SELECT n.code, n.status FROM type_definitions t '
        'LEFT JOIN number_sequences n ON n.id = t.number_sequence_id '
        "WHERE t.scope_bo=? AND t.level='header' AND t.code=?",
        (bo, code))
    if not row:
        return [_issue(
            ERROR, bo, 'numbering',
            '头类型 {0} 不存在，无法校验编号序列挂接'.format(code),
            '先补头类型种子（见 types 项）')]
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


def _check_default_type(handle, bo: str, req: Dict[str, Any]) -> List[Issue]:
    """头类型的 default_type_id 必须指向本 BO 存在的行类型。"""
    header = next((code for level, code in req.get('types') or []
                   if level == 'header'), None)
    if not header or not _table_exists(handle, 'type_definitions'):
        return []
    header_id = _header_type_id(handle, bo, header)
    if header_id is None:
        return []
    row = _rows(handle,
                'SELECT default_type_id FROM type_definitions WHERE id=?',
                (header_id,))
    default_id = row[0][0] if row else None
    if not default_id:
        return [_issue(
            ERROR, bo, 'default_type',
            '头类型 {0} 未设置默认行类型'.format(header),
            "UPDATE type_definitions SET default_type_id="
            "(SELECT id FROM type_definitions WHERE scope_bo='{0}' AND level='line' "
            "ORDER BY id LIMIT 1) WHERE id={1}".format(bo, header_id))]
    resolved = _rows(
        handle, 'SELECT scope_bo, level FROM type_definitions WHERE id=?',
        (default_id,))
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
                '核对规则 source_bo 或更新 BO_SEED_REQUIREMENTS'))
        if (status or '') != 'active':
            issues.append(_issue(
                ERROR, bo, 'doc_flow.{0}'.format(rule_id),
                '规则未启用（status={0}）'.format(status),
                "UPDATE doc_flow_rule SET status='active' WHERE rule_id='{0}'".format(
                    rule_id)))
        if pool not in POOLS_BY_SOURCE_BO.get(source_bo, ()):
            issues.append(_issue(
                ERROR, bo, 'doc_flow.pool',
                '规则 {0} 的池 {1!r} 未登记到 source_bo {2!r}'.format(
                    rule_id, pool, source_bo),
                '在 meta/core/doc_flow_schema.py 声明池常量并在 '
                'POOLS_BY_SOURCE_BO 登记 source_bo 映射'))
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
    columns = {f.db_column for f in obj.fields if f.db_column}
    columns |= {f.id for f in obj.fields}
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
    """返回 (是否仍生效, 说明)。说明含 reason / owner / expire。"""
    entry = EXEMPTIONS.get(bo)
    if not entry:
        return False, None
    try:
        reason, owner, expire = entry
    except (TypeError, ValueError):
        return False, 'EXEMPTIONS[{0}] 结构非法（应为 (reason, owner, expire)）'.format(bo)
    if not owner:
        return False, 'EXEMPTIONS[{0}] 缺少 owner'.format(bo)
    try:
        expired = date.fromisoformat(str(expire)) < date.today()
    except ValueError:
        return False, 'EXEMPTIONS[{0}] expire 不是 ISO 日期: {1!r}'.format(bo, expire)
    if expired:
        return False, 'EXEMPTIONS[{0}] 已于 {1} 过期（owner={2}）'.format(
            bo, expire, owner)
    return True, '豁免生效至 {0}（owner={1}）：{2}'.format(expire, owner, reason)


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

def check(bo: str, ds=None) -> List[Issue]:
    """检查单个 BO 的种子完备性；未登记时返回 WARN。"""
    if bo not in BO_SEED_REQUIREMENTS:
        return [_issue(
            WARN, bo, 'registration',
            '未登记完备性要求（BO_SEED_REQUIREMENTS 无此项）',
            '在 meta/core/bo_completeness.py 的 BO_SEED_REQUIREMENTS 登记种子清单')]

    handle, should_close = _open(ds)
    try:
        return _check_with_handle(bo, handle)
    finally:
        if should_close:
            handle.close()


def _unregistered_with_seeds(handle) -> List[Issue]:
    """已有类型种子但未登记要求的 BO（防漏登记），只报 WARN。"""
    if not _table_exists(handle, 'type_definitions'):
        return []
    registered = set(BO_SEED_REQUIREMENTS) | set(EXEMPTIONS)
    scopes = {row[0] for row in _rows(
        handle, 'SELECT DISTINCT scope_bo FROM type_definitions') if row[0]}
    return [
        _issue(WARN, scope, 'registration',
               '已有类型种子但未登记完备性要求',
               '在 BO_SEED_REQUIREMENTS 登记该 BO 的种子清单')
        for scope in sorted(scopes - registered)
    ]


def check_all(ds=None) -> List[Issue]:
    """检查所有已登记 BO + 未登记但已有种子的 BO。"""
    handle, should_close = _open(ds)
    try:
        issues: List[Issue] = []
        for bo in BO_SEED_REQUIREMENTS:
            issues += _check_with_handle(bo, handle)
        issues += _unregistered_with_seeds(handle)
    finally:
        if should_close:
            handle.close()
    return issues


def _check_with_handle(bo: str, handle) -> List[Issue]:
    """check(bo) 的句柄复用版本（避免 check_all 为每个 BO 重开连接）。"""
    req = BO_SEED_REQUIREMENTS.get(bo)
    if req is None:
        return [_issue(
            WARN, bo, 'registration', '未登记完备性要求（BO_SEED_REQUIREMENTS 无此项）',
            '在 BO_SEED_REQUIREMENTS 登记种子清单')]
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


def _cli_main() -> int:
    parser = argparse.ArgumentParser(description='BO 种子完备性自检')
    parser.add_argument('--check', action='store_true', help='执行检查')
    parser.add_argument('--bo', default=None, help='只检查指定 BO')
    args = parser.parse_args()

    if not args.check:
        parser.print_help()
        return 0

    try:
        issues = check(args.bo) if args.bo else check_all()
    except FileNotFoundError as exc:
        print('! {0}'.format(exc))
        return 2

    errors = [i for i in issues if i.level == ERROR]
    warnings = [i for i in issues if i.level == WARN]
    if issues:
        print(format_issues(issues))
        print()
    print('=== 汇总 ===')
    print('  ERROR: {0}'.format(len(errors)))
    print('  WARN:  {0}'.format(len(warnings)))
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(_cli_main())
