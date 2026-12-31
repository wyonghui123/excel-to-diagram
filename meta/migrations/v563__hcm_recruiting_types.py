# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 类型定义播种迁移按平台既有口径（v176 等）直写 type_definitions。
"""v563 —— HCM 招聘 ATS（B2）4 个单头类型定义 + 编号序列挂接。

背景：
  v558 已播种 4 条编号序列（RQ/CD/JA/OF），但编号序列必须挂在 type_definitions
  的 header 类型上才会被 DocumentNumberService 引擎通道使用；缺这一步时取号只能
  走 fallback（`<PREFIX>-YYYYMM-####`），bo_completeness 也会报「序列未挂接头类型」。

  本迁移补齐 4 条 header 类型并挂接序列：

    recruiting_requisition → RQ_STD (RQ)
    candidate              → CD_STD (CD)
    job_application        → JA_STD (JA)
    offer                  → OF_STD (OF)

边界：
  · 只建 header 类型（7 个对象均无行类型），is_default=1；
  · 幂等：按 (scope_bo, level, code) 判重；序列不存在时挂接失败并回滚；
  · 回滚：仅删本迁移新增的 4 行（先解挂再删）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v563__hcm_recruiting_types'

TYPE_TABLE = 'type_definitions'
SEQ_TABLE = 'number_sequences'

TYPES = (
    ('RQ_STD', '招聘需求单', 'recruiting_requisition', 'RQ'),
    ('CD_STD', '候选人档案', 'candidate', 'CD'),
    ('JA_STD', '求职申请单', 'job_application', 'JA'),
    ('OF_STD', 'Offer 单', 'offer', 'OF'),
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def _seq_id(conn, code):
    row = conn.execute('SELECT id FROM %s WHERE code=?' % SEQ_TABLE, [code]).fetchone()
    return row[0] if row else None


def _type_id(conn, scope_bo, code):
    row = conn.execute(
        'SELECT id FROM %s WHERE scope_bo=? AND level=? AND code=?' % TYPE_TABLE,
        [scope_bo, 'header', code]).fetchone()
    return row[0] if row else None


def migrate_conn(conn):
    print('[v563] 开始: 招聘 ATS 单头类型 + 编号挂接')
    conn.execute('BEGIN')
    try:
        if not _has_table(conn, TYPE_TABLE):
            print('[v563] [SKIP] type_definitions 不存在')
            conn.commit()
            return True
        created = linked = 0
        for code, name, scope_bo, seq_code in TYPES:
            seq_id = _seq_id(conn, seq_code)
            if seq_id is None:
                raise RuntimeError('编号序列缺失：%s（请先执行 v558）' % seq_code)
            type_id = _type_id(conn, scope_bo, code)
            if type_id is None:
                conn.execute(
                    'INSERT INTO %s (code, name, scope_bo, level, is_default, '
                    'number_sequence_id, document_category) '
                    "VALUES (?, ?, ?, 'header', 1, ?, 'standard')" % TYPE_TABLE,
                    [code, name, scope_bo, seq_id])
                created += 1
                print('[v563] [NEW] %s → %s/%s（%s）'
                      % (code, scope_bo, name, seq_code))
            else:
                conn.execute(
                    'UPDATE %s SET number_sequence_id=? WHERE id=?' % TYPE_TABLE,
                    [seq_id, type_id])
                linked += 1
                print('[v563] [LINK] %s → %s/%s（%s）'
                      % (code, scope_bo, name, seq_code))
        conn.commit()
        print('[v563] 完成: 新建 %d 条，补挂 %d 条' % (created, linked))
        return True
    except Exception:
        conn.rollback()
        raise


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


upgrade = migrate


def downgrade_conn(conn):
    """移除本迁移新增的 4 条头类型（幂等：不存在即 no-op）。"""
    conn.execute('BEGIN')
    try:
        if not _has_table(conn, TYPE_TABLE):
            conn.commit()
            return True
        for code, _name, scope_bo, _seq_code in TYPES:
            conn.execute(
                'DELETE FROM %s WHERE scope_bo=? AND level=? AND code=?' % TYPE_TABLE,
                [scope_bo, 'header', code])
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def downgrade(db_path):
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return downgrade_conn(conn)
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    if not _has_table(conn, TYPE_TABLE):
        print('[v563 verify] [SKIP] type_definitions 不存在')
        return True
    problems = []
    for code, _name, scope_bo, seq_code in TYPES:
        row = conn.execute(
            'SELECT t.number_sequence_id, s.code FROM %s t '
            'LEFT JOIN %s s ON s.id = t.number_sequence_id '
            "WHERE t.scope_bo=? AND t.level='header' AND t.code=?" % (TYPE_TABLE, SEQ_TABLE),
            [scope_bo, code]).fetchone()
        if not row:
            problems.append('%s(缺头类型)' % code)
        elif row[1] != seq_code:
            problems.append('%s(序列=%r)' % (code, row[1]))
    if problems:
        print('[v563 verify] FAIL: %s' % ', '.join(problems))
        return False
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v563 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()