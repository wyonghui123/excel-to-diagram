# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移对象（生产不执行 down migration）。
"""[v624 2026-12-18] 组织分型字段 + 回填 + 冲突报告（OD-P1）。

依据:
  docs/specs/spec-org-domain-unification-2026-12-18.md §2.2 / §2.3 / §4
  meta/config/org_domain.yaml（规则唯一来源）

内容:
  · orgs 补 org_kind / org_subtype（与 schema 生成语义一致：NOT NULL DEFAULT）；
  · 按 org_domain 规则回填：legal_entity 职能优先 → legacy_org_type_map → 冲突报告；
  · 冲突写入 org_kind_backfill_conflicts，verify 非空即失败（阻断静默默认）；
  · 维持 legal_entity 职能投影行与 org_kind 双向 parity；
  · org_unit.org_type 校验命中 subtypes_by_kind.hcm_org。

幂等:
  列已存在时跳过列/回填（避免覆盖已通过分类服务调整的分类）；冲突表保留；
  parity 补齐幂等。

回滚:
  删除冲突表与索引；**保留**新增列与旧 org_type 列（SQLite 删列不可逆）。
"""
import sqlite3
from pathlib import Path

from meta.core import org_domain
from meta.migrations._migration_schema import (
    has_table,
    index_names,
    migrate_ddl,
    table_columns,
)

ORG_TABLE = 'orgs'
FUNCTION_TABLE = 'org_functions'
ORG_UNIT_TABLE = 'org_unit'
CONFLICT_TABLE = 'org_kind_backfill_conflicts'
CLASS_INDEX = 'idx_org_classification'

ORG_COLUMNS = (
    ('org_kind',
     "VARCHAR(32) NOT NULL DEFAULT 'operating_unit' "
     "CHECK (org_kind IN ('legal_entity', 'operating_unit', 'team', 'hcm_org'))"),
    ('org_subtype',
     "VARCHAR(32) NOT NULL DEFAULT 'department' "
     "CHECK (org_subtype IN ('company', 'division', 'department', 'business_unit', 'other', 'team'))"),
)


def _table_exists(conn, name):
    checker = getattr(conn, 'schema_has_table', None)
    if callable(checker):
        return bool(checker(name))
    return has_table(conn, name)


def _columns(conn, table):
    if not _table_exists(conn, table):
        return set()
    checker = getattr(conn, 'schema_table_columns', None)
    if callable(checker):
        return set(checker(table))
    return set(table_columns(conn, table))


def _index_exists(conn, name):
    try:
        return name in set(index_names(conn, ORG_TABLE))
    except Exception:  # noqa: BLE001
        return False


def _ensure_conflict_table(conn):
    ddl = (
        'CREATE TABLE IF NOT EXISTS {0} ('
        'id INTEGER PRIMARY KEY, '
        'org_id INTEGER NOT NULL, '
        'org_type VARCHAR(64), '
        'has_legal_entity_function INTEGER NOT NULL DEFAULT 0, '
        'resolved_kind VARCHAR(32), '
        'resolved_subtype VARCHAR(32), '
        'reason TEXT, '
        'resolved INTEGER NOT NULL DEFAULT 0, '
        'created_at DATETIME DEFAULT CURRENT_TIMESTAMP)'
    ).format(CONFLICT_TABLE)
    conn.execute(migrate_ddl(conn, ddl))


def _add_columns(conn):
    existing = _columns(conn, ORG_TABLE)
    if not existing:
        print('  - [SKIP] 表 {0} 不存在'.format(ORG_TABLE))
        return False
    fresh = 'org_kind' not in existing or 'org_subtype' not in existing
    for column, ddl_type in ORG_COLUMNS:
        if column in existing:
            print('  - [SKIP] 列 {0}.{1} 已存在'.format(ORG_TABLE, column))
            continue
        conn.execute('ALTER TABLE {0} ADD COLUMN {1} {2}'.format(
            ORG_TABLE, column, ddl_type))
        print('  - [ALTER] 列 {0}.{1}'.format(ORG_TABLE, column))
    return fresh


def _has_legal_entity_function(conn, org_id):
    if not _table_exists(conn, FUNCTION_TABLE):
        return False
    row = conn.execute(
        "SELECT 1 FROM {0} WHERE org_id = ? AND function_type = 'legal_entity' LIMIT 1"
        .format(FUNCTION_TABLE), (org_id,)).fetchone()
    return row is not None


def _backfill(conn):
    if not _table_exists(conn, ORG_TABLE):
        return
    cols = _columns(conn, ORG_TABLE)
    if 'org_kind' not in cols or 'org_subtype' not in cols:
        return
    config = org_domain.get_config()
    _ensure_conflict_table(conn)
    rows = conn.execute(
        'SELECT id, org_type FROM {0} ORDER BY id'.format(ORG_TABLE)).fetchall()
    conflicts = 0
    for org_id, org_type in rows:
        has_le = _has_legal_entity_function(conn, org_id)
        kind, subtype, reason = org_domain.resolve_initial_classification(
            org_type, has_legal_entity_function=has_le, config=config)
        compat = org_domain.compat_org_type(kind, subtype)
        conn.execute(
            'UPDATE {0} SET org_kind = ?, org_subtype = ?, org_type = ? WHERE id = ?'
            .format(ORG_TABLE), (kind, subtype, compat, org_id))
        if reason:
            conflicts += 1
            conn.execute(
                'INSERT INTO {0} (org_id, org_type, has_legal_entity_function, '
                'resolved_kind, resolved_subtype, reason) VALUES (?, ?, ?, ?, ?, ?)'
                .format(CONFLICT_TABLE),
                (org_id, org_type, 1 if has_le else 0, kind, subtype, reason))
    print('  - [BACKFILL] orgs 分型回填 {0} 行；冲突 {1} 行'.format(
        len(rows), conflicts))


def _ensure_function_parity(conn):
    if not _table_exists(conn, ORG_TABLE) or not _table_exists(conn, FUNCTION_TABLE):
        return
    cols = _columns(conn, ORG_TABLE)
    if 'org_kind' not in cols:
        return
    # kind=legal_entity 但缺投影职能行 → 补投影
    cursor = conn.execute(
        "INSERT INTO {func} (org_id, function_type, is_primary) "
        "SELECT o.id, 'legal_entity', 0 FROM {org} o "
        "WHERE o.org_kind = 'legal_entity' "
        "AND NOT EXISTS (SELECT 1 FROM {func} f WHERE f.org_id = o.id "
        "AND f.function_type = 'legal_entity')".format(
            org=ORG_TABLE, func=FUNCTION_TABLE))
    if cursor.rowcount:
        print('  - [PARITY] 补齐 legal_entity 投影行 {0} 条'.format(cursor.rowcount))


def _create_index(conn):
    if not _table_exists(conn, ORG_TABLE):
        return
    cols = _columns(conn, ORG_TABLE)
    if not {'org_kind', 'org_subtype', 'status'}.issubset(cols):
        return
    if _index_exists(conn, CLASS_INDEX):
        print('  - [SKIP] 索引 {0} 已存在'.format(CLASS_INDEX))
        return
    # 与 generated_schema.sql 对齐（SQLite 索引不含 tenant_id；PG 由生成器前导补）
    conn.execute('CREATE INDEX IF NOT EXISTS {0} ON {1}({2})'.format(
        CLASS_INDEX, ORG_TABLE, 'org_kind, org_subtype, status'))
    print('  - [ADD] 索引 {0}'.format(CLASS_INDEX))


def _apply(conn):
    fresh = _add_columns(conn)
    if fresh:
        _backfill(conn)
    else:
        print('  - [SKIP] 分类列已存在，跳过回填（避免覆盖已调整分类）')
        _ensure_conflict_table(conn)
    _ensure_function_parity(conn)
    _create_index(conn)


def migrate_conn(conn):
    _apply(conn)
    return True


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v624] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v624] 开始: 组织分型字段 + 回填 + 冲突报告')
        _apply(conn)
        conn.commit()
        print('[v624] 迁移提交完成')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v624] 失败: {0}'.format(exc))
        raise
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    ok = True
    if not _table_exists(conn, ORG_TABLE):
        print('[v624 verify] PASS (无 orgs 表)')
        return True
    cols = _columns(conn, ORG_TABLE)
    for column, _ddl in ORG_COLUMNS:
        if column not in cols:
            print('[v624 verify] FAIL: 缺列 orgs.{0}'.format(column))
            ok = False
    if not ok:
        return False

    config = org_domain.get_config()
    rows = conn.execute(
        'SELECT id, org_kind, org_subtype, org_type FROM {0}'.format(ORG_TABLE)).fetchall()
    for org_id, kind, subtype, org_type in rows:
        if not kind or not subtype:
            print('[v624 verify] FAIL: org#{0} 分类为空'.format(org_id))
            ok = False
            continue
        try:
            result = org_domain.validate_org_classification(kind, subtype)
        except Exception as exc:  # noqa: BLE001
            print('[v624 verify] FAIL: org#{0} 分类非法: {1}'.format(org_id, exc))
            ok = False
            continue
        if org_type != result['org_type']:
            print('[v624 verify] FAIL: org#{0} org_type={1!r} 与投影 {2!r} 不一致'.format(
                org_id, org_type, result['org_type']))
            ok = False

    if _table_exists(conn, FUNCTION_TABLE):
        # kind=legal_entity → 必须有 legal_entity 投影行
        missing = conn.execute(
            "SELECT o.id FROM {org} o WHERE o.org_kind = 'legal_entity' "
            "AND NOT EXISTS (SELECT 1 FROM {func} f WHERE f.org_id = o.id "
            "AND f.function_type = 'legal_entity')".format(
                org=ORG_TABLE, func=FUNCTION_TABLE)).fetchall()
        if missing:
            print('[v624 verify] FAIL: legal_entity 缺投影职能行: {0}'.format(
                [r[0] for r in missing[:10]]))
            ok = False
        extra = conn.execute(
            "SELECT DISTINCT f.org_id FROM {func} f JOIN {org} o ON o.id = f.org_id "
            "WHERE f.function_type = 'legal_entity' AND o.org_kind <> 'legal_entity'"
            .format(org=ORG_TABLE, func=FUNCTION_TABLE)).fetchall()
        if extra:
            print('[v624 verify] FAIL: legal_entity 职能与 org_kind 冲突: {0}'.format(
                [r[0] for r in extra[:10]]))
            ok = False

    if _table_exists(conn, CONFLICT_TABLE):
        unresolved = conn.execute(
            'SELECT org_id, reason FROM {0} WHERE resolved = 0'.format(
                CONFLICT_TABLE)).fetchall()
        if unresolved:
            print('[v624 verify] FAIL: 未评审分类冲突 {0} 条: {1}'.format(
                len(unresolved), unresolved[:10]))
            ok = False

    if _table_exists(conn, ORG_UNIT_TABLE):
        allowed = set((config.get('subtypes_by_kind') or {}).get('hcm_org') or ())
        unit_rows = conn.execute(
            'SELECT id, org_type FROM {0}'.format(ORG_UNIT_TABLE)).fetchall()
        bad = [r[0] for r in unit_rows if r[1] not in allowed]
        if bad:
            print('[v624 verify] FAIL: org_unit.org_type 超出 hcm_org 子类型: {0}'.format(
                bad[:10]))
            ok = False

    print('[v624 verify] {0}'.format('PASS' if ok else 'FAIL'))
    return ok


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v624 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    try:
        if _index_exists(conn, CLASS_INDEX):
            conn.execute('DROP INDEX IF EXISTS {0}'.format(CLASS_INDEX))
        if _table_exists(conn, CONFLICT_TABLE):
            conn.execute('DROP TABLE IF EXISTS {0}'.format(CONFLICT_TABLE))
        conn.commit()
        print('[v624 rollback] 完成（分类列与旧 org_type 保留）')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v624 rollback] 失败: {0}'.format(exc))
        return False


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v624 rollback] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


downgrade = rollback


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
