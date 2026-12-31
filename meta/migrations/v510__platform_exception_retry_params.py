# -*- coding: utf-8 -*-
"""v510 —— 平台异常队列重试参数外置。

背景：
  `meta/core/exception_queue.py` 原把 `MAX_ATTEMPTS = 3` 与批量 100 写死在代码里
  （P3 分层下沉时遗留），运维调整重试策略必须改代码发版。本迁移只播种两个
  控制参数，代码侧保留兜底值（缺表/缺参数时行为不变）：

  · platform.exception.max_attempts    重试上限，默认 3
  · platform.exception.retry_batch_size 单次扫描批量，默认 100

逻辑：
  · control_parameter_defs 按 (tenant_id, code) 判存：存在则 UPDATE 名称/默认值，
    不存在则 INSERT；
  · control_parameter_values 同步写入 org 级默认值（specificity_rank=100），
    缺失时补；
  · 表不存在则跳过（空库/裁剪库不报错）。

幂等: 全部按业务键判存，重复执行为 no-op。
"""
import sqlite3
from pathlib import Path

from meta.core.tenancy import DEFAULT_TENANT_ID

MIGRATION_NAME = 'v510__platform_exception_retry_params'

PARAM_DEFS = (
    ('platform.exception.max_attempts', '异常队列重试上限', 'platform', 'int',
     '3', '单条异常最多重试次数，耗尽置 gave_up；<=0 时回退代码兜底值'),
    ('platform.exception.retry_batch_size', '异常队列单次扫描批量', 'platform', 'int',
     '100', '重试 worker 每轮扫描的未决行上限；<=0 时回退代码兜底值'),
    ('contract.redline.minor_max_ratio', '战略合同红线 minor 上限', 'platform',
     'decimal', '0.1', '条款变更比例 <= 该值判 minor，否则 major；取值区间 (0, 1]'),
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    from meta.migrations._migration_schema import has_table
    return has_table(conn, name)


def _seed_parameters(conn: sqlite3.Connection) -> int:
    if not _table_exists(conn, 'control_parameter_defs'):
        print('  - [SKIP] control_parameter_defs 不存在')
        return 0
    inserted = 0
    for code, name, domain, value_type, default_value, desc in PARAM_DEFS:
        row = conn.execute(
            'SELECT id FROM control_parameter_defs WHERE tenant_id = ? AND code = ?',
            (DEFAULT_TENANT_ID, code)).fetchone()
        if row:
            conn.execute(
                'UPDATE control_parameter_defs SET name = ?, domain = ?, '
                'value_type = ?, default_value = ?, description = ?, status = ? '
                'WHERE id = ?',
                (name, domain, value_type, default_value, desc, 'active', row[0]))
            param_id = row[0]
        else:
            cur = conn.execute(
                'INSERT INTO control_parameter_defs '
                '(tenant_id, code, name, domain, value_type, target_bo, '
                ' default_value, status, description, created_at) '
                "VALUES (?, ?, ?, ?, ?, NULL, ?, 'active', ?, datetime('now'))",
                (DEFAULT_TENANT_ID, code, name, domain, value_type,
                 default_value, desc))
            param_id = cur.lastrowid
            print('  + INSERT param def {0}'.format(code))
            inserted += 1
        if _table_exists(conn, 'control_parameter_values'):
            if not conn.execute(
                    'SELECT 1 FROM control_parameter_values '
                    'WHERE control_parameter_id = ? AND org_id IS NULL '
                    'AND specificity_rank = 100',
                    (param_id,)).fetchone():
                conn.execute(
                    'INSERT INTO control_parameter_values '
                    '(control_parameter_id, org_id, document_type_id, '
                    ' line_type_id, item_group_id, specificity_rank, value, '
                    ' status, created_at) '
                    "VALUES (?, NULL, NULL, NULL, NULL, 100, ?, 'active', "
                    "datetime('now'))",
                    (param_id, default_value))
    return inserted


def migrate_conn(conn) -> int:
    return _seed_parameters(conn)


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v510] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        print('[v510] 开始: 平台异常队列重试参数外置')
        conn.execute('BEGIN')
        inserted = migrate_conn(conn)
        conn.commit()
        print('[v510] 完成: 新增参数定义 %d 条' % inserted)
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn) -> bool:
    if not _table_exists(conn, 'control_parameter_defs'):
        print('[v510 verify] [SKIP] control_parameter_defs 不存在')
        return True
    missing = []
    for code, _name, _domain, _vtype, default_value, _desc in PARAM_DEFS:
        row = conn.execute(
            'SELECT default_value, status FROM control_parameter_defs '
            'WHERE tenant_id = ? AND code = ?',
            (DEFAULT_TENANT_ID, code)).fetchone()
        if not row:
            missing.append(code)
            print('[v510 verify] FAIL: 参数缺失 %s' % code)
        elif str(row[0]) != default_value or row[1] != 'active':
            print('[v510 verify] FAIL: 参数默认值/状态不符 %s -> %s/%s'
                  % (code, row[0], row[1]))
            return False
    return not missing


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v510 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()