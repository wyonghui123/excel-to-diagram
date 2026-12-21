# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移对象（生产不执行 down migration）。
"""[v627 2026-12-18] 组织生效版本与组织调整：建表 + 初始化 version 1（OD-P3）。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.5 / §3 P3-1 / §4

范围:
  · 按 meta/schemas/org_adjustment.yaml / org_adjustment_item.yaml /
    org_entity_version.yaml 生成语义建 3 表与索引（含 retry_count/last_error/last_attempt_at）；
  · 为全部 orgs / org_unit 初始化 version_no=1（effective_from=1970-01-01, effective_to=NULL）；
  · 写入 org_adjustment:* 权限码镜像（声明位置 = YAML seeds.permissions）；
  · 不改写 orgs / org_unit 当前数据；ORG_ADJUSTMENT_ENFORCED 默认关闭。

幂等:
  表/索引 IF NOT EXISTS；版本按 (tenant_id, org_entity, org_id, version_no) 判存；
  权限码按 code 判存。

回滚:
  删除 org_entity_versions / org_adjustment_items / org_adjustments 与索引；
  删除本迁移写入的权限码镜像；当前表 orgs / org_unit 保留原数据。
"""
import sqlite3
from pathlib import Path

from meta.core import org_domain
from meta.migrations import _seed_helper
from meta.migrations._migration_schema import (
    has_table,
    migrate_ddl,
    rebuild_sqlite_table,
    table_columns,
    table_foreign_key_count,
    table_info_dict,
)

INITIAL_EFFECTIVE_FROM = '1970-01-01'

ORG_TABLE = 'orgs'
ORG_UNIT_TABLE = 'org_unit'
ADJUSTMENT_TABLE = 'org_adjustments'
ITEM_TABLE = 'org_adjustment_items'
VERSION_TABLE = 'org_entity_versions'

PERMISSION_SEEDS = (
    ('org_adjustment:read', '查询组织调整单'),
    ('org_adjustment:create', '新建组织调整单'),
    ('org_adjustment:update', '更新组织调整单'),
    ('org_adjustment:submit', '提交组织调整单'),
    ('org_adjustment:approve', '审批组织调整单'),
    ('org_adjustment:publish', '发布组织调整单'),
    ('org_adjustment:cancel', '取消组织调整单'),
)

DDL = (
    '''CREATE TABLE IF NOT EXISTS org_adjustments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    adjustment_no VARCHAR(40) NOT NULL,
    title VARCHAR(200) NOT NULL,
    effective_date DATETIME NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'approved', 'published', 'cancelled')),
    scope_entities VARCHAR(16) NOT NULL DEFAULT 'org' CHECK (scope_entities IN ('org', 'org_unit', 'mixed')),
    reason TEXT,
    compensates_adjustment_id INTEGER,
    retry_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    last_attempt_at DATETIME,
    submitted_by INTEGER,
    submitted_at DATETIME,
    approved_by INTEGER,
    approved_at DATETIME,
    published_by INTEGER,
    published_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, adjustment_no),
    FOREIGN KEY (compensates_adjustment_id) REFERENCES org_adjustments(id)
)''',
    '''CREATE TABLE IF NOT EXISTS org_adjustment_items (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    adjustment_id INTEGER NOT NULL,
    item_type VARCHAR(32) NOT NULL CHECK (item_type IN ('create_org', 'update_org', 'deactivate_org', 'activate_org', 'move_parent', 'change_manager', 'change_subtype', 'publish_hierarchy')),
    target_entity VARCHAR(16) NOT NULL CHECK (target_entity IN ('org', 'org_unit')),
    target_id INTEGER,
    payload_json TEXT,
    before_json TEXT,
    status VARCHAR(16) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'applied', 'failed', 'skipped')),
    error_message TEXT,
    applied_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (adjustment_id) REFERENCES org_adjustments(id)
)''',
    '''CREATE TABLE IF NOT EXISTS org_entity_versions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    org_entity VARCHAR(16) NOT NULL CHECK (org_entity IN ('org', 'org_unit')),
    org_id INTEGER NOT NULL,
    version_no INTEGER NOT NULL,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    adjustment_id INTEGER,
    adjustment_item_id INTEGER,
    code VARCHAR(64),
    name VARCHAR(200),
    org_kind VARCHAR(32),
    org_subtype VARCHAR(32),
    parent_id INTEGER,
    status VARCHAR(16),
    manager_ref INTEGER,
    attributes_json TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (adjustment_id) REFERENCES org_adjustments(id)
)''',
)

INDEXES = (
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_org_adjustment_no '
    'ON org_adjustments(tenant_id, adjustment_no)',
    'CREATE INDEX IF NOT EXISTS idx_org_adjustment_due '
    'ON org_adjustments(status, effective_date)',
    'CREATE INDEX IF NOT EXISTS idx_org_adjustment_compensates '
    'ON org_adjustments(compensates_adjustment_id)',
    'CREATE INDEX IF NOT EXISTS idx_org_adjustments_tenant '
    'ON org_adjustments(tenant_id)',
    'CREATE INDEX IF NOT EXISTS idx_org_adjustment_item_parent '
    'ON org_adjustment_items(adjustment_id)',
    'CREATE INDEX IF NOT EXISTS idx_org_adjustment_item_status '
    'ON org_adjustment_items(adjustment_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_org_adjustment_items_tenant '
    'ON org_adjustment_items(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_org_entity_version_unique '
    'ON org_entity_versions(tenant_id, org_entity, org_id, version_no)',
    'CREATE INDEX IF NOT EXISTS idx_org_entity_version_effective '
    'ON org_entity_versions(org_entity, org_id, effective_from)',
    'CREATE INDEX IF NOT EXISTS idx_org_entity_version_adjustment '
    'ON org_entity_versions(adjustment_id)',
    'CREATE INDEX IF NOT EXISTS idx_org_entity_versions_tenant '
    'ON org_entity_versions(tenant_id)',
)

ALL_TABLES = (VERSION_TABLE, ITEM_TABLE, ADJUSTMENT_TABLE)
ALL_INDEXES = (
    'idx_org_adjustment_no', 'idx_org_adjustment_due',
    'idx_org_adjustment_compensates', 'idx_org_adjustments_tenant',
    'idx_org_adjustment_item_parent', 'idx_org_adjustment_item_status',
    'idx_org_adjustment_items_tenant', 'idx_org_entity_version_unique',
    'idx_org_entity_version_effective', 'idx_org_entity_version_adjustment',
    'idx_org_entity_versions_tenant',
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


def _org_unit_kind():
    """从 org_domain 策略取 entity_store=org_unit 的 kind（不硬编码词表）。"""
    policy = org_domain.get_config().get('org_kind_policy') or {}
    for kind, item in policy.items():
        if (item or {}).get('entity_store') == 'org_unit':
            return kind
    return None


def _select_expr(cols, name, alias=None, fallback='NULL'):
    target = alias or name
    if name in cols:
        return name if not alias else '{0} AS {1}'.format(name, alias)
    return '{0} AS {1}'.format(fallback, target)


def _org_unit_allowed_subtypes():
    kind = _org_unit_kind()
    if not kind:
        return []
    return list((org_domain.get_config().get('subtypes_by_kind') or {}).get(kind) or [])


def _insert_version(conn, entity, org_id, snapshot, tenant_id):
    row = conn.execute(
        'SELECT COALESCE(MAX(version_no), 0) FROM org_entity_versions '
        'WHERE org_entity = ? AND org_id = ?', (entity, org_id)).fetchone()
    max_no = int(row[0] or 0) if row else 0
    if max_no > 0:
        existing = conn.execute(
            'SELECT id FROM org_entity_versions WHERE org_entity = ? AND org_id = ? '
            'AND version_no = 1', (entity, org_id)).fetchone()
        if existing:
            return False
    version_no = max_no + 1 if max_no > 0 else 1
    conn.execute(
        'INSERT INTO org_entity_versions (tenant_id, org_entity, org_id, '
        'version_no, effective_from, effective_to, adjustment_id, '
        'adjustment_item_id, code, name, org_kind, org_subtype, parent_id, '
        'status, manager_ref, attributes_json) '
        'VALUES (?, ?, ?, ?, ?, NULL, NULL, NULL, ?, ?, ?, ?, ?, ?, ?, NULL)',
        (tenant_id or 1, entity, org_id, version_no, INITIAL_EFFECTIVE_FROM,
         snapshot.get('code'), snapshot.get('name'),
         snapshot.get('org_kind'), snapshot.get('org_subtype'),
         snapshot.get('parent_id'), snapshot.get('status'),
         snapshot.get('manager_ref')))
    return True


def _backfill(conn):
    inserted = 0
    if _table_exists(conn, ORG_TABLE):
        cols = _columns(conn, ORG_TABLE)
        select = ['id']
        select.append(_select_expr(cols, 'code'))
        select.append(_select_expr(cols, 'name'))
        select.append(_select_expr(cols, 'parent_id'))
        select.append(_select_expr(cols, 'status', fallback="'active'"))
        select.append(_select_expr(cols, 'tenant_id', fallback='1'))
        select.append(_select_expr(cols, 'org_type'))
        select.append(_select_expr(cols, 'manager_id'))
        if {'org_kind', 'org_subtype'}.issubset(cols):
            select.append('org_kind')
            select.append('org_subtype')
        else:
            select.append('NULL AS org_kind')
            select.append('NULL AS org_subtype')
        rows = conn.execute(
            'SELECT {0} FROM orgs ORDER BY id'.format(', '.join(select))).fetchall()
        for row in rows:
            org_id, code, name, parent_id, status, tenant_id, org_type, manager_id, \
                kind, subtype = row
            if not kind or not subtype:
                try:
                    inferred = org_domain.infer_classification_from_legacy(org_type)
                    kind = kind or inferred.get('kind')
                    subtype = subtype or inferred.get('subtype')
                except Exception:  # noqa: BLE001 - 未知旧枚举时由 verify 报告
                    pass
            snapshot = {
                'code': code, 'name': name, 'org_kind': kind,
                'org_subtype': subtype, 'parent_id': parent_id,
                'status': status, 'manager_ref': manager_id,
            }
            if _insert_version(conn, 'org', org_id, snapshot, tenant_id):
                inserted += 1
    if _table_exists(conn, ORG_UNIT_TABLE):
        cols = _columns(conn, ORG_UNIT_TABLE)
        select = ['id']
        select.append(_select_expr(cols, 'code'))
        select.append(_select_expr(cols, 'name'))
        select.append(_select_expr(cols, 'parent_id'))
        select.append(_select_expr(cols, 'status', fallback="'active'"))
        select.append(_select_expr(cols, 'tenant_id', fallback='1'))
        select.append(_select_expr(cols, 'org_type'))
        select.append(_select_expr(cols, 'manager_employee_id'))
        unit_kind = _org_unit_kind()
        rows = conn.execute(
            'SELECT {0} FROM org_unit ORDER BY id'.format(', '.join(select))).fetchall()
        for row in rows:
            org_id, code, name, parent_id, status, tenant_id, org_type, manager_id = row
            snapshot = {
                'code': code, 'name': name, 'org_kind': unit_kind,
                'org_subtype': org_type, 'parent_id': parent_id,
                'status': status, 'manager_ref': manager_id,
            }
            if _insert_version(conn, 'org_unit', org_id, snapshot, tenant_id):
                inserted += 1
    print('  + VERSION v1 回填 {0} 条'.format(inserted))
    return inserted


ORG_FUNCTIONS_DDL = """CREATE TABLE __TABLE__ (
    id INTEGER PRIMARY KEY,
    org_id INTEGER NOT NULL,
    function_type VARCHAR(50) NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0,
    effective_from DATETIME,
    effective_to DATETIME
)"""

ORG_FUNCTIONS_INDEXES = (
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_org_functions_org_type '
    'ON org_functions(org_id, function_type)',
    'CREATE INDEX IF NOT EXISTS idx_org_functions_org ON org_functions(org_id)',
    'CREATE INDEX IF NOT EXISTS idx_org_functions_type '
    'ON org_functions(function_type)',
)


def _normalize_org_functions(conn):
    if not isinstance(conn, sqlite3.Connection):
        return
    if not has_table(conn, 'org_functions'):
        return
    info = table_info_dict(conn, 'org_functions')
    expected = {
        'function_type': ('VARCHAR(50)', 1),
        'is_primary': ('INTEGER', 1),
        'effective_from': ('DATETIME', 0),
        'effective_to': ('DATETIME', 0),
    }
    actual = {k: (v['type'], v['notnull']) for k, v in info.items() if k in expected}
    if table_foreign_key_count(conn, 'org_functions') or actual != expected:
        if rebuild_sqlite_table(conn, 'org_functions', ORG_FUNCTIONS_DDL):
            for sql in ORG_FUNCTIONS_INDEXES:
                conn.execute(sql)
            print('  - [REBUILD] org_functions 对齐 canonical DDL')


def _recreate_yaml_view(conn, schema_file, view_name):
    if not isinstance(conn, sqlite3.Connection):
        return
    import yaml
    yaml_path = Path(__file__).resolve().parents[1] / 'schemas' / schema_file
    if not yaml_path.exists():
        return
    data = yaml.safe_load(yaml_path.read_text(encoding='utf-8')) or {}
    definition = str(data.get('view_definition') or '').strip()
    if not definition:
        return
    try:
        conn.execute('DROP VIEW IF EXISTS "%s"' % view_name)
        conn.execute('CREATE VIEW "%s" AS %s' % (view_name, definition))
    except Exception as exc:  # noqa: BLE001
        print('  - [SKIP] 重建视图 %s 失败: %s' % (view_name, exc))


def _apply(conn):
    _normalize_org_functions(conn)
    for ddl in DDL:
        conn.execute(migrate_ddl(conn, ddl))
    for ddl in INDEXES:
        conn.execute(ddl)
    _seed_helper.ensure_permissions(conn, PERMISSION_SEEDS)
    _backfill(conn)
    _recreate_yaml_view(conn, 'org_legal_entity.yaml', 'org_legal_entity')
    _recreate_yaml_view(conn, 'party_internal.yaml', 'party_internal')


def migrate_conn(conn):
    _apply(conn)
    return True


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v627] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v627] 开始: 组织调整单/明细/组织版本建表 + version 1 回填')
        _apply(conn)
        conn.commit()
        print('[v627] 迁移提交完成')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v627] 失败: {0}'.format(exc))
        raise
    finally:
        conn.close()


def _current_snapshot(conn, entity, org_id):
    table = ORG_TABLE if entity == 'org' else ORG_UNIT_TABLE
    if not _table_exists(conn, table):
        return None
    cols = _columns(conn, table)
    if 'id' not in cols:
        return None
    select = ['id']
    for name in ('code', 'name', 'parent_id', 'status'):
        select.append(_select_expr(cols, name))
    if entity == 'org':
        select.append(_select_expr(cols, 'org_kind'))
        select.append(_select_expr(cols, 'org_subtype'))
        select.append(_select_expr(cols, 'manager_id', alias='manager_ref'))
    else:
        select.append(_select_expr(cols, 'org_type', alias='org_subtype'))
        select.append(_select_expr(cols, 'manager_employee_id', alias='manager_ref'))
    rows = conn.execute(
        'SELECT {0} FROM {1} WHERE id = ?'.format(', '.join(select), table),
        (org_id,)).fetchall()
    if not rows:
        return None
    row = rows[0]
    return {
        'code': row[1], 'name': row[2], 'parent_id': row[3], 'status': row[4],
        'org_subtype': row[5] if entity == 'org_unit' else row[6],
        'org_kind': None if entity == 'org_unit' else row[5],
        'manager_ref': row[6] if entity == 'org_unit' else row[7],
    }


def _check_versions(conn, entity):
    problems = []
    rows = conn.execute(
        'SELECT org_id, version_no, effective_from, effective_to, code, name, '
        'org_kind, org_subtype, parent_id, status, manager_ref '
        'FROM org_entity_versions WHERE org_entity = ? '
        'ORDER BY org_id, version_no', (entity,)).fetchall()
    by_org = {}
    for row in rows:
        by_org.setdefault(row[0], []).append(row)
    table = ORG_TABLE if entity == 'org' else ORG_UNIT_TABLE
    if _table_exists(conn, table):
        ids = {r[0] for r in conn.execute('SELECT id FROM {0}'.format(table))}
        missing = sorted(ids - set(by_org))
        if missing:
            problems.append('{0} 缺少初始版本: {1}'.format(entity, missing[:10]))
    allowed_subtypes = _org_unit_allowed_subtypes() if entity == 'org_unit' else None
    for org_id, versions in by_org.items():
        prev_to = None
        for index, row in enumerate(versions):
            _org, version_no, eff_from, eff_to, code, name, kind, subtype, \
                parent_id, status, manager_ref = row
            if not version_no or not str(eff_from or '').strip():
                problems.append('{0}#{1} 版本字段为空'.format(entity, org_id))
            if index == 0 and version_no != 1:
                problems.append('{0}#{1} 缺少 version 1'.format(entity, org_id))
            if index > 0 and versions[index - 1][1] + 1 != version_no:
                problems.append('{0}#{1} 版本号不连续: {2}'.format(
                    entity, org_id, version_no))
            start = str(eff_from or '')[:10]
            end = str(eff_to)[:10] if eff_to is not None else None
            if end is not None and end <= start:
                problems.append('{0}#{1} v{2} 区间非法 [{3},{4})'.format(
                    entity, org_id, version_no, start, end))
            if prev_to is not None and start < prev_to:
                problems.append('{0}#{1} v{2} 与上一版本区间重叠'.format(
                    entity, org_id, version_no))
            if end is None and index != len(versions) - 1:
                problems.append('{0}#{1} v{2} 非最后版本却为开放区间'.format(
                    entity, org_id, version_no))
            if index == len(versions) - 1 and end is not None:
                problems.append('{0}#{1} 最新版本缺少开放区间'.format(entity, org_id))
            if not code or not name or not kind or not subtype or not status:
                problems.append('{0}#{1} v{2} 快照字段为空'.format(
                    entity, org_id, version_no))
            if allowed_subtypes and subtype not in allowed_subtypes:
                problems.append('{0}#{1} v{2} org_subtype 非法: {3}'.format(
                    entity, org_id, version_no, subtype))
            prev_to = end
        latest = versions[-1]
        current = _current_snapshot(conn, entity, org_id)
        if current is not None:
            expected = {
                'code': latest[4], 'name': latest[5], 'org_kind': latest[6],
                'org_subtype': latest[7], 'parent_id': latest[8],
                'status': latest[9], 'manager_ref': latest[10],
            }
            for key, value in expected.items():
                cur_value = current.get(key)
                if entity == 'org_unit' and key == 'org_kind':
                    continue
                if cur_value != value:
                    problems.append('{0}#{1} 当前快照与最新版本不一致: {2}'.format(
                        entity, org_id, key))
    return problems


def verify_conn(conn) -> bool:
    ok = True
    for table in ALL_TABLES:
        if not _table_exists(conn, table):
            print('[v627 verify] FAIL: 缺少表 {0}'.format(table))
            ok = False
    if not ok:
        return False
    for entity in ('org', 'org_unit'):
        problems = _check_versions(conn, entity)
        for message in problems[:20]:
            print('[v627 verify] FAIL: {0}'.format(message))
        if problems:
            ok = False
    if _table_exists(conn, 'permissions'):
        missing = _seed_helper.verify_permissions(
            conn, [code for code, _name in PERMISSION_SEEDS])
        for message in missing:
            print('[v627 verify] FAIL: {0}'.format(message))
            ok = False
    print('[v627 verify] {0}'.format('PASS' if ok else 'FAIL'))
    return ok


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v627 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    for table in ALL_TABLES:
        conn.execute('DROP TABLE IF EXISTS {0}'.format(table))
    for index in ALL_INDEXES:
        conn.execute('DROP INDEX IF EXISTS {0}'.format(index))
    _seed_helper.delete_permissions(
        conn, [code for code, _name in PERMISSION_SEEDS])
    return True


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v627 rollback] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        rollback_conn(conn)
        conn.commit()
        print('[v627 rollback] 完成（调整单/版本表已删除，orgs/org_unit 未改动）')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v627 rollback] 失败: {0}'.format(exc))
        return False
    finally:
        conn.close()


downgrade = rollback


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
