# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移以数据种子方式补齐抽样策略 UD 枚举与控制参数（零 DDL）。
"""v638 — 质量抽样策略种子（P2-1 / T-Q8 P2-A）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §11.3 P2-A
范围（零 DDL，数据行对齐，可重复执行）:
  1. 新增 UD 枚举 quality_sampling_method（full / fixed / percentage / aql），
     YAML inspection_plan / inspection_plan_line / inspection 的 sampling_method 绑定；
  2. 播种 8 个控制参数 defs/values（全局默认值唯一来源，服务只读注册表）：
     · quality.sampling.enabled_methods          默认 full,fixed,percentage（P2-B 追加 aql）
     · quality.sampling.default_method           默认 full
     · quality.sampling.default_sample_size      默认 1（fixed 回退）
     · quality.sampling.default_sample_qty_per_unit 默认 1
     · quality.sampling.default_percentage       默认 10
     · quality.sampling.over_lot_policy          默认 clamp（clamp|reject）
     · quality.sampling.allowed_inspection_types 默认 receiving,inventory,production
     · quality.sampling.disallowed_type_policy   默认 force_full（force_full|reject）

回滚（rollback）：删除本迁移播种的 8 个参数 defs/values 与枚举类型/值。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meta.core.tenancy import DEFAULT_TENANT_ID

SAMPLING_METHOD_ENUM = 'quality_sampling_method'

ENUM_TYPES: Tuple[Dict[str, Any], ...] = (
    {
        'id': SAMPLING_METHOD_ENUM,
        'name': '抽样方式',
        'description': '质量检验抽样方式（P2-A 启用 full/fixed/percentage；aql 为 P2-B 预留）',
        'values': (
            ('full', '全检', 'Full'),
            ('fixed', '固定样本', 'Fixed'),
            ('percentage', '百分比', 'Percentage'),
            ('aql', 'AQL', 'AQL'),
        ),
    },
)

#: (code, name, value_type, enum_type_id, default_value, description)
PARAM_DEFS: Tuple[Tuple[str, str, str, Optional[str], str, str], ...] = (
    ('quality.sampling.enabled_methods', '启用的抽样方式', 'string', None,
     'full,fixed,percentage',
     '逗号分隔；取值须属于 quality_sampling_method 枚举；不在集合内的方法报 QUALITY_SAMPLING_NOT_SUPPORTED'),
    ('quality.sampling.default_method', '默认抽样方式', 'enum', SAMPLING_METHOD_ENUM,
     'full', '计划头/行未指定抽样方式时的默认值'),
    ('quality.sampling.default_sample_size', '默认固定样本量', 'int', None, '1',
     'fixed 未指定 sample_size 时的回退值（正整数）'),
    ('quality.sampling.default_sample_qty_per_unit', '默认单位样本量', 'decimal', None,
     '1', '每个抽样单元耗用的物料数量默认值（>0）'),
    ('quality.sampling.default_percentage', '默认抽样比例', 'decimal', None, '10',
     'percentage 未指定比例时的回退值（0<pct<=100）'),
    ('quality.sampling.over_lot_policy', '超批量抽样策略', 'string', None, 'clamp',
     '抽样单元数超过批量时的策略：clamp（夹紧到批量）| reject（报错）'),
    ('quality.sampling.allowed_inspection_types', '允许抽样的检验类型', 'string', None,
     'receiving,inventory,production',
     '逗号分隔白名单，取值须属于 quality_inspection_type 枚举值域'),
    ('quality.sampling.disallowed_type_policy', '不允许类型时的策略', 'string', None,
     'force_full', '检验类型不在白名单时：force_full（强制全检）| reject（报错）'),
)

_REQUIRED_TABLES = (
    'enum_types', 'enum_values',
    'control_parameter_defs', 'control_parameter_values',
)


def requires_tables() -> list:
    return list(_REQUIRED_TABLES)


def prerequisites() -> list:
    return ['v344__quality_inspection_seed.py']


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat(' ')


def _table_exists(conn, table: str) -> bool:
    checker = getattr(conn, 'schema_has_table', None)
    if callable(checker):
        return bool(checker(table))
    from meta.migrations._migration_schema import has_table
    return has_table(conn, table)


def _table_columns(conn, table: str) -> set:
    try:
        checker = getattr(conn, 'schema_table_columns', None)
        if callable(checker):
            return set(checker(table))
        from meta.migrations._migration_schema import table_columns
        return set(table_columns(conn, table))
    except Exception:  # noqa: BLE001
        return set()


def _rows(conn, sql: str, params: Sequence[Any] = ()) -> List[tuple]:
    cur = conn.execute(sql, tuple(params))
    return list(cur.fetchall() or [])


def _one(conn, sql: str, params: Sequence[Any] = ()) -> Optional[tuple]:
    rows = _rows(conn, sql, params)
    return rows[0] if rows else None


def _seed_enums(conn) -> None:
    for item in ENUM_TYPES:
        type_id = item['id']
        if not _one(conn, 'SELECT 1 FROM enum_types WHERE id=?', (type_id,)):
            conn.execute(
                "INSERT INTO enum_types (id, name, category, mutability, "
                "dimension_schema, description, created_at) "
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, ?)",
                (type_id, item['name'], item['description'], _now()))
        for sort_order, (code, label, name_en) in enumerate(item['values'], start=1):
            if _one(conn, 'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (type_id, code)):
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                'sort_order, is_active, is_system, created_at) '
                'VALUES (?, ?, ?, ?, ?, 1, 0, ?)',
                (type_id, code, label, name_en, sort_order, _now()))


def _seed_params(conn) -> int:
    def_cols = _table_columns(conn, 'control_parameter_defs')
    val_cols = _table_columns(conn, 'control_parameter_values')
    has_tenant_def = 'tenant_id' in def_cols
    has_tenant_val = 'tenant_id' in val_cols
    inserted = 0
    for code, name, value_type, enum_type_id, default_value, desc in PARAM_DEFS:
        if has_tenant_def:
            row = _one(conn,
                       'SELECT id FROM control_parameter_defs WHERE tenant_id=? AND code=?',
                       (DEFAULT_TENANT_ID, code))
        else:
            row = _one(conn, 'SELECT id FROM control_parameter_defs WHERE code=?', (code,))
        if row:
            # 已存在：不覆盖运维已调整的默认值/元信息（幂等只补缺）
            param_id = int(row[0])
        else:
            payload = {
                'code': code, 'name': name, 'domain': 'inventory',
                'value_type': value_type, 'enum_type_id': enum_type_id,
                'default_value': default_value, 'description': desc,
                'status': 'active', 'created_at': _now(),
            }
            if has_tenant_def:
                payload['tenant_id'] = DEFAULT_TENANT_ID
            keys = [k for k in payload if k in def_cols]
            conn.execute(
                'INSERT INTO control_parameter_defs (%s) VALUES (%s)'
                % (', '.join(keys), ', '.join('?' for _ in keys)),
                [payload[k] for k in keys])
            row = _one(conn, 'SELECT id FROM control_parameter_defs WHERE code=?',
                       (code,))
            param_id = int(row[0])
            inserted += 1

        value_row = _one(
            conn,
            'SELECT id FROM control_parameter_values WHERE control_parameter_id=? '
            'AND org_id IS NULL AND document_type_id IS NULL '
            'AND line_type_id IS NULL AND item_group_id IS NULL',
            (param_id,))
        if value_row:
            # 已存在全局值行：保留运维配置，不重复写入
            continue
        vp = {
            'control_parameter_id': param_id,
            'org_id': None, 'document_type_id': None,
            'line_type_id': None, 'item_group_id': None,
            'specificity_rank': 100, 'value': default_value,
            'status': 'active', 'created_at': _now(),
        }
        if has_tenant_val:
            vp['tenant_id'] = DEFAULT_TENANT_ID
        vkeys = [k for k in vp if k in val_cols]
        conn.execute(
            'INSERT INTO control_parameter_values (%s) VALUES (%s)'
            % (', '.join(vkeys), ', '.join('?' for _ in vkeys)),
            [vp[k] for k in vkeys])
    return inserted


def _apply(conn) -> Dict[str, Any]:
    missing = [t for t in _REQUIRED_TABLES if not _table_exists(conn, t)]
    if missing:
        raise RuntimeError('缺少前置表: %s' % ', '.join(missing))
    _seed_enums(conn)
    inserted = _seed_params(conn)
    return {'enum_types': len(ENUM_TYPES), 'params': len(PARAM_DEFS),
            'inserted_params': inserted}


def migrate_conn(conn) -> bool:
    """在已打开连接上播种（事务由调用方控制）。"""
    result = _apply(conn)
    print('[v638] 完成: 枚举=%d 参数=%d（新增 %d）'
          % (result['enum_types'], result['params'], result['inserted_params']))
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v638] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        migrate_conn(conn)
        conn.commit()
        return True
    except Exception as error:
        conn.rollback()
        print('[v638] 失败: %s' % error)
        raise
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    return _verify_conn(conn)


def _verify_conn(conn) -> bool:
    problems: List[str] = []
    for table in _REQUIRED_TABLES:
        if not _table_exists(conn, table):
            problems.append('缺表 %s' % table)
    if problems:
        print('[v638 verify] FAIL: %s' % '; '.join(problems))
        return False
    for item in ENUM_TYPES:
        type_id = item['id']
        if not _one(conn, 'SELECT 1 FROM enum_types WHERE id=?', (type_id,)):
            problems.append('缺枚举类型 %s' % type_id)
            continue
        codes = {str(row[0]) for row in _rows(
            conn, 'SELECT code FROM enum_values WHERE enum_type_id=?', (type_id,))}
        expected = {value[0] for value in item['values']}
        if not expected <= codes:
            problems.append('%s 缺枚举值 %s' % (type_id, sorted(expected - codes)))
    for code, _name, _vtype, _enum_id, default_value, _desc in PARAM_DEFS:
        row = _one(conn,
                   'SELECT id, default_value, status FROM control_parameter_defs '
                   'WHERE code=?', (code,))
        if not row:
            problems.append('缺参数定义 %s' % code)
            continue
        if str(row[1]) != default_value or row[2] != 'active':
            problems.append('参数默认值/状态不符 %s -> %s/%s'
                            % (code, row[1], row[2]))
        value_row = _one(
            conn,
            'SELECT value, status FROM control_parameter_values '
            'WHERE control_parameter_id=? AND org_id IS NULL '
            'AND document_type_id IS NULL AND line_type_id IS NULL '
            'AND item_group_id IS NULL',
            (int(row[0]),))
        if not value_row:
            problems.append('缺参数全局取值 %s' % code)
        elif str(value_row[0]) != default_value or value_row[1] != 'active':
            problems.append('参数取值不符 %s -> %s/%s'
                            % (code, value_row[0], value_row[1]))
    if problems:
        print('[v638 verify] FAIL: %s' % '; '.join(problems))
        return False
    print('[v638 verify] PASS')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v638 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path))
    try:
        return _verify_conn(conn)
    finally:
        conn.close()


def _rollback_conn(conn) -> None:
    for code, *_rest in PARAM_DEFS:
        row = _one(conn, 'SELECT id FROM control_parameter_defs WHERE code=?', (code,))
        if not row:
            continue
        param_id = int(row[0])
        conn.execute('DELETE FROM control_parameter_values WHERE control_parameter_id=?',
                     (param_id,))
        conn.execute('DELETE FROM control_parameter_defs WHERE id=?', (param_id,))
    for item in ENUM_TYPES:
        type_id = item['id']
        conn.execute('DELETE FROM enum_values WHERE enum_type_id=?', (type_id,))
        conn.execute('DELETE FROM enum_types WHERE id=?', (type_id,))


def rollback_conn(conn) -> bool:
    """在已打开连接上回滚（事务由调用方控制）。"""
    _rollback_conn(conn)
    print('[v638 rollback] 完成（删除抽样枚举与 8 个控制参数）')
    return True


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        rollback_conn(conn)
        conn.commit()
        return True
    except Exception as error:
        conn.rollback()
        print('[v638 rollback] 失败: %s' % error)
        return False
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    try:
        _apply(conn)
        return True
    except Exception as error:
        print('[v638 pg] 失败: %s' % error)
        return False


downgrade = rollback
