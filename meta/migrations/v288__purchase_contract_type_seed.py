# -*- coding: utf-8 -*-
"""采购合同类型种子（Wave A）。

依据: docs/specs/spec-purchase-contract-object-model-2026-11-16.md
      §4（编号与单据骨架）/ §4.1（头 / 行类型）/ §4.2（行类型解析）
      §8（控制参数）

范围:
  1. number_sequences 增编号序列 PC（PC-{年月}-5 位流水）；
  2. type_definitions 头类型 PC（scope_bo=purchase_contract, level=header,
     document_category=standard）；
  3. type_definitions 行类型 PCL_STD（material, delivery_relevant=1）/
     PCL_SVC（service, delivery_relevant=0）；
  4. PC.number_sequence_id → PC；PC.default_type_id → PCL_STD；
  5. line_type_assignments：PC + 通配物料组 → PCL_STD（rank 100 兜底）；
     服务物料组 → PCL_SVC 由行类型配置页维护，迁移不写死物料组 id；
  6. 控制参数 pc_approval_threshold（decimal，默认 0）/ pc_over_release_mode
     （enum，默认 warn，取值 warn|block），domain=procurement，
     target_bo=purchase_contract。

幂等:
  编号 / 类型 / 绑定 / assignment / 参数先查后用；重复执行打印 [SKIP]。
表缺失（老库或单测内存库）一律 SKIP，不阻断迁移链。
"""
import sqlite3
import sys
from pathlib import Path

SCOPE_BO = 'purchase_contract'
TYPE_TABLE = 'type_definitions'
ASSIGNMENT_TABLE = 'line_type_assignments'
PARAM_TABLE = 'control_parameter_defs'

HEADER_TYPE_CODE = 'PC'
MATERIAL_LINE_CODE = 'PCL_STD'
SERVICE_LINE_CODE = 'PCL_SVC'

#: 头类型 (code, name, document_category, description)
HEADER_TYPE = (
    'PC', '标准采购合同', 'standard',
    '采购合同抬头：按供应商 / 采购组织 / 有效期管理框架合同，可被采购订单行引用释放',
)

#: 行类型 (code, name, line_category, delivery_relevant, description)
LINE_TYPES = (
    ('PCL_STD', '标准物料行', 'material', 1,
     '可释放的物料合同行：数量合同按 contract_qty 累计释放'),
    ('PCL_SVC', '服务行', 'service', 0,
     '不参与交付的服务合同行，订单侧须挂服务行释放'),
)

#: (code, name, pattern, date_field, start_value, on_exhaust, description)
NUMBER_SEQUENCE = (
    'PC', '采购合同编号', 'PC-{DATE:yyyymm}-{SEQ:5}', 'contract_date', 1,
    'error', '采购合同取号：PC-年月-5 位流水，按年度重置',
)

#: 兜底 assignment 的 specificity_rank（业务优先级最低，仅作最后回落）
ASSIGNMENT_RANK = 100

#: (code, name, value_type, default_value, description)
PARAMS = (
    ('pc_approval_threshold', '采购合同激活免审金额阈值', 'decimal', '0',
     '未税金额低于该阈值的合同 draft→active 免审批人 / 时间；0 = 全量必审'),
    ('pc_over_release_mode', '采购合同超量释放处置', 'enum', 'warn',
     '订单行释放超过合同余量的处置：warn = 警告并脱钩放行，block = 硬控拒绝'),
)

DOMAIN = 'procurement'


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _type_id(conn: sqlite3.Connection, code: str, level: str):
    row = conn.execute(
        'SELECT id FROM type_definitions WHERE scope_bo=? AND level=? AND code=?',
        (SCOPE_BO, level, code)).fetchone()
    return row[0] if row else None


def _ensure_type(conn: sqlite3.Connection, code: str, name: str, level: str,
                 document_category, line_category, delivery_relevant,
                 description: str) -> int:
    existing = _type_id(conn, code, level)
    if existing:
        print(f'  - [SKIP] 类型 {SCOPE_BO}/{level}/{code} 已存在 (id={existing})')
        return int(existing)

    now = conn.execute("SELECT datetime('now')").fetchone()[0]
    if level == 'header':
        cur = conn.execute(
            'INSERT INTO type_definitions '
            '(code, name, scope_bo, level, document_category, status, description, '
            ' created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (code, name, SCOPE_BO, level, document_category, 'active',
             description, now))
    else:
        cur = conn.execute(
            'INSERT INTO type_definitions '
            '(code, name, scope_bo, level, line_category, delivery_relevant, '
            ' status, description, created_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (code, name, SCOPE_BO, level, line_category, delivery_relevant,
             'active', description, now))
    new_id = int(cur.lastrowid)
    print(f'  - [NEW] 类型 {SCOPE_BO}/{level}/{code} (id={new_id})')
    return new_id


def _do_types(conn: sqlite3.Connection) -> dict:
    if not _table_exists(conn, TYPE_TABLE):
        print(f'  - [SKIP] 表 {TYPE_TABLE} 不存在, 跳过类型种子')
        return {}
    ids = {'header': _ensure_type(
        conn, HEADER_TYPE[0], HEADER_TYPE[1], 'header', HEADER_TYPE[2],
        None, 1, HEADER_TYPE[3])}
    for code, name, line_category, delivery_relevant, desc in LINE_TYPES:
        ids[code] = _ensure_type(
            conn, code, name, 'line', None, line_category, delivery_relevant,
            desc)
    return ids


def _do_number_sequence(conn: sqlite3.Connection):
    if not _table_exists(conn, 'number_sequences'):
        print('  - [SKIP] 表 number_sequences 不存在, 跳过编号序列种子')
        return None
    code = NUMBER_SEQUENCE[0]
    row = conn.execute(
        'SELECT id FROM number_sequences WHERE code=?', (code,)).fetchone()
    if row:
        print(f'  - [SKIP] 编号序列 {code} 已存在 (id={row[0]})')
        return int(row[0])
    cur = conn.execute(
        'INSERT INTO number_sequences '
        '(code, name, pattern, scope_fields, date_field, start_value, '
        ' on_exhaust, preview, status, description, created_at) '
        "VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, 'active', ?, datetime('now'))",
        (code, NUMBER_SEQUENCE[1], NUMBER_SEQUENCE[2], NUMBER_SEQUENCE[3],
         NUMBER_SEQUENCE[4], NUMBER_SEQUENCE[5], NUMBER_SEQUENCE[6]))
    print(f'  - [NEW] 编号序列 {code} (id={cur.lastrowid})')
    return int(cur.lastrowid)


def _do_type_bindings(conn: sqlite3.Connection, type_ids: dict,
                      sequence_id) -> None:
    if not _table_exists(conn, TYPE_TABLE):
        return
    header_id = type_ids.get('header')
    material_id = type_ids.get(MATERIAL_LINE_CODE)

    if header_id and sequence_id:
        row = conn.execute(
            'SELECT number_sequence_id FROM type_definitions WHERE id=?',
            (header_id,)).fetchone()
        if row and row[0]:
            print(f'  - [SKIP] 头类型 number_sequence_id 已绑定 (id={row[0]})')
        else:
            conn.execute(
                'UPDATE type_definitions SET number_sequence_id=? WHERE id=?',
                (sequence_id, header_id))
            print(f'  - [BIND] 头类型 → 编号序列 id={sequence_id}')

    if header_id and material_id:
        row = conn.execute(
            'SELECT default_type_id FROM type_definitions WHERE id=?',
            (header_id,)).fetchone()
        if row and row[0]:
            print(f'  - [SKIP] 头类型 default_type_id 已绑定 (id={row[0]})')
        else:
            conn.execute(
                'UPDATE type_definitions SET default_type_id=? WHERE id=?',
                (material_id, header_id))
            print(f'  - [BIND] 头类型 → 默认行类型 id={material_id}')


def _do_assignment(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, ASSIGNMENT_TABLE):
        print(f'  - [SKIP] 表 {ASSIGNMENT_TABLE} 不存在')
        return
    header_id = _type_id(conn, HEADER_TYPE_CODE, 'header')
    material_id = _type_id(conn, MATERIAL_LINE_CODE, 'line')
    if not header_id or not material_id:
        print(f'  - [SKIP] 缺 {HEADER_TYPE_CODE} / {MATERIAL_LINE_CODE}，'
              f'跳过 assignment')
        return
    row = conn.execute(
        'SELECT id FROM line_type_assignments WHERE document_type_id=? '
        'AND item_group_id IS NULL AND line_type_id=?',
        (header_id, material_id)).fetchone()
    if row:
        print(f'  - [SKIP] assignment {HEADER_TYPE_CODE}→{MATERIAL_LINE_CODE} '
              f'已存在 (id={row[0]})')
        return
    conn.execute(
        'INSERT INTO line_type_assignments '
        '(document_type_id, item_group_id, specificity_rank, line_type_id, '
        ' status, created_at) '
        "VALUES (?, NULL, ?, ?, 'active', datetime('now'))",
        (header_id, ASSIGNMENT_RANK, material_id))
    print(f'  - [CREATE] assignment {HEADER_TYPE_CODE}→{MATERIAL_LINE_CODE} '
          f'(rank={ASSIGNMENT_RANK})')


def _do_params(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, PARAM_TABLE):
        print(f'  - [SKIP] 表 {PARAM_TABLE} 不存在')
        return
    for code, name, value_type, default_value, desc in PARAMS:
        row = conn.execute(
            'SELECT id FROM control_parameter_defs WHERE code=?', (code,)).fetchone()
        if row:
            conn.execute(
                'UPDATE control_parameter_defs SET name=?, domain=?, value_type=?, '
                'target_bo=?, default_value=?, description=?, status=? WHERE id=?',
                (name, DOMAIN, value_type, SCOPE_BO,
                 default_value, desc, 'active', row[0]))
            print(f'  - [SKIP] 参数 {code} 已存在 (id={row[0]})')
            continue
        conn.execute(
            'INSERT INTO control_parameter_defs '
            '(code, name, domain, value_type, target_bo, default_value, status, '
            ' description, created_at) '
            "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, datetime('now'))",
            (code, name, DOMAIN, value_type, SCOPE_BO, default_value, desc))
        print(f'  - [CREATE] 参数 {code}')


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    if not db_path.exists():
        print(f'[v288] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v288] 开始: 采购合同类型 / 编号 / 控制参数种子')
        sequence_id = _do_number_sequence(conn)
        type_ids = _do_types(conn)
        _do_type_bindings(conn, type_ids, sequence_id)
        _do_assignment(conn)
        _do_params(conn)
        conn.commit()
        print('[v288] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v288] 失败: {e}')
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v288 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True

        if _table_exists(conn, 'number_sequences'):
            if not conn.execute(
                    'SELECT 1 FROM number_sequences WHERE code=?',
                    (NUMBER_SEQUENCE[0],)).fetchone():
                print(f'[v288 verify] FAIL: 缺编号序列 {NUMBER_SEQUENCE[0]}')
                ok = False

        if _table_exists(conn, TYPE_TABLE):
            for code, _name, line_category, delivery_relevant, _desc in LINE_TYPES:
                type_id = _type_id(conn, code, 'line')
                if not type_id:
                    print(f'[v288 verify] FAIL: 缺行类型 {code}')
                    ok = False
                    continue
                row = conn.execute(
                    'SELECT line_category, delivery_relevant, status '
                    'FROM type_definitions WHERE id=?', (type_id,)).fetchone()
                if (row[0] or '') != line_category:
                    print(f'[v288 verify] FAIL: 行类型 {code} line_category 不符')
                    ok = False
                if int(row[1] or 0) != delivery_relevant:
                    print(f'[v288 verify] FAIL: 行类型 {code} delivery_relevant 不符')
                    ok = False
                if (row[2] or '') != 'active':
                    print(f'[v288 verify] FAIL: 行类型 {code} 未启用')
                    ok = False

            header_id = _type_id(conn, HEADER_TYPE_CODE, 'header')
            material_id = _type_id(conn, MATERIAL_LINE_CODE, 'line')
            if not header_id or not material_id:
                print(f'[v288 verify] FAIL: 缺 {HEADER_TYPE_CODE} / '
                      f'{MATERIAL_LINE_CODE}')
                ok = False
            else:
                row = conn.execute(
                    'SELECT default_type_id, number_sequence_id '
                    'FROM type_definitions WHERE id=?', (header_id,)).fetchone()
                if int(row[0] or 0) != int(material_id):
                    print(f'[v288 verify] FAIL: PC.default_type_id 未指向 '
                          f'{MATERIAL_LINE_CODE}')
                    ok = False
                if not row[1]:
                    print('[v288 verify] FAIL: PC.number_sequence_id 未绑定')
                    ok = False

            if _table_exists(conn, ASSIGNMENT_TABLE):
                if not header_id or not material_id:
                    ok = False
                elif not conn.execute(
                        'SELECT 1 FROM line_type_assignments WHERE document_type_id=? '
                        'AND item_group_id IS NULL AND line_type_id=?',
                        (header_id, material_id)).fetchone():
                    print(f'[v288 verify] FAIL: 缺 assignment {HEADER_TYPE_CODE}→'
                          f'{MATERIAL_LINE_CODE}')
                    ok = False

        if _table_exists(conn, PARAM_TABLE):
            for code, _name, value_type, default_value, _desc in PARAMS:
                row = conn.execute(
                    'SELECT domain, value_type, target_bo, default_value, status '
                    'FROM control_parameter_defs WHERE code=?', (code,)).fetchone()
                if not row:
                    print(f'[v288 verify] FAIL: 缺参数 {code}')
                    ok = False
                    continue
                if (row[0] or '') != DOMAIN:
                    print(f'[v288 verify] FAIL: 参数 {code} domain 不符')
                    ok = False
                if (row[1] or '') != value_type:
                    print(f'[v288 verify] FAIL: 参数 {code} value_type 不符')
                    ok = False
                if (row[2] or '') != SCOPE_BO:
                    print(f'[v288 verify] FAIL: 参数 {code} target_bo 不符')
                    ok = False
                if str(row[3] or '') != default_value:
                    print(f'[v288 verify] FAIL: 参数 {code} default_value 不符')
                    ok = False
                if (row[4] or '') != 'active':
                    print(f'[v288 verify] FAIL: 参数 {code} 未启用')
                    ok = False

        if ok:
            print('[v288 verify] OK')
        return ok
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    """回滚：删参数 / assignment / 编号。类型行保留（可能已被合同单据引用）。"""
    if not db_path.exists():
        print(f'[v288] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if _table_exists(conn, ASSIGNMENT_TABLE):
            header_id = _type_id(conn, HEADER_TYPE_CODE, 'header')
            material_id = _type_id(conn, MATERIAL_LINE_CODE, 'line')
            if header_id and material_id:
                conn.execute(
                    'DELETE FROM line_type_assignments WHERE document_type_id=? '
                    'AND item_group_id IS NULL AND line_type_id=?',
                    (header_id, material_id))
        if _table_exists(conn, PARAM_TABLE):
            for code, _name, _vt, _dv, _desc in PARAMS:
                conn.execute(
                    'DELETE FROM control_parameter_defs WHERE code=?', (code,))
        if _table_exists(conn, 'number_sequences'):
            conn.execute(
                'DELETE FROM number_sequences WHERE code=?',
                (NUMBER_SEQUENCE[0],))
        conn.commit()
        print('[v288] 回滚完成（类型行保留）')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v288] 回滚失败: {e}')
        raise
    finally:
        conn.close()


def migrate_conn(conn) -> bool:
    """在既有连接上执行 v288（不 commit / 不 close）。"""
    try:
        print('[v288] 开始: 采购合同类型 / 编号 / 控制参数种子')
        sequence_id = _do_number_sequence(conn)
        type_ids = _do_types(conn)
        _do_type_bindings(conn, type_ids, sequence_id)
        _do_assignment(conn)
        _do_params(conn)
        print('[v288] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v288] 失败: {e}')
        raise


def verify_conn(conn) -> bool:
    """在既有连接上校验 v288（不 close）。"""
    ok = True

    if _table_exists(conn, 'number_sequences'):
        if not conn.execute(
                'SELECT 1 FROM number_sequences WHERE code=?',
                (NUMBER_SEQUENCE[0],)).fetchone():
            print(f'[v288 verify] FAIL: 缺编号序列 {NUMBER_SEQUENCE[0]}')
            ok = False

    if _table_exists(conn, TYPE_TABLE):
        for code, _name, line_category, delivery_relevant, _desc in LINE_TYPES:
            type_id = _type_id(conn, code, 'line')
            if not type_id:
                print(f'[v288 verify] FAIL: 缺行类型 {code}')
                ok = False
                continue
            row = conn.execute(
                'SELECT line_category, delivery_relevant, status '
                'FROM type_definitions WHERE id=?', (type_id,)).fetchone()
            if (row[0] or '') != line_category:
                print(f'[v288 verify] FAIL: 行类型 {code} line_category 不符')
                ok = False
            if int(row[1] or 0) != delivery_relevant:
                print(f'[v288 verify] FAIL: 行类型 {code} delivery_relevant 不符')
                ok = False
            if (row[2] or '') != 'active':
                print(f'[v288 verify] FAIL: 行类型 {code} 未启用')
                ok = False

        header_id = _type_id(conn, HEADER_TYPE_CODE, 'header')
        material_id = _type_id(conn, MATERIAL_LINE_CODE, 'line')
        if not header_id or not material_id:
            print(f'[v288 verify] FAIL: 缺 {HEADER_TYPE_CODE} / '
                  f'{MATERIAL_LINE_CODE}')
            ok = False
        else:
            row = conn.execute(
                'SELECT default_type_id, number_sequence_id '
                'FROM type_definitions WHERE id=?', (header_id,)).fetchone()
            if int(row[0] or 0) != int(material_id):
                print(f'[v288 verify] FAIL: PC.default_type_id 未指向 '
                      f'{MATERIAL_LINE_CODE}')
                ok = False
            if not row[1]:
                print('[v288 verify] FAIL: PC.number_sequence_id 未绑定')
                ok = False

        if _table_exists(conn, ASSIGNMENT_TABLE):
            if not header_id or not material_id:
                ok = False
            elif not conn.execute(
                    'SELECT 1 FROM line_type_assignments WHERE document_type_id=? '
                    'AND item_group_id IS NULL AND line_type_id=?',
                    (header_id, material_id)).fetchone():
                print(f'[v288 verify] FAIL: 缺 assignment {HEADER_TYPE_CODE}→'
                      f'{MATERIAL_LINE_CODE}')
                ok = False

    if _table_exists(conn, PARAM_TABLE):
        for code, _name, value_type, default_value, _desc in PARAMS:
            row = conn.execute(
                'SELECT domain, value_type, target_bo, default_value, status '
                'FROM control_parameter_defs WHERE code=?', (code,)).fetchone()
            if not row:
                print(f'[v288 verify] FAIL: 缺参数 {code}')
                ok = False
                continue
            if (row[0] or '') != DOMAIN:
                print(f'[v288 verify] FAIL: 参数 {code} domain 不符')
                ok = False
            if (row[1] or '') != value_type:
                print(f'[v288 verify] FAIL: 参数 {code} value_type 不符')
                ok = False
            if (row[2] or '') != SCOPE_BO:
                print(f'[v288 verify] FAIL: 参数 {code} target_bo 不符')
                ok = False
            if str(row[3] or '') != default_value:
                print(f'[v288 verify] FAIL: 参数 {code} default_value 不符')
                ok = False
            if (row[4] or '') != 'active':
                print(f'[v288 verify] FAIL: 参数 {code} 未启用')
                ok = False

    if ok:
        print('[v288 verify] OK')
    return ok


def rollback_conn(conn) -> bool:
    """在既有连接上回滚 v288（不 commit / 不 close）。"""
    try:
        if _table_exists(conn, ASSIGNMENT_TABLE):
            header_id = _type_id(conn, HEADER_TYPE_CODE, 'header')
            material_id = _type_id(conn, MATERIAL_LINE_CODE, 'line')
            if header_id and material_id:
                conn.execute(
                    'DELETE FROM line_type_assignments WHERE document_type_id=? '
                    'AND item_group_id IS NULL AND line_type_id=?',
                    (header_id, material_id))
        if _table_exists(conn, PARAM_TABLE):
            for code, _name, _vt, _dv, _desc in PARAMS:
                conn.execute(
                    'DELETE FROM control_parameter_defs WHERE code=?', (code,))
        if _table_exists(conn, 'number_sequences'):
            conn.execute(
                'DELETE FROM number_sequences WHERE code=?',
                (NUMBER_SEQUENCE[0],))
        print('[v288] 回滚完成（类型行保留）')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v288] 回滚失败: {e}')
        raise


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v288__purchase_contract_type_seed.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)
