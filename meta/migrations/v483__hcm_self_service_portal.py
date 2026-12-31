"""v483 — HCM 员工自助与审批门户：服务目录 seed

依据:
  docs/specs/spec-hcm-employee-self-service-portal-2026-12-09.md §4.3 / §10
  docs/specs/tasks-hcm-self-service-portal-2026-12-09.md §3（T2）

范围:
  1. 向 `service_catalog_items` 写入 3 条 HR 目录项（个人信息变更 / 在职证明 /
     资质续期），`code` 判重、幂等，不覆盖人工调整的名称 / 审批策略。
  2. 不改表结构：`person_change_request_lines` 由 meta/schemas 生成物下发
     （sync_schema --generate + gen_tenant_tables.py），本文件不写 CREATE TABLE。
  3. 文档类型码值 `employment_certificate` 由服务层常量承载（仓库无
     person_document_type 实体码表），本迁移不新建码表。

幂等: `WHERE NOT EXISTS (tenant_id, code)`；重复执行行数不变。
回滚: 按 `code` 删除本迁移写入的 3 条目录项，不动业务数据。
"""
import sqlite3
from pathlib import Path

from meta.core.tenancy import DEFAULT_TENANT_ID

MIGRATION_NAME = 'v483__hcm_self_service_portal'

CATALOG_TABLE = 'service_catalog_items'

#: 门户规格 §4.3：code / 名称 / 状态 / 优先级 / 是否审批 / 审批策略快照 / 说明
#: P0 只有 HR_PROFILE_CHANGE、HR_EMPLOYMENT_CERT 激活；
#: HR_QUALIFICATION_RENEWAL 为 P1 占位（inactive，便于灰度开闸）。
CATALOG_SEEDS = (
    (
        'HR_PROFILE_CHANGE',
        '个人信息变更',
        'active',
        'medium',
        1,
        '{"approver_roles": ["supervisor", "hr"]}',
        '员工自助发起联系方式 / 家庭信息变更，审批通过后按生效日写入人员档案',
    ),
    (
        'HR_EMPLOYMENT_CERT',
        '在职证明',
        'active',
        'medium',
        1,
        '{"approver_roles": ["hr"]}',
        '员工自助申请在职证明，审批通过后生成证明文件',
    ),
    (
        'HR_QUALIFICATION_RENEWAL',
        '资质续期',
        'inactive',
        'medium',
        1,
        '{"approver_roles": ["hr"]}',
        '资质续期入口（P1 占位，默认停用）',
    ),
)

_COLUMNS = ('code', 'name', 'status', 'default_priority',
            'requires_approval', 'approval_policy', 'description')


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _seed_catalog(conn: sqlite3.Connection) -> int:
    """按 (tenant_id, code) 幂等写入目录项，返回新增行数。"""
    inserted = 0
    placeholders = ', '.join('?' * len(_COLUMNS))
    insert_sql = (
        'INSERT INTO service_catalog_items (tenant_id, {cols}) '
        'SELECT ?, {placeholders} '
        'WHERE NOT EXISTS (SELECT 1 FROM service_catalog_items '
        '                  WHERE tenant_id = ? AND code = ?)'
    ).format(cols=', '.join(_COLUMNS), placeholders=placeholders)
    for row in CATALOG_SEEDS:
        code = row[0]
        cursor = conn.execute(
            insert_sql, (DEFAULT_TENANT_ID,) + tuple(row)
            + (DEFAULT_TENANT_ID, code))
        if cursor.rowcount:
            inserted += cursor.rowcount
            print('  + INSERT catalog %s' % code)
        else:
            print('  - [SKIP] catalog %s 已存在' % code)
    return inserted


def migrate_conn(conn) -> bool:
    try:
        print('[v483] 开始: HCM 员工自助目录 seed')
        if not _table_exists(conn, CATALOG_TABLE):
            raise RuntimeError('缺少表 %s（请先应用 schema 生成物）' % CATALOG_TABLE)
        _seed_catalog(conn)
        conn.commit()
        print('[v483] 迁移提交完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v483] 失败: %s' % exc)
        raise


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v483] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    if not _table_exists(conn, CATALOG_TABLE):
        print('[v483 verify] FAIL: 缺少表 %s' % CATALOG_TABLE)
        return False
    codes = [row[0] for row in CATALOG_SEEDS]
    placeholders = ', '.join('?' * len(codes))
    rows = conn.execute(
        'SELECT code FROM service_catalog_items WHERE tenant_id = ? '
        'AND code IN ({0})'.format(placeholders),
        [DEFAULT_TENANT_ID] + codes).fetchall()
    found = {row[0] for row in rows}
    missing = set(codes) - found
    if missing:
        print('[v483 verify] FAIL: 缺目录项 %s' % sorted(missing))
        return False
    print('[v483 verify] OK: 3 条目录项就位')
    return True


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v483 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    """按 code 回收 3 条目录项；历史请求（service_requests）保留。"""
    try:
        if not _table_exists(conn, CATALOG_TABLE):
            print('[v483 rollback] SKIP: 缺表 %s' % CATALOG_TABLE)
            return True
        codes = [row[0] for row in CATALOG_SEEDS]
        placeholders = ', '.join('?' * len(codes))
        cursor = conn.execute(
            'DELETE FROM service_catalog_items WHERE tenant_id = ? '
            'AND code IN ({0})'.format(placeholders),
            [DEFAULT_TENANT_ID] + codes)
        conn.commit()
        print('[v483 rollback] 删除 %d 条目录项' % cursor.rowcount)
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v483 rollback] 失败: %s' % exc)
        return False


def rollback(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v483 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


#: 与任务文档口径对齐的别名（runner 优先调用 rollback）
downgrade = rollback