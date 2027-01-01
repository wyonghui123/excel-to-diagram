# ALLOW_RAW_SQL: 迁移兼容 SQLite/PG 连接，sqlite_master / datetime('now') 由兼容层翻译
"""v470 — PII 揭示策略控制参数（P2-②）

依据:
  docs/specs/spec-pii-metadata-driven-targets-2026-12-08.md §8.2

播种 2 个全局零维整数参数（编码按元模型 pattern ``^[a-z][a-z0-9_]*$``，
规格中的点号写法映射为下划线）:
  · pii_reveal_rate_limit_per_hour  揭示限流（次/小时），默认 60，范围 1–600
  · pii_reveal_grant_ttl_seconds    L4 一次性授权有效期（秒），默认 300，范围 60–3600

默认值唯一真源 = 本迁移写入的 ``default_value``；代码只声明参数码与合法范围，
不保留同名常量。定义缺失时调用方 fail-closed（503 PII_POLICY_UNAVAILABLE），
不做无上限放行。

幂等:
  定义按 code 判存在；已存在则刷新名称 / 值类型 / 默认值 / 说明，不重置 status。

回滚:
  删除本迁移创建的 2 条定义（仅当该定义下无取值）。
"""
import sqlite3
from pathlib import Path

from meta.core.pii_access_audit import RATE_LIMIT_BOUNDS, RATE_LIMIT_PARAM
from meta.core.pii_reveal_grant import GRANT_TTL_BOUNDS, GRANT_TTL_PARAM

#: 参数定义（code, name, value_type, default_value, description）
PARAM_DEFS = (
    (RATE_LIMIT_PARAM, 'PII 揭示限流阈值（次/小时）', 'int', '60',
     '每个用户每小时允许的揭示次数，取值 %d–%d；默认 60'
     % RATE_LIMIT_BOUNDS),
    (GRANT_TTL_PARAM, 'PII 一次性授权有效期（秒）', 'int', '300',
     'L4 揭示授权自签发起有效的秒数，取值 %d–%d；默认 300'
     % GRANT_TTL_BOUNDS),
)

DOMAIN = 'platform'


def _table_exists(conn, name):
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _param_id(conn, code):
    row = conn.execute(
        'SELECT id FROM control_parameter_defs WHERE code = ?', (code,)
    ).fetchone()
    return row[0] if row else None


def migrate_conn(conn) -> bool:
    try:
        print('[v470] 开始: PII 揭示策略控制参数')
        if not _table_exists(conn, 'control_parameter_defs'):
            print('[v470] 缺少 control_parameter_defs，跳过')
            return False

        for code, name, value_type, default_value, desc in PARAM_DEFS:
            if _param_id(conn, code):
                conn.execute(
                    'UPDATE control_parameter_defs SET name = ?, domain = ?, '
                    'value_type = ?, default_value = ?, description = ?, status = ? '
                    'WHERE code = ?',
                    (name, DOMAIN, value_type, default_value, desc, 'active', code))
                print('  ~ UPDATE def %s' % code)
            else:
                conn.execute(
                    'INSERT INTO control_parameter_defs '
                    '(code, name, domain, value_type, target_bo, default_value, '
                    ' status, description, created_at) '
                    "VALUES (?, ?, ?, ?, NULL, ?, 'active', ?, datetime('now'))",
                    (code, name, DOMAIN, value_type, default_value, desc))
                print('  + INSERT def %s' % code)

        conn.commit()
        print('[v470] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print('[v470] migrate 失败: %s' % e)
        raise


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v470] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    missing = [code for code, *_ in PARAM_DEFS if not _param_id(conn, code)]
    if missing:
        print('[v470 verify] FAIL: 定义缺失 %s' % missing)
        return False
    print('[v470 verify] OK: 2 条 PII 策略参数定义已就位')
    return True


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v470 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v470 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        for code, *_ in PARAM_DEFS:
            param_id = _param_id(conn, code)
            if not param_id:
                continue
            remain = conn.execute(
                'SELECT COUNT(*) FROM control_parameter_values '
                'WHERE control_parameter_id = ?', (param_id,)).fetchone()[0]
            if remain:
                print('  ! 定义 %s 仍有 %s 条取值，保留' % (code, remain))
                continue
            conn.execute('DELETE FROM control_parameter_defs WHERE id = ?', (param_id,))
            print('  - DELETE def %s' % code)
        conn.commit()
        print('[v470 rollback] 完成')
        return True
    finally:
        conn.close()