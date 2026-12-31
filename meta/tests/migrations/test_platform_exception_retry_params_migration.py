# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在用例级隔离库建参数表并造数，用文件声明豁免 raw-SQL 守卫。
"""v510：平台异常队列重试参数 + 合同红线阈值外置。

覆盖:
  · 三个参数定义与默认值/默认值行被播种；
  · 重复执行为 no-op（幂等），verify 仍为 True；
  · verify 能识别被改坏的默认值。
"""

from meta.migrations import v510__platform_exception_retry_params as v510
from meta.tests.shared.schema_subset import create_tables
from meta.tests.test_db_support import new_compat_conn

PARAM_CODES = tuple(item[0] for item in v510.PARAM_DEFS)


def _make_conn(tmp_path):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    create_tables(conn, ['control_parameter_defs', 'control_parameter_values'])
    conn.commit()
    return conn


def _params(conn):
    return {row[0]: (row[1], row[2]) for row in conn.execute(
        'SELECT code, default_value, status FROM control_parameter_defs '
        'WHERE code IN (%s)' % ', '.join('?' for _ in PARAM_CODES),
        list(PARAM_CODES))}


def _count(conn, table):
    return conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]


def test_migrate_seeds_params_and_values(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v510.migrate_conn(conn) == len(PARAM_CODES)
        conn.commit()
        seeded = _params(conn)
        assert set(seeded) == set(PARAM_CODES)
        assert seeded['platform.exception.max_attempts'] == ('3', 'active')
        assert seeded['platform.exception.retry_batch_size'] == ('100', 'active')
        assert seeded['contract.redline.minor_max_ratio'] == ('0.1', 'active')
        assert _count(conn, 'control_parameter_values') == len(PARAM_CODES)
        assert v510.verify_conn(conn) is True
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v510.migrate_conn(conn) == len(PARAM_CODES)
        assert v510.migrate_conn(conn) == 0
        conn.commit()
        assert _count(conn, 'control_parameter_defs') == len(PARAM_CODES)
        assert _count(conn, 'control_parameter_values') == len(PARAM_CODES)
        assert v510.verify_conn(conn) is True
    finally:
        conn.close()


def test_verify_detects_changed_default(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v510.migrate_conn(conn) == len(PARAM_CODES)
        conn.commit()
        conn.execute(
            "UPDATE control_parameter_defs SET default_value = '9' "
            'WHERE code = ?', ['platform.exception.max_attempts'])
        conn.commit()
        assert v510.verify_conn(conn) is False
    finally:
        conn.close()
