# -*- coding: utf-8 -*-
"""v617：TM 运价主数据补齐（RT_MIN_FREIGHT + PRICE_TRANSPORT / PRICE_MIN_FREIGHT）。

依据：docs/specs/spec-tm-masterdata-followup-2026-12-18.md MD-T5
单一事实源：meta/seeds/pricing.yaml（迁移按 code 读取该声明，不重复抄值）

幂等：按 code 先查后插；已存在跳过不覆盖。
回滚：仅删未被子表引用（rate_records / pricing_determinations）的本迁移行。
"""
import json
import sqlite3
import sys
from pathlib import Path

import yaml

from meta.migrations._migration_schema import (
    has_table,
    table_columns,
    sqlite_ddl_with_autoincrement,  # noqa: F401 - 保持迁移契约导入
)

MIGRATION_NAME = 'v652__tm_pricing_masterdata_seeds'
MARKER = 'migration:v617'

RATE_TYPE_CODE = 'RT_MIN_FREIGHT'
PROCEDURE_CODES = ('PRICE_TRANSPORT', 'PRICE_MIN_FREIGHT')
STEPS_BY_CODE = {
    'PRICE_TRANSPORT': [
        (10, 'formula', 'RT_FREIGHT', {'expr': 'lookup_amount'}, '基本运费'),
        (20, 'formula', 'RT_FUEL', {'expr': 'lookup_amount'}, '燃油附加费'),
        (30, 'formula', 'RT_WAITING', {'expr': 'lookup_amount'}, '等候费'),
        (40, 'formula', 'RT_LIFTING', {'expr': 'lookup_amount'}, '装卸费'),
        (50, 'formula', 'RT_ACCESSORIAL', {'expr': 'lookup_amount'}, '其他附加费'),
        (90, 'round', None, {'mode': 'round', 'digits': 2}, '按两位小数取整'),
    ],
    'PRICE_MIN_FREIGHT': [
        (10, 'formula', RATE_TYPE_CODE, {'expr': 'lookup_amount'}, '最低收费金额'),
        (20, 'round', None, {'mode': 'round', 'digits': 2}, '按两位小数取整'),
    ],
}


def _now() -> str:
    return '2026-12-18 00:00:00'


def _seed_declaration():
    path = Path(__file__).resolve().parents[1] / 'seeds' / 'pricing.yaml'
    data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    return (data.get('records') or {})


def _code_id(conn, table: str, code: str):
    if not has_table(conn, table):
        return None
    row = conn.execute(
        'SELECT id FROM %s WHERE code = ?' % table, (code,)).fetchone()
    return row[0] if row else None


def _insert_filtered(conn, table: str, values: dict) -> None:
    cols = set(table_columns(conn, table))
    keys = [key for key in values if key in cols]
    conn.execute(
        'INSERT INTO %s (%s) VALUES (%s)'
        % (table, ', '.join(keys), ', '.join('?' for _ in keys)),
        [values[key] for key in keys])


def migrate_conn(conn: sqlite3.Connection) -> bool:
    records = _seed_declaration()
    now = _now()

    # 1) RT_MIN_FREIGHT
    if has_table(conn, 'rate_types'):
        if _code_id(conn, 'rate_types', RATE_TYPE_CODE):
            print('  - [SKIP] rate_type %s 已存在' % RATE_TYPE_CODE)
        else:
            decl = None
            for item in records.get('rate_type') or []:
                if item.get('code') == RATE_TYPE_CODE:
                    decl = item
                    break
            if decl is None:
                raise ValueError('pricing.yaml 缺少 rate_type %s' % RATE_TYPE_CODE)
            seq = (decl.get('lookup_sequence') or {}).get('code')
            seq_id = _code_id(conn, 'lookup_sequences', seq) if seq else None
            values = {
                'code': decl['code'],
                'name': decl.get('name'),
                'rate_class': decl.get('rate_class'),
                'calc_type': decl.get('calc_type'),
                'rate_source': decl.get('rate_source'),
                'sign': decl.get('sign', '+'),
                'rounding': decl.get('rounding', 'round'),
                'numeric_field': decl.get('numeric_field'),
                'display_scale': decl.get('display_scale'),
                'manual_allowed': 1 if decl.get('manual_allowed') else 0,
                'mandatory': 1 if decl.get('mandatory') else 0,
                'statistical': 1 if decl.get('statistical') else 0,
                'lookup_sequence_id': seq_id,
                'description': decl.get('description'),
                'created_at': now,
                'updated_at': now,
            }
            _insert_filtered(conn, 'rate_types', values)
            print('  - [NEW] rate_type %s' % RATE_TYPE_CODE)
    else:
        print('  - [SKIP] 缺表 rate_types')

    # 2) calc_procedures + steps
    if has_table(conn, 'calc_procedures'):
        decls = {item.get('code'): item
                 for item in records.get('calc_procedure') or []}
        for code in PROCEDURE_CODES:
            if _code_id(conn, 'calc_procedures', code):
                print('  - [SKIP] calc_procedure %s 已存在' % code)
                continue
            decl = decls.get(code) or {}
            values = {
                'code': code,
                'name': decl.get('name') or code,
                'procedure_type': decl.get('procedure_type', 'pricing'),
                'result_semantic': decl.get('result_semantic', 'price'),
                'currency': decl.get('currency'),
                'subtotal_keys': json.dumps(decl.get('subtotal_keys') or []),
                'description': decl.get('description'),
                'created_at': now,
                'updated_at': now,
            }
            _insert_filtered(conn, 'calc_procedures', values)
            print('  - [NEW] calc_procedure %s' % code)
        if has_table(conn, 'calc_procedure_steps'):
            for code in PROCEDURE_CODES:
                procedure_id = _code_id(conn, 'calc_procedures', code)
                if not procedure_id:
                    continue
                for seq, element_type, rate_code, params, desc in STEPS_BY_CODE[code]:
                    exists = conn.execute(
                        'SELECT 1 FROM calc_procedure_steps '
                        'WHERE calc_procedure_id = ? AND seq = ?',
                        (procedure_id, seq)).fetchone()
                    if exists:
                        print('  - [SKIP] step %s/%s 已存在' % (code, seq))
                        continue
                    rate_type_id = (_code_id(conn, 'rate_types', rate_code)
                                    if rate_code else None)
                    step_values = {
                        'calc_procedure_id': procedure_id,
                        'seq': seq,
                        'element_type': element_type,
                        'rate_type_id': rate_type_id,
                        'condition': None,
                        'params': json.dumps(params),
                        'rolling': 0,
                        'base_step': None,
                        'subtotal_key': None,
                        'description': desc,
                        'created_at': now,
                        'updated_at': now,
                    }
                    _insert_filtered(conn, 'calc_procedure_steps', step_values)
                    print('  - [NEW] step %s/%s' % (code, seq))
                    if rate_code and rate_type_id is None:
                        print('  - [WARN] 步骤引用 rate_type %s 不存在（留空）'
                              % rate_code)
        else:
            print('  - [SKIP] 缺表 calc_procedure_steps')
    else:
        print('  - [SKIP] 缺表 calc_procedures')
    return True


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v617] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v617] 开始: TM 运价主数据种子')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v617] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn: sqlite3.Connection) -> bool:
    problems = []
    if not has_table(conn, 'rate_types'):
        problems.append('缺表 rate_types')
    else:
        rt_id = _code_id(conn, 'rate_types', RATE_TYPE_CODE)
        if not rt_id:
            problems.append('缺 rate_type %s' % RATE_TYPE_CODE)
        else:
            cols = set(table_columns(conn, 'rate_types'))
            if 'lower_limit' in cols and 'upper_limit' in cols:
                row = conn.execute(
                    'SELECT lower_limit, upper_limit FROM rate_types WHERE id = ?',
                    (rt_id,)).fetchone()
                if row and (row[0] is not None or row[1] is not None):
                    problems.append('%s lower_limit/upper_limit 必须为空'
                                    % RATE_TYPE_CODE)
            if has_table(conn, 'lookup_sequences'):
                seq_id = _code_id(conn, 'lookup_sequences', 'LK_TRANSPORT')
                row = conn.execute(
                    'SELECT lookup_sequence_id FROM rate_types WHERE id = ?',
                    (rt_id,)).fetchone()
                if seq_id and (not row or row[0] != seq_id):
                    problems.append('%s lookup_sequence 应为 LK_TRANSPORT'
                                    % RATE_TYPE_CODE)
    for code in PROCEDURE_CODES:
        if not has_table(conn, 'calc_procedures') \
                or not _code_id(conn, 'calc_procedures', code):
            problems.append('缺 calc_procedure %s' % code)
            continue
        if not has_table(conn, 'calc_procedure_steps'):
            problems.append('缺表 calc_procedure_steps')
            continue
        procedure_id = _code_id(conn, 'calc_procedures', code)
        steps = conn.execute(
            'SELECT s.seq, s.element_type, rt.code, s.params '
            'FROM calc_procedure_steps s '
            'LEFT JOIN rate_types rt ON rt.id = s.rate_type_id '
            'WHERE s.calc_procedure_id = ? ORDER BY s.seq',
            (procedure_id,)).fetchall()
        expected = STEPS_BY_CODE[code]
        if [row[0] for row in steps] != [item[0] for item in expected]:
            problems.append('%s 步骤顺序不符' % code)
            continue
        for row, item in zip(steps, expected):
            seq, element_type, rt_code, raw_params = row
            _, exp_element, exp_rt, exp_params, _ = item
            if element_type != exp_element:
                problems.append('%s/%s element_type 不符' % (code, seq))
            if exp_rt and rt_code != exp_rt:
                problems.append('%s/%s rate_type=%r != %s'
                                % (code, seq, rt_code, exp_rt))
            try:
                params = json.loads(raw_params or '{}')
            except Exception:  # noqa: BLE001
                params = {}
            if params != exp_params:
                problems.append('%s/%s params 不符' % (code, seq))
    if problems:
        print('[v617 verify] FAIL: ' + '；'.join(problems[:8]))
        return False
    print('[v617 verify] OK: RT_MIN_FREIGHT 与运输定价过程')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def _rollback_conn(conn: sqlite3.Connection) -> bool:
    for code in PROCEDURE_CODES:
        procedure_id = _code_id(conn, 'calc_procedures', code)
        if not procedure_id:
            continue
        referenced = False
        if has_table(conn, 'pricing_determinations'):
            cols = set(table_columns(conn, 'pricing_determinations'))
            if 'calc_procedure_id' in cols:
                referenced = bool(conn.execute(
                    'SELECT 1 FROM pricing_determinations '
                    'WHERE calc_procedure_id = ? LIMIT 1', (procedure_id,)).fetchone())
        if referenced:
            print('  - [KEEP] %s 被定价确定规则引用' % code)
            continue
        if has_table(conn, 'calc_procedure_steps'):
            conn.execute(
                'DELETE FROM calc_procedure_steps WHERE calc_procedure_id = ?',
                (procedure_id,))
        conn.execute('DELETE FROM calc_procedures WHERE id = ?', (procedure_id,))
        print('  - [DEL] calc_procedure %s' % code)

    rt_id = _code_id(conn, 'rate_types', RATE_TYPE_CODE)
    if rt_id:
        referenced = False
        if has_table(conn, 'rate_records'):
            cols = set(table_columns(conn, 'rate_records'))
            if 'rate_type_id' in cols:
                referenced = bool(conn.execute(
                    'SELECT 1 FROM rate_records WHERE rate_type_id = ? LIMIT 1',
                    (rt_id,)).fetchone())
        if has_table(conn, 'calc_procedure_steps'):
            cols = set(table_columns(conn, 'calc_procedure_steps'))
            if 'rate_type_id' in cols:
                referenced = referenced or bool(conn.execute(
                    'SELECT 1 FROM calc_procedure_steps WHERE rate_type_id = ? '
                    'LIMIT 1', (rt_id,)).fetchone())
        if referenced:
            print('  - [KEEP] %s 仍被引用' % RATE_TYPE_CODE)
        else:
            conn.execute('DELETE FROM rate_types WHERE id = ?', (rt_id,))
            print('  - [DEL] rate_type %s' % RATE_TYPE_CODE)
    return True


def rollback(target) -> bool:
    conn = None
    close_after = False
    if isinstance(target, sqlite3.Connection):
        conn = target
    else:
        path = Path(target)
        if not path.exists():
            print('[v617 rollback] DB 不存在')
            return False
        conn = sqlite3.connect(str(path), timeout=60)
        close_after = True
    try:
        print('[v617] 开始回滚: TM 运价主数据种子')
        if close_after:
            conn.execute('BEGIN IMMEDIATE')
        _rollback_conn(conn)
        if close_after:
            conn.commit()
        print('[v617 rollback] 完成')
        return True
    except Exception:
        if conn is not None and close_after:
            conn.rollback()
        raise
    finally:
        if close_after and conn is not None:
            conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)


if __name__ == '__main__':  # coverage: no cover
    if len(sys.argv) >= 2:
        print(migrate(sys.argv[1]))
