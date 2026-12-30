# -*- coding: utf-8 -*-
"""[v446 2026-12-03] 合同条款触发规则表 + 平台种子导入（规则模型范围 M1）

依据:
  docs/specs/spec-rule-model-scope-2026-12-03.md v1.1 §9.3.2 / §9.3.4 / §9.8 M1
  meta/schemas/contract_clause_rule.yaml（列结构真源）
  meta/seeds/strategic_contract_clause_triggers.yaml（平台种子）

范围:
  1. 新建租户级规则表 contract_clause_rules：
     tenant_id=0 平台种子，tenant_id=N 租户覆盖，按 rule_key 合并。
  2. 索引：同租户同 rule_key 仅一条 active（部分唯一索引）。
  3. 把 YAML 种子按 tenant_id=0 幂等 upsert（默认 rules 为空 = 无操作）。

口径:
  · 列结构以 meta/schemas/generated_schema.sql 为准（本迁移与其保持一致）；
  · 运行期只读 status='active'；YAML 只作平台种子，不再在求值路径读取；
  · 租户行 enabled=0 表示显式禁用同名平台规则，不是删除；
  · 平台层固定 tenant_id=0（meta/core/tenancy.py PLATFORM_TENANT_ID），
    不使用历史服务里的 "IN (?, 1)" 口径。

幂等: 表 / 索引先查后用；种子按 (tenant_id=0, rule_key) 判重，已存在则跳过。
回滚: DROP INDEX + DROP TABLE contract_clause_rules（种子随表删除）。
"""
import json
import sqlite3
from pathlib import Path

TABLE = 'contract_clause_rules'
SEED_PATH = Path(__file__).resolve().parents[1] / 'seeds' / 'strategic_contract_clause_triggers.yaml'
PLATFORM_TENANT_ID = 0
ENUM_TYPE_ID = 'contract_clause_rule_status'
ENUM_TYPE_NAME = '合同条款规则状态'
ENUM_VALUES = (
    ('active', '生效', 'Active'),
    ('inactive', '失效', 'Inactive'),
    ('draft', '草稿', 'Draft'),
)

TABLE_DDL = """
CREATE TABLE IF NOT EXISTS contract_clause_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_key TEXT NOT NULL,
    contract_type_id INTEGER,
    when_json TEXT NOT NULL,
    required_clause_codes_json TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    enabled INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(200) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'inactive', 'draft')),
    version TEXT,
    effective_from DATETIME,
    effective_to DATETIME,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (contract_type_id) REFERENCES contract_types(id)
)
"""

INDEXES = (
    'CREATE INDEX IF NOT EXISTS idx_contract_clause_rules_contract_type_id '
    'ON contract_clause_rules(contract_type_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_clause_rule_active '
    "ON contract_clause_rules(tenant_id, rule_key) WHERE status = 'active'",
    'CREATE INDEX IF NOT EXISTS idx_contract_clause_rule_lookup '
    'ON contract_clause_rules(contract_type_id, enabled, status)',
    'CREATE INDEX IF NOT EXISTS idx_contract_clause_rules_priority '
    'ON contract_clause_rules(priority)',
    'CREATE INDEX IF NOT EXISTS idx_contract_clause_rules_tenant '
    'ON contract_clause_rules(tenant_id)',
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn: sqlite3.Connection, table: str) -> list:
    if not _table_exists(conn, table):
        return []
    return [row[1] for row in conn.execute(
        'PRAGMA table_info({0})'.format(table)).fetchall()]


def _do_table(conn: sqlite3.Connection) -> None:
    if _table_exists(conn, TABLE):
        print('  - [SKIP] 表 {0} 已存在'.format(TABLE))
    else:
        conn.execute(TABLE_DDL)
        print('  - [CREATE] 表 {0}'.format(TABLE))
    for sql in INDEXES:
        conn.execute(sql)


def _do_enum(conn: sqlite3.Connection) -> None:
    """注册状态枚举（与 YAML enum_values 一致，LINT-2 口径）。"""
    if not _table_exists(conn, 'enum_types'):
        print('  - [SKIP] enum_types 表不存在')
        return
    exists = conn.execute(
        'SELECT 1 FROM enum_types WHERE id=?', (ENUM_TYPE_ID,)).fetchone()
    if not exists:
        conn.execute(
            "INSERT INTO enum_types (id, name, category, mutability, "
            "dimension_schema, description, created_at) "
            "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
            (ENUM_TYPE_ID, ENUM_TYPE_NAME, '合同条款规则发布状态'))
        print('  - [CREATE] 枚举类型 {0}'.format(ENUM_TYPE_ID))
    for sort_order, (code, name, name_en) in enumerate(ENUM_VALUES, start=1):
        if conn.execute(
                'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                (ENUM_TYPE_ID, code)).fetchone():
            continue
        conn.execute(
            "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
            "sort_order, is_active, is_system, created_at) "
            "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
            (ENUM_TYPE_ID, code, name, name_en, sort_order))
        print('    - [CREATE] 枚举值 {0}.{1}'.format(ENUM_TYPE_ID, code))


def _load_seed() -> dict:
    if not SEED_PATH.exists():
        print('  - [SKIP] 种子文件不存在: {0}'.format(SEED_PATH))
        return {}
    import yaml
    with SEED_PATH.open('r', encoding='utf-8') as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError('种子顶层必须是对象: {0}'.format(SEED_PATH))
    return data


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _do_seed(conn: sqlite3.Connection) -> None:
    data = _load_seed()
    rules = data.get('rules') or []
    if not rules:
        print('  - [SKIP] 种子 rules 为空（默认无平台条款规则）')
        return

    version = str(data.get('version') or '')
    now = conn.execute("SELECT datetime('now')").fetchone()[0]
    for item in rules:
        rule_key = str(item.get('id') or '').strip()
        if not rule_key:
            raise ValueError('种子规则缺少 id')
        when = item.get('when') or {}
        codes = item.get('required_clause_codes') or []
        if not isinstance(when, dict) or not isinstance(codes, list):
            raise ValueError('种子规则形状非法: {0}'.format(rule_key))

        exists = conn.execute(
            "SELECT id FROM {0} WHERE tenant_id=? AND rule_key=? AND status='active'"
            .format(TABLE), (PLATFORM_TENANT_ID, rule_key)).fetchone()
        if exists:
            print('  - [SKIP] 平台规则已存在: {0}'.format(rule_key))
            continue
        conn.execute(
            "INSERT INTO {0} (tenant_id, rule_key, contract_type_id, when_json, "
            " required_clause_codes_json, priority, enabled, status, version, "
            " description, created_at, updated_at) "
            "VALUES (?, ?, NULL, ?, ?, ?, 1, 'active', ?, ?, ?, ?)".format(TABLE),
            (PLATFORM_TENANT_ID, rule_key, _dump(when), _dump(codes),
             int(item.get('priority') or 100), version,
             item.get('description') or '平台种子', now, now))
        print('  - [CREATE] 平台规则 {0}'.format(rule_key))


def migrate_conn(conn) -> bool:
    print('[v446] 开始: 合同条款触发规则表 + 平台种子')
    _do_table(conn)
    _do_enum(conn)
    _do_seed(conn)
    conn.commit()
    print('[v446] 迁移提交完成')
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v446] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return migrate_conn(conn)
    except Exception as e:
        conn.rollback()
        print('[v446] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v446 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        if not _table_exists(conn, TABLE):
            print('[v446 verify] FAIL: 缺表 {0}'.format(TABLE))
            return False
        columns = set(_columns(conn, TABLE))
        for column in ('rule_key', 'contract_type_id', 'when_json',
                       'required_clause_codes_json', 'priority', 'enabled',
                       'status', 'version', 'effective_from', 'effective_to',
                       'tenant_id'):
            if column not in columns:
                print('[v446 verify] FAIL: {0} 缺列 {1}'.format(TABLE, column))
                ok = False
        for index in ('uq_contract_clause_rule_active',
                      'idx_contract_clause_rule_lookup',
                      'idx_contract_clause_rules_tenant'):
            if not conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
                    (index,)).fetchone():
                print('[v446 verify] FAIL: 缺索引 {0}'.format(index))
                ok = False
        if ok:
            print('[v446 verify] OK')
        return ok
    finally:
        conn.close()