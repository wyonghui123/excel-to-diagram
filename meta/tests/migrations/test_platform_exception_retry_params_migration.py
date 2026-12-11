# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库直接建表/插数，用文件声明豁免 raw-SQL 守卫。
"""v510：平台异常队列重试参数 + 合同红线阈值外置。

覆盖:
  · 三个参数定义与默认值/默认值行被播种；
  · 重复执行为 no-op（幂等），verify 仍为 True；
  · verify 能识别被改坏的默认值。
"""

import sqlite3

from meta.migrations import v510__platform_exception_retry_params as v510
from meta.tests.shared.schema_subset import create_tables

PARAM_CODES = tuple(item[0] for item in v510.PARAM_DEFS)


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        create_tables(conn, ['control_parameter_defs', 'control_parameter_values'])
        conn.commit()
    finally:
        conn.close()
    return db_path


def _params(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[0]: (row[1], row[2]) for row in conn.execute(
            'SELECT code, default_value, status FROM control_parameter_defs '
            'WHERE code IN (%s)' % ', '.join('?' for _ in PARAM_CODES),
            list(PARAM_CODES))}
    finally:
        conn.close()


def test_migrate_seeds_params_and_values(tmp_path):
    db_path = _make_db(tmp_path)
    assert v510.migrate(str(db_path)) is True

    seeded = _params(db_path)
    assert set(seeded) == set(PARAM_CODES)
    assert seeded['platform.exception.max_attempts'] == ('3', 'active')
    assert seeded['platform.exception.retry_batch_size'] == ('100', 'active')
    assert seeded['contract.redline.minor_max_ratio'] == ('0.1', 'active')

    conn = sqlite3.connect(str(db_path))
    try:
        value_count = conn.execute(
            'SELECT COUNT(*) FROM control_parameter_values').fetchone()[0]
    finally:
        conn.close()
    assert value_count == len(PARAM_CODES)
    assert v510.verify(str(db_path)) is True


def test_migrate_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)
    assert v510.migrate(str(db_path)) is True
    assert v510.migrate(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        def_count = conn.execute(
            'SELECT COUNT(*) FROM control_parameter_defs').fetchone()[0]
        value_count = conn.execute(
            'SELECT COUNT(*) FROM control_parameter_values').fetchone()[0]
    finally:
        conn.close()
    assert def_count == len(PARAM_CODES)
    assert value_count == len(PARAM_CODES)
    assert v510.verify(str(db_path)) is True


def test_verify_detects_changed_default(tmp_path):
    db_path = _make_db(tmp_path)
    assert v510.migrate(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "UPDATE control_parameter_defs SET default_value = '9' "
            'WHERE code = ?', ['platform.exception.max_attempts'])
        conn.commit()
    finally:
        conn.close()

    assert v510.verify(str(db_path)) is False