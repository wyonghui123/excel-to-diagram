# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移对象（生产不执行 down migration）。
"""[v626 2026-12-18] 多用途组织层级：建表 + 回填初始层级 + 双读 parity（OD-P2）。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.4 / §3 P2-1~P2-3 / §4

范围:
  · 按 meta/schemas/org_hierarchy_{def,version,node,closure}.yaml 生成语义建 4 表与索引；
  · 回填 security_default（from orgs.parent_id）与 hcm_management（from org_unit.parent_id）；
  · 仅回填已发布初始版本并重建 org_hierarchy_closures（派生缓存）；
  · 未知组织类型/非法父节点写入 org_hierarchy_backfill_conflicts，verify 阻断；
  · 过渡期旧表仍为权威，本迁移不改写 orgs.parent_id / org_unit.parent_id / 旧 org_hierarchy。

幂等:
  表/索引 IF NOT EXISTS；定义与版本按 code / (hierarchy_id, version_no) 判存，已存在不覆盖。

回滚:
  删除 org_hierarchy_closures/nodes/versions/defs 与冲突表（旧表不变）。
"""
import sqlite3
from datetime import datetime
from pathlib import Path

from meta.core import org_domain
from meta.migrations._migration_schema import (
    has_table,
    migrate_ddl,
    table_columns,
)


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat(' ')

CONFLICT_TABLE = 'org_hierarchy_backfill_conflicts'
DEFAULT_EFFECTIVE_FROM = '1970-01-01'
SECURITY_CODE = 'security_default'
MANAGEMENT_CODE = 'hcm_management'

DDL = (
    '''CREATE TABLE IF NOT EXISTS org_hierarchy_defs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    purpose VARCHAR(32) NOT NULL CHECK (purpose IN ('security', 'management', 'reporting', 'procurement', 'establishment')),
    scope_entity VARCHAR(16) NOT NULL CHECK (scope_entity IN ('org', 'org_unit')),
    is_default INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description VARCHAR(500),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (created_by) REFERENCES users(id)
)''',
    '''CREATE TABLE IF NOT EXISTS org_hierarchy_versions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    hierarchy_id INTEGER NOT NULL,
    version_no INTEGER NOT NULL,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published', 'archived')),
    published_at DATETIME,
    published_by INTEGER,
    change_note VARCHAR(500),
    adjustment_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (hierarchy_id) REFERENCES org_hierarchy_defs(id)
)''',
    '''CREATE TABLE IF NOT EXISTS org_hierarchy_nodes (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    hierarchy_id INTEGER NOT NULL,
    version_id INTEGER NOT NULL,
    org_entity VARCHAR(16) NOT NULL CHECK (org_entity IN ('org', 'org_unit')),
    org_id INTEGER NOT NULL,
    parent_org_id INTEGER,
    tree_order INTEGER NOT NULL DEFAULT 0,
    is_root INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (hierarchy_id) REFERENCES org_hierarchy_defs(id),
    FOREIGN KEY (version_id) REFERENCES org_hierarchy_versions(id)
)''',
    '''CREATE TABLE IF NOT EXISTS org_hierarchy_closures (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    hierarchy_id INTEGER NOT NULL,
    version_id INTEGER NOT NULL,
    ancestor_entity VARCHAR(16) NOT NULL CHECK (ancestor_entity IN ('org', 'org_unit')),
    ancestor_id INTEGER NOT NULL,
    descendant_entity VARCHAR(16) NOT NULL CHECK (descendant_entity IN ('org', 'org_unit')),
    descendant_id INTEGER NOT NULL,
    depth INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (version_id) REFERENCES org_hierarchy_versions(id)
)''',
)

INDEXES = (
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_org_hierarchy_closure_unique '
    'ON org_hierarchy_closures(version_id, ancestor_entity, ancestor_id, '
    'descendant_entity, descendant_id)',
    'CREATE INDEX IF NOT EXISTS idx_org_hierarchy_closure_ancestor '
    'ON org_hierarchy_closures(version_id, ancestor_entity, ancestor_id, depth)',
    'CREATE INDEX IF NOT EXISTS idx_org_hierarchy_closure_descendant '
    'ON org_hierarchy_closures(version_id, descendant_entity, descendant_id, depth)',
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_org_hierarchy_def_code '
    'ON org_hierarchy_defs(code)',
    'CREATE INDEX IF NOT EXISTS idx_org_hierarchy_def_default '
    'ON org_hierarchy_defs(purpose, is_default, status)',
    'CREATE INDEX IF NOT EXISTS idx_org_hierarchy_def_purpose '
    'ON org_hierarchy_defs(purpose, status)',
    'CREATE INDEX IF NOT EXISTS idx_org_hierarchy_defs_name '
    'ON org_hierarchy_defs(name)',
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_org_hierarchy_node_unique '
    'ON org_hierarchy_nodes(version_id, org_entity, org_id)',
    'CREATE INDEX IF NOT EXISTS idx_org_hierarchy_node_parent '
    'ON org_hierarchy_nodes(version_id, parent_org_id)',
    'CREATE INDEX IF NOT EXISTS idx_org_hierarchy_node_hierarchy '
    'ON org_hierarchy_nodes(hierarchy_id, version_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_org_hierarchy_version_no '
    'ON org_hierarchy_versions(tenant_id, hierarchy_id, version_no)',
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_org_hierarchy_version_from '
    'ON org_hierarchy_versions(tenant_id, hierarchy_id, effective_from)',
    'CREATE INDEX IF NOT EXISTS idx_org_hierarchy_version_status '
    'ON org_hierarchy_versions(hierarchy_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_org_hierarchy_version_effective '
    'ON org_hierarchy_versions(status, effective_from, effective_to)',
    'CREATE INDEX IF NOT EXISTS idx_org_hierarchy_versions_tenant '
    'ON org_hierarchy_versions(tenant_id)',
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


def _ensure_conflict_table(conn):
    ddl = (
        'CREATE TABLE IF NOT EXISTS {0} ('
        'id INTEGER PRIMARY KEY, '
        'hierarchy_code VARCHAR(50), '
        'org_entity VARCHAR(16), '
        'org_id INTEGER, '
        'reason TEXT, '
        'resolved INTEGER NOT NULL DEFAULT 0, '
        'created_at DATETIME DEFAULT CURRENT_TIMESTAMP)'
    ).format(CONFLICT_TABLE)
    conn.execute(migrate_ddl(conn, ddl))


def _record_conflict(conn, hierarchy_code, org_entity, org_id, reason):
    conn.execute(
        'INSERT INTO {0} (hierarchy_code, org_entity, org_id, reason) '
        'VALUES (?, ?, ?, ?)'.format(CONFLICT_TABLE),
        (hierarchy_code, org_entity, org_id, reason))


def _ensure_def(conn, code, name, purpose, scope_entity, description):
    row = conn.execute(
        'SELECT id FROM org_hierarchy_defs WHERE code = ?', (code,)).fetchone()
    if row:
        return row[0]
    cursor = conn.execute(
        'INSERT INTO org_hierarchy_defs '
        '(tenant_id, code, name, purpose, scope_entity, is_default, status, '
        'description) VALUES (1, ?, ?, ?, ?, 1, ?, ?)',
        (code, name, purpose, scope_entity, 'active', description))
    print('  + CREATE def {0}#{1}'.format(code, cursor.lastrowid))
    return cursor.lastrowid


def _ensure_version(conn, hierarchy_id):
    row = conn.execute(
        "SELECT id FROM org_hierarchy_versions WHERE hierarchy_id = ? "
        "AND version_no = 1", (hierarchy_id,)).fetchone()
    if row:
        return row[0], False
    cursor = conn.execute(
        'INSERT INTO org_hierarchy_versions '
        '(tenant_id, hierarchy_id, version_no, effective_from, status, '
        'published_at, change_note) VALUES (1, ?, 1, ?, ?, ?, ?)',
        (hierarchy_id, DEFAULT_EFFECTIVE_FROM, 'published', _now(),
         'OD-P2 初始回填'))
    print('  + CREATE version hierarchy#{0} v1'.format(hierarchy_id))
    return cursor.lastrowid, True


def _insert_nodes(conn, hierarchy_id, version_id, scope_entity, rows):
    valid_ids = {row['id'] for row in rows}
    inserted = 0
    for order, row in enumerate(rows, start=1):
        parent = row.get('parent_id')
        if parent not in valid_ids or parent == row['id']:
            parent = None
        conn.execute(
            'INSERT INTO org_hierarchy_nodes '
            '(tenant_id, hierarchy_id, version_id, org_entity, org_id, '
            'parent_org_id, tree_order, is_root) VALUES (1, ?, ?, ?, ?, ?, ?, ?)',
            (hierarchy_id, version_id, scope_entity, row['id'], parent, order,
             1 if parent is None else 0))
        inserted += 1
    return inserted


def _rebuild_closure(conn, hierarchy_id, version_id, scope_entity):
    rows = conn.execute(
        'SELECT org_id, parent_org_id FROM org_hierarchy_nodes WHERE version_id = ?',
        (version_id,)).fetchall()
    parents = {row[0]: row[1] for row in rows}
    conn.execute('DELETE FROM org_hierarchy_closures WHERE version_id = ?',
                 (version_id,))
    count = 0
    for node_id in parents:
        depth = 0
        current = node_id
        seen = set()
        while current is not None and current not in seen:
            seen.add(current)
            conn.execute(
                'INSERT INTO org_hierarchy_closures '
                '(tenant_id, hierarchy_id, version_id, ancestor_entity, ancestor_id, '
                'descendant_entity, descendant_id, depth) VALUES (1, ?, ?, ?, ?, ?, ?, ?)',
                (hierarchy_id, version_id, scope_entity, current, scope_entity,
                 node_id, depth))
            count += 1
            current = parents.get(current)
            depth += 1
    return count


def _org_rows(conn):
    """读取 orgs 并归一分类（兼容尚未执行 v624 的旧库）。"""
    cols = _columns(conn, 'orgs')
    if not cols:
        return []
    select_cols = ['id']
    for name in ('org_type', 'parent_id', 'status', 'tenant_id'):
        select_cols.append(name if name in cols else 'NULL AS {0}'.format(name))
    if 'org_kind' in cols and 'org_subtype' in cols:
        has_kind = True
        select_cols.extend(['org_kind', 'org_subtype'])
    else:
        has_kind = False
    rows = conn.execute(
        'SELECT {0} FROM orgs ORDER BY id'.format(', '.join(select_cols))).fetchall()
    has_le_fn = _table_exists(conn, 'org_functions')
    le_org_ids = set()
    if has_le_fn:
        le_org_ids = {
            r[0] for r in conn.execute(
                "SELECT org_id FROM org_functions WHERE function_type='legal_entity'")
        }
    result = []
    for row in rows:
        org_id, org_type, parent_id, status, tenant_id = row[:5]
        if has_kind:
            kind, subtype = row[5], row[6]
        else:
            kind, subtype, _reason = org_domain.resolve_initial_classification(
                org_type, has_legal_entity_function=(org_id in le_org_ids))
        result.append({
            'id': org_id, 'org_type': org_type, 'parent_id': parent_id,
            'status': status, 'tenant_id': tenant_id,
            'kind': kind, 'subtype': subtype,
        })
    return result


def _allowed_for_purpose(purpose, row):
    policy = org_domain.get_purpose_policy(purpose)
    if policy.get('allowed_kinds') and row['kind'] not in policy['allowed_kinds']:
        return False
    kind_policy = (org_domain.get_config().get('org_kind_policy') or {}).get(
        row['kind']) or {}
    if kind_policy.get('in_hierarchy') is False:
        return False
    if policy.get('allowed_subtypes') and row['subtype'] not in policy['allowed_subtypes']:
        return False
    return True


def _backfill(conn):
    _ensure_conflict_table(conn)
    # ---- security_default (orgs) ----
    security_id = _ensure_def(
        conn, SECURITY_CODE, '安全默认层级', 'security', 'org',
        '由 orgs.parent_id 回填的默认安全/权限层级')
    sec_version_id, sec_fresh = _ensure_version(conn, security_id)
    if sec_fresh:
        rows = []
        unknown = []
        for org in _org_rows(conn):
            if not org['kind'] or not org['subtype']:
                _record_conflict(conn, SECURITY_CODE, 'org', org['id'],
                                 '缺少 org_kind/org_subtype')
                unknown.append(org['id'])
                continue
            # 未知 legacy 类型/类型映射非法仅记录；按 purpose 策略过滤非层级分类（team）
            try:
                org_domain.validate_org_classification(org['kind'], org['subtype'])
            except Exception as exc:  # noqa: BLE001
                _record_conflict(conn, SECURITY_CODE, 'org', org['id'], str(exc))
                unknown.append(org['id'])
                continue
            if not _allowed_for_purpose('security', org):
                continue
            rows.append(org)
        inserted = _insert_nodes(conn, security_id, sec_version_id, 'org', rows)
        closed = _rebuild_closure(conn, security_id, sec_version_id, 'org')
        print('  - [BACKFILL] {0}: nodes={1} closure={2}'.format(
            SECURITY_CODE, inserted, closed))
    else:
        print('  - [SKIP] {0} 版本已存在，跳过回填'.format(SECURITY_CODE))

    # ---- hcm_management (org_unit) ----
    management_id = _ensure_def(
        conn, MANAGEMENT_CODE, 'HCM 管理层级', 'management', 'org_unit',
        '由 org_unit.parent_id 回填的默认人员管理层级')
    mgt_version_id, mgt_fresh = _ensure_version(conn, management_id)
    if mgt_fresh:
        rows = []
        unit_cols = _columns(conn, 'org_unit')
        if unit_cols:
            parent_col = 'parent_id' if 'parent_id' in unit_cols else 'NULL'
            type_col = 'org_type' if 'org_type' in unit_cols else 'NULL'
            for unit_id, org_type, parent_id in conn.execute(
                    'SELECT id, {0}, {1} FROM org_unit ORDER BY id'.format(
                        type_col, parent_col)):
                policy = org_domain.get_purpose_policy('management')
                allowed = set(policy.get('allowed_subtypes') or ())
                subtype = org_type if org_type in allowed else None
                if not subtype:
                    _record_conflict(conn, MANAGEMENT_CODE, 'org_unit', unit_id,
                                     '非法 org_type=%r' % (org_type,))
                    continue
                rows.append({'id': unit_id, 'parent_id': parent_id,
                             'subtype': subtype})
            inserted = _insert_nodes(conn, management_id, mgt_version_id,
                                     'org_unit', rows)
            closed = _rebuild_closure(conn, management_id, mgt_version_id, 'org_unit')
            print('  - [BACKFILL] {0}: nodes={1} closure={2}'.format(
                MANAGEMENT_CODE, inserted, closed))
        else:
            print('  - [SKIP] org_unit 表不存在')
    else:
        print('  - [SKIP] {0} 版本已存在，跳过回填'.format(MANAGEMENT_CODE))


def _apply(conn):
    for ddl in DDL:
        conn.execute(migrate_ddl(conn, ddl))
    for ddl in INDEXES:
        conn.execute(ddl)
    _backfill(conn)


def migrate_conn(conn):
    _apply(conn)
    return True


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v626] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v626] 开始: 多用途组织层级建表 + 回填')
        _apply(conn)
        conn.commit()
        print('[v626] 迁移提交完成')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v626] 失败: {0}'.format(exc))
        raise
    finally:
        conn.close()


def _legacy_parent_map(conn, scope_entity):
    if scope_entity == 'org':
        cols = _columns(conn, 'orgs')
        if not cols or 'parent_id' not in cols:
            return {}
        return {row[0]: row[1] for row in conn.execute(
            'SELECT id, parent_id FROM orgs')}
    cols = _columns(conn, 'org_unit')
    if not cols or 'parent_id' not in cols:
        return {}
    return {row[0]: row[1] for row in conn.execute(
        'SELECT id, parent_id FROM org_unit')}


def verify_conn(conn) -> bool:
    ok = True
    for table in ('org_hierarchy_defs', 'org_hierarchy_versions',
                  'org_hierarchy_nodes', 'org_hierarchy_closures'):
        if not _table_exists(conn, table):
            print('[v626 verify] FAIL: 缺表 {0}'.format(table))
            return False

    # 1) 默认定义唯一 + 策略一致
    defaults = conn.execute(
        "SELECT purpose, COUNT(*) FROM org_hierarchy_defs "
        "WHERE status = 'active' AND is_default = 1 GROUP BY purpose").fetchall()
    for purpose, cnt in defaults:
        if cnt > 1:
            print('[v626 verify] FAIL: purpose={0} 存在 {1} 个 active 默认层级'.format(
                purpose, cnt))
            ok = False
    for def_id, code, purpose, scope_entity in conn.execute(
            'SELECT id, code, purpose, scope_entity FROM org_hierarchy_defs'):
        policy = (org_domain.get_config().get('hierarchy_purpose_policy') or {}).get(
            purpose)
        if not policy:
            print('[v626 verify] FAIL: def#{0} 未知 purpose={1}'.format(def_id, purpose))
            ok = False
            continue
        if scope_entity not in (policy.get('scope_entities') or []):
            print('[v626 verify] FAIL: def#{0} scope_entity={1} 不被 purpose 允许'.format(
                def_id, scope_entity))
            ok = False

    # 2) 版本区间：不重叠/不悬空/最后 open-ended
    for (hierarchy_id,) in conn.execute(
            'SELECT DISTINCT hierarchy_id FROM org_hierarchy_versions').fetchall():
        versions = conn.execute(
            "SELECT id, version_no, effective_from, effective_to FROM "
            "org_hierarchy_versions WHERE hierarchy_id = ? AND status = 'published' "
            "ORDER BY effective_from", (hierarchy_id,)).fetchall()
        for index, ver in enumerate(versions):
            ver_id, _no, eff_from, eff_to = ver
            if not eff_from:
                print('[v626 verify] FAIL: version#{0} effective_from 为空'.format(ver_id))
                ok = False
            if index < len(versions) - 1:
                next_from = versions[index + 1][2]
                if eff_to is None:
                    print('[v626 verify] FAIL: version#{0} 未关闭 effective_to 但存在后续版本'.format(
                        ver_id))
                    ok = False
                elif eff_to != next_from:
                    print('[v626 verify] FAIL: version#{0} effective_to={1} 与下一版本 '
                          'effective_from={2} 悬空/重叠'.format(ver_id, eff_to, next_from))
                    ok = False
            elif eff_to is not None:
                print('[v626 verify] FAIL: 最后版本 version#{0} 应 open-ended'.format(ver_id))
                ok = False

    # 3) 每个已发布版本：节点/闭包一致性 + 父节点 + 类型矩阵
    for version_id, hierarchy_id, scope_entity, status in conn.execute(
            'SELECT v.id, v.hierarchy_id, d.scope_entity, v.status '
            'FROM org_hierarchy_versions v JOIN org_hierarchy_defs d '
            'ON d.id = v.hierarchy_id').fetchall():
        nodes = conn.execute(
            'SELECT org_id, parent_org_id, is_root, org_entity FROM org_hierarchy_nodes '
            'WHERE version_id = ?', (version_id,)).fetchall()
        node_ids = {n[0] for n in nodes}
        parents = {}
        for org_id, parent_id, is_root, org_entity in nodes:
            if org_entity != scope_entity:
                print('[v626 verify] FAIL: version#{0} node#{1} org_entity={2} 与 scope={3} 不一致'
                      .format(version_id, org_id, org_entity, scope_entity))
                ok = False
            if parent_id is not None and parent_id not in node_ids:
                print('[v626 verify] FAIL: version#{0} node#{1} 父节点 {2} 不在版本内'
                      .format(version_id, org_id, parent_id))
                ok = False
            if parent_id == org_id:
                print('[v626 verify] FAIL: version#{0} node#{1} 自引用'.format(
                    version_id, org_id))
                ok = False
            if bool(is_root) != (parent_id is None):
                print('[v626 verify] FAIL: version#{0} node#{1} is_root 与 parent 不一致'
                      .format(version_id, org_id))
                ok = False
            parents[org_id] = parent_id
        # 成环检测
        for node_id in node_ids:
            seen = set()
            current = node_id
            while current is not None:
                if current in seen:
                    print('[v626 verify] FAIL: version#{0} 存在环 (node#{1})'.format(
                        version_id, node_id))
                    ok = False
                    break
                seen.add(current)
                current = parents.get(current)
            if not ok:
                break
        # 闭包一致性（draft 尚未发布，不要求闭包）
        if status != 'draft':
            expected = set()
            for node_id in node_ids:
                depth = 0
                current = node_id
                seen = set()
                while current is not None and current not in seen:
                    seen.add(current)
                    expected.add((current, node_id, depth))
                    current = parents.get(current)
                    depth += 1
            actual = {
                (r[0], r[1], r[2]) for r in conn.execute(
                    'SELECT ancestor_id, descendant_id, depth FROM org_hierarchy_closures '
                    'WHERE version_id = ?', (version_id,))
            }
            if expected != actual:
                print('[v626 verify] FAIL: version#{0} 闭包与节点不一致 (missing={1}, extra={2})'
                      .format(version_id, len(expected - actual), len(actual - expected)))
                ok = False
        if status == 'published':
            # 4) 仅最新 published 版本与旧树 parity（历史版本不随投影变化）
            latest = conn.execute(
                "SELECT id FROM org_hierarchy_versions WHERE hierarchy_id = ? "
                "AND status = 'published' ORDER BY effective_from DESC LIMIT 1",
                (hierarchy_id,)).fetchone()
            if latest and latest[0] != version_id:
                continue
            legacy = _legacy_parent_map(conn, scope_entity)
            for node_id, parent_id in parents.items():
                if node_id not in legacy:
                    continue
                legacy_parent = legacy.get(node_id)
                if legacy_parent not in node_ids:
                    legacy_parent = None
                if legacy_parent != parent_id:
                    print('[v626 verify] FAIL: {0} node#{1} parent={2} 与旧树 parent={3} '
                          '不一致'.format(scope_entity, node_id, parent_id, legacy_parent))
                    ok = False

    if _table_exists(conn, CONFLICT_TABLE):
        unresolved = conn.execute(
            'SELECT hierarchy_code, org_entity, org_id, reason FROM {0} '
            'WHERE resolved = 0'.format(CONFLICT_TABLE)).fetchall()
        if unresolved:
            print('[v626 verify] FAIL: 未处理回填冲突 {0} 条: {1}'.format(
                len(unresolved), unresolved[:5]))
            ok = False

    print('[v626 verify] {0}'.format('PASS' if ok else 'FAIL'))
    return ok


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v626 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    try:
        for table in ('org_hierarchy_closures', 'org_hierarchy_nodes',
                      'org_hierarchy_versions', 'org_hierarchy_defs',
                      CONFLICT_TABLE):
            conn.execute('DROP TABLE IF EXISTS {0}'.format(table))
        for index in ('idx_org_hierarchy_closure_unique',
                      'idx_org_hierarchy_closure_ancestor',
                      'idx_org_hierarchy_closure_descendant',
                      'idx_org_hierarchy_def_code',
                      'idx_org_hierarchy_def_default',
                      'idx_org_hierarchy_def_purpose',
                      'idx_org_hierarchy_defs_name',
                      'idx_org_hierarchy_node_unique',
                      'idx_org_hierarchy_node_parent',
                      'idx_org_hierarchy_node_hierarchy',
                      'idx_org_hierarchy_version_no',
                      'idx_org_hierarchy_version_from',
                      'idx_org_hierarchy_version_status',
                      'idx_org_hierarchy_version_effective',
                      'idx_org_hierarchy_versions_tenant'):
            conn.execute('DROP INDEX IF EXISTS {0}'.format(index))
        conn.commit()
        print('[v626 rollback] 完成（新层级表已删除，旧表未改动）')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v626 rollback] 失败: {0}'.format(exc))
        return False


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v626 rollback] DB 不存在: {0}'.format(db_path))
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
