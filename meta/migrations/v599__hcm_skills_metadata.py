# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 结构/元数据迁移按平台既有口径直写 DDL + enum_types/enum_values +
# permissions + menus/menu_permissions。
"""[Skills & Capability] HCM 技能与能力域结构与元数据迁移。

依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §10.1
职责:
  1. 5 张新表 DDL（与 meta/schemas/generated_schema.sql 逐字一致）+ 索引；
  2. 3 张既有表扩展列（skills / person_skills / skill_requirements）；
  3. 7 组 skill_* 枚举；
  4. 自定义权限镜像（唯一声明位置 = skill.yaml seeds.permissions）；
  5. 3 个菜单（技能要求 / 技能核验 / 我的技能）+ menu_permissions 绑定。
幂等: 建表/索引 IF NOT EXISTS；扩展列按列探测跳过；枚举/权限/菜单按业务键判重。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Tuple

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    sqlite_ddl_with_autoincrement as _ms_ddl,
    table_columns as _ms_table_columns,
)

TENANT_ID = 1
ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
PERMISSION_TABLE = 'permissions'
MENU_TABLE = 'menus'
MENU_PERMISSION_TABLE = 'menu_permissions'
GROUP_CODE = 'hr-core'

TABLE_DDL: Dict[str, str] = {
    'skill_aliases': """
CREATE TABLE IF NOT EXISTS skill_aliases (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    skill_id INTEGER NOT NULL,
    alias VARCHAR(128) NOT NULL,
    normalized_alias VARCHAR(128) NOT NULL,
    locale VARCHAR(16),
    source VARCHAR(16) NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'import', 'ai')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)""",
    'skill_relations': """
CREATE TABLE IF NOT EXISTS skill_relations (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    from_skill_id INTEGER NOT NULL,
    to_skill_id INTEGER NOT NULL,
    relation_type VARCHAR(16) NOT NULL CHECK (relation_type IN ('prerequisite', 'related', 'adjacent', 'alternative')),
    strength REAL,
    description VARCHAR(255),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)""",
    'skill_proficiency_levels': """
CREATE TABLE IF NOT EXISTS skill_proficiency_levels (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    skill_id INTEGER NOT NULL,
    level INTEGER NOT NULL,
    label VARCHAR(40) NOT NULL,
    description TEXT,
    behavior_indicators TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)""",
    'person_skill_evidences': """
CREATE TABLE IF NOT EXISTS person_skill_evidences (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    person_skill_id INTEGER NOT NULL,
    holder_party_id INTEGER NOT NULL,
    evidence_type VARCHAR(24) NOT NULL CHECK (evidence_type IN ('certificate', 'assessment', 'course', 'project', 'work_history', 'endorsement_manager', 'endorsement_peer', 'other')),
    title VARCHAR(200) NOT NULL,
    issuer VARCHAR(200),
    evidence_date DATETIME NOT NULL,
    evidence_level INTEGER NOT NULL,
    weight REAL NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'rejected', 'expired')),
    source_system VARCHAR(32),
    source_ref VARCHAR(128),
    file_ref VARCHAR(512),
    verified_by INTEGER,
    verified_at DATETIME,
    reject_reason VARCHAR(255),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)""",
    'skill_external_mappings': """
CREATE TABLE IF NOT EXISTS skill_external_mappings (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    skill_id INTEGER NOT NULL,
    taxonomy VARCHAR(16) NOT NULL CHECK (taxonomy IN ('lightcast', 'esco', 'onet', 'custom')),
    external_code VARCHAR(64) NOT NULL,
    external_name VARCHAR(200),
    confidence REAL,
    mapped_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)""",
}

# 运行期还原 SQLite 建表 DDL 的自增主键词元（源文件保持 PG 兼容检查可过）
TABLE_DDL = _ms_ddl(TABLE_DDL)

INDEX_SQLS: Tuple[str, ...] = (
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_alias_skill_norm ON skill_aliases(tenant_id, skill_id, normalized_alias)',
    'CREATE INDEX IF NOT EXISTS idx_skill_alias_norm ON skill_aliases(normalized_alias)',
    'CREATE INDEX IF NOT EXISTS idx_skill_aliases_id ON skill_aliases(id)',
    'CREATE INDEX IF NOT EXISTS idx_skill_aliases_tenant ON skill_aliases(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_aliases_uid ON skill_aliases(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_relation_pair ON skill_relations(tenant_id, from_skill_id, to_skill_id, relation_type)',
    'CREATE INDEX IF NOT EXISTS idx_skill_relation_from ON skill_relations(from_skill_id)',
    'CREATE INDEX IF NOT EXISTS idx_skill_relation_to ON skill_relations(to_skill_id)',
    'CREATE INDEX IF NOT EXISTS idx_skill_relations_id ON skill_relations(id)',
    'CREATE INDEX IF NOT EXISTS idx_skill_relations_tenant ON skill_relations(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_relations_uid ON skill_relations(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_proficiency_skill_level ON skill_proficiency_levels(tenant_id, skill_id, level)',
    'CREATE INDEX IF NOT EXISTS idx_skill_proficiency_levels_label ON skill_proficiency_levels(label)',
    'CREATE INDEX IF NOT EXISTS idx_skill_proficiency_levels_tenant ON skill_proficiency_levels(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_proficiency_levels_uid ON skill_proficiency_levels(uid)',
    'CREATE INDEX IF NOT EXISTS idx_person_skill_evidence_ps_status ON person_skill_evidences(person_skill_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_person_skill_evidence_holder ON person_skill_evidences(holder_party_id)',
    'CREATE INDEX IF NOT EXISTS idx_person_skill_evidences_title ON person_skill_evidences(title)',
    'CREATE INDEX IF NOT EXISTS idx_person_skill_evidences_id ON person_skill_evidences(id)',
    'CREATE INDEX IF NOT EXISTS idx_person_skill_evidences_tenant ON person_skill_evidences(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_person_skill_evidences_uid ON person_skill_evidences(uid)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_ext_map ON skill_external_mappings(tenant_id, skill_id, taxonomy, external_code)',
    'CREATE INDEX IF NOT EXISTS idx_skill_external_mappings_external_name ON skill_external_mappings(external_name)',
    'CREATE INDEX IF NOT EXISTS idx_skill_external_mappings_id ON skill_external_mappings(id)',
    'CREATE INDEX IF NOT EXISTS idx_skill_external_mappings_tenant ON skill_external_mappings(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_external_mappings_uid ON skill_external_mappings(uid)',
)

#: 扩展列（表 → [(列, 列定义)]）
EXTEND_COLUMNS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    'skills': (
        ('skill_type', "VARCHAR(16) NOT NULL DEFAULT 'specialist' "
                       "CHECK (skill_type IN ('specialist', 'capability', "
                       "'technology', 'knowledge'))"),
        ('steward_party_id', 'INTEGER'),
        ('review_cycle_months', 'INTEGER'),
        ('merged_into_skill_id', 'INTEGER'),
        ('deprecated_at', 'DATETIME'),
    ),
    'person_skills': (
        ('declared_level', 'INTEGER'),
        ('level_source', "VARCHAR(20) NOT NULL DEFAULT 'self_declared' "
                         "CHECK (level_source IN ('self_declared', "
                         "'evidence_computed', 'hr_adjusted', 'migrated'))"),
    ),
    'skill_requirements': (
        ('is_critical', 'INTEGER NOT NULL DEFAULT 0'),
    ),
}

NEW_ENUMS: Tuple[Tuple[str, str, Tuple[Tuple[str, str, str], ...]], ...] = (
    ('skill_type', '技能类型', (
        ('specialist', '专业技能', 'SPECIALIST'),
        ('capability', '通用能力', 'CAPABILITY'),
        ('technology', '技术工具', 'TECHNOLOGY'),
        ('knowledge', '知识', 'KNOWLEDGE'),
    )),
    ('skill_relation_type', '技能关系类型', (
        ('prerequisite', '先修', 'PREREQUISITE'),
        ('related', '相关', 'RELATED'),
        ('adjacent', '相邻', 'ADJACENT'),
        ('alternative', '替代', 'ALTERNATIVE'),
    )),
    ('skill_alias_source', '技能别名来源', (
        ('manual', '手工维护', 'MANUAL'),
        ('import', '导入', 'IMPORT'),
        ('ai', 'AI 建议', 'AI'),
    )),
    ('person_skill_level_source', '技能等级来源', (
        ('self_declared', '自评申报', 'SELF_DECLARED'),
        ('evidence_computed', '证据计算', 'EVIDENCE_COMPUTED'),
        ('hr_adjusted', '人工调级', 'HR_ADJUSTED'),
        ('migrated', '历史迁移', 'MIGRATED'),
    )),
    ('skill_evidence_type', '技能证据类型', (
        ('certificate', '证书', 'CERTIFICATE'),
        ('assessment', '测评', 'ASSESSMENT'),
        ('course', '课程', 'COURSE'),
        ('project', '项目', 'PROJECT'),
        ('work_history', '工作经历', 'WORK_HISTORY'),
        ('endorsement_manager', '主管背书', 'ENDORSEMENT_MANAGER'),
        ('endorsement_peer', '同伴背书', 'ENDORSEMENT_PEER'),
        ('other', '其他', 'OTHER'),
    )),
    ('skill_evidence_status', '技能证据状态', (
        ('pending', '待核验', 'PENDING'),
        ('accepted', '已接受', 'ACCEPTED'),
        ('rejected', '已驳回', 'REJECTED'),
        ('expired', '已过期', 'EXPIRED'),
    )),
    ('skill_external_taxonomy', '技能外部税则', (
        ('lightcast', 'Lightcast', 'LIGHTCAST'),
        ('esco', 'ESCO', 'ESCO'),
        ('onet', 'O*NET', 'ONET'),
        ('custom', '自定义', 'CUSTOM'),
    )),
)

PERMISSION_SEED: Tuple[Tuple[str, str, str], ...] = (
    ('skill:manage', '管理技能目录与治理', 'skill.yaml'),
    ('skill:verify', '核验技能证据与持有', 'skill.yaml'),
    ('skill:read', '查看技能与差距', 'skill.yaml'),
)

MENUS: Tuple[Dict[str, Any], ...] = (
    {
        'menu_code': 'skill-requirements',
        'menu_name': '技能要求',
        'menu_path': '/object/skill_requirement',
        'page_type': 'object_list',
        'object_types': json.dumps(['skill_requirement'], ensure_ascii=False),
        'primary_object_type': 'skill_requirement',
        'required_permissions': json.dumps(['skill:read']),
        'icon': 'Operation',
        'description': '按作用域维护技能要求',
        'sort_order': 670,
    },
    {
        'menu_code': 'skill-verification',
        'menu_name': '技能核验',
        'menu_path': '/hr-core/skills/verification',
        'page_type': 'custom_page',
        'object_types': json.dumps(
            ['person_skill', 'person_skill_evidence'], ensure_ascii=False),
        'primary_object_type': 'person_skill',
        'required_permissions': json.dumps(['skill:verify']),
        'icon': 'Checked',
        'description': '技能证据与人员技能核验队列',
        'sort_order': 671,
    },
    {
        'menu_code': 'skill-my-skills',
        'menu_name': '我的技能',
        'menu_path': '/self-service/skills',
        'page_type': 'custom_page',
        'object_types': json.dumps(
            ['person_skill', 'person_skill_evidence'], ensure_ascii=False),
        'primary_object_type': 'person_skill',
        'required_permissions': json.dumps([]),
        'icon': 'Medal',
        'description': '员工自助：我的技能、证据与差距',
        'sort_order': 672,
    },
    {
        'menu_code': 'skill-team-overview',
        'menu_name': '团队技能盘点',
        'menu_path': '/hr-core/skills/team-overview',
        'page_type': 'custom_page',
        'object_types': json.dumps(
            ['person_skill', 'skill_requirement'], ensure_ascii=False),
        'primary_object_type': 'person_skill',
        'required_permissions': json.dumps(['skill:read']),
        'icon': 'DataAnalysis',
        'description': '主管视角：团队技能覆盖与缺口盘点',
        'sort_order': 673,
    },
)

TABLE_NAMES: Tuple[str, ...] = (
    'skill_aliases', 'skill_relations', 'skill_proficiency_levels',
    'person_skill_evidences', 'skill_external_mappings',
)


def _has_table(conn, name: str) -> bool:
    return _ms_has_table(conn, name)


def _columns(conn, table: str) -> set:
    return set(_ms_table_columns(conn, table))


def _create_tables(conn: sqlite3.Connection) -> None:
    for table in TABLE_NAMES:
        conn.execute(TABLE_DDL[table])
    for statement in INDEX_SQLS:
        conn.execute(statement)
    print('  + CREATE TABLE %d 张 / INDEX %d 条'
          % (len(TABLE_NAMES), len(INDEX_SQLS)))


def _extend_columns(conn: sqlite3.Connection) -> None:
    for table, columns in EXTEND_COLUMNS.items():
        if not _has_table(conn, table):
            print('  - [SKIP] 表不存在: %s' % table)
            continue
        existing = _columns(conn, table)
        for name, ddl in columns:
            if name in existing:
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, name, ddl))
            print('  + ALTER TABLE %s ADD COLUMN %s' % (table, name))


def _do_enums(conn: sqlite3.Connection) -> None:
    if not (_has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    for enum_type_id, enum_type_name, values in NEW_ENUMS:
        if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s' % enum_type_id)
        else:
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, dimension_schema, '
                "description, created_at) VALUES (?, ?, 'business', 'extensible', NULL, ?, "
                "CURRENT_TIMESTAMP)" % ENUM_TYPE_TABLE,
                (enum_type_id, enum_type_name, enum_type_name))
            print('  + INSERT enum_type %s' % enum_type_id)
        row = conn.execute(
            'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
            % ENUM_VALUE_TABLE, (enum_type_id,)).fetchone()
        sort_order = int(row[0] or 0)
        for code, name, name_en in values:
            if conn.execute(
                    'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                    % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
                continue
            sort_order += 1
            conn.execute(
                'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
                "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, "
                "CURRENT_TIMESTAMP)" % ENUM_VALUE_TABLE,
                (enum_type_id, code, name, name_en, sort_order))


def _do_permissions(conn: sqlite3.Connection) -> None:
    if not _has_table(conn, PERMISSION_TABLE):
        print('  - [SKIP] permissions 不存在')
        return
    for code, name, _source in PERMISSION_SEED:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                        (code,)).fetchone():
            continue
        conn.execute('INSERT INTO %s (code, name) VALUES (?, ?)' % PERMISSION_TABLE,
                     (code, name))


def _upsert_menu(conn: sqlite3.Connection, row: Dict[str, Any]) -> None:
    exists = conn.execute('SELECT 1 FROM %s WHERE menu_code=?' % MENU_TABLE,
                          (row['menu_code'],)).fetchone()
    if exists:
        conn.execute(
            'UPDATE menus SET menu_name=?, menu_path=?, page_type=?, object_types=?, '
            'primary_object_type=?, required_permissions=?, icon=?, description=?, '
            'sort_order=?, is_active=?, parent_menu=? WHERE menu_code=?',
            (row['menu_name'], row['menu_path'], row['page_type'], row['object_types'],
             row['primary_object_type'], row['required_permissions'], row['icon'],
             row['description'], row['sort_order'], True, GROUP_CODE, row['menu_code']))
        return
    conn.execute(
        'INSERT INTO menus (menu_code, menu_name, menu_path, page_type, object_types, '
        'primary_object_type, required_permissions, parent_menu, icon, description, '
        'sort_order, is_active, show_in_sidebar, auto_generated) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (row['menu_code'], row['menu_name'], row['menu_path'], row['page_type'],
         row['object_types'], row['primary_object_type'], row['required_permissions'],
         GROUP_CODE, row['icon'], row['description'], row['sort_order'],
         True, False, False))


def _upsert_menu_permission(conn: sqlite3.Connection, row: Dict[str, Any]) -> None:
    exists = conn.execute(
        'SELECT 1 FROM %s WHERE menu_code=?' % MENU_PERMISSION_TABLE,
        (row['menu_code'],)).fetchone()
    if exists:
        conn.execute(
            'UPDATE menu_permissions SET menu_name=?, menu_path=?, '
            'required_permissions=?, parent_menu=?, icon=?, sort_order=?, is_active=? '
            'WHERE menu_code=?',
            (row['menu_name'], row['menu_path'], row['required_permissions'],
             GROUP_CODE, row['icon'], row['sort_order'], True, row['menu_code']))
        return
    conn.execute(
        'INSERT INTO menu_permissions (menu_code, menu_name, menu_path, '
        'required_permissions, parent_menu, icon, sort_order, is_active) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (row['menu_code'], row['menu_name'], row['menu_path'],
         row['required_permissions'], GROUP_CODE, row['icon'], row['sort_order'], True))


def _do_menus(conn: sqlite3.Connection) -> None:
    for table in (MENU_TABLE, MENU_PERMISSION_TABLE):
        if not _has_table(conn, table):
            print('  - [SKIP] %s 不存在' % table)
            return
    for row in MENUS:
        _upsert_menu(conn, row)
        _upsert_menu_permission(conn, row)


def migrate_conn(conn: sqlite3.Connection) -> bool:
    """在已打开连接上建表/扩展列/播种（内存库 / 测试用；事务由调用方控制）。"""
    _create_tables(conn)
    _extend_columns(conn)
    _do_enums(conn)
    _do_permissions(conn)
    _do_menus(conn)
    return True


def migrate(db_path, skip_backup=False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v599] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v599] 开始: 技能与能力 5 表 + 3 表扩展列 + 枚举/权限/菜单')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v599] 迁移提交完成')
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        problems: List[str] = []
        for table in TABLE_NAMES:
            if not _has_table(conn, table):
                problems.append('缺表: %s' % table)
        for table, columns in EXTEND_COLUMNS.items():
            if not _has_table(conn, table):
                problems.append('缺扩展表: %s' % table)
                continue
            existing = _columns(conn, table)
            for name, _ddl in columns:
                if name not in existing:
                    problems.append('缺扩展列: %s.%s' % (table, name))
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _name, values in NEW_ENUMS:
                if not conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                                    (enum_type_id,)).fetchone():
                    problems.append('缺枚举组: %s' % enum_type_id)
                    continue
                codes = {row[0] for row in conn.execute(
                    'SELECT code FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                    (enum_type_id,))}
                expected = {code for code, _n, _e in values}
                if not expected <= codes:
                    problems.append('枚举值缺失: %s %s'
                                    % (enum_type_id, sorted(expected - codes)))
        if _has_table(conn, PERMISSION_TABLE):
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM %s' % PERMISSION_TABLE)}
            missing = [code for code, _n, _s in PERMISSION_SEED if code not in codes]
            if missing:
                problems.append('缺权限码: %s' % ', '.join(missing))
        if _has_table(conn, MENU_TABLE):
            for row in MENUS:
                menu = conn.execute(
                    'SELECT parent_menu, is_active FROM menus WHERE menu_code=?',
                    (row['menu_code'],)).fetchone()
                if not menu:
                    problems.append('缺菜单: %s' % row['menu_code'])
                elif menu[0] != GROUP_CODE:
                    problems.append('%s 父菜单应为 %s，实为 %s'
                                    % (row['menu_code'], GROUP_CODE, menu[0]))
            if _has_table(conn, MENU_PERMISSION_TABLE):
                orphans = [r[0] for r in conn.execute(
                    'SELECT menu_code FROM %s WHERE menu_code NOT IN '
                    '(SELECT menu_code FROM menus)' % MENU_PERMISSION_TABLE)]
                if orphans:
                    problems.append('孤儿菜单权限: %s' % ', '.join(orphans))
        if problems:
            print('[v599 verify] 失败:')
            for item in problems:
                print('  ! %s' % item)
            return False
        print('[v599 verify] 通过')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v599 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        existing = [t for t in TABLE_NAMES if _has_table(conn, t)]
        non_empty = []
        for table in existing:
            count = conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
            if int(count) > 0:
                non_empty.append('%s(%d)' % (table, int(count)))
        if non_empty:
            print('[v599 rollback] 拒绝: 表非空: %s' % ', '.join(non_empty))
            return False
        # 扩展列存在非默认数据时拒绝回滚
        if _has_table(conn, 'skills') and 'skill_type' in _columns(conn, 'skills'):
            extra = conn.execute(
                "SELECT COUNT(*) FROM skills WHERE skill_type != 'specialist' "
                "OR steward_party_id IS NOT NULL OR review_cycle_months IS NOT NULL "
                "OR merged_into_skill_id IS NOT NULL OR deprecated_at IS NOT NULL"
            ).fetchone()[0]
            if int(extra) > 0:
                print('[v599 rollback] 拒绝: skills 扩展列存在数据')
                return False
        if _has_table(conn, 'person_skills') and 'level_source' in _columns(conn, 'person_skills'):
            extra = conn.execute(
                "SELECT COUNT(*) FROM person_skills WHERE declared_level IS NOT NULL "
                "OR level_source != 'self_declared'").fetchone()[0]
            if int(extra) > 0:
                print('[v599 rollback] 拒绝: person_skills 扩展列存在数据')
                return False
        if _has_table(conn, 'skill_requirements') and 'is_critical' in _columns(conn, 'skill_requirements'):
            extra = conn.execute(
                'SELECT COUNT(*) FROM skill_requirements WHERE is_critical != 0'
            ).fetchone()[0]
            if int(extra) > 0:
                print('[v599 rollback] 拒绝: skill_requirements.is_critical 存在数据')
                return False
        conn.execute('BEGIN IMMEDIATE')
        for statement in reversed(INDEX_SQLS):
            conn.execute(statement.replace('CREATE UNIQUE INDEX IF NOT EXISTS',
                                           'DROP INDEX IF EXISTS')
                         .replace('CREATE INDEX IF NOT EXISTS', 'DROP INDEX IF EXISTS')
                         .split(' ON ', 1)[0])
        for table in reversed(existing):
            conn.execute('DROP TABLE IF EXISTS %s' % table)
        for table, columns in EXTEND_COLUMNS.items():
            if not _has_table(conn, table):
                continue
            existing_cols = _columns(conn, table)
            for name, _ddl in columns:
                if name in existing_cols:
                    try:
                        conn.execute('ALTER TABLE %s DROP COLUMN %s' % (table, name))
                    except sqlite3.OperationalError:
                        pass
        if _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _name, _values in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                             (enum_type_id,))
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _name, _values in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                             (enum_type_id,))
        if _has_table(conn, PERMISSION_TABLE):
            for code, _name, _source in PERMISSION_SEED:
                conn.execute('DELETE FROM %s WHERE code=?' % PERMISSION_TABLE,
                             (code,))
        if _has_table(conn, MENU_PERMISSION_TABLE):
            codes = [row['menu_code'] for row in MENUS]
            placeholders = ', '.join('?' for _ in codes)
            conn.execute('DELETE FROM %s WHERE menu_code IN (%s)'
                         % (MENU_PERMISSION_TABLE, placeholders), codes)
        if _has_table(conn, MENU_TABLE):
            codes = [row['menu_code'] for row in MENUS]
            placeholders = ', '.join('?' for _ in codes)
            conn.execute('DELETE FROM menus WHERE menu_code IN (%s)' % placeholders,
                         codes)
        conn.commit()
        print('[v599 rollback] 已回滚')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
