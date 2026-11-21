# -*- coding: utf-8 -*-
"""[FR-003 阶段 B] 从 YAML `seeds:` 声明生成 create-only 迁移

spec-platform-metadata-behavior-capabilities-2026-11-18 §15.3 / §13.3。

原则（TBD-15）:
  1. 生成物只 INSERT，不 UPDATE / DELETE；
  2. 每张表按业务键先查后插，整包可重复执行（第二次全 SKIP）；
  3. `--update` 仅在显式开启时追加**白名单字段**的守卫式 UPDATE，
     且 permissions / number_sequences 永不更新。

用法:

    python -m meta.core.seed_generator --bo sales_quotation --dry-run
    python -m meta.core.seed_generator --bo sales_quotation \\
        --out meta/migrations/v303__sales_quotation_seed.py
    python -m meta.core.seed_generator --bo sales_quotation --out ... --update
"""
from __future__ import annotations

import argparse
import json
import pprint
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from meta.core.seed_declaration import SeedDeclaration, load_declarations

#: TBD-15：`--update` 允许覆盖的字段（其余一律拒绝）。
UPDATE_WHITELIST: Dict[str, frozenset] = {
    'menus': frozenset({
        'menu_path', 'page_type', 'object_types', 'primary_object_type',
        'bo_bindings', 'required_permissions', 'parent_menu', 'is_active',
    }),
    'menu_permissions': frozenset({
        'menu_path', 'required_permissions', 'required_any_permission',
        'parent_menu', 'is_active',
    }),
    'type_definitions': frozenset({'status'}),
    'permissions': frozenset(),
    'number_sequences': frozenset(),
    'control_parameter_defs': frozenset(),
    'doc_flow_rule': frozenset(),
}


def allowed_updates(table: str, fields: Iterable[str]) -> List[str]:
    """校验并按白名单收敛字段；含非白名单字段直接拒绝。"""
    allowed = UPDATE_WHITELIST.get(table, frozenset())
    blocked = sorted(set(fields) - allowed)
    if blocked:
        raise ValueError(
            '表 {0} 不允许 --update 覆盖字段: {1}'.format(table, ', '.join(blocked)))
    return sorted(set(fields) & allowed)


def _pyliteral(value: Any) -> str:
    """输出 Python 字面量（布尔/None 必须为 True/False/None，不能是 JSON 的 true/null）。"""
    return pprint.pformat(value, indent=4, width=79, sort_dicts=False)


def _split_types(types: Sequence[Dict[str, Any]]):
    lines = [dict(item) for item in types if (item.get('level') or 'header') == 'line']
    headers = [dict(item) for item in types if (item.get('level') or 'header') == 'header']
    return lines, headers


def render_migration(decl: SeedDeclaration, update: bool = False) -> str:
    """生成一个可导入的迁移模块源码（create-only，可选白名单 update）。"""
    lines, headers = _split_types(decl.types)
    body = '''# -*- coding: utf-8 -*-
"""[generated] {bo} 种子（来源: {source}#seeds）

由 meta/core/seed_generator.py 生成，请勿手工编辑。
语义: create-only；每张表先查后插，整包可重复执行。
"""
import json
import sqlite3
from pathlib import Path

SCOPE_BO = {bo_literal}
TYPES_LINE = {types_line}
TYPES_HEADER = {types_header}
NUMBERING = {numbering}
PERMISSIONS = {permissions}
CONTROL_PARAMETERS = {params}
DOC_FLOW = {doc_flow}
MENUS = {menus}

# [C2 / TP-27 2026-11-21] 审批策略声明（policy / condition / step）
APPROVALS = {approvals}


def _exists(conn, sql, params):
    return conn.execute(sql, params).fetchone() is not None


def _table_exists(conn, table):
    return _exists(conn, "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                   (table,))


def _insert_type(conn, item, default_type_id=None, seq_id=None):
    level = item.get('level') or 'header'
    code = item['code']
    if _exists(conn, 'SELECT 1 FROM type_definitions WHERE scope_bo=? AND level=? '
                     'AND code=?', (SCOPE_BO, level, code)):
        print('  SKIP type %s/%s' % (level, code))
        return conn.execute('SELECT id FROM type_definitions WHERE scope_bo=? '
                            'AND level=? AND code=?',
                            (SCOPE_BO, level, code)).fetchone()[0]
    cols = ['scope_bo', 'level', 'code', 'name', 'status',
            'document_category', 'line_category', 'is_default',
            'default_type_id', 'number_sequence_id']
    vals = [SCOPE_BO, level, code, item.get('name') or code,
            item.get('status') or 'active', item.get('document_category'),
            item.get('line_category'), int(item.get('is_default') or 0),
            default_type_id, seq_id]
    # [TP-24 2026-11-21] 行类型的 delivery_relevant 与说明是业务语义，
    # 仅在声明显式给出时写入，避免影响未使用这两个键的对象。
    # [C3b / TP-28 2026-11-21] 头类型的 document_role / direction 同样按需透传。
    for key in ('delivery_relevant', 'description', 'document_role', 'direction'):
        if key in item:
            cols.append(key)
            vals.append(item[key])
    cur = conn.execute(
        'INSERT INTO type_definitions (%s) VALUES (%s)'
        % (', '.join(cols), ', '.join('?' * len(cols))), vals)
    print('  + INSERT type %s/%s' % (level, code))
    return cur.lastrowid


def _seed_approvals(conn):
    """[C2 / TP-27 2026-11-21] 审批策略：policy/condition/step 三段幂等补种。"""
    if not APPROVALS:
        return
    for table in ('approval_policies', 'approval_policy_conditions',
                  'approval_policy_steps'):
        if not _table_exists(conn, table):
            print('  SKIP approvals: %s 不存在' % table)
            return
    for item in APPROVALS:
        code = item.get('code') or ''
        if not code:
            continue
        row = conn.execute('SELECT id FROM approval_policies WHERE code=?',
                           (code,)).fetchone()
        if row:
            policy_id = int(row[0])
            print('  SKIP approval policy %s' % code)
        else:
            cur = conn.execute(
                'INSERT INTO approval_policies (code, name, scope_bo, '
                'trigger_action, priority, status, description, created_at) '
                "VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))",
                (code, item.get('name') or code, SCOPE_BO,
                 item.get('trigger_action') or 'submit',
                 int(item.get('priority') or 100),
                 item.get('status') or 'active',
                 item.get('description') or ''))
            policy_id = int(cur.lastrowid)
            print('  + INSERT approval policy %s' % code)

        for index, cond in enumerate(item.get('conditions') or (), 1):
            group_no = int(cond.get('group_no') or 1)
            field_id = cond.get('field_id') or cond.get('field') or ''
            operator = cond.get('operator') or '='
            if cond.get('value_text') is not None:
                value_text = cond['value_text']
                value_number = value_json = None
            elif cond.get('value_number') is not None:
                value_number = cond['value_number']
                value_text = value_json = None
            else:
                value_json = cond.get('value_json')
                if isinstance(value_json, (dict, list)):
                    value_json = json.dumps(value_json, ensure_ascii=False)
                value_text = value_number = None
            exists = conn.execute(
                'SELECT 1 FROM approval_policy_conditions WHERE policy_id=? '
                'AND group_no=? AND field_id=? AND operator=? '
                "AND IFNULL(value_text,'')=IFNULL(?,'') "
                'AND IFNULL(value_number,-1)=IFNULL(?,-1) '
                "AND IFNULL(value_json,'')=IFNULL(?,'')",
                (policy_id, group_no, field_id, operator,
                 value_text, value_number, value_json)).fetchone()
            if exists:
                print('  SKIP approval condition %s#%s' % (code, index))
                continue
            conn.execute(
                'INSERT INTO approval_policy_conditions (policy_id, group_no, '
                'logic, field_id, operator, value_text, value_number, '
                "value_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))",
                (policy_id, group_no, cond.get('logic') or 'and', field_id,
                 operator, value_text, value_number, value_json))
            print('  + INSERT approval condition %s#%s' % (code, index))

        for index, step in enumerate(item.get('steps') or (), 1):
            step_no = int(step.get('step_no') or index)
            exists = conn.execute(
                'SELECT 1 FROM approval_policy_steps '
                'WHERE policy_id=? AND step_no=?',
                (policy_id, step_no)).fetchone()
            if exists:
                print('  SKIP approval step %s#%s' % (code, step_no))
                continue
            conn.execute(
                'INSERT INTO approval_policy_steps (policy_id, step_no, '
                'approver_type, approver_ref, approve_mode, created_at) '
                "VALUES (?, ?, ?, ?, ?, datetime('now'))",
                (policy_id, step_no, step.get('approver_type') or 'role',
                 step.get('approver_ref') or '',
                 step.get('approve_mode') or 'any'))
            print('  + INSERT approval step %s#%s' % (code, step_no))


def migrate(db_path, skip_backup=False):
    db_path = Path(db_path)
    if not db_path.exists():
        print('[seed] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        seq_id = None
        if NUMBERING:
            code = NUMBERING['code']
            row = conn.execute('SELECT id FROM number_sequences WHERE code=?',
                               (code,)).fetchone()
            if row:
                seq_id = row[0]
                print('  SKIP number_sequence %s' % code)
            else:
                cur = conn.execute(
                    'INSERT INTO number_sequences (code, name, pattern, date_field, '
                    'start_value, on_exhaust, status) VALUES (?, ?, ?, ?, ?, ?, ?)',
                    (code, NUMBERING.get('name') or code,
                     NUMBERING.get('pattern') or '{{SEQ:6}}',
                     NUMBERING.get('date_field') or 'order_date',
                     int(NUMBERING.get('start_value') or 1),
                     NUMBERING.get('on_exhaust') or 'error',
                     NUMBERING.get('status') or 'active'))
                seq_id = cur.lastrowid
                print('  + INSERT number_sequence %s' % code)

        line_ids = {{}}
        for item in TYPES_LINE:
            line_ids[item['code']] = _insert_type(conn, item)
        for item in TYPES_HEADER:
            default_id = line_ids.get(item.get('default_type'))
            if item.get('default_type') and default_id is None:
                raise ValueError('默认行类型 %s 未在声明中' % item['default_type'])
            _insert_type(conn, item, default_type_id=default_id, seq_id=seq_id)

        for code in PERMISSIONS:
            if _exists(conn, 'SELECT 1 FROM permissions WHERE code=?', (code,)):
                print('  SKIP permission %s' % code)
                continue
            conn.execute('INSERT INTO permissions (code, name) VALUES (?, ?)',
                         (code, code))
            print('  + INSERT permission %s' % code)

        for item in CONTROL_PARAMETERS:
            code = item['code']
            if _exists(conn, 'SELECT 1 FROM control_parameter_defs WHERE code=?',
                       (code,)):
                print('  SKIP control_parameter %s' % code)
                continue
            conn.execute(
                'INSERT INTO control_parameter_defs (code, name, domain, target_bo) '
                'VALUES (?, ?, ?, ?)',
                (code, item.get('name') or code, item.get('domain') or 'sales',
                 SCOPE_BO))
            print('  + INSERT control_parameter %s' % code)

        for rule in DOC_FLOW:
            rule_id = rule['rule_id']
            if _exists(conn, 'SELECT 1 FROM doc_flow_rule WHERE rule_id=?',
                       (rule_id,)):
                print('  SKIP doc_flow %s' % rule_id)
                continue
            conn.execute(
                'INSERT INTO doc_flow_rule (rule_id, source_bo, target_bo, pool) '
                'VALUES (?, ?, ?, ?)',
                (rule_id, rule.get('source_bo') or SCOPE_BO,
                 rule.get('target_bo') or '', rule.get('pool') or 'default'))
            print('  + INSERT doc_flow %s' % rule_id)

        # [C8 加固 2026-11-21] 菜单种子：缺表跳过；menu_code 与 MenuAutoGenerator 同口径。
        # [C3 / TP-28 2026-11-21] 展示字段与权限字段改为声明值，缺省保持既有行为。
        if MENUS and _table_exists(conn, 'menus'):
            for menu in MENUS:
                menu_code = menu.get('menu_code') or ''
                if not menu_code:
                    continue
                if _exists(conn, 'SELECT 1 FROM menus WHERE menu_code=?', (menu_code,)):
                    print('  SKIP menu %s' % menu_code)
                    continue
                any_permission = menu.get('required_any_permission')
                if isinstance(any_permission, (list, tuple, dict)):
                    any_permission = json.dumps(any_permission, ensure_ascii=False)
                else:
                    any_permission = int(any_permission or 0)
                hint = menu.get('data_permission_hint')
                if isinstance(hint, (dict, list)):
                    hint = json.dumps(hint, ensure_ascii=False)
                elif hint is None:
                    hint = json.dumps({{}}, ensure_ascii=False)
                is_active = menu.get('is_active')
                is_active = 1 if is_active is None else int(is_active)
                show_in_sidebar = menu.get('show_in_sidebar')
                show_in_sidebar = 1 if show_in_sidebar is None else int(show_in_sidebar)
                auto_generated = menu.get('auto_generated')
                auto_generated = 1 if auto_generated is None else int(auto_generated)
                conn.execute(
                    'INSERT OR IGNORE INTO menus (menu_code, menu_name, menu_path, '
                    'page_type, object_types, primary_object_type, bo_bindings, '
                    'required_permissions, required_any_permission, '
                    'data_permission_hint, page_config, parent_menu, icon, color, '
                    'description, sort_order, is_active, show_in_sidebar, '
                    'auto_generated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
                    '?, ?, ?, ?, ?)',
                    (menu_code,
                     menu.get('menu_name') or menu_code,
                     menu.get('menu_path') or '',
                     menu.get('page_type') or 'object_list',
                     json.dumps(menu.get('object_types') or [SCOPE_BO],
                                ensure_ascii=False),
                     menu.get('primary_object_type') or SCOPE_BO,
                     json.dumps(menu.get('bo_bindings') or [], ensure_ascii=False),
                     json.dumps(menu.get('required_permissions') or [],
                                ensure_ascii=False),
                     any_permission,
                     hint,
                     json.dumps(menu.get('page_config') or {{}}, ensure_ascii=False),
                     menu.get('parent_menu') or '',
                     menu.get('icon') or '',
                     menu.get('color') or '',
                     menu.get('description') or '',
                     int(menu.get('sort_order') or 0),
                     is_active,
                     show_in_sidebar,
                     auto_generated))
                print('  + INSERT menu %s' % menu_code)

        _seed_approvals(conn)

{update_block}
        conn.commit()
        print('[seed] {bo} 完成')
        return True
    except Exception as error:
        conn.rollback()
        print('[seed] {bo} 失败: %s' % error)
        return False
    finally:
        conn.close()
'''.format(
        bo=decl.bo,
        bo_literal=json.dumps(decl.bo, ensure_ascii=False),
        source=decl.source,
        types_line=_pyliteral(lines),
        types_header=_pyliteral(headers),
        numbering=_pyliteral(decl.numbering or {}),
        permissions=_pyliteral(list(decl.permissions)),
        params=_pyliteral(list(decl.control_parameters)),
        doc_flow=_pyliteral(list(decl.doc_flow)),
        menus=_pyliteral(list(decl.menus)),
        approvals=_pyliteral(list(decl.approval)),
        update_block=_render_update_block(decl) if update else '',
    )
    return body


def _render_update_block(decl: SeedDeclaration) -> str:
    """只对白名单字段生成守卫式 UPDATE（type_definitions.status）。"""
    if not decl.types:
        return ''
    allowed_updates('type_definitions', ['status'])
    return (
        "        # --update：仅白名单字段（TBD-15），guard status<>目标值\n"
        "        for item in TYPES_LINE + TYPES_HEADER:\n"
        "            level = item.get('level') or 'header'\n"
        "            target = item.get('status') or 'active'\n"
        "            conn.execute(\n"
        "                'UPDATE type_definitions SET status=? WHERE scope_bo=? '\n"
        "                'AND level=? AND code=? AND status<>?',\n"
        "                (target, SCOPE_BO, level, item['code'], target))\n"
    )


def emit(bo: str, out_path: Optional[str] = None, update: bool = False,
         declarations: Optional[Dict[str, SeedDeclaration]] = None) -> str:
    """生成并（可选）落盘；返回源码文本。"""
    items = declarations if declarations is not None else load_declarations()
    if bo not in items:
        raise KeyError('未找到 seeds 声明: {0}'.format(bo))
    source = render_migration(items[bo], update=update)
    if out_path:
        Path(out_path).write_text(source, encoding='utf-8')
    return source


def _cli_main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='从 YAML seeds 生成迁移')
    parser.add_argument('--bo', required=True, help='业务对象 ID')
    parser.add_argument('--out', default=None, help='输出路径（缺省打印到 stdout）')
    parser.add_argument('--update', action='store_true',
                        help='追加白名单字段的守卫式 UPDATE（TBD-15）')
    parser.add_argument('--dry-run', action='store_true',
                        help='只打印，不落盘（等价于省略 --out）')
    args = parser.parse_args(argv)
    try:
        source = emit(args.bo, None if args.dry_run else args.out,
                      update=args.update)
    except KeyError as error:
        print('! {0}'.format(error))
        return 2
    if not args.out:
        print(source)
    else:
        print('已生成: {0}'.format(args.out))
    return 0


if __name__ == '__main__':
    sys.exit(_cli_main())
