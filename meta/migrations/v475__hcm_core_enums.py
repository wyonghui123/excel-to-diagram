"""[v475 2026-12-08] HCM 主数据与成员投影枚举注册

依据:
  docs/specs/spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md
  meta/schemas/{org_unit,position,employment,assignment,org_member}.yaml

范围:
  schema_lint LINT-2：带 enum_values 的字段必须声明
  `value_help.source = {type: enum, enum_type_id: ...}`，且该枚举类型
  在 enum_types / enum_values 中已注册。本迁移只做字典播种，不改表结构。

口径:
  · 统一 `hcm_` 前缀（人事域），避免与既有 `employment_type`
    （员工档案，含 contractor/dispatched）等平台字典语义混淆；
  · org_member 两枚举属成员投影域，不加 hcm_ 前缀；
  · 字典值与 YAML enum_values 一一对应。

幂等: 按 (enum_type_id) / (enum_type_id, code) 判存，重复执行只跳过。
回滚: 删除本迁移注册的枚举值/类型（仅这些 hcm_/org_member_ 新字典）。
"""
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import has_table as _ms_has_table

# 枚举注册（与 YAML enum_values 一一对应，LINT-2 口径）
ENUMS = (
    ('hcm_org_unit_type', '人事组织类型', (
        ('company', '公司', 'company'),
        ('business_unit', '事业部', 'business_unit'),
        ('division', '分部', 'division'),
        ('department', '部门', 'department'),
        ('team', '团队', 'team'),
    )),
    ('hcm_org_unit_status', '人事组织状态', (
        ('active', '启用', 'active'),
        ('inactive', '停用', 'inactive'),
    )),
    ('hcm_position_hiring_status', '岗位招聘状态', (
        ('open', '开放', 'open'),
        ('frozen', '冻结', 'frozen'),
        ('closed', '关闭', 'closed'),
    )),
    ('hcm_position_status', '岗位状态', (
        ('active', '启用', 'active'),
        ('inactive', '停用', 'inactive'),
    )),
    ('hcm_employment_type', '雇佣类型', (
        ('full_time', '全日制', 'full_time'),
        ('part_time', '兼职', 'part_time'),
        ('intern', '实习', 'intern'),
        ('fixed_term', '固定期限', 'fixed_term'),
    )),
    ('hcm_employment_status', '雇佣状态', (
        ('planned', '计划', 'planned'),
        ('active', '在岗', 'active'),
        ('ended', '已结束', 'ended'),
    )),
    ('hcm_assignment_type', '任职类型', (
        ('primary', '主岗', 'primary'),
        ('secondary', '兼岗', 'secondary'),
        ('secondment', '借调', 'secondment'),
        ('global', '海外派遣', 'global'),
    )),
    ('hcm_assignment_status', '任职状态', (
        ('planned', '计划', 'planned'),
        ('active', '在岗', 'active'),
        ('ended', '已结束', 'ended'),
    )),
    ('hcm_probation_status', '试用期状态', (
        ('none', '无试用期', 'none'),
        ('pending', '试用中', 'pending'),
        ('passed', '通过', 'passed'),
        ('extended', '延长', 'extended'),
        ('failed', '未通过', 'failed'),
    )),
    ('hcm_assignment_source', '任职来源', (
        ('hire', '入职', 'hire'),
        ('transfer', '调动', 'transfer'),
        ('mobility', '异动', 'mobility'),
        ('backfill', '补缺', 'backfill'),
        ('migration', '迁移', 'migration'),
    )),
    ('org_member_source', '成员关系来源', (
        ('derived', '派生', 'derived'),
        ('manual', '手工', 'manual'),
        ('exception', '例外', 'exception'),
    )),
    ('org_member_access_mode', '成员访问模式', (
        ('read', '只读', 'read'),
        ('write', '读写', 'write'),
    )),
)

ENUM_TYPE_IDS = tuple(item[0] for item in ENUMS)


def _table_exists(conn, name):
    return _ms_has_table(conn, name)


def _do_enums(conn):
    """注册枚举（create-only，按 enum_type_id + code 幂等）。"""
    if not _table_exists(conn, 'enum_types') or not _table_exists(conn, 'enum_values'):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    for enum_type_id, enum_type_name, values in ENUMS:
        if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
            conn.execute(
                'INSERT INTO enum_types (id, name, category, mutability, '
                'dimension_schema, description, created_at) '
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
                (enum_type_id, enum_type_name, enum_type_name))
            print('  + INSERT enum_type {0}'.format(enum_type_id))
        for sort_order, (code, name, name_en) in enumerate(values, start=1):
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (enum_type_id, code)).fetchone():
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                'sort_order, is_active, is_system, created_at) '
                'VALUES (?, ?, ?, ?, ?, 1, 0, datetime(\'now\'))',
                (enum_type_id, code, name, name_en, sort_order))
            print('    + INSERT enum_value {0}.{1}'.format(enum_type_id, code))


def _do_remove_enums(conn):
    """回滚：删除本迁移注册的字典值/类型。"""
    if not _table_exists(conn, 'enum_types') or not _table_exists(conn, 'enum_values'):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    placeholders = ','.join('?' for _ in ENUM_TYPE_IDS)
    conn.execute('DELETE FROM enum_values WHERE enum_type_id IN ({0})'.format(
        placeholders), ENUM_TYPE_IDS)
    conn.execute('DELETE FROM enum_types WHERE id IN ({0})'.format(
        placeholders), ENUM_TYPE_IDS)
    print('  - DELETE {0} 个枚举类型'.format(len(ENUM_TYPE_IDS)))


def migrate_conn(conn) -> bool:
    print('[v475] 开始: HCM 核心枚举注册')
    _do_enums(conn)
    print('[v475] 迁移提交完成')
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v475] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        migrate_conn(conn)
        conn.commit()
        return True
    except Exception as e:
        conn.rollback()
        print('[v475] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    print('[v474 rollback] 开始: 回收 HCM 核心枚举')
    _do_remove_enums(conn)
    print('[v474 rollback] 回滚提交完成')
    return True


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v474 rollback] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        rollback_conn(conn)
        conn.commit()
        return True
    except Exception as e:
        conn.rollback()
        print('[v474 rollback] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


#: 迁移协议别名（与既有迁移保持一致）
downgrade = rollback


def verify_conn(conn) -> bool:
    if not _table_exists(conn, 'enum_types') or not _table_exists(conn, 'enum_values'):
        print('[v474 verify] FAIL: 缺 enum_types / enum_values')
        return False
    for enum_type_id, _, values in ENUMS:
        if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?',
                (enum_type_id,)).fetchone():
            print('[v474 verify] FAIL: 缺枚举类型 {0}'.format(enum_type_id))
            return False
        count = conn.execute(
            'SELECT COUNT(*) FROM enum_values WHERE enum_type_id=?',
            (enum_type_id,)).fetchone()[0]
        if count < len(values):
            print('[v474 verify] FAIL: 枚举 {0} 值不足 {1}/{2}'.format(
                enum_type_id, count, len(values)))
            return False
    print('[v474 verify] PASS')
    return True


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v474 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()